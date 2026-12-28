"""Distribution behaviour: frozen (PyInstaller) binary shims, hidden web-worker command,
binary-install self-update message, and the web-worker JSON protocol."""

from __future__ import annotations

import json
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
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    st = update_mod.check_status(None, fetch=False)
    assert st["available"] is False and st["reason"] == "binary_install"
    assert "releases" in st["error"] and "binary" in st["error"]
    assert update_mod.is_frozen() is True
    res = update_mod.apply_update(None, {})
    assert res["ok"] is False
    assert res["status"]["reason"] == "binary_install"
    assert "releases" in res["error"]
    assert res["steps"] == []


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


def test_update_from_source_still_reports_no_repo(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    st = update_mod.check_status(None, fetch=False)
    assert st["reason"] == "no_repo" and "git checkout" in st["error"]
    assert update_mod.is_frozen() is False
