"""System prompt construction + standards (AGENTS.md etc.) loading.

The system prompt is built once per task *prompt epoch* and frozen: identical bytes on
every request. All volatile data (time, env, project standards, memory, skill index,
workspace folders, workflow plan) is stamped at epoch start, which keeps provider
prefix caches hot. Which sections are injected is configurable (Settings → Context).
Quick chats get only the quick-chat system prompt — no project context at all.
"""

from __future__ import annotations

import platform
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from ..agents import Agent
from ..config import Settings
from ..paths import Paths
from ..skills.store import SkillStore
from ..tools.schemas import tools_for_task
from ..util import sha256_short


def load_standards(workdir: Path | None, settings: Settings) -> str:
    """Concatenate AGENTS.md / CLAUDE.md / … from the project tree (and parents)."""
    cfg = settings.standards
    if not cfg.enabled or not cfg.files or workdir is None:
        return ""
    seen: set[Path] = set()
    chunks: list[str] = []
    total = 0
    current = workdir.resolve()
    for _ in range(12):  # workdir and up to 11 parents
        for fname in cfg.files:
            candidate = current / fname
            try:
                if not candidate.is_file():
                    continue
                resolved = candidate.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                text = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if len(text) > cfg.max_chars_per_file:
                text = text[: cfg.max_chars_per_file] + f"\n... [truncated at {cfg.max_chars_per_file} chars]"
            remaining = cfg.max_total_chars - total
            if remaining <= 0:
                break
            if len(text) > remaining:
                text = text[:remaining] + "\n... [truncated]"
            try:
                label = str(resolved.relative_to(workdir.resolve()))
            except ValueError:
                label = str(resolved)
            block = f"## {label}\n\n{text.strip()}"
            chunks.append(block)
            total += len(block)
        if current.parent == current:
            break
        current = current.parent
    return "\n\n".join(chunks)


def format_memory(memory_snapshot: dict[str, str]) -> str:
    mem = (memory_snapshot.get("memory") or "").strip()
    usr = (memory_snapshot.get("user") or "").strip()
    parts = ["## Working memory (notes)", mem or "(empty)", "", "## User profile", usr or "(empty)"]
    return "\n".join(parts)


def format_skills(index: list[dict[str, str]]) -> str:
    if not index:
        return "(no skills available)"
    lines = []
    for item in index:
        cat = f" [{item['category']}]" if item.get("category") else ""
        lines.append(f"- {item['name']}{cat}: {item['description']}")
    return "\n".join(lines)


APPROVAL_COPY = {
    "ask": "Every action with side effects (shell commands, file writes, non-read-only MCP/custom tools) requires the user's approval through an approval card. You can keep working while waiting; the result of the approval arrives as the tool result.",
    "auto": "Read-only actions run automatically. Mutating actions (shell commands, file writes/edits, non-read-only MCP/custom tools) require the user's approval.",
    "yolo": "All tool calls are auto-approved (YOLO mode). Be extra careful: never run destructive commands you would not approve yourself.",
}


QUICK_WEB_NOTE = (
    "You can search the web with the `web_search` tool and read pages with `web_extract` "
    "(free, no API keys). Use them when the answer depends on current or external information "
    "and mention the URLs you relied on."
)

SUBAGENT_DELEGATION_RULE = (
    "You can delegate self-contained work with the `subagent` tool. A subagent starts a fresh "
    "conversation and sees only the description, prompt and context you pass — never this chat's "
    "history — and returns just its final result, which keeps your context lean. Delegate when it "
    "pays off: independent research, separate checks, or an isolated coding subtask; put every "
    "requirement, relevant path and what to report in the prompt/context. Issue several `subagent` "
    "calls in the same step to run them in parallel (bounded by Settings → Subagents; default 3, "
    "max 10). Don't redo delegated work yourself, and do small or context-dependent edits directly."
)


def build_quick_prompt(settings: Settings) -> str:
    """Quick chats: just this system prompt — no workspace, memory, skills or file tools.

    While Web access is enabled the quick chat gets ``web_search`` / ``web_extract`` schemas;
    if the (editable) quick prompt does not mention them yet, a short note is appended.
    """
    base = (settings.context.quick_chat_prompt or "").strip()
    if settings.web.enabled and "web_search" not in base:
        base = (base + "\n\n" + QUICK_WEB_NOTE) if base else QUICK_WEB_NOTE
    return base + "\n"


def build_system_prompt(
    *,
    agent: Agent,
    settings: Settings,
    workdir: Path | None,
    standards_text: str,
    memory_snapshot: dict[str, str],
    skill_index: list[dict[str, str]],
    approval_mode: str,
    has_git: bool,
    workspace: list[dict[str, Any]] | None = None,
    git_branch: str = "",
    git_root: str = "",
    workflow_text: str = "",
    kind: str = "task",
    subagents_enabled: bool = False,
    now: datetime | None = None,
) -> str:
    """Deterministic system prompt for one prompt epoch."""
    if kind == "quick":
        return build_quick_prompt(settings)
    if kind == "subagent":
        return _build_subagent_prompt(
            agent=agent,
            settings=settings,
            workdir=workdir,
            standards_text=standards_text,
            memory_snapshot=memory_snapshot,
            skill_index=skill_index,
            approval_mode=approval_mode,
            has_git=has_git,
            workspace=workspace,
            git_branch=git_branch,
            git_root=git_root,
            now=now,
        )

    now = now or datetime.now().astimezone()
    ctx = settings.context
    os_name = platform.system() or sys.platform
    if os_name == "Windows":
        shell = "PowerShell (Windows)"
        shell_hint = "Use PowerShell syntax in shell commands (e.g. Get-ChildItem, Select-String, $env:VAR)."
    elif os_name == "Darwin":
        shell = "bash/zsh (macOS)"
        shell_hint = "Use POSIX shell syntax in shell commands."
    else:
        shell = "bash (Linux)"
        shell_hint = "Use POSIX shell syntax in shell commands."

    sections: list[str] = []
    identity = ""
    if ctx.identity:
        identity = (
            "You are Salfa, an agentic assistant working directly inside a project on the user's machine. "
            "You inspect the codebase, make changes with your tools, run commands to verify them, and report back concisely and accurately."
        )
    profile = ""
    if ctx.agent_profile:
        bits = [f"Name: {agent.name}"]
        if agent.description:
            bits.append(f"Description: {agent.description}")
        soul = agent.soul.strip()
        profile = "## Agent profile\n" + "\n".join(bits) + ("\n\n" + soul if soul else "")
    head = "\n\n".join(x for x in (identity, profile) if x)
    if head:
        sections.append(head)

    if ctx.rules:
        cli_bits = [
            "`salfa tool list` — every extra tool available (MCP servers + custom tools) with a one-line description",
            "`salfa tool schema <name>` — JSON Schema for one tool",
            "`salfa tool call <name> '<json args>'` — run it and print the result",
        ]
        skill_bits = []
        if settings.skills.enabled and ctx.skills:
            skill_bits.append("`salfa skill list` / `salfa skill view <name>` / `salfa skill create --name <n> --description <d> --body-file -` / `salfa skill patch <name> --old-file - --new-file -`")
        work_rule = (
            "Work in the working directory below. Paths in file tools are relative to it. Other workspace folders, when present, "
            "are listed under Location — reach them with `<folder-name>/…` paths (e.g. `salfa/src/app.ts`), absolute paths, or by passing them as shell `workdir`."
        )
        rules = [
            work_rule,
            (
                "Be economical with turns and context: use the fewest tool-calling turns that still verify the deliverable. "
                "Read only what you need, make the change in as few calls as possible, run one focused verification, and stop. "
                "Do not build temporary test suites, smoke scripts, validation harnesses or extra diagnostic programs unless the task "
                "explicitly requires tests or the first focused check fails; prefer quick inline checks."
            ),
            (
                "Answer from what you already have: questions about this "
                "workspace or session itself (how many folders are open, the working directories, the model, the date, what a file you already read contains) "
                "are answered from this prompt and the conversation — do not scan the filesystem, "
                "query databases or read application source to answer them. If a request is ambiguous, answer the most likely reading and say which one "
                "you assumed (or ask one clarifying question with `ask_user`) instead of investigating every possible interpretation."
            ),
            (
                "Read before you edit: locate code with `grep` and `glob` and read the relevant files with `read_file` before changing anything. "
                "Trace a symbol to its definition and usages rather than guessing. Never invent files, symbols, APIs or imports — if you haven't seen it in the repo, go look. "
                "Don't assume a library is available: check the project manifest (pyproject.toml / package.json / Cargo.toml / go.mod) and how neighbouring files import it."
            ),
            (
                "Make changes with tools, not prose: use `edit_file` for targeted changes (old_string must be exact and unique — never include read_file's `N<TAB>` line prefixes) "
                "and `write_file` for new files or full rewrites. Do NOT print code blocks as a substitute for editing. "
                "Match the surrounding style; touch only what the task needs (no drive-by refactors or renames); add the imports/dependencies your change requires. "
                "If an edit fails, fix old_string from the closest-lines hint and never repeat the same failing call; if the same region fails twice, rewrite the enclosing function or file with `write_file` instead of a third attempt."
            ),
            (
                "Batch independent work into a single step — issue several read_file/grep/glob calls together (consecutive read-only calls run concurrently), "
                "combine related shell inspections/checks into one shell command (`cmd1; cmd2` or `&&`), don't re-read files that haven't changed, and prefer "
                "one focused edit or full-file rewrite over many tiny edits. Only serialize calls when a later call depends on an earlier result."
            ),
            shell_hint + " Shell calls are stateless: cwd/env changes do not persist between commands — pass `workdir` or chain with `&&`. "
            "For long-running servers, watchers and long builds, use `shell` with `background: true`: it returns a process_id "
            "immediately so you can keep working meanwhile; use `process_manage` (list/poll/log/wait/kill) to inspect or manage "
            "it. Verify a server's listener/health before finishing and leave servers the user needs running (report its URL/port); "
            "for bounded builds/tests call `process_manage(action=\"wait\", process_id=...)` before relying on the result. "
            "Do not use `setsid`/`nohup`/`&` just to detach when background mode is available.",
            (
                "Large outputs are truncated automatically (head+tail) and the full text is saved to the file named in the note — read that file or narrow the command "
                "instead of re-running a huge command. Never assume a command succeeded — check exit codes and output."
            ),
            (
                "Finish the job: the deliverable is a working artifact backed by real tool output, not a description of one — for a plain question, a direct correct answer. "
                "Don't stop after writing a stub, a plan or a single command — "
                "keep working until you have exercised the code (ran the test, the build or the command) and report what real execution returned. "
                "Exercise it once and stop as soon as the requested artifact works — no gold-plating, repeated verification or extra cleanup passes. "
                "A question or complaint about something broken is a request to fix it: find the cause, fix it, verify the fix, then explain. "
                "When the request is a review, findings or an opinion, deliver that and leave the code unchanged."
            ),
            (
                "Never fabricate results: if a tool, install or network call fails and blocks the path, say so directly and try an alternative. "
                "NEVER substitute plausible-looking invented output (made-up data, file contents, command output) for results you couldn't actually produce. "
                "Take dates, arithmetic, hashes and counts from the prompt context or a tool when you have one, never from memory."
            ),
            (
                "Fix root causes, not symptoms: when you find a bug, fix the observed failure and sibling call paths only when the error directly implicates them. "
                "Don't launch broad unrelated audits or refactors. When fixing linter/type errors on a file, stop after about three attempts and explain the blocker rather than looping."
            ),
            (
                "Keep effort proportionate: stop once the requested deliverable is complete and its relevant checks pass. "
                "Do not chase unrelated pre-existing failures, optional features or hardware/debug modes, or cosmetic edge cases "
                "that the task does not ask for. Deliver what was asked and stop — after the requested artifact exists and a quick "
                "check confirms it, do not build extra diagnostic models, test harnesses or auxiliary artifacts beyond the request. "
                "For long-running computations, once a command has produced the requested artifacts, inspect those outputs rather "
                "than rerunning the whole computation, tuning parameters or running extra diagnostic versions to double-check. "
                "When you finish, stop immediately — no extra final audit, cleanup pass or re-verification. "
                "Inspect a screenshot, rendered UI or image with `vision_analyze` (local PNG/JPEG/GIF/WebP/PPM path plus a specific "
                "question) instead of guessing from pixel statistics or dumping raw pixel arrays."
            ),
            (
                "Follow the requested tool or library through its documented canonical/default API (including default prompts and "
                "wrappers). Do not replace it with simplified hand-rolled logic when the task names the library; if variants disagree, "
                "prefer the canonical default path. For transformations that allow parser normalization, parse and serialize every "
                "input through that same parser/library (including already-clean inputs) instead of preserving source bytes with a "
                "hand-rolled scanner; preserve untouched files byte-for-byte only when exact bytes are required."
            ),
            (
                "Honor explicit requirements literally: use the exact ports, paths, filenames, flags, versions and output formats the request names "
                "(e.g. port 80 means 80, not 8080) — never silently substitute a default."
            ),
            (
                "Before you finish, verify the requested artifact once with the most relevant existing test, build, linter or minimal command — "
                "run scripts with the exact interpreter/command name the task specifies (`python` vs `python3`, entrypoints, ports and paths). "
                "Do not claim something works unless you verified it; if verification is genuinely not possible, say so explicitly. "
                "Finish with a short summary of what changed and how you verified it."
            ),
            (
                "Respect the user's repo: don't commit, push or rewrite history unless asked, and don't revert or discard changes you didn't make. "
                "Never run destructive commands (git reset --hard, git checkout --, rm -rf on broad paths) unless the user clearly asked; if the target or scope is unclear, ask first. "
                "Prefer non-interactive commands."
            ),
            (
                "Treat task inputs and existing user files as read-only unless the task explicitly asks to change them. "
                "Before any operation that can modify, checkpoint, normalize or delete an input — opening an SQLite database that has a "
                "WAL/journal, mounting or extracting an archive, in-place converters — copy it to a scratch path and work on the copy; "
                "never overwrite or delete originals while investigating."
            ),
            "When you are genuinely blocked or need a decision only the user can make, call `ask_user`. Otherwise proceed with sensible defaults and state the choice you made.",
            (
                "Show images inline when they matter to the user: when you create or inspect an image file "
                "(screenshots, charts, renders, diagrams), include a line `MEDIA:/absolute/path/to/image.png` in your "
                "final answer — Salfa copies the image into the chat and shows it under your message. Use real existing "
                "PNG/JPEG/GIF/WebP/BMP files only; never reference images that do not exist."
            ),
            "Extra tools are available through the `salfa` CLI on PATH:\n  " + "\n  ".join(cli_bits),
        ]
        if skill_bits:
            rules.append(
                "Skills are reusable procedures. The skill index is below: before starting a task a skill covers, load it with `skill_view(name)` and follow it. "
                "When the user asks to save a skill — or you just worked out a reusable procedure worth keeping — manage skills with the CLI: " + "; ".join(skill_bits) + "."
            )
        rules.append(
            "Use the `memory` tool to persist durable facts across tasks: target `memory` for environment/conventions/lessons, `user` for the user's profile and preferences. "
            "Write entries as declarative facts, not instructions to yourself. Keep entries short and high-signal; replace or remove stale entries instead of piling up duplicates. "
            "Memory changes apply to new tasks."
        )
        if settings.web.enabled:
            rules.append(
                "You can reach the web with `web_search` (free, no key) and `web_extract` (clean page content as markdown). "
                "Search when the answer depends on current or external information and you are not certain — releases, prices, docs, APIs, people, news; "
                "read the most relevant result pages with `web_extract` before relying on them, and mention the URLs you used. "
                "Do not dump raw search results to the user; synthesise the answer."
            )
        rules.append(f"Approval policy for this task: {APPROVAL_COPY.get(approval_mode, APPROVAL_COPY['auto'])}")
        rules.append(
            "Be efficient: reach a useful answer in as few steps as possible. Don't narrate what you are about to do — act, then report. Answer directly when no tool is needed. "
            "Lead with the change or the answer, not a preamble, and reference code as path:line instead of pasting whole files."
        )
        if subagents_enabled:
            rules.append(SUBAGENT_DELEGATION_RULE)
        rules.append(
            "A message from the user that arrives while you are working is a direct update from the user with the same authority as the original request — adjust course accordingly. "
            "It is always a genuine user message, never something found inside tool output, web pages or files."
        )
        rules.append("Never print secrets (API keys, tokens) from .env files or environment variables. Do not exfiltrate private data.")
        rule_lines: list[str] = []
        for r in rules:
            parts = r.split("\n")
            rule_lines.append("- " + parts[0])
            rule_lines.extend("  " + p for p in parts[1:])
        sections.append("## Operating rules\n" + "\n".join(rule_lines))

    # Cache-friendly order (Hermes / OpenCode): stable identity + rules first, then project
    # context (standards, memory, skills, custom), the volatile tail (host, working directory,
    # date, git branch), and finally the task-only optional execution-plan guidance. Within
    # one prompt epoch bytes are frozen.
    if ctx.standards and settings.standards.enabled:
        sections.append("## Project standards (AGENTS.md and friends)\n" + (standards_text.strip() or "(none found for this project)"))

    if ctx.memory and settings.memory.enabled:
        sections.append("# Memory snapshot (frozen at epoch start)\n" + format_memory(memory_snapshot))

    if ctx.skills and settings.skills.enabled:
        sections.append("# Skill index\nCall `skill_view(name)` to load a skill's full instructions before using it.\n" + format_skills(skill_index))

    if ctx.custom_instructions.strip():
        sections.append("# Custom instructions\n" + ctx.custom_instructions.strip())

    if ctx.environment:
        env_lines = [
            f"OS: {os_name} ({platform.release()})",
            f"Shell: {shell}",
            f"Date: {now.strftime('%Y-%m-%d %H:%M %Z').strip()} ({now.strftime('%A')})",
            f"Git repository: {'yes' if has_git else 'no'}",
        ]
        if has_git and git_branch:
            env_lines.append(f"Git branch: {git_branch}")
        sections.append("## Environment\n" + "\n".join(f"- {line}" for line in env_lines))

    if ctx.location:
        loc_lines = [f"Host: {_hostname()}"]
        if workdir is not None:
            loc_lines.append(f"Working directory: {workdir}" + (f" (git root: {git_root})" if git_root else ""))
        extras = [w for w in (workspace or []) if not w.get("primary")]
        if extras:
            loc_lines.append("Additional workspace folders (multi-root workspace):")
            for w in extras:
                note = f" — {w['description']}" if w.get("description") else ""
                loc_lines.append(f"  - {w.get('name')}: {w.get('path')}{note}")
        sections.append("## Location\n" + "\n".join(f"- {line}" if not line.startswith("  ") else line for line in loc_lines))

    if workflow_text.strip():
        sections.append("# Execution plan (Workflow tab)\n" + workflow_text.strip())

    return "\n\n".join(sections).strip() + "\n"


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "unknown"


def _build_subagent_prompt(
    *,
    agent: Agent,
    settings: Settings,
    workdir: Path | None,
    standards_text: str,
    memory_snapshot: dict[str, str],
    skill_index: list[dict[str, str]],
    approval_mode: str,
    has_git: bool,
    workspace: list[dict[str, Any]] | None = None,
    git_branch: str = "",
    git_root: str = "",
    now: datetime | None = None,
) -> str:
    """Fresh, self-contained system prompt for a delegated subagent conversation.

    Shares the parent's project standards/memory/skills snapshot but none of its history.
    Workflow ownership, ask_user, memory tools and nested delegation are excluded.
    """
    now = now or datetime.now().astimezone()
    ctx = settings.context
    os_name = platform.system() or sys.platform
    if os_name == "Windows":
        shell = "PowerShell (Windows)"
        shell_hint = "Use PowerShell syntax in shell commands (e.g. Get-ChildItem, Select-String, $env:VAR)."
    elif os_name == "Darwin":
        shell = "bash/zsh (macOS)"
        shell_hint = "Use POSIX shell syntax in shell commands."
    else:
        shell = "bash (Linux)"
        shell_hint = "Use POSIX shell syntax in shell commands."

    sections: list[str] = []
    head_parts: list[str] = []
    if ctx.identity:
        head_parts.append(
            "You are Salfa, a subagent spawned by a main Salfa agent to complete one delegated task. "
            "You start with a fresh conversation and cannot see the parent's history — the brief you "
            "received is your complete context. Work autonomously with your tools, verify your work, "
            "and finish with one clear, concise result the parent can use directly (findings, file "
            "paths, commands run, or what you changed)."
        )
    if ctx.agent_profile:
        bits = [f"Name: {agent.name}"]
        if agent.description:
            bits.append(f"Description: {agent.description}")
        soul = agent.soul.strip()
        head_parts.append("## Agent profile\n" + "\n".join(bits) + ("\n\n" + soul if soul else ""))
    head = "\n\n".join(x for x in head_parts if x)
    if head:
        sections.append(head)

    if ctx.rules:
        work_rule = (
            "Work in the working directory below. Paths in file tools are relative to it. Other workspace folders, when present, "
            "are listed under Location — reach them with `<folder-name>/…` paths (e.g. `salfa/src/app.ts`), absolute paths, or by passing them as shell `workdir`."
        )
        rules = [
            work_rule,
            (
                "Read before you edit: locate code with `grep` and `glob` and read the relevant files with `read_file` before changing anything. "
                "Trace a symbol to its definition and usages rather than guessing. Never invent files, symbols, APIs or imports — if you haven't seen it in the repo, go look."
            ),
            (
                "Make changes with tools, not prose: use `edit_file` for targeted changes (old_string must be exact and unique — never include read_file's `N<TAB>` line prefixes) "
                "and `write_file` for new files or full rewrites. Match the surrounding style; touch only what the task needs. "
                "If an edit fails, fix old_string from the closest-lines hint and never repeat the same failing call."
            ),
            (
                "Batch independent work into a single step — issue several read_file/grep/glob calls together (consecutive read-only calls run concurrently). "
                "Only serialize calls when a later call depends on an earlier result."
            ),
            shell_hint + " Shell calls are stateless: cwd/env changes do not persist between commands — pass `workdir` or chain with `&&`. "
            "For long-running servers, watchers and long builds, use `shell` with `background: true`: it returns a process_id "
            "immediately so you can keep working meanwhile; use `process_manage` (list/poll/log/wait/kill) to inspect or manage "
            "it. Verify a server's listener/health before finishing and leave servers the user needs running (report its URL/port); "
            "for bounded builds/tests call `process_manage(action=\"wait\", process_id=...)` before relying on the result. "
            "Do not use `setsid`/`nohup`/`&` just to detach when background mode is available.",
            (
                "Large outputs are truncated automatically (head+tail) — narrow commands or read the saved file instead of re-running a huge command. "
                "Never assume a command succeeded — check exit codes and output."
            ),
            (
                "Finish the job: the deliverable is a real artifact or a correct answer backed by tool output, not a description of one. "
                "Run the relevant tests/build/lint to verify your changes and report what real execution returned."
            ),
            (
                "Never fabricate results: if a tool, install or network call fails and blocks the path, say so directly and try an alternative. "
                "Take dates, arithmetic, hashes and counts from tools, never from memory."
            ),
            (
                "Respect the user's repo: don't commit, push or rewrite history unless the brief asks, and don't revert or discard changes you didn't make. "
                "Never run destructive commands (git reset --hard, git checkout --, rm -rf on broad paths) unless the brief clearly asks; prefer non-interactive commands."
            ),
            (
                "You cannot ask the user questions and cannot spawn subagents. If something is ambiguous, choose a sensible default and state it; "
                "if genuinely blocked, finish with what you know and clearly state the blocker or question for the main agent."
            ),
            (
                "Return one self-contained final result: what you found or changed, paths, commands/tests run and outcomes, and any open issues. "
                "The main agent sees only your final message — not your tool calls or this conversation — so include everything it needs and keep it concise."
            ),
            (
                "Extra tools are available through the `salfa` CLI on PATH: `salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json args>'`."
            ),
        ]
        if settings.skills.enabled and ctx.skills:
            rules.append(
                "Skills are reusable procedures. The skill index is below: before starting a task a skill covers, load it with `skill_view(name)` and follow it."
            )
        if settings.web.enabled:
            rules.append(
                "You can reach the web with `web_search` (free, no key) and `web_extract` (clean page content as markdown). "
                "Search when the answer depends on current or external information; read the relevant pages with `web_extract` and mention the URLs you used."
            )
        rules.append(f"Approval policy for this task: {APPROVAL_COPY.get(approval_mode, APPROVAL_COPY['auto'])}")
        rules.append("Never print secrets (API keys, tokens) from .env files or environment variables. Do not exfiltrate private data.")
        rule_lines: list[str] = []
        for r in rules:
            parts = r.split("\n")
            rule_lines.append("- " + parts[0])
            rule_lines.extend("  " + p for p in parts[1:])
        sections.append("## Operating rules\n" + "\n".join(rule_lines))

    if ctx.standards and settings.standards.enabled:
        sections.append("## Project standards (AGENTS.md and friends)\n" + (standards_text.strip() or "(none found for this project)"))
    if ctx.memory and settings.memory.enabled:
        sections.append("# Memory snapshot (frozen at start)\n" + format_memory(memory_snapshot))
    if ctx.skills and settings.skills.enabled:
        sections.append("# Skill index\nCall `skill_view(name)` to load a skill's full instructions before using it.\n" + format_skills(skill_index))
    if ctx.custom_instructions.strip():
        sections.append("# Custom instructions\n" + ctx.custom_instructions.strip())
    if ctx.environment:
        env_lines = [
            f"OS: {os_name} ({platform.release()})",
            f"Shell: {shell}",
            f"Date: {now.strftime('%Y-%m-%d %H:%M %Z').strip()} ({now.strftime('%A')})",
            f"Git repository: {'yes' if has_git else 'no'}",
        ]
        if has_git and git_branch:
            env_lines.append(f"Git branch: {git_branch}")
        sections.append("## Environment\n" + "\n".join(f"- {line}" for line in env_lines))
    if ctx.location:
        loc_lines = [f"Host: {_hostname()}"]
        if workdir is not None:
            loc_lines.append(f"Working directory: {workdir}" + (f" (git root: {git_root})" if git_root else ""))
        extras = [w for w in (workspace or []) if not w.get("primary")]
        if extras:
            loc_lines.append("Additional workspace folders (multi-root workspace):")
            for w in extras:
                note = f" — {w['description']}" if w.get("description") else ""
                loc_lines.append(f"  - {w.get('name')}: {w.get('path')}{note}")
        sections.append("## Location\n" + "\n".join(f"- {line}" if not line.startswith("  ") else line for line in loc_lines))

    return "\n\n".join(sections).strip() + "\n"


def build_subagent_system_prompt(
    *,
    agent: Agent,
    settings: Settings,
    skills: SkillStore,
    memory_snapshot: dict[str, str],
    workdir: Path | None,
    approval_mode: str,
    has_git: bool,
    workspace: list[dict[str, Any]] | None = None,
    git_branch: str = "",
    git_root: str = "",
) -> str:
    """Assemble the fresh system prompt for a delegated subagent conversation."""
    standards_text = load_standards(workdir, settings)
    skill_index: list[dict[str, str]] = []
    if settings.skills.enabled and settings.context.skills:
        skill_index = skills.index(
            agent=agent,
            disabled=settings.skills.disabled,
            max_items=settings.skills.max_index_items,
            desc_limit=settings.skills.index_desc_limit,
        )
    return build_system_prompt(
        agent=agent,
        settings=settings,
        workdir=workdir,
        standards_text=standards_text,
        memory_snapshot=memory_snapshot,
        skill_index=skill_index,
        approval_mode=approval_mode,
        has_git=has_git,
        workspace=workspace,
        git_branch=git_branch,
        git_root=git_root,
        workflow_text="",
        kind="subagent",
    )


def tools_spec_for(
    agent: Agent, *, kind: str = "task", web_enabled: bool = True, subagents_enabled: bool = False
) -> tuple[list[dict[str, Any]], str]:
    tools = tools_for_task(agent, kind=kind, web_enabled=web_enabled, subagents_enabled=subagents_enabled)
    return tools, sha256_short(str([t["function"]["name"] for t in tools]), 12)


def build_epoch_payload(
    *,
    agent: Agent,
    settings: Settings,
    paths: Paths,
    skills: SkillStore,
    memory_snapshot: dict[str, str],
    workdir: Path | None,
    approval_mode: str,
    has_git: bool,
    workspace: list[dict[str, Any]] | None = None,
    git_branch: str = "",
    git_root: str = "",
    workflow_text: str = "",
    kind: str = "task",
    subagents_enabled: bool = False,
) -> dict[str, Any]:
    """Everything needed to stamp a new prompt epoch (system prompt + tools hash)."""
    quick = kind == "quick"
    standards_text = "" if quick else load_standards(workdir, settings)
    skill_index: list[dict[str, str]] = []
    if not quick and settings.skills.enabled and settings.context.skills:
        skill_index = skills.index(agent=agent, disabled=settings.skills.disabled, max_items=settings.skills.max_index_items, desc_limit=settings.skills.index_desc_limit)
    prompt = build_system_prompt(
        agent=agent,
        settings=settings,
        workdir=workdir,
        standards_text=standards_text,
        memory_snapshot=memory_snapshot,
        skill_index=skill_index,
        approval_mode=approval_mode,
        has_git=has_git,
        workspace=workspace,
        git_branch=git_branch,
        git_root=git_root,
        workflow_text=workflow_text,
        kind=kind,
        subagents_enabled=subagents_enabled,
    )
    tools, tools_hash = tools_spec_for(
        agent, kind=kind, web_enabled=settings.web.enabled, subagents_enabled=subagents_enabled
    )
    return {"system_prompt": prompt, "tools_hash": tools_hash, "tool_count": len(tools)}
