"""Interactive terminal sessions for the task window (PTY on POSIX, pipe shell on Windows).

The terminal opens in the task's main workspace directory and is served over an authenticated
WebSocket: the client sends JSON ``{"type": "input", "data": "..."}`` / ``{"type": "resize",
"cols": N, "rows": N}`` and receives ``{"type": "ready", ...}``, ``{"type": "output", "data":
"..."}`` and ``{"type": "exit", "code": N}`` frames.
"""

from __future__ import annotations

import asyncio
import codecs
import json
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from ..util import clean_child_env

try:  # POSIX only
    import fcntl
    import pty
    import struct
    import termios

    _HAS_PTY = True
except ImportError:  # pragma: no cover - Windows
    fcntl = pty = struct = termios = None  # type: ignore[assignment]
    _HAS_PTY = False

MAX_OUTPUT_FRAME = 128 * 1024
MAX_INPUT_FRAME = 64 * 1024
MAX_INPUT_CHARS = 32 * 1024


class TerminalSession:
    """One shell process attached to a PTY (POSIX) or pipes (Windows)."""

    def __init__(self, cwd: Path, *, cols: int = 100, rows: int = 30):
        self.cwd = Path(cwd)
        self.cols = max(20, min(400, int(cols or 100)))
        self.rows = max(5, min(200, int(rows or 30)))
        self.proc: subprocess.Popen[bytes] | None = None
        self.master_fd: int | None = None
        self.shell_name = ""
        self._queue: asyncio.Queue[bytes | None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed = False
        self._posix = _HAS_PTY
        self._reader_thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.cwd.is_dir():
            raise ValueError(f"working directory does not exist: {self.cwd}")
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        env = clean_child_env()
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env.pop("NO_COLOR", None)
        # Keep the interactive shell's full readline/PTY behaviour (tab completion, colours,
        # Ctrl+C, history) instead of a pageable-less "dumb" terminal.

        if self._posix:
            shell = str(env.get("SHELL") or "")
            candidates = [shell, "/bin/bash", "/bin/sh", shutil.which("bash") or "", shutil.which("sh") or ""]
            shell_path = next((c for c in candidates if c and Path(c).is_file()), "")
            if not shell_path:
                raise RuntimeError("no POSIX shell found")
            self.shell_name = Path(shell_path).name
            master, slave = pty.openpty()
            self._set_winsize(master, self.cols, self.rows)

            def _child_setup() -> None:
                try:
                    os.setsid()
                except OSError:
                    pass
                try:
                    fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # type: ignore[union-attr]
                except OSError:
                    pass

            try:
                self.proc = subprocess.Popen(
                    [shell_path, "-i"],
                    stdin=slave, stdout=slave, stderr=slave,
                    cwd=str(self.cwd), env=env, preexec_fn=_child_setup, close_fds=True,
                )
            finally:
                os.close(slave)
            self.master_fd = master
            os.set_blocking(master, False)
            self._loop.add_reader(master, self._on_readable)
        else:  # pragma: no cover - Windows fallback
            shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe") or env.get("COMSPEC") or "cmd.exe"
            self.shell_name = Path(shell).name
            if "cmd" in self.shell_name.lower():
                args = [shell, "/Q", "/K"]
            else:
                args = [shell, "-NoLogo", "-NoProfile", "-NoExit", "-Command", "-"]
            self.proc = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                cwd=str(self.cwd), env=env, bufsize=0,
            )

            def _pump_pipes() -> None:
                assert self.proc is not None and self.proc.stdout is not None and self._loop is not None
                try:
                    while True:
                        data = self.proc.stdout.read(4096)
                        if not data:
                            break
                        self._loop.call_soon_threadsafe(self._queue.put_nowait, data)  # type: ignore[union-attr]
                except (OSError, ValueError):
                    pass
                finally:
                    try:
                        self._loop.call_soon_threadsafe(self._queue.put_nowait, None)  # type: ignore[union-attr]
                    except RuntimeError:
                        pass

            self._reader_thread = threading.Thread(target=_pump_pipes, name="salfa-terminal-reader", daemon=True)
            self._reader_thread.start()

    def _on_readable(self) -> None:  # pragma: no cover - exercised via live shell tests
        if self.master_fd is None or self._queue is None:
            return
        try:
            data = os.read(self.master_fd, MAX_OUTPUT_FRAME)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data:
            self._queue.put_nowait(data)
            return
        try:
            assert self._loop is not None
            self._loop.remove_reader(self.master_fd)
        except (RuntimeError, ValueError):
            pass
        self._queue.put_nowait(None)

    @staticmethod
    def _set_winsize(fd: int, cols: int, rows: int) -> None:
        if not _HAS_PTY:
            return
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))  # type: ignore[union-attr]
        except OSError:
            pass

    async def read(self) -> bytes | None:
        if self._queue is None:
            return None
        return await self._queue.get()

    def write(self, data: str) -> None:
        if self._closed or self.proc is None:
            return
        raw = data.encode("utf-8", "replace")
        try:
            if self._posix and self.master_fd is not None:
                os.write(self.master_fd, raw)
            elif self.proc.stdin is not None:
                self.proc.stdin.write(raw)
                self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def resize(self, cols: int, rows: int) -> None:
        try:
            self.cols = max(20, min(400, int(cols)))
            self.rows = max(5, min(200, int(rows)))
        except (TypeError, ValueError):
            return
        if self._posix and self.master_fd is not None:
            self._set_winsize(self.master_fd, self.cols, self.rows)

    def exit_code(self) -> int | None:
        if self.proc is None:
            return None
        try:
            return self.proc.poll()
        except OSError:
            return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._posix:
            if self.master_fd is not None and self._loop is not None:
                try:
                    self._loop.remove_reader(self.master_fd)
                except (RuntimeError, ValueError):
                    pass
            if self.proc is not None and self.proc.poll() is None:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    try:
                        self.proc.terminate()
                    except OSError:
                        pass
            if self.master_fd is not None:
                try:
                    os.close(self.master_fd)
                except OSError:
                    pass
                self.master_fd = None
        else:  # pragma: no cover - Windows
            if self.proc is not None and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except OSError:
                    pass
        if self.proc is not None:
            try:
                self.proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except OSError:
                    pass
        self.proc = None


async def _pump_output(websocket: WebSocket, session: TerminalSession) -> None:
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while True:
            data = await session.read()
            if data is None:
                break
            text = decoder.decode(data)
            if not text:
                continue
            try:
                await websocket.send_json({"type": "output", "data": text})
            except Exception:  # noqa: BLE001
                break
    finally:
        try:
            await websocket.send_json({"type": "exit", "code": session.exit_code()})
        except Exception:  # noqa: BLE001
            pass
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass


async def serve_terminal(websocket: WebSocket, task: dict[str, Any]) -> None:
    """Run one interactive terminal WebSocket session for a regular task (already accepted)."""
    cwd = Path(str(task.get("workdir") or ""))
    if not cwd.is_dir():
        try:
            await websocket.send_json({"type": "error", "message": "task working directory does not exist"})
            await websocket.close(code=4404)
        except Exception:  # noqa: BLE001
            pass
        return
    session = TerminalSession(cwd)
    try:
        session.start()
    except Exception as exc:  # noqa: BLE001
        try:
            await websocket.send_json({"type": "error", "message": f"could not start terminal: {exc}"})
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
        return
    try:
        await websocket.send_json({"type": "ready", "cwd": str(cwd), "shell": session.shell_name})
        pump = asyncio.create_task(_pump_output(websocket, session))
        try:
            while True:
                raw = await websocket.receive_text()
                if len(raw) > MAX_INPUT_FRAME:
                    try:
                        await websocket.close(code=1009)
                    except Exception:  # noqa: BLE001
                        pass
                    break
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "input":
                    data = str(msg.get("data") or "")
                    session.write(data[:MAX_INPUT_CHARS])
                elif kind == "resize":
                    try:
                        cols = int(msg.get("cols") or session.cols)
                        rows = int(msg.get("rows") or session.rows)
                    except (TypeError, ValueError):
                        continue
                    session.resize(cols, rows)
                elif kind == "close":
                    break
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            pump.cancel()
    finally:
        session.close()
