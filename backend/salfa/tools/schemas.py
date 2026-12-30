"""Built-in tool definitions (one small fixed schema set → cache-stable prefix)."""

from __future__ import annotations

from typing import Any

from ..tool_sets import CHAT_TOOL_NAMES, DEFAULT_CHAT_TOOLS, WEB_TOOL_NAMES, WORKFLOW_TOOL_NAMES

# Tools that never need approval and are auto-allowed in every mode.
SAFE_TOOLS = {"read_file", "grep", "glob", "skill_view", "ask_user", "memory", "workflow_plan", "workflow_update", "web_search", "web_extract"}
# Tools that only read state (no side effects on the machine or project).
READ_ONLY_TOOLS = {"read_file", "grep", "glob", "skill_view", "web_search", "web_extract"}

# Web access tools: offered only while settings.web.enabled is true (see tools_for_task).
# Task workflow tools: appended to every regular task (never offered in quick chats).

BUILTIN_TOOL_NAMES = [
    "shell", "read_file", "write_file", "edit_file", "grep", "glob", "ask_user", "memory", "skill_view",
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
            "do not persist between calls — pass workdir or chain with &&. The `salfa` CLI is on PATH for extra "
            "tools: `salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json args>'`."
        ),
        {
            "command": {"type": "string", "description": "The command to run."},
            "timeout_ms": {"type": "integer", "description": "Optional timeout in milliseconds (max 600000)."},
            "workdir": {"type": "string", "description": "Optional working directory (relative to the task working directory, inside the workspace)."},
        },
        ["command"],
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
# filesystem/shell tool. Appended to every regular task regardless of the agent's tool filter.
WORKFLOW_TOOLS: list[dict[str, Any]] = [
    _fn(
        "workflow_plan",
        (
            "REQUIRED first tool call for every regular task — call it before any shell, read_file, write_file or edit_file call, "
            "even for small single-file scripts or games. Create the task's initial execution plan, shown to the user as a live "
            "diagram in the Workflow tab. Pass a short goal and an ordered list of clear, verifiable steps (typically 2-8). "
            "The Workflow tab stays empty until this is called. Planned steps are labeled 'planned'; use workflow_update to track "
            "progress and add steps discovered later."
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
            "Update the task's live workflow plan in the Workflow tab. Mark the step you are doing 'in_progress' and "
            "each finished step 'done' with a short note as soon as it is finished (or 'skipped' with the reason); "
            "call it before your final answer so no finished step stays open. If you get stuck, change approach or "
            "discover work not in the original plan, pass add_steps (optionally insert_after a step id) — added steps "
            "are labeled 'added' in the diagram. step_id is the id shown in brackets, e.g. s1."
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


def tools_for_task(
    agent: Any, *, kind: str = "task", web_enabled: bool = True, chat_tools: list[str] | None = None
) -> list[dict[str, Any]]:
    """Tool schemas exposed for one task.

    Quick chats always get the fixed web tools (``web_search`` / ``web_extract`` while
    ``web.enabled``). Complex chats (``kind="chat"``) get the tools configured in
    Settings → Chats (default: all non-workflow builtins), still filtered by the agent and
    ``web.enabled``; workflow planning tools are never offered there. Regular tasks get the
    agent-filtered builtins plus ``workflow_plan`` / ``workflow_update``.
    """
    if kind == "quick":
        return tools_for_agent(agent, web_enabled=web_enabled, only=WEB_TOOL_NAMES)
    if kind == "chat":
        selected = list(chat_tools) if chat_tools is not None else list(DEFAULT_CHAT_TOOLS)
        allowed = {name for name in selected if name in CHAT_TOOL_NAMES}
        return tools_for_agent(agent, web_enabled=web_enabled, only=allowed)
    tools = tools_for_agent(agent, web_enabled=web_enabled)
    return tools + WORKFLOW_TOOLS


def tools_for_agent(
    agent: Any, *, web_enabled: bool = True, only: set[str] | None = None
) -> list[dict[str, Any]]:
    """The function schemas exposed to the model for this agent.

    ``only`` restricts the result to a subset (used for quick chats, which get the web tools
    only); ``web_enabled=False`` removes the web tools everywhere. Workflow tools are not
    part of the agent-filtered set here — tools_for_task appends them to every regular task.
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
    for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]:
        if t["function"]["name"] == name:
            return t["function"]["parameters"]
    return None
