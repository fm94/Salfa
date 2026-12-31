"""Distribution behaviour: frozen (PyInstaller) binary shims, hidden web-worker command,
binary-install self-update message, and the web-worker JSON protocol."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import salfa.update as update_mod
import salfa.web_worker as web_worker
from salfa import cli


def test_cli_shim_points_to_the_binary_when_frozen(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    fake_exe = tmp_path / "opt" / "salfa"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("binary")
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    paths = SimpleNamespace(bin_dir=tmp_path / "home" / "bin")
    cli.ensure_cli_shim(paths)
    sh = (paths.bin_dir / "salfa").read_bytes()
    cmd = (paths.bin_dir / "salfa.cmd").read_bytes()
    expected = f'@"{fake_exe.resolve()}" %*'.encode()
    assert sh == f'#!/bin/sh\nexec "{fake_exe.resolve()}" "$@"\n'.encode()
    assert cmd == expected + b"\r\n"
    assert b"-m salfa" not in sh and b"-m salfa" not in cmd
    assert (paths.bin_dir / "salfa").stat().st_mode & 0o111


def test_cli_shim_uses_module_invocation_from_source(tmp_path: Path, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    paths = SimpleNamespace(bin_dir=tmp_path / "bin")
    cli.ensure_cli_shim(paths)
    assert (paths.bin_dir / "salfa").read_bytes() == b'#!/bin/sh\nexec "/usr/bin/python3" -m salfa "$@"\n'
    assert (paths.bin_dir / "salfa.cmd").read_bytes() == b'@"/usr/bin/python3" -m salfa %*\r\n'


def test_hidden_web_worker_subcommand_dispatches_and_is_undocumented(monkeypatch):
    called: dict[str, bool] = {}

    def fake_main() -> int:
        called["ok"] = True
        return 0

    monkeypatch.setattr(web_worker, "main", fake_main)
    assert cli.main(["web-worker"]) == 0
    assert called == {"ok": True}
    # internal plumbing: never advertised in `salfa --help`
    assert "web-worker" not in cli.build_parser().format_help()


def test_web_worker_protocol_over_stdin_stdout():
    # the disposable subprocess protocol: one JSON request in, one JSON envelope out
    proc = subprocess.run(
        [sys.executable, "-m", "salfa", "web-worker"],
        input=json.dumps({"query": ""}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    envelope = json.loads(proc.stdout.strip().splitlines()[-1])
    assert envelope["ok"] is False and "empty query" in envelope["error"]


def test_update_reports_binary_install_when_frozen(monkeypatch):
    # Frozen binary without a checkout: still connected to the GitHub repository (Releases).
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    update_mod._RELEASE_CACHE.clear()
    st = update_mod.check_status(None, fetch=False)
    assert st["available"] is True and st["mode"] == "binary"
    assert st["repository"] == "fm94/Salfa" and st["reason"] == "not_checked"
    assert st["version"] == cli.__version__ and st["can_update"] is False
    assert st["branch"] == "releases" and st["asset"]


def test_cli_restart_delay_waits_and_clears_env(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setenv("SALFA_RESTART_DELAY", "1.5")
    monkeypatch.setattr(cli.time, "sleep", lambda s: sleeps.append(s))
    waits: list[tuple[str, int]] = []
    monkeypatch.setattr(cli, "_wait_for_port_release", lambda host, port: waits.append((host, port)))
    monkeypatch.setenv("SALFA_RESTART_WAIT_HOST", "127.0.0.1")
    monkeypatch.setenv("SALFA_RESTART_WAIT_PORT", "8788")
    cli._apply_restart_delay()
    assert sleeps == [1.5] and waits == [("127.0.0.1", 8788)]
    assert "SALFA_RESTART_DELAY" not in os.environ
    assert "SALFA_RESTART_WAIT_HOST" not in os.environ and "SALFA_RESTART_WAIT_PORT" not in os.environ
    monkeypatch.setenv("SALFA_RESTART_DELAY", "bogus")
    cli._apply_restart_delay()  # never raises on a bad value
    assert len(sleeps) == 1 and len(waits) == 1


def test_cli_wait_for_port_release_polls_until_connection_refused(monkeypatch):
    calls: list[tuple[str, int]] = []
    sleeps: list[float] = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_connect(addr, timeout=None):
        calls.append(addr)
        if len(calls) < 3:
            return Conn()
        raise ConnectionRefusedError

    monkeypatch.setattr(cli.socket, "create_connection", fake_connect)
    monkeypatch.setattr(cli.time, "sleep", lambda s: sleeps.append(s))
    cli._wait_for_port_release("0.0.0.0", 8788)
    assert calls == [("127.0.0.1", 8788)] * 3 and len(sleeps) == 2
    # a closed port returns immediately (no sleeps)
    calls.clear()
    sleeps.clear()
    monkeypatch.setattr(cli.socket, "create_connection", lambda addr, timeout=None: (_ for _ in ()).throw(OSError()))
    cli._wait_for_port_release("127.0.0.1", 8788)
    assert sleeps == []


def test_cli_reconfigures_stdio_for_utf8():
    calls = []

    class Stream:
        def __init__(self, supports: bool) -> None:
            self.supports = supports

        def reconfigure(self, **kwargs):
            if not self.supports:
                raise ValueError("no reconfigure")
            calls.append(kwargs)

    cli.reconfigure_stdio((Stream(True), Stream(False), Stream(True)))
    assert calls == [{"encoding": "utf-8", "errors": "replace"}] * 2


def test_no_windows_reserved_file_names_in_repo():
    # Windows refuses checkout of names like aux.py / nul.txt, which broke the Windows binary
    # job at actions/checkout until backend/salfa/aux.py was renamed to auxiliary.py.
    root = Path(__file__).resolve().parents[2]
    if not (root / ".git").exists():
        return
    proc = subprocess.run(
        ["git", "ls-files"], cwd=root, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    reserved = {"con", "prn", "aux", "nul"}
    reserved |= {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
    bad = [
        path
        for path in proc.stdout.splitlines()
        if any(part.split(".")[0].lower() in reserved for part in path.split("/"))
    ]
    assert not bad, f"tracked paths use Windows reserved device names: {bad}"


def test_desktop_shell_is_frameless_and_ships_updater():
    root = Path(__file__).resolve().parents[2]
    main = (root / "desktop" / "main.js").read_text(encoding="utf-8")
    preload = (root / "desktop" / "preload.js").read_text(encoding="utf-8")
    updater = (root / "desktop" / "updater.js").read_text(encoding="utf-8")
    package = json.loads((root / "desktop" / "package.json").read_text(encoding="utf-8"))
    # No native frame on Windows/Linux, no traffic lights on macOS; custom title bar only.
    assert "frame: false" in main
    assert "titleBarStyle: 'hidden'" in main
    assert "setWindowButtonVisibility(false)" in main
    assert "update:install" in main and "update:install" in preload
    assert "onUpdateProgress" in preload and "prepareUpdate" in updater
    assert "--force-run" in updater and "Start-Process" not in updater and ".ps1" not in updater
    # Desktop hardening: window IPC validates the sender origin, DevTools are dev-only, and a
    # failing log stream cannot crash the main process.
    assert "isAppUrl(event.sender.getURL())" in main
    assert "app.isPackaged ? [] : [{ role: 'toggleDevTools' }]" in main
    assert "log.on('error'" in main
    # One download per platform: installer, AppImage, dmg (no deb/zip/standalone CLI assets).
    build = package["build"]
    assert [t["target"] for t in build["win"]["target"]] == ["nsis"]
    assert [t["target"] for t in build["mac"]["target"]] == ["dmg"]
    assert [t["target"] for t in build["linux"]["target"]] == ["AppImage"]
    assert "updater.js" in build["files"]


def test_frontend_has_error_boundary_and_enforces_unused_checks():
    root = Path(__file__).resolve().parents[2]
    main = (root / "frontend" / "src" / "main.tsx").read_text(encoding="utf-8")
    boundary = (root / "frontend" / "src" / "components" / "ErrorBoundary.tsx").read_text(encoding="utf-8")
    tsconfig = json.loads((root / "frontend" / "tsconfig.json").read_text(encoding="utf-8"))["compilerOptions"]
    assert "<ErrorBoundary><App /></ErrorBoundary>" in main
    assert "getDerivedStateFromError" in boundary and "crash-screen" in boundary
    assert tsconfig["noUnusedLocals"] is True and tsconfig["noUnusedParameters"] is True


def test_update_from_source_still_reports_no_repo(monkeypatch):
    # A non-frozen install without a checkout (e.g. pip wheel) also checks GitHub Releases.
    monkeypatch.delattr(sys, "frozen", raising=False)
    update_mod._RELEASE_CACHE.clear()
    st = update_mod.check_status(None, fetch=False)
    assert st["available"] is True and st["mode"] == "package"
    assert st["repository"] == "fm94/Salfa" and st["reason"] == "not_checked"
    assert st["asset_kind"] == "wheel" and st["can_update"] is False
    assert update_mod.is_frozen() is False
