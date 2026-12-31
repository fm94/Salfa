"""Backend support for UI conveniences: folder creation, raw image previews, terminal sessions."""

from __future__ import annotations

import asyncio
import base64
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import mock_runtime
from salfa.server.app import create_app
from salfa.server.terminal import TerminalSession

TOKEN = "test-token"
H = {"x-salfa-token": TOKEN}

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
)


def make_client(rt) -> httpx.AsyncClient:
    app = create_app(rt, dist_dir=None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_fs_mkdir_creates_folder(home: Path, repo: Path):
    rt = mock_runtime(home)
    parent = repo / "projects"
    parent.mkdir()
    async with make_client(rt) as c:
        r = await c.post("/api/fs/mkdir", headers=H, json={"parent": str(parent), "name": "new-project"})
        assert r.status_code == 200, r.text
        body = r.json()
        created = parent / "new-project"
        assert body["path"] == str(created.resolve()) and body["name"] == "new-project"
        assert created.is_dir()
        # the browser lists the freshly created folder
        r = await c.get("/api/fs/browse", headers=H, params={"path": str(parent)})
        assert "new-project" in [d["name"] for d in r.json()["dirs"]]

        # existing folder refused
        r = await c.post("/api/fs/mkdir", headers=H, json={"parent": str(parent), "name": "new-project"})
        assert r.status_code == 400 and "already exists" in r.json()["detail"]
        # path separators / dot names / empty names refused
        for bad in ["", "  ", ".", "..", "a/b", "a\\b"]:
            r = await c.post("/api/fs/mkdir", headers=H, json={"parent": str(parent), "name": bad})
            assert r.status_code == 400, bad
        # missing parent refused
        r = await c.post("/api/fs/mkdir", headers=H, json={"parent": str(repo / "nope"), "name": "x"})
        assert r.status_code == 400
        # auth required
        assert (await c.post("/api/fs/mkdir", json={"parent": str(parent), "name": "y"})).status_code == 401


async def test_file_raw_image_preview_and_mime(home: Path, repo: Path):
    rt = mock_runtime(home)
    (repo / "pixel.png").write_bytes(PNG_1X1)
    async with make_client(rt) as c:
        tid = (await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})).json()["task"]["id"]
        # metadata reports binary + image mime (Files tab chooses the preview from this)
        r = await c.get(f"/api/tasks/{tid}/file", headers=H, params={"path": "pixel.png"})
        assert r.status_code == 200, r.text
        meta = r.json()
        assert meta["binary"] is True and meta["mime"] == "image/png" and meta["content"] == ""
        # raw bytes served with image content type, inline and uncached
        r = await c.get(f"/api/tasks/{tid}/file-raw", headers=H, params={"path": "pixel.png"})
        assert r.status_code == 200 and r.content == PNG_1X1
        assert r.headers["content-type"].startswith("image/png")
        assert "inline" in r.headers.get("content-disposition", "")
        assert "no-store" in r.headers.get("cache-control", "")
        # raw endpoint stays inside the workspace and requires auth
        assert (await c.get(f"/api/tasks/{tid}/file-raw", headers=H, params={"path": "../etc/passwd"})).status_code == 400
        assert (await c.get(f"/api/tasks/{tid}/file-raw", headers=H, params={"path": "missing.png"})).status_code == 400
        assert (await c.get(f"/api/tasks/{tid}/file-raw", params={"path": "pixel.png"})).status_code == 401
        # active workspace files are opaque downloads, never inline same-origin HTML
        (repo / "evil.html").write_text("<html><script>alert(1)</script></html>", encoding="utf-8")
        r = await c.get(f"/api/tasks/{tid}/file-raw", headers=H, params={"path": "evil.html"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("application/octet-stream")
        assert "attachment" in r.headers.get("content-disposition", "")
        assert "default-src 'none'" in r.headers.get("content-security-policy", "")


async def test_windows_terminal_uses_conpty_pty(monkeypatch):
    import types

    calls: dict[str, object] = {}

    class FakePty:
        def __init__(self) -> None:
            self.alive = True
            self.writes: list[str] = []
            self.sizes: list[tuple[int, int]] = []

        def isalive(self) -> bool:
            return self.alive

        def read(self, size: int) -> str:
            if not getattr(self, "_sent", False):
                self._sent = True
                return "PS C:\\> "
            raise EOFError

        def write(self, data: str) -> None:
            self.writes.append(data)

        def setwinsize(self, rows: int, cols: int) -> None:
            self.sizes.append((rows, cols))

        def terminate(self, force: bool = False) -> None:
            calls["force"] = force
            self.alive = False

        exitstatus = 0

    fake = FakePty()

    def spawn(argv, **kwargs):
        calls["argv"] = argv
        calls["cwd"] = kwargs.get("cwd")
        calls["dimensions"] = kwargs.get("dimensions")
        return fake

    fake_mod = types.ModuleType("winpty")
    fake_mod.PtyProcess = types.SimpleNamespace(spawn=spawn)
    monkeypatch.setitem(sys.modules, "winpty", fake_mod)
    monkeypatch.setattr("salfa.server.terminal._HAS_PTY", False)
    monkeypatch.setattr("salfa.server.terminal.shutil.which", lambda name: "C:\\Windows\\System32\\powershell.exe" if name == "powershell.exe" else None)

    session = TerminalSession(Path.cwd())
    session.start()
    try:
        assert session.shell_name.lower().endswith("powershell.exe")
        argv = calls["argv"]
        assert isinstance(argv, list) and argv[0].endswith("powershell.exe")
        assert "-NoLogo" in argv and "-NoProfile" in argv and "-Command" not in argv
        assert calls["cwd"] == str(Path.cwd())
        session.write("echo hi\r")
        session.resize(100, 30)
        assert fake.writes == ["echo hi\r"]
        assert fake.sizes == [(30, 100)]
        assert session.exit_code() is None
    finally:
        session.close()
    assert calls["force"] is True


@pytest.mark.skipif(sys.platform.startswith("win"), reason="PTY terminal test runs on POSIX only")
async def test_terminal_session_runs_in_task_directory(repo: Path):
    session = TerminalSession(repo)
    session.start()
    try:
        session.resize(120, 40)
        session.write("test -f README.md && echo TERMINAL_README_OK\r")
        text = ""
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and "TERMINAL_README_OK" not in text:
            try:
                chunk = await asyncio.wait_for(session.read(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if chunk is None:
                break
            text += chunk.decode("utf-8", "replace")
        assert "TERMINAL_README_OK" in text, text
        session.write("echo TERMINAL_ECHO_42\r")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and "TERMINAL_ECHO_42" not in text:
            try:
                chunk = await asyncio.wait_for(session.read(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if chunk is None:
                break
            text += chunk.decode("utf-8", "replace")
        assert "TERMINAL_ECHO_42" in text, text
        # interactive terminal: full xterm terminfo + colour, so readline/tab completion work
        session.write("printf 'TERMVAL:%s\\n' \"$TERM\"\r")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and "TERMVAL:xterm-256color" not in text:
            try:
                chunk = await asyncio.wait_for(session.read(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if chunk is None:
                break
            text += chunk.decode("utf-8", "replace")
        assert "TERMVAL:xterm-256color" in text, text
        assert session.exit_code() is None
    finally:
        session.close()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="PTY terminal test runs on POSIX only")
def test_terminal_websocket_auth_and_echo(home: Path, repo: Path):
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    rt = mock_runtime(home, update={"enabled": False, "auto_check": False})
    task = rt.create_task(workdir=str(repo), title="Terminal E2E")
    app = create_app(rt, dist_dir=None)
    with TestClient(app) as tc:
        # wrong token is rejected before the shell starts
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect(f"/api/tasks/{task['id']}/terminal/ws", subprotocols=["salfa", "wrong"]) as ws:
                ws.receive_json()
        # non-task conversations have no terminal
        with pytest.raises(WebSocketDisconnect):
            with tc.websocket_connect("/api/tasks/nope/terminal/ws", subprotocols=["salfa", TOKEN]) as ws:
                ws.receive_json()
        with tc.websocket_connect(f"/api/tasks/{task['id']}/terminal/ws", subprotocols=["salfa", TOKEN]) as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready" and Path(ready["cwd"]) == repo.resolve() and ready["shell"]
            # malformed resize frames are ignored without killing the session
            ws.send_json({"type": "resize", "cols": "nope", "rows": []})
            ws.send_json({"type": "input", "data": "echo WS_TERMINAL_OK\r"})
            text = ""
            for _ in range(80):
                msg = ws.receive_json()
                if msg.get("type") == "output":
                    text += str(msg.get("data") or "")
                if "WS_TERMINAL_OK" in text:
                    break
            assert "WS_TERMINAL_OK" in text, text
        # closing the socket terminates the shell session cleanly (server keeps running)
        async def _still_ok() -> bool:
            async with make_client(rt) as c:
                r = await c.get("/api/health")
                return r.status_code == 200

        assert asyncio.run(_still_ok())


async def test_file_rename_duplicate_delete_and_guards(home: Path, repo: Path):
    rt = mock_runtime(home)
    nested = repo / "sub"
    nested.mkdir()
    (nested / "notes.txt").write_text("alpha\n", encoding="utf-8")
    (nested / "other.txt").write_text("beta\n", encoding="utf-8")
    async with make_client(rt) as c:
        tid = (await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})).json()["task"]["id"]
        base = f"/api/tasks/{tid}/file"

        # rename keeps the folder and moves the content
        r = await c.post(f"{base}/rename", headers=H, json={"path": "sub/notes.txt", "name": "renamed.txt"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["path"] == "sub/renamed.txt" and body["old_path"] == "sub/notes.txt"
        assert not (nested / "notes.txt").exists()
        assert (nested / "renamed.txt").read_text(encoding="utf-8") == "alpha\n"

        # invalid names, clashes, escapes and missing files are refused
        for bad in ["", " ", ".", "..", "a/b", "a\\b"]:
            r = await c.post(f"{base}/rename", headers=H, json={"path": "sub/renamed.txt", "name": bad})
            assert r.status_code == 400, bad
        r = await c.post(f"{base}/rename", headers=H, json={"path": "sub/renamed.txt", "name": "other.txt"})
        assert r.status_code == 400 and "already exists" in r.json()["detail"]
        r = await c.post(f"{base}/rename", headers=H, json={"path": "../escape.txt", "name": "x.txt"})
        assert r.status_code == 400
        r = await c.post(f"{base}/rename", headers=H, json={"path": "sub/missing.txt", "name": "x.txt"})
        assert r.status_code == 400

        # duplicate creates unique sibling copies with the same bytes
        r = await c.post(f"{base}/duplicate", headers=H, json={"path": "sub/renamed.txt"})
        assert r.status_code == 200, r.text
        assert r.json()["path"] == "sub/renamed copy.txt"
        assert (nested / "renamed copy.txt").read_text(encoding="utf-8") == "alpha\n"
        r = await c.post(f"{base}/duplicate", headers=H, json={"path": "sub/renamed.txt"})
        assert r.json()["path"] == "sub/renamed copy 2.txt"
        assert (nested / "renamed copy 2.txt").is_file()

        # delete removes only the file (never a folder), and auth is enforced
        r = await c.delete(base, headers=H, params={"path": "sub/renamed copy.txt"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert not (nested / "renamed copy.txt").exists()
        r = await c.delete(base, headers=H, params={"path": "sub"})
        assert r.status_code == 400 and "file not found" in r.json()["detail"]
        r = await c.delete(base, headers=H, params={"path": "../escape.txt"})
        assert r.status_code == 400
        assert (await c.delete(base, params={"path": "sub/renamed.txt"})).status_code == 401
