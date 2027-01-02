"""Built-in tool definitions (one small fixed schema set → cache-stable prefix)."""

from __future__ import annotations

from typing import Any

from ..tool_sets import WEB_TOOL_NAMES, WORKFLOW_TOOL_NAMES

# Tools that never need approval and are auto-allowed in every mode.
SAFE_TOOLS = {"read_file", "grep", "glob", "skill_view", "ask_user", "memory", "workflow_plan", "workflow_update", "web_search", "web_extract", "vision_analyze"}
# Tools that only read state (no side effects on the machine or project).
READ_ONLY_TOOLS = {"read_file", "grep", "glob", "skill_view", "web_search", "web_extract"}

# Web access tools: offered only while settings.web.enabled is true (see tools_for_task).
# Workflow tools: offered only when the task's Workflow toggle is enabled (never in quick chats).
BUILTIN_TOOL_NAMES = [
    "shell", "process_manage", "read_file", "write_file", "edit_file", "grep", "glob", "vision_analyze", "ask_user", "memory", "skill_view",
    "web_search", "web_extract", "workflow_plan", "workflow_update",
]


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        params["required"] = required
    return {"type": "function", "function": {"name": name, "description": description, "parameters": params}}


BUILTIN_TOOLS: list[dict[str, Any]] = [
    _fn(
        "shell",
        (
            "Run a shell command in the working directory (bash on Linux/macOS, PowerShell on Windows). "
            "Non-interactive; use it for builds, tests, git and anything without a dedicated tool — prefer "
            "read_file/grep/glob over cat/grep/find. Output is capped (head+tail) and the full text is saved "
            "to a file named in the note; prefer filtering output yourself when it is large. cwd/env changes "
            "do not persist between calls — pass workdir or chain with &&. Set `background: true` for "
            "long-running servers, watchers and long builds: it returns a process_id immediately so you "
            "can keep working and you are notified automatically when it finishes. A foreground command "
            "still running at its timeout moves to the background instead of being killed. Before your "
            "final answer stop any background process nobody needs after you finish. The `salfa` CLI is on PATH for extra "
            "tools: `salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json args>'`."
        ),
        {
            "command": {"type": "string", "description": "The command to run."},
            "timeout_ms": {"type": "integer", "description": "Optional timeout in milliseconds (max 600000); a still-running foreground command moves to the background at this timeout."},
            "workdir": {"type": "string", "description": "Optional working directory (relative to the task working directory, inside the workspace)."},
            "background": {"type": "boolean", "description": "Run in the background and return immediately with a process_id (dev servers, long builds). Do not add '&' to the command; you will be notified when it finishes — DO NOT poll for completion."},
        },
        ["command"],
    ),
    _fn(
        "process_manage",
        (
            "Manage background processes started by shell(background=true) or moved to the background at "
            "timeout. Actions: list (all processes for this task), poll (status + output since the last poll), "
            "log (full output), wait (block until exit or timeout_ms, returning new output), kill (terminate the "
            "process group). Background completion is reported automatically as a <background-result> notice, so "
            "normally do not poll or wait: continue other work, or end your response and you will be resumed when it "
            "finishes. Use wait only when you need the result before continuing; log inspects earlier output. Leave "
            "servers the user still needs running and report their URL/port; stop processes nobody needs before finishing."
        ),
        {
            "action": {"type": "string", "enum": ["list", "poll", "log", "wait", "kill"], "description": "Operation to perform."},
            "process_id": {"type": "string", "description": "Process id returned by shell(background=true). Required for poll/log/wait/kill."},
            "timeout_ms": {"type": "integer", "description": "For wait: maximum milliseconds to wait for exit (default 30000, max 600000)."},
        },
        ["action"],
    ),
    _fn(
        "read_file",
        (
            "Read a text file (or a line range). Returns numbered lines `N<TAB>content` — the number prefix is "
            "not part of the file, never include it in edit_file. Large files are paged: the footer names the "
            "next start_line. Missing paths suggest close matches."
        ),
        {
            "path": {"type": "string", "description": "File path (relative to the working directory, or absolute inside it)."},
            "start_line": {"type": "integer", "description": "First line to read (1-based, optional)."},
            "end_line": {"type": "integer", "description": "Last line to read (inclusive, optional)."},
        },
        ["path"],
    ),
    _fn(
        "write_file",
        "Create or overwrite a file with the given content. Parent directories are created automatically.",
        {
            "path": {"type": "string", "description": "File path relative to the working directory."},
            "content": {"type": "string", "description": "Full file content."},
        },
        ["path", "content"],
    ),
    _fn(
        "edit_file",
        (
            "Replace text in a file: old_string must identify a UNIQUE location (add context, or set replace_all). "
            "Read the file first and copy its exact text, without read_file's `N<TAB>` prefixes. If the exact match "
            "fails it retries ignoring typographic quotes/dashes, CRLF and trailing whitespace; a miss returns the "
            "closest lines. After two failed edits on the same region, rewrite the function or file with write_file."
        ),
        {
            "path": {"type": "string", "description": "File path relative to the working directory."},
            "old_string": {"type": "string", "description": "Text to find (exact, unique)."},
            "new_string": {"type": "string", "description": "Replacement text."},
            "replace_all": {"type": "boolean", "description": "Replace every occurrence (default false)."},
        },
        ["path", "old_string", "new_string"],
    ),
    _fn(
        "grep",
        (
            "Search file contents (Python regex by default, or a literal string) and return matching paths with "
            "line numbers and line previews. Much cheaper than shell grep for code search; skips .git, node_modules, "
            "virtualenvs and binaries. Narrow with `path` or `include`."
        ),
        {
            "pattern": {"type": "string", "description": "Regex (e.g. `def\\s+foo` or `TODO`) or literal text."},
            "path": {"type": "string", "description": "Directory or file to search (default: the working directory)."},
            "include": {"type": "string", "description": "Optional filename glob, e.g. `*.py` or `*.{ts,tsx}`."},
            "literal": {"type": "boolean", "description": "Treat pattern as literal text instead of regex."},
            "case_sensitive": {"type": "boolean", "description": "Case-sensitive search (default true)."},
            "limit": {"type": "integer", "description": "Max matches to return (default 100, max 500)."},
        },
        ["pattern"],
    ),
    _fn(
        "glob",
        (
            "Find files by glob pattern, e.g. `**/*.py`, `src/**/*.ts`, `*_test.go`. Returns relative paths; "
            "skips .git, node_modules and virtualenvs. Use it instead of shell find."
        ),
        {
            "pattern": {"type": "string", "description": "Glob pattern (`**` matches directories)."},
            "path": {"type": "string", "description": "Directory to search from (default: the working directory)."},
            "limit": {"type": "integer", "description": "Max paths to return (default 100, max 500)."},
        },
        ["pattern"],
    ),
    _fn(
        "vision_analyze",
        (
            "Look at an image and return a detailed text analysis (visible text, dialogs, layout, state) "
            "from the configured vision model. Use it for screenshots, QEMU/VNC screendumps, rendered UIs and "
            "diagrams instead of guessing from file heuristics or dumping raw pixels. Accepts local PNG, JPEG, "
            "GIF, WebP or PPM files inside the workspace (PPM is converted automatically). Ask a specific "
            "question when you need one detail; images are not kept in the conversation, only the analysis text."
        ),
        {
            "image_url": {"type": "string", "description": "Path to the image file (relative to the working directory, or absolute inside the workspace)."},
            "question": {"type": "string", "description": "Optional specific question about the image (default: describe it in detail, including all text)."},
        },
        ["image_url"],
    ),
    _fn(
        "ask_user",
        "Ask the user a question when you need a decision or missing information. Blocks until they answer. Optionally offer choices.",
        {
            "question": {"type": "string", "description": "The question to ask."},
            "options": {"type": "array", "items": {"type": "string"}, "description": "Optional suggested answers."},
        },
        ["question"],
    ),
    _fn(
        "memory",
        (
            "Update your persistent memory that is loaded into every new task. Targets: 'memory' (durable notes: environment, "
            "conventions, lessons) and 'user' (who the user is, their preferences). Use action add / replace / remove; "
            "old_text must match exactly one existing entry. Or pass an `operations` list for several changes at once. "
            "Keep entries short and declarative. Changes apply to new tasks, not the current one."
        ),
        {
            "action": {"type": "string", "enum": ["add", "replace", "remove"]},
            "target": {"type": "string", "enum": ["memory", "user"]},
            "content": {"type": "string", "description": "New entry text (add/replace)."},
            "old_text": {"type": "string", "description": "Text identifying the existing entry (replace/remove)."},
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["add", "replace", "remove"]},
                        "target": {"type": "string", "enum": ["memory", "user"]},
                        "content": {"type": "string"},
                        "old_text": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        [],
    ),
    _fn(
        "skill_view",
        "Load a skill by name (the skill index is in your system prompt). Optionally read a linked file inside the skill folder (e.g. references/api.md, scripts/tool.py).",
        {
            "name": {"type": "string", "description": "Skill name from the skill index."},
            "file": {"type": "string", "description": "Optional relative path of a linked file inside the skill."},
        },
        ["name"],
    ),
    _fn(
        "web_search",
        (
            "Search the web (free, no API key) for current information, docs, release notes or facts you are unsure about. "
            "Returns JSON: results with title, url and snippet. Read the useful pages with web_extract. "
            "Use operators like site:example.com, \"exact phrase\" or -term when they help."
        ),
        {
            "query": {"type": "string", "description": "What to search for on the web."},
            "limit": {"type": "integer", "description": "Maximum number of results (1-20, default from settings)."},
        },
        ["query"],
    ),
    _fn(
        "web_extract",
        (
            "Fetch web pages and return their readable content (markdown/text, no summarisation) for up to 5 URLs. "
            "Use it on web_search result URLs or any link the user mentions. Long pages are truncated head+tail — pass a "
            "larger char_limit when you need more. Plain-text/JSON pages are returned as text; PDFs are not supported."
        ),
        {
            "urls": {"type": "array", "items": {"type": "string"}, "description": "URLs to extract (max 5)."},
            "char_limit": {"type": "integer", "description": "Per-page character budget (default from settings, 1000-100000)."},
        },
        ["urls"],
    ),
]


# Task-scoped execution plan (see workflow.py); handled by the runtime, never executed as a
# filesystem/shell tool. Offered only when the task's workflow_enabled flag is on.
WORKFLOW_TOOLS: list[dict[str, Any]] = [
    _fn(
        "workflow_plan",
        (
            "Create the task's live execution plan (shown as a diagram in the Workflow tab). Workflow planning "
            "is enabled for this task: call it first with a short goal and 2-8 ordered, verifiable steps, then "
            "track progress and add newly discovered work with workflow_update. Call it at most once."
        ),
        {
            "goal": {"type": "string", "description": "Short one-line goal of the task."},
            "steps": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short step title (imperative)."},
                        "description": {"type": "string", "description": "Optional details / what done looks like."},
                    },
                    "required": ["title"],
                },
                "description": "Ordered execution steps.",
            },
        },
        ["goal", "steps"],
    ),
    _fn(
        "workflow_update",
        (
            "Update the task's live workflow plan (only after workflow_plan created one). At meaningful milestones, "
            "mark finished steps 'done' with a short outcome note and the current step 'in_progress'; use 'skipped' "
            "or 'blocked' with a reason when needed. Batch updates instead of calling it after every command. When "
            "work outside the plan appears, pass add_steps (optionally insert_after a step id). Before your final "
            "answer close out the plan so no completed step stays open. step_id is the id shown in brackets, e.g. s1."
        ),
        {
            "step_id": {"type": "string", "description": "Existing step id to update (e.g. s1)."},
            "status": {"type": "string", "enum": ["pending", "in_progress", "done", "skipped", "blocked"], "description": "New status for step_id."},
            "note": {"type": "string", "description": "Short outcome / summary / reason (shown on the step and timeline)."},
            "add_steps": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short step title."},
                        "description": {"type": "string", "description": "Optional details."},
                    },
                    "required": ["title"],
                },
                "description": "New steps discovered outside the initial plan (recorded with origin 'added').",
            },
            "insert_after": {"type": "string", "description": "Optional existing step id to insert added steps after (default: append)."},
        },
        [],
    ),
]


# Subagent delegation tool (tasks only, gated by settings.subagents.enabled and the task's
# subagents_enabled flag). One call = one fresh child conversation that returns its final
# result; several calls in one assistant step run concurrently up to max_parallel.
SUBAGENT_TOOL = _fn(
    "subagent",
    (
        "Delegate a self-contained side task to a fresh subagent. The subagent starts with a new, "
        "empty conversation: it sees only `description`, `prompt` and optional `context` (plus the "
        "project system prompt and workspace) — never this conversation's history. Give it a complete, "
        "self-contained brief and a clear definition of what to return. It can use the file/shell/web/"
        "skill tools (no ask_user, memory, workflow or further subagents). Returns only the subagent's "
        "final result, which keeps this main context lean. Issue several `subagent` calls in the SAME "
        "step to run them in parallel (bounded by Settings → Subagents → Max parallel; default 3, max "
        "10); extra calls over the limit return an error. Prefer it for independent research, isolated "
        "coding/verification subtasks, or a second opinion; do the work directly when it is small or "
        "depends on much of the current conversation unless you summarize what it needs."
    ),
    {
        "description": {"type": "string", "description": "Short 3-8 word label for this delegated task (shown in the tool card)."},
        "prompt": {
            "type": "string",
            "description": "Complete, self-contained instructions for the subagent: the goal, relevant paths, constraints, and exactly what to report back.",
        },
        "context": {
            "type": "string",
            "description": "Optional extra background or constraints appended to the brief (findings, snippets, decisions).",
        },
    },
    ["description", "prompt"],
)
SUBAGENT_TOOLS = [SUBAGENT_TOOL]
SUBAGENT_TOOL_NAMES = {"subagent"}
# Tools never offered to a subagent (no user interaction, no global memory edits, no workflow
# ownership, no recursive delegation).
SUBAGENT_EXCLUDED_TOOLS = {"subagent", "ask_user", "memory", "workflow_plan", "workflow_update", "vision_analyze"}


def subagents_enabled_for(task: dict[str, Any], agent: Any, settings: Any = None) -> bool:
    """True when a regular task may use the subagent tool right now."""
    if str(task.get("kind") or "task") != "task":
        return False
    if settings is not None:
        cfg = getattr(settings, "subagents", None)
        if cfg is not None and not bool(getattr(cfg, "enabled", True)):
            return False
    if not bool(task.get("subagents_enabled", 1)):
        return False
    return bool(agent.allows_tool("subagent"))


def subagent_max_parallel(settings: Any) -> int:
    try:
        n = int(getattr(getattr(settings, "subagents", None), "max_parallel", 3))
    except (TypeError, ValueError):
        n = 3
    return max(1, min(10, n))


def tools_for_task(
    agent: Any, *, kind: str = "task", web_enabled: bool = True, subagents_enabled: bool = False,
    workflow_enabled: bool = False, skills_enabled: bool = False,
) -> list[dict[str, Any]]:
    """Tool schemas exposed for one conversation.

    Quick chats get the fixed web tools (``web_search`` / ``web_extract`` while
    ``web.enabled``) plus ``skill_view`` when the chat has skills selected. Regular tasks get
    the agent-filtered builtins, optionally ``subagent``, plus ``workflow_plan`` /
    ``workflow_update`` only while workflow planning is enabled for the task.
    """
    if kind == "quick":
        only = set(WEB_TOOL_NAMES) | ({"skill_view"} if skills_enabled else set())
        return tools_for_agent(agent, web_enabled=web_enabled, only=only)
    tools = tools_for_agent(agent, web_enabled=web_enabled)
    if subagents_enabled and agent.allows_tool("subagent"):
        tools = [*tools, *SUBAGENT_TOOLS]
    if workflow_enabled:
        tools = [*tools, *WORKFLOW_TOOLS]
    return tools


def tools_for_subagent(agent: Any, *, web_enabled: bool = True) -> list[dict[str, Any]]:
    """Tool schemas offered inside a child conversation (fresh context, no nesting)."""
    base = tools_for_agent(agent, web_enabled=web_enabled)
    return [t for t in base if t["function"]["name"] not in SUBAGENT_EXCLUDED_TOOLS]


def tools_for_agent(
    agent: Any, *, web_enabled: bool = True, only: set[str] | None = None
) -> list[dict[str, Any]]:
    """The function schemas exposed to the model for this agent.

    ``only`` restricts the result to a subset (used for quick chats, which get the web tools
    plus an opt-in skill tool); ``web_enabled=False`` removes the web tools everywhere.
    Workflow tools are not part of the agent-filtered set here — tools_for_task appends them
    only when workflow planning is enabled for a regular task.
    """
    out: list[dict[str, Any]] = []
    for tool in BUILTIN_TOOLS:
        name = tool["function"]["name"]
        if name in WORKFLOW_TOOL_NAMES:
            continue
        if only is not None and name not in only:
            continue
        if not web_enabled and name in WEB_TOOL_NAMES:
            continue
        if agent.allows_tool(name):
            out.append(tool)
    return out


def tool_schema(name: str) -> dict[str, Any] | None:
    for t in [*BUILTIN_TOOLS, *SUBAGENT_TOOLS, *WORKFLOW_TOOLS]:
        if t["function"]["name"] == name:
            return t["function"]["parameters"]
    return None
