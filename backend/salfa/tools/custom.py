"""Custom tools — declarative YAML files in ``<SALFA_HOME>/tools/*.yaml``.

Example::

    name: count_lines
    description: Count lines in a file
    read_only: true
    argv: ["wc", "-l", "{{path}}"]
    params:
      type: object
      properties:
        path: {type: string, description: File to count}
      required: [path]
    timeout_s: 30

``argv`` runs without a shell (cross-platform, safe substitution). Alternatively
``command`` runs a shell string with placeholders quoted for the platform. Every call
also receives the JSON arguments in ``SALFA_TOOL_ARGS`` and on stdin.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

import yaml

from ..util import atomic_write_text, clean_child_env, truncate_text

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,47}$")
RESERVED = {
    "shell", "read_file", "write_file", "edit_file", "grep", "glob", "ask_user", "memory", "skill_view",
    "web_search", "web_extract", "workflow_plan", "workflow_update", "subagent",
}
MAX_OUTPUT = 60_000


class CustomToolError(Exception):
    pass


def _validate(doc: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise CustomToolError("tool definition must be a YAML mapping")
    name = str(doc.get("name") or "").strip()
    if not _NAME_RE.match(name):
        raise CustomToolError("tool name must be lowercase letters, digits or '_' (max 48 chars)")
    if name in RESERVED or name.startswith("mcp"):
        raise CustomToolError(f"tool name {name!r} is reserved")
    description = str(doc.get("description") or "").strip()
    if not description:
        raise CustomToolError("a custom tool needs a description")
    if not doc.get("argv") and not doc.get("command"):
        raise CustomToolError("a custom tool needs either `argv` (list) or `command` (string)")
    params = doc.get("params") or {"type": "object", "properties": {}}
    if not isinstance(params, dict) or params.get("type") != "object":
        raise CustomToolError("`params` must be a JSON Schema object")
    argv = doc.get("argv")
    if argv is not None and (not isinstance(argv, list) or not all(isinstance(a, str) for a in argv)):
        raise CustomToolError("`argv` must be a list of strings")
    return {
        "name": name,
        "description": description,
        "read_only": bool(doc.get("read_only", False)),
        "argv": argv,
        "command": doc.get("command") if not argv else None,
        "params": params,
        "timeout_s": int(doc.get("timeout_s") or 60),
        "env": {str(k): str(v) for k, v in (doc.get("env") or {}).items()},
        "yaml": None,
    }


class CustomToolStore:
    def __init__(self, tools_dir: Path):
        self.dir = Path(tools_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        if not isinstance(name, str) or not _NAME_RE.match(name):
            raise CustomToolError("tool name must be lowercase letters, digits or '_' (max 48 chars)")
        path = (self.dir / f"{name}.yaml").resolve()
        if path.parent != self.dir.resolve():
            raise CustomToolError("invalid tool name")
        return path

    def list(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.dir.glob("*.y*ml")):
            try:
                doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                tool = _validate({**doc, "name": doc.get("name") or p.stem})
                tool["yaml"] = p.read_text(encoding="utf-8")
                tool["path"] = str(p)
                out.append(tool)
            except (yaml.YAMLError, CustomToolError, OSError):
                continue
        return out

    def get(self, name: str) -> dict[str, Any] | None:
        for t in self.list():
            if t["name"] == name:
                return t
        return None

    def save_yaml(self, yaml_text: str, *, name: str | None = None) -> dict[str, Any]:
        try:
            doc = yaml.safe_load(yaml_text) or {}
        except yaml.YAMLError as exc:
            raise CustomToolError(f"invalid YAML: {exc}") from exc
        if not isinstance(doc, dict):
            raise CustomToolError("the definition must be a YAML mapping")
        doc_name = str(doc.get("name") or "").strip()
        tool_name = str(name or doc_name).strip()
        if name and doc_name and doc_name != name:
            raise CustomToolError(f"`name: {doc_name}` in the YAML must match the tool's file name ({name}) or be omitted")
        doc["name"] = tool_name
        _validate(doc)
        atomic_write_text(self._path(tool_name), yaml_text.rstrip() + "\n")
        return self.get(tool_name)  # type: ignore[return-value]

    def delete(self, name: str) -> bool:
        try:
            p = self._path(name)
        except CustomToolError:
            return False
        if p.exists():
            p.unlink()
            return True
        return False


def _substitute(text: str, args: dict[str, Any], *, quote: bool) -> str:
    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in args:
            raise CustomToolError(f"missing parameter {key!r}")
        value = args[key]
        s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if quote:
            if sys.platform == "win32":
                return "'" + s.replace("'", "''") + "'"
            return shlex.quote(s)
        return s

    return re.sub(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", repl, text)


def _check_required(tool: dict[str, Any], args: dict[str, Any]) -> None:
    required = (tool.get("params") or {}).get("required") or []
    missing = [r for r in required if r not in args or args[r] in (None, "")]
    if missing:
        raise CustomToolError("missing required parameter(s): " + ", ".join(missing))


async def run_custom_tool(tool: dict[str, Any], args: dict[str, Any], *, workdir: Path, bufsize: int = MAX_OUTPUT) -> dict[str, Any]:
    """Execute a custom tool and return {ok, content, meta}."""
    import time

    started = time.time()
    try:
        _check_required(tool, args)
        # Custom tools never need the master API token or provider keys.
        env = clean_child_env()
        env.update(tool.get("env", {}))
        env["SALFA_TOOL_ARGS"] = json.dumps(args, ensure_ascii=False)
        timeout = float(tool.get("timeout_s") or 60)
        if tool.get("argv"):
            argv = [_substitute(a, args, quote=False) for a in tool["argv"]]
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(workdir),
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        else:
            command = _substitute(str(tool.get("command") or ""), args, quote=True)
            if sys.platform == "win32":
                shell_argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
            else:
                shell_argv = ["bash", "-lc", command] if _has_bash() else ["sh", "-lc", command]
            proc = await asyncio.create_subprocess_exec(
                *shell_argv,
                cwd=str(workdir),
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        try:
            out, err = await asyncio.wait_for(proc.communicate(json.dumps(args).encode("utf-8")), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {"ok": False, "content": f"Tool timed out after {int(timeout)}s.", "meta": {"duration_ms": int((time.time() - started) * 1000), "timeout": True}}
        stdout = out.decode("utf-8", errors="replace")
        stderr = err.decode("utf-8", errors="replace")
        content = stdout
        if stderr:
            content = (content + "\n--- stderr ---\n" + stderr).strip()
        content, truncated = truncate_text(content or "(no output)", bufsize)
        exit_code = proc.returncode or 0
        if exit_code != 0:
            content = f"[exit code {exit_code}]\n{content}"
        return {
            "ok": exit_code == 0,
            "content": content,
            "meta": {"exit_code": exit_code, "duration_ms": int((time.time() - started) * 1000), "truncated": truncated},
        }
    except CustomToolError as exc:
        return {"ok": False, "content": str(exc), "meta": {"duration_ms": int((time.time() - started) * 1000)}}
    except FileNotFoundError as exc:
        return {"ok": False, "content": f"Command not found: {exc}", "meta": {"duration_ms": int((time.time() - started) * 1000)}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "content": f"Custom tool failed: {exc}", "meta": {"duration_ms": int((time.time() - started) * 1000)}}


def _has_bash() -> bool:
    return any(os.access(os.path.join(p, "bash"), os.X_OK) for p in os.environ.get("PATH", "").split(os.pathsep))


TEMPLATE_YAML = """name: word_count
description: Count words in a text file
read_only: true
argv: ["wc", "-w", "{{path}}"]
params:
  type: object
  properties:
    path:
      type: string
      description: File to count words in
  required: [path]
timeout_s: 30
"""
