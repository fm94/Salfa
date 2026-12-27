"""Built-in tool definitions (one small fixed schema set → cache-stable prefix)."""

from __future__ import annotations

from typing import Any

# Tools that never need approval and are auto-allowed in every mode.
SAFE_TOOLS = {"read_file", "grep", "glob", "skill_view", "ask_user", "memory", "workflow_complete", "web_search", "web_extract"}
# Tools that only read state (no side effects on the machine or project).
READ_ONLY_TOOLS = {"read_file", "grep", "glob", "skill_view", "web_search", "web_extract"}

# Web access tools: offered only while settings.web.enabled is true (see tools_for_task).
WEB_TOOL_NAMES = {"web_search", "web_extract"}

BUILTIN_TOOL_NAMES = [
    "shell", "read_file", "write_file", "edit_file", "grep", "glob", "ask_user", "memory", "skill_view",
    "web_search", "web_extract",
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


# Offered only while the task has a workflow bound (see workflows.py); handled by the runtime.
WORKFLOW_COMPLETE_TOOL: dict[str, Any] = _fn(
    "workflow_complete",
    (
        "Mark a stage of the task's workflow plan as complete. Pass the stage id shown in brackets "
        "in the workflow plan (e.g. n2) and a one-line summary of what the stage produced. "
        "Call it as soon as you finish a stage, then continue with the next stage."
    ),
    {
        "stage_id": {"type": "string", "description": "Stage id from the workflow plan (the value in brackets, e.g. n2)."},
        "summary": {"type": "string", "description": "One-line summary of the stage outcome."},
    },
    ["stage_id"],
)


def tools_for_task(
    agent: Any, *, kind: str = "task", workflow_active: bool = False, web_enabled: bool = True
) -> list[dict[str, Any]]:
    """Tool schemas exposed for one task.

    Quick chats are workspace-less, so they only get the web tools (``web_search`` /
    ``web_extract``, while ``web.enabled``); regular tasks get the agent-filtered builtins plus
    ``workflow_complete`` while a workflow is bound.
    """
    if kind == "quick":
        return tools_for_agent(agent, web_enabled=web_enabled, only=WEB_TOOL_NAMES)
    tools = tools_for_agent(agent, web_enabled=web_enabled)
    if workflow_active:
        tools = tools + [WORKFLOW_COMPLETE_TOOL]
    return tools


def tools_for_agent(
    agent: Any, *, web_enabled: bool = True, only: set[str] | None = None
) -> list[dict[str, Any]]:
    """The function schemas exposed to the model for this agent.

    ``only`` restricts the result to a subset (used for quick chats, which get the web tools
    only); ``web_enabled=False`` removes the web tools everywhere.
    """
    out: list[dict[str, Any]] = []
    for tool in BUILTIN_TOOLS:
        name = tool["function"]["name"]
        if only is not None and name not in only:
            continue
        if not web_enabled and name in WEB_TOOL_NAMES:
            continue
        if agent.allows_tool(name):
            out.append(tool)
    return out


def tool_schema(name: str) -> dict[str, Any] | None:
    for t in BUILTIN_TOOLS:
        if t["function"]["name"] == name:
            return t["function"]["parameters"]
    return None
