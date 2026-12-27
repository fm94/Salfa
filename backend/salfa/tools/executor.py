"""Built-in tool execution: shell, file read/write/edit, memory, skill_view."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings
from ..memory.store import MemoryStore
from ..skills.store import SkillStore
from ..util import ensure_within, truncate_text
from ..web import WebError, web_extract as web_extract_pages, web_search as web_search_pages

MAX_READ_LINES = 2000
MAX_READ_CHARS = 80_000
BINARY_SNIFF = 8192


@dataclass
class ToolContext:
    workdir: Path
    task_id: str | None
    settings: Settings
    memory: MemoryStore
    skills: SkillStore
    server_url: str = ""
    token: str = ""
    bin_dir: Path | None = None
    salfa_home: Path | None = None
    extra_env: dict[str, str] = field(default_factory=dict)

    def skill_disabled(self) -> list[str]:
        return list(self.settings.skills.disabled)


def _err(message: str, **meta: Any) -> dict[str, Any]:
    return {"ok": False, "content": message, "meta": meta}


def _ok(content: str, **meta: Any) -> dict[str, Any]:
    return {"ok": True, "content": content, "meta": meta}


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------

def build_shell_env(ctx: ToolContext) -> dict[str, str]:
    env = dict(os.environ)
    env.update(ctx.extra_env)
    if ctx.salfa_home:
        env["SALFA_HOME"] = str(ctx.salfa_home)
    if ctx.task_id:
        env["SALFA_TASK_ID"] = ctx.task_id
    env["SALFA_WORKDIR"] = str(ctx.workdir)
    if ctx.server_url:
        env["SALFA_SERVER_URL"] = ctx.server_url
    if ctx.token:
        env["SALFA_TOKEN"] = ctx.token
    if ctx.bin_dir:
        env["PATH"] = str(ctx.bin_dir) + os.pathsep + env.get("PATH", "")
    return env


def _shell_argv(command: str) -> list[str]:
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    for candidate in ("/bin/bash", "/usr/bin/bash"):
        if os.path.exists(candidate):
            return [candidate, "-lc", command]
    return ["/bin/sh", "-lc", command]


async def run_shell(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return _err("shell requires a non-empty `command` string")
    timeout_s = float(ctx.settings.agent.shell.timeout_s or 120)
    if args.get("timeout_ms"):
        try:
            timeout_s = max(1.0, min(600.0, float(args["timeout_ms"]) / 1000.0))
        except (TypeError, ValueError):
            pass
    started = time.time()
    proc = await asyncio.create_subprocess_exec(
        *_shell_argv(command),
        cwd=str(ctx.workdir),
        env=build_shell_env(ctx),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(sys.platform != "win32"),
    )
    timed_out = False
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        timed_out = True
        try:
            if sys.platform != "win32":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=5)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            out, err = b"", b""
    stdout = (out or b"").decode("utf-8", errors="replace")
    stderr = (err or b"").decode("utf-8", errors="replace")
    duration_ms = int((time.time() - started) * 1000)
    limit = int(ctx.settings.agent.shell.max_output_chars or 60_000)
    parts: list[str] = []
    truncated = False
    if stdout:
        s, t = truncate_text(stdout, limit)
        truncated = truncated or t
        parts.append(s.rstrip("\n"))
    if stderr:
        s, t = truncate_text(stderr, max(4000, limit // 3))
        truncated = truncated or t
        parts.append(("stderr:\n" if stdout else "") + s.rstrip("\n"))
    body = "\n".join(parts) if parts else "(no output)"
    exit_code = proc.returncode if proc.returncode is not None else -1
    if timed_out:
        head = f"Command timed out after {int(timeout_s)}s and was killed."
        return {
            "ok": False,
            "content": f"{head}\n{body}",
            "meta": {"exit_code": None, "duration_ms": duration_ms, "timeout": True, "truncated": truncated},
        }
    return {
        "ok": True,
        "content": f"exit_code: {exit_code}\n{body}",
        "meta": {"exit_code": exit_code, "duration_ms": duration_ms, "truncated": truncated},
    }


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------

def _resolve(ctx: ToolContext, path: Any, *, must_exist: bool = False) -> Path | str:
    if not isinstance(path, str) or not path.strip():
        return "path must be a non-empty string"
    try:
        target = ensure_within(ctx.workdir, Path(path.strip()))
    except ValueError as exc:
        return str(exc)
    if must_exist and not target.exists():
        return f"file not found: {path}"
    return target


def _is_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:BINARY_SNIFF]


def read_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve(ctx, args.get("path"), must_exist=True)
    if isinstance(resolved, str):
        return _err(resolved)
    if resolved.is_dir():
        return _err(f"{args.get('path')} is a directory — use shell (ls) to list folders")
    try:
        raw = resolved.read_bytes()
    except OSError as exc:
        return _err(f"could not read {args.get('path')}: {exc}")
    if _is_binary(raw):
        return _err(f"{args.get('path')} looks like a binary file ({len(raw)} bytes)")
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)

    def _int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    start = max(1, _int(args.get("start_line"), 1))
    end = _int(args.get("end_line"), total) if args.get("end_line") else total
    end = min(total, max(end, start))
    if start > total:
        return _ok(f"(file has {total} lines; start_line {start} is past the end)")
    if end - start + 1 > MAX_READ_LINES:
        end = start + MAX_READ_LINES - 1
    numbered = "\n".join(f"{n}\t{lines[n - 1]}" for n in range(start, end + 1))
    extra = ""
    if end < total:
        extra = f"\n...(showing lines {start}-{end} of {total}; use start_line/end_line for more)"
    if len(numbered) > MAX_READ_CHARS:
        numbered = numbered[:MAX_READ_CHARS] + "\n...(truncated — read a smaller line range)"
    return _ok(f"{args.get('path')} (lines {start}-{end} of {total}):\n{numbered}{extra}", path=str(resolved.relative_to(ctx.workdir.resolve())))


def write_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve(ctx, args.get("path"))
    if isinstance(resolved, str):
        return _err(resolved)
    content = args.get("content")
    if not isinstance(content, str):
        return _err("write_file requires `content` (string)")
    if resolved.exists() and resolved.is_dir():
        return _err(f"{args.get('path')} is a directory")
    rel = str(resolved.relative_to(ctx.workdir.resolve()))
    existed = resolved.exists()
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(content, encoding="utf-8")
    except OSError as exc:
        return _err(f"could not write {args.get('path')}: {exc}")
    lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    return _ok(f"{'Updated' if existed else 'Created'} {rel} ({len(content)} bytes, {lines} lines)", path=rel, created=not existed, bytes=len(content))


def edit_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve(ctx, args.get("path"), must_exist=True)
    if isinstance(resolved, str):
        return _err(resolved)
    old = args.get("old_string")
    new = args.get("new_string")
    if not isinstance(old, str) or not old:
        return _err("edit_file requires a non-empty `old_string`")
    if not isinstance(new, str):
        return _err("edit_file requires `new_string` (use an empty string to delete)")
    if old == new:
        return _err("old_string and new_string are identical — nothing to change")
    try:
        text = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _err(f"could not read {args.get('path')} as UTF-8 text: {exc}")
    count = text.count(old)
    rel = str(resolved.relative_to(ctx.workdir.resolve()))
    if count == 0:
        return _err(f"old_string was not found in {rel}. Read the file and copy the exact text (including indentation).")
    replace_all = bool(args.get("replace_all"))
    if count > 1 and not replace_all:
        return _err(f"old_string appears {count} times in {rel}. Add more surrounding context, or pass replace_all: true.")
    updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    try:
        resolved.write_text(updated, encoding="utf-8")
    except OSError as exc:
        return _err(f"could not write {args.get('path')}: {exc}")
    n = count if replace_all else 1
    return _ok(f"Edited {rel}: replaced {n} occurrence{'s' if n != 1 else ''}.", path=rel, replaced=n)


# ---------------------------------------------------------------------------
# memory + skill_view
# ---------------------------------------------------------------------------

def memory_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ops: list[dict[str, Any]] = []
    if isinstance(args.get("operations"), list):
        ops = [o for o in args["operations"] if isinstance(o, dict)]
    else:
        action = args.get("action")
        if not action:
            return _err("memory requires `action` (add/replace/remove) or an `operations` list")
        ops = [{"action": action, "target": args.get("target") or "memory", "content": args.get("content"), "old_text": args.get("old_text")}]
    result = ctx.memory.apply_ops(ops, source="agent", task_id=ctx.task_id)
    lines = []
    if result["applied"]:
        lines.append("Memory updated (applies to new tasks):\n- " + "\n- ".join(result["applied"]))
    if result["errors"]:
        lines.append("Errors:\n- " + "\n- ".join(result["errors"]))
    content = "\n".join(lines) or "No changes."
    return _ok(content, applied=result["applied"], errors=result["errors"]) if not result["errors"] else {"ok": False, "content": content, "meta": {"applied": result["applied"], "errors": result["errors"]}}


def skill_view_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        return _err("skill_view requires `name`")
    try:
        sk = ctx.skills.view(name.strip(), args.get("file") or None, disabled=ctx.skill_disabled())
    except Exception as exc:  # noqa: BLE001 - SkillError
        return _err(str(exc))
    header = [f"# Skill: {sk['name']}", f"{sk['description']}"]
    if sk.get("files"):
        header.append("Linked files: " + ", ".join(sk["files"][:30]))
    out = "\n".join(header) + "\n\n" + (sk.get("content") or "")
    return _ok(out, name=sk["name"], file=args.get("file"))


# ---------------------------------------------------------------------------
# web_search / web_extract (free web access — see salfa/web.py)
# ---------------------------------------------------------------------------

def _web_disabled_error() -> dict[str, Any]:
    return _err("Web access is disabled — enable it in Settings → Agent & compaction → Web access (web.enabled).")


async def run_web_search(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    cfg = ctx.settings.web
    if not cfg.enabled:
        return _web_disabled_error()
    query = str(args.get("query") or "").strip()
    if not query:
        return _err("web_search requires a non-empty `query` string.")
    try:
        out = await web_search_pages(query, limit=args.get("limit"), cfg=cfg)
    except WebError as exc:
        return _err(str(exc))
    results = out.get("results") or []
    payload = {"query": query, "backend": out.get("backend"), "results": results}
    if not results:
        payload["note"] = "No results. Try a shorter or more specific query."
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    return _ok(content, backend=out.get("backend"), engine=out.get("engine"), results=len(results))


async def run_web_extract(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    cfg = ctx.settings.web
    if not cfg.enabled:
        return _web_disabled_error()
    urls = args.get("urls")
    if isinstance(urls, str):
        urls = [urls]
    if not isinstance(urls, list) or not [u for u in urls if str(u or "").strip()]:
        return _err("web_extract requires a non-empty `urls` list (up to 5 URLs).")
    try:
        out = await web_extract_pages(urls, cfg=cfg, char_limit=args.get("char_limit"))
    except WebError as exc:
        return _err(str(exc))
    results = out.get("results") or []
    payload: dict[str, Any] = {"results": results}
    if out.get("dropped"):
        payload["dropped"] = out["dropped"]
        payload["note"] = f"{out['dropped']} URL(s) were skipped (only 5 per call)."
    content = json.dumps(payload, ensure_ascii=False)
    ok_count = sum(1 for r in results if not r.get("error"))
    err_count = len(results) - ok_count
    meta = {"urls": len(results), "ok": ok_count, "errors": err_count}
    if ok_count == 0:
        return {"ok": False, "content": content, "meta": meta}
    return _ok(content, **meta)


# ---------------------------------------------------------------------------
# dispatcher
# ---------------------------------------------------------------------------

async def execute_builtin(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a non-interactive built-in tool and return {ok, content, meta}."""
    args = args if isinstance(args, dict) else {}
    started = time.time()
    if name == "shell":
        return await run_shell(ctx, args)
    if name == "read_file":
        return read_file_sync(ctx, args)
    if name == "write_file":
        return write_file_sync(ctx, args)
    if name == "edit_file":
        return edit_file_sync(ctx, args)
    if name == "memory":
        return memory_sync(ctx, args)
    if name == "skill_view":
        return skill_view_sync(ctx, args)
    if name == "web_search":
        return await run_web_search(ctx, args)
    if name == "web_extract":
        return await run_web_extract(ctx, args)
    if name == "ask_user":
        return _err("ask_user is handled by the task runtime")
    return _err(f"unknown tool: {name}", duration_ms=int((time.time() - started) * 1000))


def args_preview(args: dict[str, Any], limit: int = 300) -> str:
    """Compact one-line args preview for logs and events."""
    try:
        text = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(args)
    return text if len(text) <= limit else text[: limit - 1] + "…"
