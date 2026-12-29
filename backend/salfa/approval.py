"""Approval policy: which tool calls need the user's explicit OK."""

from __future__ import annotations

from typing import Any

from .config import ApprovalRule, Settings
from .tools.schemas import SAFE_TOOLS

MUTATING_TOOLS = {"shell", "write_file", "edit_file"}
# Characters that can chain another command, redirect I/O, or expand a sub-command. A prefix
# rule must never match a command that appends any of these after the approved prefix.
_SHELL_CONTROL_CHARS = set(";&|`$()<>\n\r")


def _shell_prefix_match(command: str, prefix: str, *, exact: bool) -> bool:
    cmd = command.strip()
    pre = prefix.strip()
    if not cmd or not pre:
        return False
    if cmd == pre:
        return True
    if exact or not cmd.startswith(pre):
        return False
    rest = cmd[len(pre):]
    if not rest[:1].isspace():
        return False
    return not any(ch in rest for ch in _SHELL_CONTROL_CHARS)


def _rule_matches(rule: ApprovalRule | dict[str, Any], tool: str, args: dict[str, Any]) -> bool:
    r_tool = rule.tool if isinstance(rule, ApprovalRule) else rule.get("tool")
    r_prefix = rule.prefix if isinstance(rule, ApprovalRule) else rule.get("prefix")
    r_exact = bool(rule.exact if isinstance(rule, ApprovalRule) else rule.get("exact", False))
    if r_tool not in ("*", tool):
        return False
    if not r_prefix:
        return True
    if tool == "shell":
        command = str(args.get("command") or "")
        return _shell_prefix_match(command, str(r_prefix), exact=r_exact)
    # prefix rules only apply to shell commands; other tools match on name only
    return False


def needs_approval(settings: Settings, mode: str, tool: str, args: dict[str, Any], *, read_only: bool = False) -> bool:
    """Approval decision for one tool call under the task's approval mode."""
    if mode == "yolo":
        return False
    if tool in SAFE_TOOLS:
        return False
    for rule in settings.approvals.rules:
        if _rule_matches(rule, tool, args):
            return False
    if mode == "auto" and read_only:
        return False
    return True


def remember_rule_for(tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """The "always allow" rule derived from an approved call.

    Shell calls are remembered **exactly**: a prefix rule would let ``git status; evil`` ride on
    an approval for ``git status``. Hand-written prefix rules in settings remain supported but
    are checked for shell control operators.
    """
    if tool == "shell":
        command = str(args.get("command") or "").strip()
        if not command:
            return None
        return {"tool": "shell", "prefix": command, "exact": True}
    if tool in MUTATING_TOOLS or tool.startswith("mcp.") or tool.startswith("tool."):
        return {"tool": tool}
    return {"tool": tool}


def add_rule(settings_manager: Any, rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Append an allow rule to settings (deduped) and persist."""
    rules = [r.model_dump(mode="json") for r in settings_manager.settings.approvals.rules]
    if rule in rules:
        return rules
    rules.append(rule)
    settings_manager.patch({"approvals": {"rules": rules}})
    return rules
