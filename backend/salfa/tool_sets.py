"""Built-in tool name sets shared by settings, schemas, prompt and runtime."""

from __future__ import annotations

WEB_TOOL_NAMES = {"web_search", "web_extract"}
WORKFLOW_TOOL_NAMES = {"workflow_plan", "workflow_update"}
# Tools a complex chat can be configured to use (Settings → Chats). Workflow planning tools
# belong to tasks only; every other built-in tool is selectable.
CHAT_TOOL_NAMES = [
    "shell",
    "read_file",
    "write_file",
    "edit_file",
    "grep",
    "glob",
    "ask_user",
    "memory",
    "skill_view",
    "web_search",
    "web_extract",
]
CHAT_TOOL_NAME_SET = frozenset(CHAT_TOOL_NAMES)
DEFAULT_CHAT_TOOLS = list(CHAT_TOOL_NAMES)
