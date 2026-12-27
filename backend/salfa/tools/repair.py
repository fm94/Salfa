"""Unambiguous tool-call repairs before dispatch (inspired by OpenCode's tool-input-repair
and Hermes's schema-guided argument coercion).

Models trained on other harnesses frequently call ``bash`` / ``edit`` / ``terminal`` or send
``"20"`` for an integer, ``{"urls": "https://…"}`` for an array, camelCase keys or ``cwd``.
Repairing those instead of returning a schema error saves a whole round-trip per slip. Only
unambiguous repairs are applied — anything else is left for the tool's own validation.
"""

from __future__ import annotations

import json
from typing import Any

from .schemas import tool_schema

# Model-habit tool names → Salfa's real builtin tools (applied only when the call is not
# otherwise known and the alias target exists).
TOOL_ALIASES = {
    "bash": "shell",
    "Bash": "shell",
    "terminal": "shell",
    "run_command": "shell",
    "read": "read_file",
    "write": "write_file",
    "edit": "edit_file",
    "str_replace_editor": "edit_file",
}

# Parameter aliases seen in other harnesses → Salfa argument names.
PARAM_ALIASES = {
    "file_path": "path",
    "filePath": "path",
    "filename": "path",
    "oldString": "old_string",
    "newString": "new_string",
    "replaceAll": "replace_all",
    "startLine": "start_line",
    "endLine": "end_line",
    "cwd": "workdir",
    "dir": "workdir",
    "timeout": "timeout_ms",
    "cmd": "command",
    "q": "query",
}


def _coerce(value: Any, spec: dict[str, Any]) -> Any:
    """Coerce a value toward the JSON-schema type when the conversion is unambiguous."""
    typ = spec.get("type")
    if typ == "integer" and isinstance(value, str):
        s = value.strip()
        try:
            return int(s)
        except ValueError:
            return value
    if typ == "number" and isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    if typ == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
        return value
    if typ == "array":
        if isinstance(value, str):
            s = value.strip()
            if s.startswith("["):
                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, list):
                        return parsed
                except ValueError:
                    pass
            items = spec.get("items") or {}
            it_type = items.get("type")
            if it_type != "object" or s:
                return [value]
        if isinstance(value, list):
            items = spec.get("items") or {}
            return [_coerce(v, items) if isinstance(v, (str, int, float, bool)) else v for v in value]
    if typ == "object":
        if isinstance(value, str):
            s = value.strip()
            if s.startswith("{"):
                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, dict):
                        return parsed
                except ValueError:
                    pass
    return value


def _apply_param_aliases(args: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    props = schema.get("properties") or {}
    out: dict[str, Any] = {}
    for key, value in args.items():
        target = key if key in props else PARAM_ALIASES.get(key, key)
        # memory tool: content/old_text/action/target live inside `operations` items too; a
        # flat call is handled by the tool itself, so don't rename there.
        if target not in out:
            out[target] = value
    return out


def repair_tool_call(name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any], list[str]]:
    """Return ``(name, args, notes)``. ``notes`` are short model-readable repair receipts."""
    notes: list[str] = []
    original_name = name
    if name in TOOL_ALIASES:
        name = TOOL_ALIASES[name]
        notes.append(f'There is no "{original_name}" tool, so this ran as "{name}". Call "{name}" next time.')
    if not isinstance(args, dict):
        return name, {}, notes
    schema = tool_schema(name)
    if schema is None:
        return name, args, notes
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    fixed = _apply_param_aliases(args, schema)
    out: dict[str, Any] = {}
    for key, value in fixed.items():
        if key not in props:
            continue  # closed schema: drop unknown extras (the tool would ignore them anyway)
        spec = props[key] or {}
        if value is None and key not in required:
            continue
        coerced = _coerce(value, spec)
        if coerced is None and key not in required:
            continue
        out[key] = coerced
    # If aliasing removed a required key that the model supplied under an alias, keep it.
    for key in required:
        if key not in out and key in fixed:
            out[key] = fixed[key]
    return name, out, notes
