"""Built-in tool execution: shell, file read/write/edit, grep/glob, memory, skill_view."""

from __future__ import annotations

import asyncio
import difflib
import fnmatch
import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import Settings
from ..memory.store import MemoryStore
from ..skills.store import SkillStore
from ..util import clean_child_env, ensure_within, is_binary_bytes
from .output import MAX_BYTES, MAX_LINES, limit_output

MAX_READ_LINES = 2000
MAX_READ_BYTES = MAX_BYTES  # 50 KiB per read page (same budget as every other tool result)
MAX_READ_FILE_BYTES = 10 * 1024 * 1024  # refuse to slurp huge/binary-special files into memory
MAX_LINE_PREVIEW = 2000  # a single longer line is shown as a clipped excerpt
TAIL_LINES = 100          # offset past the end / negative offset → last lines
SEARCH_LIMIT_DEFAULT = 100
SEARCH_LIMIT_MAX = 500
SEARCH_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", ".next", ".turbo", ".cache",
    "target", ".idea", ".vscode", "coverage", ".svelte-kit",
}
SEARCH_MAX_FILE_BYTES = 2 * 1024 * 1024
SEARCH_MAX_FILES = 20_000


@dataclass
class ToolContext:
    workdir: Path
    task_id: str | None
    settings: Settings
    memory: MemoryStore
    skills: SkillStore
    # Per-task skill selection: None = follow the global catalog; a list = only these names.
    skills_enabled: list[str] | None = None
    server_url: str = ""
    token: str = ""
    bin_dir: Path | None = None
    salfa_home: Path | None = None
    extra_env: dict[str, str] = field(default_factory=dict)
    spill_dir: Path | None = None  # where truncated tool outputs are saved in full
    # Additional workspace folders (name → path) from the task's extra_dirs. File tools accept
    # absolute paths inside any of them and `<name>/…` paths relative to their root.
    extra_roots: dict[str, Path] = field(default_factory=dict)
    # Background process registry owned by the runtime (None in isolated tool tests).
    processes: Any = None

    def skill_disabled(self) -> list[str]:
        disabled = set(self.settings.skills.disabled)
        if self.skills_enabled is None:
            return sorted(disabled)
        try:
            all_names = {s.name for s in self.skills.list(disabled=[])}
        except Exception:  # noqa: BLE001 - catalog read errors must not crash a tool call
            all_names = set()
        disabled |= all_names - set(self.skills_enabled)
        return sorted(disabled)


def _err(message: str, **meta: Any) -> dict[str, Any]:
    return {"ok": False, "content": message, "meta": meta}


def _ok(content: str, **meta: Any) -> dict[str, Any]:
    return {"ok": True, "content": content, "meta": meta}


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------

# Non-interactive defaults: keep pagers, progress bars and credential prompts from hanging a tool
# call (mini-swe-agent ships the same set for its benchmarks).
NONINTERACTIVE_ENV = {
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "MANPAGER": "cat",
    "LESS": "-R",
    "PIP_PROGRESS_BAR": "off",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "TQDM_DISABLE": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_EDITOR": "true",
    "NO_COLOR": "1",
}


def build_shell_env(ctx: ToolContext) -> dict[str, str]:
    env = clean_child_env()
    for key, value in NONINTERACTIVE_ENV.items():
        env.setdefault(key, value)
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
    path = env.get("PATH", "")
    if ctx.bin_dir:
        path = str(ctx.bin_dir) + os.pathsep + path
    # Fallback interpreter: minimal container images sometimes ship without any Python even
    # though Salfa runs on one (source installs / bundled runtime). Append Salfa's own
    # interpreter directory after the existing PATH so project interpreters still win, but
    # `python3`/`python` works when the image has none (e.g. build/test helper scripts).
    try:
        py_dir = Path(sys.executable).resolve().parent
        names = ("python.exe", "python3.exe", "python3", "python") if sys.platform == "win32" else ("python3", "python")
        if any((py_dir / n).exists() for n in names):
            entries = [p for p in path.split(os.pathsep) if p]
            if str(py_dir) not in entries:
                path = path + (os.pathsep if path else "") + str(py_dir)
    except (OSError, RuntimeError):
        pass
    env["PATH"] = path
    return env


def _shell_argv(command: str) -> list[str]:
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    for candidate in ("/bin/bash", "/usr/bin/bash"):
        if os.path.exists(candidate):
            return [candidate, "-lc", command]
    return ["/bin/sh", "-lc", command]


def _shell_cwd(ctx: ToolContext, args: dict[str, Any]) -> Path | str:
    raw = args.get("workdir")
    if raw is None or raw == "":
        return ctx.workdir
    if not isinstance(raw, str):
        return "workdir must be a string"
    target = _resolve(ctx, raw.strip())
    if isinstance(target, str):
        return target.replace("path ", "workdir ", 1) if target.startswith("path ") else target
    if not target.exists():
        return f"workdir not found: {raw}"
    if not target.is_dir():
        return f"workdir is not a directory: {raw}"
    return target


async def run_shell(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return _err("shell requires a non-empty `command` string")
    cwd = _shell_cwd(ctx, args)
    if isinstance(cwd, str):
        return _err(cwd)
    timeout_s = float(ctx.settings.agent.shell.timeout_s or 120)
    if args.get("timeout_ms"):
        try:
            timeout_s = max(1.0, min(600.0, float(args["timeout_ms"]) / 1000.0))
        except (TypeError, ValueError):
            pass
    if bool(args.get("background")):
        if ctx.processes is None:
            return _err("background processes are not available in this context")
        started_bg = time.time()
        spawned = await ctx.processes.spawn(
            task_id=str(ctx.task_id or ""),
            command=command.strip(),
            argv=_shell_argv(command),
            env=build_shell_env(ctx),
            cwd=cwd,
            workdir=str(cwd),
        )
        if not spawned.get("ok"):
            return _err(spawned.get("error") or "could not start background process")
        proc = spawned.get("process") or {}
        content = (
            "Running in background.\n"
            f"process_id: {proc.get('id')}\n"
            f"pid: {proc.get('pid')}\n"
            f"command: {proc.get('command')}\n"
            f"workdir: {proc.get('workdir')}\n"
            "status: running\n"
            "Continue working on other things while it runs; use "
            "process_manage(action=\"poll\"|\"log\"|\"wait\"|\"kill\", process_id=...) to inspect or manage it. "
            "For a server the user needs, leave it running, verify its port/health, and report its URL; "
            "for a bounded build/test, wait for its result before relying on it."
        )
        return _ok(
            content,
            background=True,
            process_id=proc.get("id"),
            status="running",
            exit_code=None,
            pid=proc.get("pid"),
            command=proc.get("command"),
            cwd=proc.get("workdir"),
            started_at=proc.get("started_at"),
            duration_ms=int((time.time() - started_bg) * 1000),
        )
    started = time.time()
    proc = await asyncio.create_subprocess_exec(
        *_shell_argv(command),
        cwd=str(cwd),
        env=build_shell_env(ctx),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(sys.platform != "win32"),
    )
    out_buf = bytearray()
    err_buf = bytearray()
    extra_cbs: list = []
    capture = [True]

    async def _drain(stream: asyncio.StreamReader, sink: bytearray) -> None:
        while True:
            chunk = await stream.read(65536)
            if not chunk:
                break
            if capture[0]:
                sink.extend(chunk)
            for cb in list(extra_cbs):
                try:
                    cb(chunk)
                except Exception:  # noqa: BLE001 - log bridge must never kill the reader
                    pass

    t_out = asyncio.create_task(_drain(proc.stdout, out_buf))
    t_err = asyncio.create_task(_drain(proc.stderr, err_buf))

    async def _stop_readers(grace: float) -> None:
        """Let readers hit EOF briefly, then detach pipes from daemonized descendants.

        A service that daemonizes (e.g. `nginx`) forks a child inheriting the shell's
        stdout/stderr. The direct shell process exits, but the pipe stays open while the
        daemon runs; waiting for EOF would block until the shell timeout even though the
        command already finished. Once the direct child is gone, only detached descendants
        can hold the pipes, so stop reading after a short grace and return what we have.
        """
        _done, pending = await asyncio.wait({t_out, t_err}, timeout=grace)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass

    timed_out = False

    async def _wait_exit(deadline: float) -> bool:
        """Poll the direct child's returncode without waiting for inherited pipe EOF."""
        while proc.returncode is None and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        return proc.returncode is not None

    try:
        exited = await _wait_exit(time.monotonic() + timeout_s)
        if not exited:
            timed_out = True
            if ctx.processes is not None:
                # OpenCode semantics: a foreground command still running at its timeout moves
                # to the background (keeping its process group) instead of being killed.
                init_out = bytes(out_buf)
                init_err = bytes(err_buf)
                capture[0] = False
                adopted = await ctx.processes.adopt(
                    proc=proc,
                    task_id=str(ctx.task_id or ""),
                    command=command.strip(),
                    workdir=str(cwd),
                    started_at=started,
                    initial_output=init_out + init_err,
                    callbacks=extra_cbs,
                    readers=[t_out, t_err],
                    streams=[proc.stdout, proc.stderr],
                )
                if adopted.get("ok"):
                    info = adopted.get("process") or {}
                    duration_ms = int((time.time() - started) * 1000)
                    stdout = init_out.decode("utf-8", errors="replace")
                    stderr = init_err.decode("utf-8", errors="replace")
                    parts: list[str] = []
                    if stdout:
                        parts.append(stdout.rstrip("\n"))
                    if stderr:
                        parts.append(("stderr:\n" if stdout else "") + stderr.rstrip("\n"))
                    body = "\n".join(parts) if parts else "(no output)"
                    limit = int(ctx.settings.agent.shell.max_output_chars or 30_000)
                    capped = limit_output(body, max_lines=MAX_LINES, max_bytes=limit, spill_dir=ctx.spill_dir, label="shell")
                    content = (
                        f"Command did not finish within {int(timeout_s)}s and was moved to the background.\n"
                        f"process_id: {info.get('id')}\n"
                        f"pid: {info.get('pid')}\n"
                        f"command: {command.strip()}\n"
                        f"workdir: {cwd}\n"
                        "status: running\n"
                        "Do not start another copy while it is running. Continue with other work; you will be notified automatically when it "
                        "finishes. Use process_manage(action=\"wait\"|\"poll\"|\"log\"|\"kill\", process_id=...) if you need the result sooner.\n\n"
                        f"Partial output so far:\n{capped.text}"
                    )
                    return _ok(
                        content,
                        background=True,
                        backgrounded_on_timeout=True,
                        process_id=info.get("id"),
                        status="running",
                        exit_code=None,
                        pid=info.get("pid"),
                        command=command.strip(),
                        cwd=str(cwd),
                        started_at=info.get("started_at"),
                        duration_ms=duration_ms,
                        timeout=True,
                        **capped.meta(),
                    )
                capture[0] = True
            # No registry or adoption failed: fall back to killing the command group.
            try:
                if sys.platform != "win32":
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:
                    proc.kill()
            except (ProcessLookupError, PermissionError, OSError):
                pass
            await _wait_exit(time.monotonic() + 5.0)
            await _stop_readers(grace=1.0)
        else:
            await _stop_readers(grace=0.25)
    except asyncio.CancelledError:
        try:
            if sys.platform != "win32":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        await _stop_readers(grace=0.2)
        raise
    out = bytes(out_buf)
    err = bytes(err_buf)
    stdout = out.decode("utf-8", errors="replace")
    stderr = err.decode("utf-8", errors="replace")
    duration_ms = int((time.time() - started) * 1000)
    parts: list[str] = []
    if stdout:
        parts.append(stdout.rstrip("\n"))
    if stderr:
        parts.append(("stderr:\n" if stdout else "") + stderr.rstrip("\n"))
    body = "\n".join(parts) if parts else "(no output)"
    limit = int(ctx.settings.agent.shell.max_output_chars or 30_000)
    capped = limit_output(body, max_lines=MAX_LINES, max_bytes=limit, spill_dir=ctx.spill_dir, label="shell")
    exit_code = proc.returncode if proc.returncode is not None else -1
    if timed_out:
        head = f"Command timed out after {int(timeout_s)}s and was killed (partial output below)."
        content = f"{head}\n{capped.text}"
        return {
            "ok": False,
            "content": content,
            "meta": {"exit_code": None, "duration_ms": duration_ms, "timeout": True, **capped.meta()},
        }
    content = f"exit_code: {exit_code}\n{capped.text}"
    return {
        "ok": True,
        "content": content,
        "meta": {"exit_code": exit_code, "duration_ms": duration_ms, "cwd": str(cwd), **capped.meta()},
    }


# ---------------------------------------------------------------------------
# background process management
# ---------------------------------------------------------------------------

def _proc_elapsed(p: dict[str, Any]) -> float:
    started = float(p.get("started_at") or 0)
    ended = p.get("ended_at")
    if ended is not None:
        return max(0.0, float(ended) - started)
    return max(0.0, time.time() - started) if started else 0.0


async def run_process_manage(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Manage background processes launched by shell(background=true)."""
    if ctx.processes is None:
        return _err("background processes are not available in this context")
    action = str(args.get("action") or "").strip().lower()
    if action not in ("list", "poll", "log", "wait", "kill"):
        return _err("process_manage requires `action` one of: list, poll, log, wait, kill")
    task_id = str(ctx.task_id or "")
    if action == "list":
        procs = ctx.processes.list_task(task_id)
        if not procs:
            return _ok("No background processes for this task.", processes=[])
        lines: list[str] = []
        for p in procs:
            status = str(p.get("status") or "running")
            exit_code = p.get("exit_code")
            tail = f" exit={exit_code}" if exit_code is not None else ""
            lines.append(f"- {p.get('id')}  {status}{tail}  {int(_proc_elapsed(p))}s  {p.get('command')}")
        return _ok("Background processes:\n" + "\n".join(lines), processes=procs)

    process_id = str(args.get("process_id") or args.get("session_id") or args.get("id") or "").strip()
    if not process_id:
        return _err(f"process_manage {action} requires `process_id` (returned by shell(background=true))")

    if action == "poll":
        res = ctx.processes.poll(process_id, task_id=task_id)
    elif action == "log":
        res = ctx.processes.log(process_id, task_id=task_id)
    elif action == "kill":
        res = await ctx.processes.kill(process_id, task_id=task_id)
    else:
        timeout_s = 30.0
        if args.get("timeout_ms") is not None:
            try:
                timeout_s = max(0.1, min(600.0, float(args["timeout_ms"]) / 1000.0))
            except (TypeError, ValueError):
                pass
        res = await ctx.processes.wait(process_id, task_id=task_id, timeout_s=timeout_s)
    if not res.get("ok"):
        return _err(res.get("error") or "process_manage failed", action=action, process_id=process_id)

    p = res.get("process") or {}
    status = res.get("status") or p.get("status") or "running"
    exit_code = res.get("exit_code", p.get("exit_code"))
    parts = [
        f"status: {status}",
        f"process_id: {p.get('id') or process_id}",
        f"command: {p.get('command') or ''}",
    ]
    if exit_code is not None:
        parts.append(f"exit_code: {exit_code}")
    if p.get("pid") is not None:
        parts.append(f"pid: {p.get('pid')}")
    timed_out = bool(res.get("timed_out"))
    if timed_out:
        parts.append("timed_out: true (still running — poll/kill it or wait again)")
    if res.get("already_finished"):
        parts.append("already_finished: true")
    limit = int(ctx.settings.agent.shell.max_output_chars or 30_000)
    capped = limit_output(
        res.get("output") or "",
        max_lines=MAX_LINES,
        max_bytes=limit,
        spill_dir=ctx.spill_dir,
        label=f"process-{process_id}",
    )
    if action in ("poll", "log", "wait"):
        if capped.text:
            label = "new output" if action == "poll" else "output"
            parts.append(f"{label}:\n{capped.text}")
        else:
            parts.append("output: (no new output)" if action == "poll" else "output: (none)")
        if res.get("truncated"):
            parts.append("note: earlier output was too large; only the latest output was returned (use log to see the tail).")
    content = "\n".join(parts)
    return _ok(
        content,
        process_id=p.get("id") or process_id,
        status=status,
        exit_code=exit_code,
        pid=p.get("pid"),
        command=p.get("command") or "",
        background=True,
        timed_out=timed_out,
        **capped.meta(),
    )


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------

def _is_within(root: Path, target: Path) -> bool:
    r = root.resolve()
    t = target.resolve() if target.is_absolute() else (r / target)
    try:
        t = t.resolve()
    except OSError:
        pass
    return t == r or r in t.parents


def _allowed_roots(ctx: ToolContext) -> str:
    parts = [str(ctx.workdir.resolve())] + [f"{name}: {path.resolve()}" for name, path in ctx.extra_roots.items()]
    return ", ".join(parts)


def _resolve(ctx: ToolContext, path: Any, *, must_exist: bool = False) -> Path | str:
    """Resolve a tool path inside the workspace (primary workdir + extra workspace folders).

    Accepted forms:
      - relative to the primary working directory (`src/app.py`)
      - `<folder-name>/…` for an additional workspace folder (`salfa/backend/…`)
      - absolute paths inside any workspace folder
    """
    if not isinstance(path, str) or not path.strip():
        return "path must be a non-empty string"
    raw = Path(path.strip()).expanduser()
    if raw.is_absolute():
        try:
            target = raw.resolve()
        except OSError as exc:
            return f"invalid path {path}: {exc}"
        roots = [ctx.workdir, *ctx.extra_roots.values()]
        if not any(_is_within(root, target) for root in roots):
            return f"path escapes the workspace: {path} (allowed roots: {_allowed_roots(ctx)})"
    else:
        try:
            target = ensure_within(ctx.workdir, raw)
        except ValueError as exc:
            return str(exc)
        # `<extra-folder>/<rel>` — only when the primary workdir has no such file/dir, so a real
        # project folder that happens to share the name still wins.
        if raw.parts and raw.parts[0] in ctx.extra_roots and not target.exists():
            root = ctx.extra_roots[raw.parts[0]]
            sub = Path(*raw.parts[1:]) if len(raw.parts) > 1 else Path(".")
            try:
                target = ensure_within(root, sub)
            except ValueError:
                return f"path escapes the workspace: {path} (allowed roots: {_allowed_roots(ctx)})"
    if must_exist and not target.exists():
        return f"file not found: {path}"
    return target


def resolve_tool_path(ctx: ToolContext, path: Any, *, must_exist: bool = False) -> Path | str:
    """Public wrapper around the workspace path resolver (used by runtime tool handlers)."""
    return _resolve(ctx, path, must_exist=must_exist)


def _display_path(ctx: ToolContext, target: Path) -> str:
    """Tool-facing path: workdir-relative for the primary folder, `<name>/<rel>` for extras."""
    resolved = target.resolve()
    wd = ctx.workdir.resolve()
    if resolved == wd:
        return "."
    if wd in resolved.parents:
        return resolved.relative_to(wd).as_posix()
    for name, root in ctx.extra_roots.items():
        r = root.resolve()
        if resolved == r:
            return name
        if r in resolved.parents:
            return f"{name}/{resolved.relative_to(r).as_posix()}"
    return str(resolved)


def _suggest_path(target: Path, raw: str) -> str:
    """'Did you mean' hint for a missing path (cheap difflib over the parent directory)."""
    try:
        parent = target.parent if target.parent.exists() else None
        if parent is None:
            return ""
        names = [p.name + ("/" if p.is_dir() else "") for p in parent.iterdir()]
    except OSError:
        return ""
    matches = difflib.get_close_matches(target.name, [n.rstrip("/") for n in names], n=3, cutoff=0.55)
    if not matches:
        return ""
    return " Did you mean: " + ", ".join(matches) + "?"


def _int_arg(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def read_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    raw_path = args.get("path")
    target = _resolve(ctx, raw_path, must_exist=False)
    if isinstance(target, str):
        return _err(target)
    if not target.exists():
        msg = f"file not found: {raw_path}.{_suggest_path(target, str(raw_path))}"
        return _err(msg)
    if target.is_dir():
        return _err(f"{raw_path} is a directory — use shell (ls) to list folders, or glob to find files")
    if not target.is_file():
        return _err(f"{raw_path} is not a regular file")
    try:
        size = target.stat().st_size
    except OSError as exc:
        return _err(f"could not read {raw_path}: {exc}")
    if size > MAX_READ_FILE_BYTES:
        return _err(
            f"{raw_path} is too large to read as one file ({size} bytes; max {MAX_READ_FILE_BYTES // (1024 * 1024)} MB) "
            "— use shell (head/tail) or grep to inspect it"
        )
    try:
        raw = target.read_bytes()
    except OSError as exc:
        return _err(f"could not read {raw_path}: {exc}")
    if is_binary_bytes(raw):
        return _err(f"{raw_path} looks like a binary file ({len(raw)} bytes)")
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    rel = _display_path(ctx, target)
    if total == 0:
        return _ok(f"Read file {rel}, 0 lines (empty file)", path=rel, total_lines=0)

    # start/end aliases: offset/limit (OpenCode style) alongside start_line/end_line
    has_offset = args.get("offset") is not None
    start = _int_arg(args.get("offset") if has_offset else args.get("start_line"), 1)
    if has_offset and start < 0:
        start = max(1, total - min(_int_arg(args.get("limit"), TAIL_LINES), TAIL_LINES) + 1)
    limit_arg = args.get("limit") if args.get("limit") is not None else None
    if args.get("end_line") is not None:
        end = _int_arg(args.get("end_line"), total)
    elif limit_arg is not None:
        end = start + max(0, _int_arg(limit_arg, MAX_READ_LINES)) - 1
    else:
        end = total
    note = ""
    if start > total:
        # like OpenCode: an offset past the end returns the tail so the model can recover
        start = max(1, total - min(TAIL_LINES, total) + 1)
        end = total
        note = f"\n(offset was past the end; the file has {total} lines — showing the last {total - start + 1} lines)"
    start = max(1, start)
    end = min(total, max(end, start))
    if end - start + 1 > MAX_READ_LINES:
        end = start + MAX_READ_LINES - 1

    out_lines: list[str] = []
    used = 0
    last_shown = start - 1
    for n in range(start, end + 1):
        line = lines[n - 1]
        prefix = f"{n}\t"
        if len(line.encode("utf-8", errors="replace")) > MAX_READ_BYTES:
            excerpt = line[:MAX_LINE_PREVIEW]
            rendered = f"{prefix}[line {n} is {len(line)} chars; only its first {MAX_LINE_PREVIEW} characters are shown]\n{excerpt}"
        else:
            rendered = prefix + line
        piece_len = len(rendered.encode("utf-8", errors="replace")) + 1
        if used and used + piece_len > MAX_READ_BYTES:
            break
        out_lines.append(rendered)
        used += piece_len
        last_shown = n
    shown_end = last_shown
    truncated = shown_end < total
    footer = ""
    if truncated:
        footer = f"\n[Output truncated. Continue reading with start_line: {shown_end + 1}]"
    header = f"Read file {rel}, lines {start}-{shown_end} of {total}"
    content = header + "\n" + "\n".join(out_lines) + footer + note
    return _ok(
        content, path=rel, total_lines=total, start_line=start, end_line=shown_end,
        next_line=shown_end + 1 if truncated else None, truncated=truncated,
    )


def write_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve(ctx, args.get("path"))
    if isinstance(resolved, str):
        return _err(resolved)
    content = args.get("content")
    if not isinstance(content, str):
        return _err("write_file requires `content` (string)")
    if resolved.exists() and resolved.is_dir():
        return _err(f"{args.get('path')} is a directory")
    rel = _display_path(ctx, resolved)
    existed = resolved.exists()
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        # Write exact bytes: Path.write_text translates \n to os.linesep on Windows, which
        # would rewrite every LF file to CRLF just by saving it.
        resolved.write_bytes(content.encode("utf-8"))
    except OSError as exc:
        return _err(f"could not write {args.get('path')}: {exc}")
    lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    return _ok(f"{'Updated' if existed else 'Created'} {rel} ({len(content)} bytes, {lines} lines)", path=rel, created=not existed, bytes=len(content))


# Typographic variants models paste from editors / other harnesses → ASCII.
_UNICODE_MAP = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": "",
})
_GUTTER_RE = re.compile(r"^\s*\d+[\t|:] ?")


def _norm_unicode(s: str) -> str:
    return s.translate(_UNICODE_MAP)


def _has_gutter(s: str) -> bool:
    lines = [ln for ln in s.splitlines() if ln.strip()]
    return bool(lines) and all(_GUTTER_RE.match(ln) for ln in lines)


def _strip_gutter(s: str) -> str:
    out = [(_GUTTER_RE.sub("", ln) if ln.strip() else ln) for ln in s.splitlines()]
    return "\n".join(out) + ("\n" if s.endswith("\n") else "")


def _literal_spans(text: str, needle: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    while needle:
        i = text.find(needle, start)
        if i < 0:
            break
        spans.append((i, i + len(needle)))
        start = i + len(needle)
    return spans


def _line_tier(text: str, old: str, new: str) -> list[tuple[int, int, str]] | None:
    """Whole-line match ignoring trailing whitespace and typographic variants per line."""
    old_lines = old.splitlines()
    if not old_lines:
        return None
    n = len(old_lines)
    old_keys = [_norm_unicode(ln.rstrip()) for ln in old_lines]
    file_lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    pos = 0
    for fl in file_lines:
        offsets.append(pos)
        pos += len(fl)
    matches: list[tuple[int, int, str]] = []
    i = 0
    while i + n <= len(file_lines):
        window_keys = [_norm_unicode(file_lines[i + k].rstrip("\r\n").rstrip()) for k in range(n)]
        if window_keys == old_keys:
            start = offsets[i]
            end = offsets[i + n - 1] + len(file_lines[i + n - 1])
            region = text[start:end]
            eol = "\r\n" if "\r\n" in region else ("\r\n" if "\r\n" in text and "\n" not in text.replace("\r\n", "") else "\n")
            repl = new.replace("\r\n", "\n")
            if eol == "\r\n":
                repl = repl.replace("\n", "\r\n")
            if region.endswith(("\n", "\r")) and not repl.endswith(("\n", "\r")):
                repl += eol
            matches.append((start, end, repl))
            i += n
        else:
            i += 1
    return matches or None


def _locate_edit(text: str, old: str, new: str) -> dict[str, Any] | None:
    """Find the edit in ``text`` using progressively more forgiving tiers.

    Returns ``{"tier", "matches": [(start, end, replacement)]}`` or None. Tiers:
    exact → CRLF (LF old_string against a CRLF file) → typographic-normalized → per-line
    trailing-whitespace → gutter recovery (``N\\t`` prefixes pasted from read_file).
    """
    spans = _literal_spans(text, old)
    if spans:
        return {"tier": "exact", "matches": [(a, b, new) for a, b in spans]}
    if "\r\n" in text and "\r" not in old and "\n" in old:
        alt_old = old.replace("\n", "\r\n")
        spans = _literal_spans(text, alt_old)
        if spans:
            alt_new = new if "\r" in new else new.replace("\n", "\r\n")
            return {"tier": "crlf", "matches": [(a, b, alt_new) for a, b in spans]}
    if _norm_unicode(text) != text or _norm_unicode(old) != old:
        spans = _literal_spans(_norm_unicode(text), _norm_unicode(old))
        if spans:
            return {"tier": "unicode", "matches": [(a, b, new) for a, b in spans]}
    line_matches = _line_tier(text, old, new)
    if line_matches:
        return {"tier": "lines", "matches": line_matches}
    if _has_gutter(old):
        stripped_old = _strip_gutter(old)
        stripped_new = _strip_gutter(new) if _has_gutter(new) else new
        inner = _locate_edit(text, stripped_old, stripped_new)
        if inner is not None:
            return {"tier": "gutter+" + inner["tier"], "matches": inner["matches"]}
    return None


def _closest_lines_hint(text: str, old: str) -> str:
    """Numbered context around the file lines most similar to ``old`` (≤ 12 lines)."""
    file_lines = text.splitlines()
    probes = [ln.strip() for ln in old.splitlines() if ln.strip()][:3]
    if not probes or not file_lines:
        return ""
    ranked: list[tuple[float, int]] = []
    for probe in probes:
        for idx, fl in enumerate(file_lines):
            ratio = difflib.SequenceMatcher(None, probe[:200], fl.strip()[:200]).ratio()
            if ratio >= 0.55:
                ranked.append((ratio, idx))
    if not ranked:
        return ""
    ranked.sort(reverse=True)
    anchors: list[int] = []
    for _, idx in ranked:
        if all(abs(idx - a) > 2 for a in anchors):
            anchors.append(idx)
        if len(anchors) >= 2:
            break
    show: list[int] = []
    for a in anchors:
        for j in range(max(0, a - 2), min(len(file_lines), a + 3)):
            if j not in show:
                show.append(j)
    show = sorted(show)[:12]
    rows = "\n".join(f"{j + 1}\t{file_lines[j][:200]}" for j in show)
    return f"\nClosest lines in the file:\n{rows}"


def edit_file_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve(ctx, args.get("path"), must_exist=True)
    if isinstance(resolved, str):
        return _err(resolved)
    old = args.get("old_string")
    new = args.get("new_string")
    if not isinstance(old, str) or not old:
        return _err(
            "old_string is empty — nothing to match. Set old_string to the exact existing text (read the file first if unsure). "
            "To create a new file or fully rewrite one, use write_file instead. Do not re-send this call unchanged."
        )
    if not isinstance(new, str):
        return _err("edit_file requires `new_string` (use an empty string to delete)")
    if old == new:
        return _err("old_string and new_string are identical — nothing to change")
    if not old.strip():
        return _err("old_string is only whitespace — nothing to match. Provide the exact text to replace (read the file first if unsure).")
    try:
        # newline="" keeps CRLF/LF line endings exactly as they are on disk
        with open(resolved, "r", encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        return _err(f"could not read {args.get('path')} as UTF-8 text: {exc}")
    rel = _display_path(ctx, resolved)
    replace_all = bool(args.get("replace_all"))

    located = _locate_edit(text, old, new)
    if located is None:
        # idempotent retry: the replacement is already there and the old text is gone
        probe = new.strip()
        if len(probe) >= 8 and (probe in text or _norm_unicode(probe) in _norm_unicode(text)):
            return _ok(
                f"No changes needed: new_string is already present in {rel} (the edit appears to be already applied).",
                path=rel, replaced=0, already_applied=True,
            )
        hint = _closest_lines_hint(text, old)
        extra = ""
        if _has_gutter(old):
            extra = " The old_string lines start with read_file's `N\\t` line prefixes — remove them (they are not part of the file)."
        msg = (
            f"old_string was not found in {rel}. It must match exactly, including whitespace and indentation — "
            f"read the file and copy the exact text (without read_file's line-number prefix).{extra}{hint}"
        )
        return _err(msg)

    tier = located["tier"]
    matches: list[tuple[int, int, str]] = located["matches"]
    count = len(matches)
    file_lines = text.splitlines()
    if count > 1 and not replace_all:
        samples = []
        for start, _, _ in matches[:5]:
            line_no = text.count("\n", 0, start) + 1
            line_txt = file_lines[line_no - 1] if line_no - 1 < len(file_lines) else ""
            samples.append(f"  L{line_no}: {line_txt.strip()[:120]}")
        more = f"\n  … and {count - len(samples)} more" if count > len(samples) else ""
        return _err(
            f"old_string appears {count} times in {rel}. Add more surrounding context to make it unique, or pass replace_all: true.\n"
            "Matches:\n" + "\n".join(samples) + more
        )
    chosen = matches if replace_all else matches[:1]
    pieces: list[str] = []
    pos = 0
    for start, end, repl in chosen:
        pieces.append(text[pos:start])
        pieces.append(repl)
        pos = end
    pieces.append(text[pos:])
    updated = "".join(pieces)
    if updated == text:
        return _err(f"No changes to apply: the edit leaves {rel} unchanged. Line endings follow the file; write \\r explicitly to change them.")
    try:
        with open(resolved, "w", encoding="utf-8", newline="") as fh:
            fh.write(updated)
    except OSError as exc:
        return _err(f"could not write {args.get('path')}: {exc}")
    n = len(chosen)
    note = ""
    if tier != "exact":
        pretty = {"crlf": "line endings (CRLF)", "unicode": "typographic quotes/dashes/spaces", "lines": "trailing whitespace"}.get(tier.split("+")[-1], tier.split("+")[-1])
        prefix = "stripped read_file line-number prefixes, then " if tier.startswith("gutter") else ""
        note = f" (matched after {prefix}normalizing {pretty} — check the diff if the boundary looks shifted)"
    return _ok(f"Edited {rel}: replaced {n} occurrence{'s' if n != 1 else ''}.{note}", path=rel, replaced=n, tier=tier)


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
    if not sk.get("enabled", True):
        return _err(f"skill {name.strip()!r} is not enabled for this conversation")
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
    from ..web import WebError, web_search as web_search_pages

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
    from ..web import WebError, web_extract as web_extract_pages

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
# grep / glob (content and path search without shell token tax)
# ---------------------------------------------------------------------------

def _expand_include(include: str) -> list[str]:
    """`*.{ts,tsx}` → ['*.ts', '*.tsx']; comma lists are expanded too."""
    include = include.strip()
    if not include:
        return []
    m = re.match(r"^(.*)\{([^{}]+)\}(.*)$", include)
    if m:
        return [f"{m.group(1)}{part.strip()}{m.group(3)}" for part in m.group(2).split(",") if part.strip()]
    return [include]


def _matches_include(rel: str, patterns: list[str]) -> bool:
    if not patterns:
        return True
    name = Path(rel).name
    # paths in extra workspace folders look like "<folder>/backend/x.py" — also match the
    # pattern against the path inside that folder ("backend/x.py")
    inner = rel.split("/", 1)[1] if "/" in rel else rel
    for pat in patterns:
        if "/" in pat:
            want = pat.lstrip("./")
            if fnmatch.fnmatchcase(rel, pat) or fnmatch.fnmatchcase(rel, want) or fnmatch.fnmatchcase(inner, want):
                return True
        elif fnmatch.fnmatchcase(name, pat):
            return True
    return False


def _iter_files(root: Path, ctx: ToolContext):
    """Yield (path, rel) under ``root`` skipping VCS/build/venv directories; sorted, bounded."""
    count = 0
    if root.is_file():
        yield root, PurePosixPath(_display_path(ctx, root)).as_posix()
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SEARCH_SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d)))
        for fname in sorted(filenames):
            path = Path(dirpath) / fname
            # Never read through a symlinked file: it could point outside the workspace.
            if os.path.islink(path):
                continue
            rel = _display_path(ctx, path)
            yield path, PurePosixPath(rel.replace(os.sep, "/")).as_posix()
            count += 1
            if count >= SEARCH_MAX_FILES:
                return


def _grep_preview(line: str, pos: int) -> str:
    if len(line) <= MAX_LINE_PREVIEW:
        return line
    start = max(0, min(pos, len(line)) - MAX_LINE_PREVIEW // 3)
    end = min(len(line), start + MAX_LINE_PREVIEW)
    piece = line[start:end]
    if start > 0:
        piece = "…" + piece
    if end < len(line):
        piece = piece + "…"
    return piece


def _search_roots(ctx: ToolContext, raw_path: str) -> tuple[list[Path], str]:
    """Search root(s) for grep/glob: empty/'.' → every workspace folder, else that path."""
    if raw_path in ("", ".", "./"):
        roots = [ctx.workdir, *ctx.extra_roots.values()]
        return [r for r in roots if r.exists()], ""
    root = _resolve(ctx, raw_path, must_exist=False)
    if isinstance(root, str):
        return [], root
    if not root.exists():
        return [], f"path not found: {raw_path}.{_suggest_path(root, raw_path)}"
    return [root], ""


def grep_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return _err("grep requires a non-empty `pattern` string")
    literal = bool(args.get("literal"))
    case_sensitive = args.get("case_sensitive") is not False
    limit = max(1, min(SEARCH_LIMIT_MAX, _int_arg(args.get("limit"), SEARCH_LIMIT_DEFAULT)))
    include = _expand_include(str(args.get("include") or ""))
    rx: re.Pattern[str] | None = None
    needle = ""
    if literal:
        needle = pattern if case_sensitive else pattern.lower()
    else:
        try:
            rx = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
        except re.error as exc:
            return _err(f"Invalid regex pattern: {exc}")
    raw_path = str(args.get("path") or "")
    roots, root_err = _search_roots(ctx, raw_path)
    if root_err:
        return _err(root_err)

    found: list[tuple[str, int, str]] = []
    truncated = False
    for _root in roots:
        for path, rel in _iter_files(_root, ctx):
            if not _matches_include(rel, include):
                continue
            try:
                if path.stat().st_size > SEARCH_MAX_FILE_BYTES:
                    continue
                raw = path.read_bytes()
            except OSError:
                continue
            if is_binary_bytes(raw):
                continue
            text = raw.decode("utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                pos = -1
                if rx is not None:
                    m = rx.search(line)
                    if m is not None:
                        pos = m.start()
                else:
                    hay = line if case_sensitive else line.lower()
                    pos = hay.find(needle)
                if pos >= 0:
                    found.append((rel, lineno, _grep_preview(line, pos)))
                    if len(found) >= limit:
                        truncated = True
                        break
            if truncated:
                break
        if truncated:
            break
    if not found:
        return _ok("No matches found", matches=0, files=0, truncated=False)
    rows = [f"Found {len(found)} match{'es' if len(found) != 1 else ''}" + (" (truncated)" if truncated else "")]
    current = None
    for rel, lineno, preview in found:
        if rel != current:
            if current is not None:
                rows.append("")
            rows.append(f"{rel}:")
            current = rel
        rows.append(f"  Line {lineno}: {preview}")
    if truncated:
        rows.append("")
        rows.append("(Results are truncated: showing first results only. Consider using a more specific path or pattern.)")
    limited = limit_output("\n".join(rows), spill_dir=ctx.spill_dir, label="grep")
    return _ok(
        limited.text,
        matches=len(found),
        files=len({rel for rel, _, _ in found}),
        truncated=truncated or limited.truncated,
    )


def _glob_match(rel: str, pattern: str) -> bool:
    pat = pattern[2:] if pattern.startswith("./") else pattern
    if "/" not in pat:
        return fnmatch.fnmatchcase(Path(rel).name, pat)
    try:
        if PurePosixPath(rel).match(pat):
            return True
    except ValueError:
        return False
    return fnmatch.fnmatchcase(rel, pat)


def glob_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        return _err("glob requires a non-empty `pattern` string (e.g. **/*.py)")
    pattern = pattern.strip()
    limit = max(1, min(SEARCH_LIMIT_MAX, _int_arg(args.get("limit"), SEARCH_LIMIT_DEFAULT)))
    raw_path = str(args.get("path") or "")
    roots, root_err = _search_roots(ctx, raw_path)
    if root_err:
        return _err(root_err)
    allow_hidden = pattern.startswith(".") or "/." in pattern
    found: list[str] = []
    truncated = False
    for _root in roots:
        for _path, rel in _iter_files(_root, ctx):
            if not allow_hidden and any(part.startswith(".") for part in PurePosixPath(rel).parts):
                continue
            if _glob_match(rel, pattern):
                found.append(rel)
                if len(found) >= limit:
                    truncated = True
                    break
        if truncated:
            break
    if not found:
        return _ok("No files found", files=0, truncated=False)
    found.sort()
    rows = list(found)
    if truncated:
        rows.append("(Results are truncated: showing first files only. Use a more specific pattern or limit.)")
    limited = limit_output("\n".join(rows), spill_dir=ctx.spill_dir, label="glob")
    return _ok(limited.text, files=len(found), truncated=truncated or limited.truncated)


# ---------------------------------------------------------------------------
# dispatcher
# ---------------------------------------------------------------------------

async def execute_builtin(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a non-interactive built-in tool and return {ok, content, meta}."""
    args = args if isinstance(args, dict) else {}
    started = time.time()
    if name == "shell":
        return await run_shell(ctx, args)
    if name == "process_manage":
        return await run_process_manage(ctx, args)
    if name == "read_file":
        return read_file_sync(ctx, args)
    if name == "write_file":
        return write_file_sync(ctx, args)
    if name == "edit_file":
        return edit_file_sync(ctx, args)
    if name == "grep":
        return await asyncio.to_thread(grep_sync, ctx, args)
    if name == "glob":
        return await asyncio.to_thread(glob_sync, ctx, args)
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
