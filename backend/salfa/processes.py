"""Background shell processes: spawn, track, poll, wait for output and terminate.

A background process is a child started in its own session/process group with stdio merged
into a log file under ``<salfa-home>/cache/processes/<task-id>/``. The model returns from the
shell call immediately and keeps working; ``process_manage`` (poll / log / wait / kill / list)
and the GUI read the same registry. Metadata lives in the ``processes`` table so a page reload
still shows running/historical jobs; processes still marked running from a previous server process
are marked ``lost`` on startup.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .db import Database
from .util import new_id

logger = logging.getLogger(__name__)

# Keep individual output reads bounded; the tool layer applies its own head+tail cap on top.
MAX_READ_BYTES = 2 * 1024 * 1024


def public_process(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Client/tool-facing process representation (no internal log paths)."""
    if not row:
        return row
    return {
        "id": row.get("id"),
        "task_id": row.get("task_id"),
        "command": row.get("command") or "",
        "workdir": row.get("workdir") or "",
        "status": row.get("status") or "running",
        "exit_code": row.get("exit_code"),
        "pid": row.get("pid"),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
    }


@dataclass
class _Session:
    id: str
    task_id: str
    command: str
    workdir: str
    proc: asyncio.subprocess.Process
    log_path: Path
    pid: int | None
    started_at: float
    log_file: Any = None
    reader: asyncio.Task | None = None
    monitor: asyncio.Task | None = None
    adopted_readers: list[asyncio.Task] = field(default_factory=list)
    adopted_streams: list[Any] = field(default_factory=list)
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    status: str = "running"
    exit_code: int | None = None
    ended_at: float | None = None
    kill_requested: bool = False
    cursor: int = 0  # byte offset of output already returned by poll/wait
    suppress_notification: bool = False


class ProcessRegistry:
    """Owns background process sessions for one Salfa runtime."""

    def __init__(
        self,
        home: Path,
        db: Database,
        emit: Callable[..., None],
        *,
        on_finish: Callable[[str, dict[str, Any], str], None] | None = None,
        on_awaited: Callable[[str, str], None] | None = None,
    ):
        self.home = Path(home)
        self.db = db
        self._emit = emit
        self._on_finish = on_finish
        self._on_awaited = on_awaited
        self._sessions: dict[str, _Session] = {}

    # --- paths / db helpers ------------------------------------------------
    def _context_dir(self, task_id: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in (task_id or "quick"))[:64] or "quick"
        return self.home / "cache" / "processes" / safe

    def _row(self, process_id: str) -> dict[str, Any] | None:
        return self.db.get_process(process_id)

    def _check_task(self, row: dict[str, Any] | None, task_id: str | None) -> bool:
        if row is None:
            return False
        if task_id is not None and str(row.get("task_id") or "") != str(task_id or ""):
            return False
        return True

    def _emit_update(self, task_id: str, row: dict[str, Any] | None) -> None:
        proc = public_process(row)
        if proc is None:
            return
        try:
            self._emit(task_id, "process.updated", {"process": proc}, persist=False)
        except Exception:  # noqa: BLE001 - an event listener failure must not break a process
            pass

    # --- lifecycle ---------------------------------------------------------
    def recover_stale(self) -> None:
        """Processes can't survive a Salfa server restart; mark stale rows lost."""
        self.db.fail_stale_processes(time.time())

    async def spawn(
        self,
        *,
        task_id: str,
        command: str,
        argv: list[str],
        env: dict[str, str],
        cwd: Path,
        workdir: str | None = None,
    ) -> dict[str, Any]:
        """Start argv in the background and return its public process row."""
        proc_id = new_id("proc", 6)
        started = time.time()
        log_dir = self._context_dir(task_id)
        log_path = log_dir / f"{proc_id}.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"could not create process log directory: {exc}"}
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=(sys.platform != "win32"),
            )
        except OSError as exc:
            return {"ok": False, "error": f"could not start background process: {exc}"}
        try:
            log_file = open(log_path, "ab", buffering=0)
        except OSError as exc:
            try:
                proc.kill()
            except (ProcessLookupError, PermissionError, OSError):
                pass
            return {"ok": False, "error": f"could not open process log: {exc}"}
        row = self.db.add_process(
            id=proc_id,
            task_id=task_id,
            command=command,
            workdir=workdir or str(cwd),
            pid=proc.pid,
            started_at=started,
            log_path=str(log_path),
        )
        sess = _Session(
            id=proc_id,
            task_id=task_id,
            command=command,
            workdir=str(row.get("workdir") or cwd),
            proc=proc,
            log_path=log_path,
            pid=proc.pid,
            started_at=started,
            log_file=log_file,
        )
        self._sessions[proc_id] = sess
        sess.reader = asyncio.create_task(self._reader(sess), name=f"salfa-proc-read-{proc_id}")
        sess.monitor = asyncio.create_task(self._monitor(sess), name=f"salfa-proc-mon-{proc_id}")
        self._emit_update(task_id, row)
        return {"ok": True, "process": public_process(row)}

    async def _reader(self, sess: _Session) -> None:
        stream = sess.proc.stdout
        if stream is None:
            return
        try:
            while True:
                chunk = await stream.read(65536)
                if not chunk:
                    break
                try:
                    sess.log_file.write(chunk)
                except (OSError, ValueError):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - pipe closed / reader detached
            pass

    async def _monitor(self, sess: _Session) -> None:
        exit_code: int | None = None
        try:
            exit_code = await sess.proc.wait()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            exit_code = None
        await self._finalize(sess, exit_code)

    async def _finalize(self, sess: _Session, exit_code: int | None) -> None:
        """Drain readers briefly, close logs, persist final status and notify."""
        # Give pipes a brief chance to drain; a daemonized child may keep them open forever.
        if sess.reader is not None:
            try:
                await asyncio.wait_for(sess.reader, timeout=0.25)
            except (asyncio.TimeoutError, TimeoutError):
                sess.reader.cancel()
                await asyncio.gather(sess.reader, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                pass
        if sess.adopted_readers:
            try:
                await asyncio.wait_for(asyncio.gather(*sess.adopted_readers, return_exceptions=True), timeout=0.25)
            except (asyncio.TimeoutError, TimeoutError):
                for task in sess.adopted_readers:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*sess.adopted_readers, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                pass
        streams = [sess.proc.stdout, *sess.adopted_streams]
        for stream in streams:
            try:
                if stream is not None:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            sess.log_file.close()
        except Exception:  # noqa: BLE001
            pass
        ended = time.time()
        status = "killed" if sess.kill_requested else ("exited" if exit_code is not None else "failed")
        sess.exit_code = exit_code
        sess.ended_at = ended
        sess.status = status
        row = self.db.update_process(sess.id, status=status, exit_code=exit_code, ended_at=ended)
        sess.done_event.set()
        if row:
            self._emit_update(sess.task_id, row)
            self._notify_finished(sess, row)

    def _notify_finished(self, sess: _Session, row: dict[str, Any]) -> None:
        if sess.suppress_notification or sess.kill_requested or self._on_finish is None:
            return
        if not sess.task_id:
            return
        output, _truncated = self._read_log(sess.log_path)
        try:
            self._on_finish(sess.task_id, public_process(row) or {}, output)
        except Exception:  # noqa: BLE001 - a notification failure must not break process completion
            logger.exception("background process completion callback failed")

    async def adopt(
        self,
        *,
        proc: asyncio.subprocess.Process,
        task_id: str,
        command: str,
        workdir: str,
        started_at: float,
        initial_output: bytes,
        callbacks: list[Callable[[bytes], None]],
        readers: list[asyncio.Task],
        streams: list[Any],
    ) -> dict[str, Any]:
        """Promote an already running foreground process to a tracked background job.

        ``callbacks`` receives one append hook that writes subsequent chunks from the
        foreground drain tasks into the background log; adding it is synchronous, before
        any caller await, so no output can slip between the snapshot and the hand-over.
        """
        proc_id = new_id("proc", 6)
        log_dir = self._context_dir(task_id)
        log_path = log_dir / f"{proc_id}.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            with open(log_path, "wb", buffering=0) as fh:
                fh.write(initial_output)
            log_file = open(log_path, "ab", buffering=0)
        except OSError as exc:
            return {"ok": False, "error": f"could not open background process log: {exc}"}
        row = self.db.add_process(
            id=proc_id,
            task_id=task_id,
            command=command,
            workdir=workdir,
            pid=proc.pid,
            started_at=started_at,
            log_path=str(log_path),
        )
        sess = _Session(
            id=proc_id,
            task_id=task_id,
            command=command,
            workdir=workdir,
            proc=proc,
            log_path=log_path,
            pid=proc.pid,
            started_at=started_at,
            log_file=log_file,
        )
        sess.adopted_readers = list(readers)
        sess.adopted_streams = list(streams)
        self._sessions[proc_id] = sess

        def _append(chunk: bytes) -> None:
            try:
                log_file.write(chunk)
            except (OSError, ValueError):
                pass

        callbacks.append(_append)
        sess.monitor = asyncio.create_task(self._monitor(sess), name=f"salfa-proc-mon-{proc_id}")
        self._emit_update(task_id, row)
        return {"ok": True, "process": public_process(row)}

    def _mark_aware(self, sess: _Session | None, row: dict[str, Any] | None, process_id: str) -> None:
        """The model already saw this process finish: suppress/remove its completion notice."""
        if sess is not None:
            sess.suppress_notification = True
        if self._on_awaited is None:
            return
        task_id = str((sess.task_id if sess is not None else (row or {}).get("task_id")) or "")
        try:
            self._on_awaited(task_id, process_id)
        except Exception:  # noqa: BLE001
            logger.exception("background process aware callback failed")

    # --- output helpers ----------------------------------------------------
    def _read_delta(self, sess: _Session, max_bytes: int = MAX_READ_BYTES) -> tuple[str, bool]:
        """Return new output since the last poll/wait and advance the session cursor."""
        try:
            size = sess.log_path.stat().st_size
        except OSError:
            return "", False
        cursor = min(max(sess.cursor, 0), size)
        if size <= cursor:
            sess.cursor = size
            return "", False
        truncated = False
        start = cursor
        if size - start > max_bytes:
            start = size - max_bytes
            truncated = True
        try:
            with open(sess.log_path, "rb") as fh:
                fh.seek(start)
                data = fh.read(size - start)
        except OSError:
            return "", False
        sess.cursor = size
        return data.decode("utf-8", errors="replace"), truncated

    def _read_log(self, log_path: str | Path, max_bytes: int = MAX_READ_BYTES) -> tuple[str, bool]:
        path = Path(log_path)
        try:
            size = path.stat().st_size
            start = max(0, size - max_bytes)
            with open(path, "rb") as fh:
                if start:
                    fh.seek(start)
                data = fh.read()
        except OSError:
            return "", False
        return data.decode("utf-8", errors="replace"), start > 0

    # --- process_manage actions -------------------------------------------
    def list_task(self, task_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in self.db.list_processes(task_id or ""):
            out.append(public_process(row) or {})
        return out

    def poll(self, process_id: str, *, task_id: str | None = None) -> dict[str, Any]:
        sess = self._sessions.get(process_id)
        if sess is not None:
            if not self._check_task(self.db.get_process(process_id), task_id):
                return {"ok": False, "error": f"process not found: {process_id}"}
            output, truncated = self._read_delta(sess)
            row = self.db.get_process(process_id) or self._session_row(sess)
            if sess.status != "running":
                self._mark_aware(sess, row, process_id)
            return {
                "ok": True,
                "process": public_process(row),
                "status": sess.status,
                "exit_code": sess.exit_code,
                "output": output,
                "truncated": truncated,
            }
        row = self._row(process_id)
        if not self._check_task(row, task_id):
            return {"ok": False, "error": f"process not found: {process_id}"}
        output, truncated = self._read_log(row.get("log_path") or "")
        status = str(row.get("status") or "exited")
        if status != "running":
            self._mark_aware(None, row, process_id)
        return {
            "ok": True,
            "process": public_process(row),
            "status": status,
            "exit_code": row.get("exit_code"),
            "output": output,
            "truncated": truncated,
        }

    def log(self, process_id: str, *, task_id: str | None = None) -> dict[str, Any]:
        sess = self._sessions.get(process_id)
        if sess is not None:
            if not self._check_task(self.db.get_process(process_id), task_id):
                return {"ok": False, "error": f"process not found: {process_id}"}
            row = self.db.get_process(process_id) or self._session_row(sess)
            output, truncated = self._read_log(sess.log_path)
            if sess.status != "running":
                self._mark_aware(sess, row, process_id)
            return {
                "ok": True,
                "process": public_process(row),
                "status": sess.status,
                "exit_code": sess.exit_code,
                "output": output,
                "truncated": truncated,
            }
        row = self._row(process_id)
        if not self._check_task(row, task_id):
            return {"ok": False, "error": f"process not found: {process_id}"}
        output, truncated = self._read_log(row.get("log_path") or "")
        status = str(row.get("status") or "exited")
        if status != "running":
            self._mark_aware(None, row, process_id)
        return {
            "ok": True,
            "process": public_process(row),
            "status": status,
            "exit_code": row.get("exit_code"),
            "output": output,
            "truncated": truncated,
        }

    async def wait(
        self, process_id: str, *, task_id: str | None = None, timeout_s: float = 30.0
    ) -> dict[str, Any]:
        sess = self._sessions.get(process_id)
        if sess is None:
            row = self._row(process_id)
            if not self._check_task(row, task_id):
                return {"ok": False, "error": f"process not found: {process_id}"}
            output, truncated = self._read_log(row.get("log_path") or "")
            status = str(row.get("status") or "exited")
            if status != "running":
                self._mark_aware(None, row, process_id)
            return {
                "ok": True,
                "process": public_process(row),
                "status": status,
                "exit_code": row.get("exit_code"),
                "timed_out": False,
                "output": output,
                "truncated": truncated,
            }
        if not self._check_task(self.db.get_process(process_id), task_id):
            return {"ok": False, "error": f"process not found: {process_id}"}
        timed_out = False
        if not sess.done_event.is_set():
            try:
                await asyncio.wait_for(sess.done_event.wait(), timeout=max(0.0, timeout_s))
            except (asyncio.TimeoutError, TimeoutError):
                timed_out = True
        output, truncated = self._read_delta(sess)
        row = self.db.get_process(process_id) or self._session_row(sess)
        if not timed_out and sess.status != "running":
            self._mark_aware(sess, row, process_id)
        return {
            "ok": True,
            "process": public_process(row),
            "status": sess.status,
            "exit_code": sess.exit_code,
            "timed_out": timed_out,
            "output": output,
            "truncated": truncated,
        }

    async def kill(self, process_id: str, *, task_id: str | None = None) -> dict[str, Any]:
        sess = self._sessions.get(process_id)
        if sess is None:
            row = self._row(process_id)
            if not self._check_task(row, task_id):
                return {"ok": False, "error": f"process not found: {process_id}"}
            self._mark_aware(None, row, process_id)
            return {"ok": True, "process": public_process(row), "already_finished": True}
        if not self._check_task(self.db.get_process(process_id), task_id):
            return {"ok": False, "error": f"process not found: {process_id}"}
        if sess.done_event.is_set():
            row = self.db.get_process(process_id) or self._session_row(sess)
            self._mark_aware(sess, row, process_id)
            return {"ok": True, "process": public_process(row), "already_finished": True}
        self._mark_aware(sess, self.db.get_process(process_id), process_id)
        sess.kill_requested = True
        self._signal_group(sess, signal.SIGTERM)
        try:
            await asyncio.wait_for(sess.done_event.wait(), timeout=3.0)
        except (asyncio.TimeoutError, TimeoutError):
            self._signal_group(sess, signal.SIGKILL)
            try:
                await asyncio.wait_for(sess.done_event.wait(), timeout=3.0)
            except (asyncio.TimeoutError, TimeoutError):
                pass
        row = self.db.get_process(process_id) or self._session_row(sess)
        return {"ok": True, "process": public_process(row)}

    def _signal_group(self, sess: _Session, sig: int) -> None:
        try:
            if sys.platform != "win32" and sess.proc.pid is not None:
                try:
                    os.killpg(os.getpgid(sess.proc.pid), sig)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            if sig == signal.SIGKILL:
                sess.proc.kill()
            else:
                sess.proc.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _session_row(self, sess: _Session) -> dict[str, Any]:
        return {
            "id": sess.id,
            "task_id": sess.task_id,
            "command": sess.command,
            "workdir": sess.workdir,
            "status": sess.status,
            "exit_code": sess.exit_code,
            "pid": sess.pid,
            "started_at": sess.started_at,
            "ended_at": sess.ended_at,
        }

    async def shutdown_task(self, task_id: str) -> None:
        rows = [r for r in self.db.list_processes(task_id or "") if r.get("status") == "running"]
        for row in rows:
            if row.get("id"):
                await self.kill(str(row["id"]), task_id=task_id)
        for sid in [s.id for s in self._sessions.values() if s.task_id == task_id]:
            self._sessions.pop(sid, None)
        shutil.rmtree(self._context_dir(task_id), ignore_errors=True)

    async def shutdown(self) -> None:
        for sid, sess in list(self._sessions.items()):
            if not sess.done_event.is_set():
                await self.kill(sid)
        for sess in list(self._sessions.values()):
            for task in (sess.reader, sess.monitor):
                if task is not None and not task.done():
                    task.cancel()
            try:
                sess.log_file.close()
            except Exception:  # noqa: BLE001
                pass
        self._sessions.clear()
