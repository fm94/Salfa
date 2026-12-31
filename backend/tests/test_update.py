"""Self-update: git status vs remote, fast-forward apply, guards, API endpoints."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import mock_runtime
from salfa import update as update_mod
from test_api import H, make_client


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)
    return proc.stdout.strip()


@pytest.fixture
def update_env(tmp_path: Path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "T")
    (work / "README.md").write_text("v1\n")
    (work / "backend").mkdir()
    (work / "backend" / "x.txt").write_text("1")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "initial")
    _git(work, "push", "-q", "-u", "origin", "main")

    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    _git(other, "config", "user.email", "t@example.com")
    _git(other, "config", "user.name", "T")
    return tmp_path, origin, work, other


def _push(other: Path, name: str, content: str, message: str) -> None:
    (other / name).write_text(content)
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", message)
    _git(other, "push", "-q")


def test_check_status_up_to_date(update_env):
    _tmp, _origin, work, _other = update_env
    st = update_mod.check_status(work, fetch=True)
    assert st["available"] is True and st["behind"] == 0 and st["ahead"] == 0
    assert st["reason"] == "up_to_date" and st["can_update"] is False
    assert st["branch"] == "main" and st["upstream"] == "origin/main" and len(st["sha"]) == 12


def test_status_not_a_repo_and_missing_remote(update_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Not a git checkout -> connected through GitHub Releases (package mode when not frozen).
    monkeypatch.setattr(update_mod, "is_frozen", lambda: False)
    update_mod._RELEASE_CACHE.clear()
    st = update_mod.check_status(tmp_path, fetch=False)
    assert st["available"] is True and st["mode"] == "package" and st["reason"] == "not_checked"
    assert st["repository"] == "fm94/Salfa"
    _tmp, _origin, work, _other = update_env
    st = update_mod.check_status(work, remote="nope", fetch=False)
    assert st["available"] is True and st["reason"] == "no_remote" and "nope" in st["error"]
    assert st["mode"] == "git"


def test_check_and_apply_update(update_env):
    _tmp, _origin, work, other = update_env
    _push(other, "feature.txt", "new file\n", "add feature")
    _push(other, "README.md", "v2\n", "update readme")

    st = update_mod.check_status(work, fetch=True)
    assert st["behind"] == 2 and st["ahead"] == 0 and st["can_update"] is True
    assert st["reason"] == "update_available"
    assert [c["subject"] for c in st["commits"]][:2] == ["update readme", "add feature"]

    res = update_mod.apply_update(work, {"remote": "origin"}, run_install=False, run_build=False)
    assert res["ok"] is True, res
    assert res["before"] == st["sha"] and res["after"] != st["sha"] and res["after"] == st["remote_sha"]
    assert [s["name"] for s in res["steps"]] == ["git merge --ff-only origin/main"]
    assert (work / "feature.txt").read_text() == "new file\n"
    assert (work / "README.md").read_text() == "v2\n"
    assert update_mod.check_status(work, fetch=False)["behind"] == 0

    again = update_mod.apply_update(work, {"remote": "origin"}, run_install=False, run_build=False)
    assert again["ok"] is False and "Already up to date" in again["error"]


def test_apply_refuses_dirty_tree(update_env):
    _tmp, _origin, work, other = update_env
    _push(other, "README.md", "v2\n", "update readme")
    (work / "README.md").write_text("local uncommitted edit\n")
    st = update_mod.check_status(work, fetch=True)
    assert st["dirty"] is True and st["dirty_count"] == 1 and st["can_update"] is False and st["reason"] == "dirty"
    res = update_mod.apply_update(work, {"remote": "origin"}, run_install=False, run_build=False)
    assert res["ok"] is False and "uncommitted changes" in res["error"]
    assert (work / "README.md").read_text() == "local uncommitted edit\n"


def test_apply_refuses_diverged_branch(update_env):
    _tmp, _origin, work, other = update_env
    _push(other, "README.md", "v2\n", "remote change")
    (work / "local.txt").write_text("mine\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "local commit")
    st = update_mod.check_status(work, fetch=True)
    assert st["ahead"] == 1 and st["behind"] == 1 and st["reason"] == "diverged" and st["can_update"] is False
    res = update_mod.apply_update(work, {"remote": "origin"}, run_install=False, run_build=False)
    assert res["ok"] is False and "fast-forward" in res["error"]


def test_apply_runs_install_and_build_commands(update_env):
    _tmp, _origin, work, other = update_env
    _push(other, "README.md", "v2\n", "update readme")
    (work / "frontend").mkdir()  # custom build commands run with cwd = frontend/
    res = update_mod.apply_update(
        work,
        {"remote": "origin", "install_command": "echo installed > install.marker", "build_command": "echo built > build.marker"},
        run_install=True, run_build=True,
    )
    assert res["ok"] is True, res
    names = [s["name"] for s in res["steps"]]
    assert names[0].startswith("git merge") and any(n.startswith("install:") for n in names) and any(n.startswith("build:") for n in names)
    assert (work / "install.marker").exists()
    assert (work / "frontend" / "build.marker").read_text().strip() == "built"


def test_apply_reports_failed_install(update_env):
    _tmp, _origin, work, other = update_env
    _push(other, "README.md", "v2\n", "update readme")
    res = update_mod.apply_update(work, {"remote": "origin", "install_command": "exit 3"}, run_install=True, run_build=False)
    assert res["ok"] is False and "Dependency install failed" in res["error"]
    assert res["steps"][-1]["ok"] is False and res["steps"][-1]["name"].startswith("install:")
    # the checkout was already fast-forwarded, which the UI reports
    assert (work / "README.md").read_text() == "v2\n"


def test_locate_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    proj = tmp_path / "proj"
    (proj / ".git").mkdir(parents=True)
    (proj / "backend" / "salfa").mkdir(parents=True)
    fake = proj / "backend" / "salfa" / "update.py"
    fake.write_text("")
    monkeypatch.setattr(update_mod, "__file__", str(fake))
    assert update_mod.locate_repo("") == proj.resolve()
    assert update_mod.locate_repo(str(proj)) == proj.resolve()
    assert update_mod.locate_repo(str(tmp_path)) is None
    assert update_mod.locate_repo(str(tmp_path / "missing")) is None


async def test_api_update_status_and_apply(home: Path, update_env, monkeypatch: pytest.MonkeyPatch):
    tmp, _origin, work, other = update_env
    monkeypatch.setattr(update_mod, "__file__", str(work / "backend" / "salfa" / "update.py"))
    rt = mock_runtime(home)
    rt.sm.patch({"update": {"remote": "origin", "branch": "main", "restart": False, "install_command": "true", "build_command": "true"}})
    _push(other, "README.md", "v2\n", "update readme")

    async with make_client(rt) as c:
        r = await c.get("/api/update/status", headers=H)
        data = r.json()
        assert r.status_code == 200 and data["available"] is True and data["behind"] == 1 and data["can_update"] is True
        assert data["enabled"] is True and data["auto_restart"] is False

        r = await c.post("/api/update/apply", headers=H, json={"restart": False})
        res = r.json()
        assert r.status_code == 200 and res["ok"] is True and res["restarting"] is False
        assert res["after"] != res["before"]
        assert (work / "README.md").read_text() == "v2\n"

        r = await c.get("/api/settings", headers=H)
        assert r.json()["update"]["last_update_at"] is not None

        r = await c.get("/api/update/status", headers=H)
        assert r.json()["behind"] == 0 and r.json()["can_update"] is False


@pytest.fixture(autouse=True)
def _clear_release_cache():
    update_mod._RELEASE_CACHE.clear()
    yield
    update_mod._RELEASE_CACHE.clear()


def _release_payload(tag: str, assets: dict[str, str]) -> dict:
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/fm94/Salfa/releases/tag/{tag}",
        "published_at": "2026-12-28T00:00:00Z",
        "body": "Release notes body",
        "assets": [
            {"name": name, "browser_download_url": url, "size": 1234}
            for name, url in assets.items()
        ],
    }


def _platform_asset() -> str:
    return update_mod.release_asset_for_platform() or "salfa-linux-x86_64"


def _fake_release(monkeypatch: pytest.MonkeyPatch, tag: str, asset: str, content: bytes, *, sums_ok: bool = True) -> None:
    payload = _release_payload(tag, {asset: f"https://dl/{asset}", "SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"})
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload)

    def fake_download(url, dest, timeout=300.0):
        dest.write_bytes(content)
        return len(content), hashlib.sha256(content).hexdigest()

    monkeypatch.setattr(update_mod, "_download_asset", fake_download)
    want = hashlib.sha256(content).hexdigest() if sums_ok else "0" * 64
    monkeypatch.setattr(update_mod, "_http_get_text", lambda url, timeout=20.0: f"{want}  {asset}\n")


def test_release_status_binary_and_package(monkeypatch: pytest.MonkeyPatch):
    asset = _platform_asset()
    wheel = "salfa-9.9.9-py3-none-any.whl"
    assets = {asset: f"https://dl/{asset}", wheel: f"https://dl/{wheel}", "SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"}
    payload = _release_payload("v9.9.9", assets)
    calls: list[str] = []

    def fake_json(url, timeout=20.0):
        calls.append(url)
        return payload

    monkeypatch.setattr(update_mod, "_http_get_json", fake_json)
    st = update_mod.check_release_status(mode="binary", repository="fm94/Salfa", fetch=True)
    assert st["reason"] == "update_available" and st["can_update"] is True and st["behind"] == 1
    assert st["latest_version"] == "9.9.9" and st["latest_tag"] == "v9.9.9"
    assert st["asset"] == asset and st["asset_url"].endswith(asset) and st["sha256_url"].endswith("SHA256SUMS.txt")
    assert calls and "api.github.com/repos/fm94/Salfa/releases/latest" in calls[0]
    assert st["repository"] == "fm94/Salfa" and st["mode"] == "binary"
    # cached fetch=False does not hit the network
    st2 = update_mod.check_release_status(mode="binary", repository="fm94/Salfa", fetch=False)
    assert st2["latest_version"] == "9.9.9" and len(calls) == 1
    # package mode picks the wheel
    update_mod._RELEASE_CACHE.clear()
    stp = update_mod.check_release_status(mode="package", repository="fm94/Salfa", fetch=True)
    assert stp["asset"] == wheel and stp["asset_kind"] == "wheel" and stp["reason"] == "update_available"
    # up to date when the release tag equals the running version
    update_mod._RELEASE_CACHE.clear()
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: _release_payload("v0.1.0", assets))
    stu = update_mod.check_release_status(mode="binary", fetch=True)
    assert stu["reason"] == "up_to_date" and stu["can_update"] is False and stu["behind"] == 0
    # missing platform asset
    update_mod._RELEASE_CACHE.clear()
    monkeypatch.setattr(
        update_mod, "_http_get_json",
        lambda url, timeout=20.0: _release_payload("v9.9.9", {"SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"}),
    )
    stm = update_mod.check_release_status(mode="binary", fetch=True)
    assert stm["reason"] == "unsupported_platform" and stm["can_update"] is False and "no" in stm["error"]


def test_release_status_fetch_failure(monkeypatch: pytest.MonkeyPatch):
    def boom(url, timeout=20.0):
        raise update_mod.UpdateHttpError("GitHub API returned HTTP 403 — rate limit")

    monkeypatch.setattr(update_mod, "_http_get_json", boom)
    st = update_mod.check_release_status(mode="binary", fetch=True)
    assert st["available"] is True and st["reason"] == "fetch_failed" and "403" in st["error"]
    assert st["can_update"] is False and st["repository"] == "fm94/Salfa"


def test_apply_release_update_replaces_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asset = _platform_asset()
    exe = tmp_path / asset
    exe.write_bytes(b"old-binary")
    new_bytes = b"new-binary-v9"
    _fake_release(monkeypatch, "v9.9.9", asset, new_bytes)
    res = update_mod.apply_release_update(repository="fm94/Salfa", exe_path=str(exe))
    assert res["ok"] is True, res
    assert res["before"] == update_mod.__version__ and res["after"] == "9.9.9"
    names = [s["name"] for s in res["steps"]]
    assert any(n.startswith("download ") for n in names)
    assert any(n.startswith("verify SHA-256") for n in names)
    assert any(n.startswith("replace ") for n in names)
    assert exe.read_bytes() == new_bytes
    assert not list(tmp_path.glob(f".{asset}.new-*"))
    assert exe.stat().st_mode & 0o111


def test_apply_release_update_rejects_bad_checksum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asset = _platform_asset()
    exe = tmp_path / asset
    exe.write_bytes(b"old-binary")
    _fake_release(monkeypatch, "v9.9.9", asset, b"tampered", sums_ok=False)
    res = update_mod.apply_release_update(exe_path=str(exe))
    assert res["ok"] is False and "Checksum" in res["error"]
    assert exe.read_bytes() == b"old-binary"
    assert not list(tmp_path.glob(f".{asset}.new-*"))


def test_apply_package_update_runs_pip(monkeypatch: pytest.MonkeyPatch):
    wheel = "salfa-9.9.9-py3-none-any.whl"
    content = b"wheel-bytes"
    payload = _release_payload("v9.9.9", {wheel: f"https://dl/{wheel}", "SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"})
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload)

    def fake_download(url, dest, timeout=300.0):
        dest.write_bytes(content)
        return len(content), hashlib.sha256(content).hexdigest()

    monkeypatch.setattr(update_mod, "_download_asset", fake_download)
    monkeypatch.setattr(
        update_mod, "_http_get_text",
        lambda url, timeout=20.0: f"{hashlib.sha256(content).hexdigest()}  {wheel}\n",
    )
    cmds: list[list[str]] = []

    def fake_run(cmd, **kw):
        cmds.append(list(cmd))
        return 0, "Successfully installed salfa-9.9.9"

    monkeypatch.setattr(update_mod, "_run", fake_run)
    res = update_mod.apply_package_update(repository="fm94/Salfa")
    assert res["ok"] is True and res["after"] == "9.9.9" and res["before"] == update_mod.__version__
    assert [s["name"] for s in res["steps"]][-1].startswith("pip install")
    flat = " ".join(cmds[0])
    assert "-m pip install" in flat and "--upgrade" in flat and wheel in flat


def test_release_update_fails_closed_without_checksum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asset = _platform_asset()
    exe = tmp_path / asset
    exe.write_bytes(b"old-binary")
    payload = _release_payload("v9.9.9", {asset: f"https://dl/{asset}"})
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload)
    st = update_mod.check_release_status(mode="binary", repository="fm94/Salfa", fetch=True)
    assert st["reason"] == "missing_checksum" and st["can_update"] is False and "SHA256SUMS" in st["error"]

    def fake_download(url, dest, timeout=300.0):
        dest.write_bytes(b"unverified")
        return len(b"unverified"), hashlib.sha256(b"unverified").hexdigest()

    monkeypatch.setattr(update_mod, "_download_asset", fake_download)
    res = update_mod.apply_release_update(exe_path=str(exe))
    assert res["ok"] is False and "checksum" in res["error"].lower()
    assert exe.read_bytes() == b"old-binary"


def test_release_update_accepts_github_asset_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asset = _platform_asset()
    exe = tmp_path / asset
    exe.write_bytes(b"old-binary")
    new_bytes = b"new-binary-digest"
    payload = _release_payload("v9.9.9", {asset: f"https://dl/{asset}"})
    payload["assets"][0]["digest"] = "sha256:" + hashlib.sha256(new_bytes).hexdigest()
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload)

    def fake_download(url, dest, timeout=300.0):
        dest.write_bytes(new_bytes)
        return len(new_bytes), hashlib.sha256(new_bytes).hexdigest()

    monkeypatch.setattr(update_mod, "_download_asset", fake_download)
    monkeypatch.setattr(update_mod, "_http_get_text", lambda url, timeout=20.0: "")
    res = update_mod.apply_release_update(exe_path=str(exe))
    assert res["ok"] is True, res
    assert exe.read_bytes() == new_bytes
    assert any("verify SHA-256" in s["name"] and s["ok"] for s in res["steps"])


async def test_api_update_release_mode_and_desktop_restart_note(home: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(update_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(update_mod, "locate_repo", lambda configured="": None)
    asset = _platform_asset()
    payload = _release_payload("v9.9.9", {asset: f"https://dl/{asset}", "SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"})
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload)
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/update/status?fetch=true", headers=H)
        data = r.json()
        assert r.status_code == 200 and data["available"] is True and data["mode"] == "binary"
        assert data["repository"] == "fm94/Salfa" and data["latest_version"] == "9.9.9"
        assert data["can_update"] is True and data["settings"]["repository"] == "fm94/Salfa"
        assert data["branch"] == "releases"

    # Desktop shell: updates are one platform installer installed by Electron itself; backend
    # apply refuses, and the restart endpoint reshuffles the backend on the same port.
    monkeypatch.setenv("SALFA_DESKTOP", "1")
    monkeypatch.setenv("SALFA_DESKTOP_PACKAGED", "1")
    desktop_asset = update_mod.desktop_asset_for_platform("9.9.9", "Linux", "x86_64")
    assert desktop_asset == "Salfa-9.9.9-x86_64.AppImage"
    assert update_mod.desktop_asset_for_platform("9.9.9", "Windows", "AMD64") == "Salfa-Setup-9.9.9.exe"
    assert update_mod.desktop_asset_for_platform("9.9.9", "Darwin", "arm64") == "Salfa-9.9.9-arm64.dmg"
    assert update_mod.desktop_asset_for_platform("9.9.9", "Darwin", "x86_64") == ""
    monkeypatch.setattr(update_mod, "desktop_asset_for_platform", lambda version, system=None, machine=None: "Salfa-9.9.9-x86_64.AppImage")
    payload_desktop = _release_payload(
        "v9.9.9",
        {"Salfa-9.9.9-x86_64.AppImage": "https://dl/Salfa-9.9.9-x86_64.AppImage", "SHA256SUMS.txt": "https://dl/SHA256SUMS.txt"},
    )
    update_mod._RELEASE_CACHE.clear()
    monkeypatch.setattr(update_mod, "_http_get_json", lambda url, timeout=20.0: payload_desktop)
    async with make_client(rt) as c:
        r = await c.get("/api/update/status?fetch=true", headers=H)
        st = r.json()
        assert r.status_code == 200 and st["mode"] == "desktop" and st["asset"] == "Salfa-9.9.9-x86_64.AppImage"
        assert st["asset_kind"] == "desktop" and st["can_update"] is True
        r = await c.post("/api/update/apply", headers=H, json={"restart": True})
        assert r.status_code == 409 and "desktop" in r.json()["detail"].lower()

    monkeypatch.setattr(update_mod, "desktop_parent_pid", lambda: 4321)
    spawned: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(update_mod, "spawn_restart", lambda *a, **kw: spawned.append((a, kw)))

    async def fake_finish(_rt):
        return None

    import salfa.server.api as api_mod
    monkeypatch.setattr(api_mod, "_finish_update_restart", fake_finish)
    async with make_client(rt) as c:
        assert (await c.post("/api/system/restart")).status_code == 401
        r = await c.post("/api/system/restart", headers=H)
        body = r.json()
        assert r.status_code == 200 and body["ok"] is True and body["restarting"] is True
        assert spawned and spawned[0][1]["desktop"] is True and spawned[0][1]["watch_parent_pid"] == 4321
        assert spawned[0][0][1] == "127.0.0.1" and int(spawned[0][0][2]) > 0


def test_spawn_restart_passes_desktop_watchdog_and_pid_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}
    monkeypatch.setattr(update_mod, "_detached_popen", lambda argv, **kw: captured.update(argv=argv, **kw))
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "2")
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "/tmp/old-mei")
    monkeypatch.setenv("_MEIPASS2", "/tmp/old-mei")
    monkeypatch.setenv("PYINSTALLER_RESET_ENVIRONMENT", "1")
    monkeypatch.setattr(sys, "_MEIPASS", "/tmp/old-mei", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/old-mei:/usr/lib")
    monkeypatch.setenv("PATH", "/tmp/old-mei:/usr/bin")
    update_mod.spawn_restart(str(tmp_path), "127.0.0.1", 8788, desktop=True, watch_parent_pid=4321)
    assert captured["env"]["SALFA_DESKTOP"] == "1"
    assert captured["env"]["SALFA_WATCH_PARENT_PID"] == "4321"
    assert captured["env"]["SALFA_RESTART_DELAY"] == "2.0"
    assert captured["env"]["SALFA_RESTART_WAIT_HOST"] == "127.0.0.1"
    assert captured["env"]["SALFA_RESTART_WAIT_PORT"] == "8788"
    assert "serve" in captured["argv"] and "--port" in captured["argv"]
    # PyInstaller runtime variables must not leak into the replacement process
    for leaked in ("_PYI_PARENT_PROCESS_LEVEL", "_PYI_APPLICATION_HOME_DIR", "_MEIPASS2", "PYINSTALLER_RESET_ENVIRONMENT"):
        assert leaked not in captured["env"]
    assert "/tmp/old-mei" not in captured["env"].get("LD_LIBRARY_PATH", "").split(os.pathsep)
    assert "/usr/lib" in captured["env"]["LD_LIBRARY_PATH"].split(os.pathsep)
    assert "/tmp/old-mei" not in captured["env"]["PATH"].split(os.pathsep)
    assert "/usr/bin" in captured["env"]["PATH"].split(os.pathsep)

    monkeypatch.setenv("SALFA_ELECTRON_PID", "9876")
    assert update_mod.desktop_parent_pid() == 9876
    monkeypatch.delenv("SALFA_ELECTRON_PID")
    assert update_mod.desktop_parent_pid() is None or isinstance(update_mod.desktop_parent_pid(), int)
    assert update_mod._pid_alive(os.getpid()) is True
    assert update_mod._pid_alive(999_999_999) is False


def test_clean_restart_env_keeps_app_settings_and_strips_runtime(monkeypatch: pytest.MonkeyPatch):
    base = {
        "_PYI_ARCHIVE_FILE": "/tmp/old/app.exe",
        "_PYI_APPLICATION_HOME_DIR": "/tmp/old/mei",
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "_MEIPASS2": "/tmp/old/mei",
        "PYINSTALLER_RESET_ENVIRONMENT": "1",
        "LD_LIBRARY_PATH": "/tmp/old/mei:/opt/keep",
        "PATH": "/usr/bin:/tmp/old/mei:/bin",
        "SALFA_HOME": "/home/u/.salfa",
        "HOME": "/home/u",
    }
    cleaned = update_mod.clean_restart_env(base, meipass="/tmp/old/mei")
    assert cleaned["SALFA_HOME"] == "/home/u/.salfa" and cleaned["HOME"] == "/home/u"
    assert cleaned["LD_LIBRARY_PATH"] == "/opt/keep"
    assert cleaned["PATH"].split(os.pathsep) == ["/usr/bin", "/bin"]
    assert not any(k.startswith("_PYI_") or k in ("_MEIPASS2", "PYINSTALLER_RESET_ENVIRONMENT") for k in cleaned)


def test_update_cache_and_daily_auto_check(home: Path, monkeypatch: pytest.MonkeyPatch):
    import json
    import os
    import stat

    from salfa import __version__

    rt = mock_runtime(home)
    calls = {"n": 0}
    now = {"t": 1000.0}

    def fake_check(repo, **kw):
        calls["n"] += 1
        return {
            "mode": "binary", "version": __version__, "repository": "fm94/Salfa",
            "reason": "up_to_date", "can_update": False, "checked_at": now["t"], "error": "",
        }

    monkeypatch.setattr(update_mod, "check_status", fake_check)

    st = rt.get_update_status(fetch=True)
    assert calls["n"] == 1 and st["checked_at"] == 1000.0
    assert rt.update_cache_file.exists()
    if os.name != "nt":
        assert stat.S_IMODE(rt.update_cache_file.stat().st_mode) == 0o600

    # fetch=False serves the persisted result without calling GitHub/git again
    cached = rt.get_update_status(fetch=False)
    assert cached["checked_at"] == 1000.0 and calls["n"] == 1

    # automatic check skips when the last check is fresh (< 24 h)
    now["t"] = 2000.0
    monkeypatch.setattr("salfa.runtime.time.time", lambda: 1000.0 + 3600)
    assert rt.maybe_auto_check_update() is None and calls["n"] == 1

    # …and runs once the cache is older than a day
    monkeypatch.setattr("salfa.runtime.time.time", lambda: 1000.0 + 25 * 3600)
    now["t"] = 1000.0 + 25 * 3600
    res = rt.maybe_auto_check_update()
    assert calls["n"] == 2 and res is not None and res["checked_at"] == now["t"]

    # a cached result from another build is ignored
    data = json.loads(rt.update_cache_file.read_text())
    data["version"] = "0.0.1"
    rt.update_cache_file.write_text(json.dumps(data))
    fresh = rt.get_update_status(fetch=False)
    assert calls["n"] == 3 and fresh["version"] == __version__

    # auto_check = False disables the background check even when due
    rt.sm.patch({"update": {"auto_check": False}})
    monkeypatch.setattr("salfa.runtime.time.time", lambda: 1.0e12)
    assert rt.maybe_auto_check_update() is None and calls["n"] == 3


async def test_client_servers_registry_persists_and_validates(home: Path):
    import os
    import stat

    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/client-servers")
        assert r.status_code == 401
        r = await c.get("/api/client-servers", headers=H)
        assert r.status_code == 200 and r.json() == {"active_id": "local", "profiles": []}

        payload = {
            "active_id": "srv_box",
            "profiles": [
                {"id": "srv_box", "name": "Build box", "baseUrl": "http://192.168.1.20:8788/", "token": "remote-token"},
                {"id": "local", "name": "Local", "baseUrl": "", "token": "local-token", "isLocal": True},
            ],
        }
        r = await c.put("/api/client-servers", headers=H, json=payload)
        assert r.status_code == 200
        data = r.json()
        assert data["active_id"] == "srv_box"
        assert data["profiles"] == [
            {"id": "srv_box", "name": "Build box", "baseUrl": "http://192.168.1.20:8788", "token": "remote-token", "isLocal": False}
        ]
        assert os.path.exists(home / "servers.json")
        if os.name != "nt":
            assert stat.S_IMODE((home / "servers.json").stat().st_mode) == 0o600

        # survives a new Runtime on the same home (desktop restart / new port / update)
        rt2 = mock_runtime(home)
        async with make_client(rt2) as c2:
            r = await c2.get("/api/client-servers", headers=H)
            assert r.json() == data

        # invalid payloads are rejected; bad ids / non-http URLs / javascript URLs fail
        for bad in (
            "not-an-object",
            {"profiles": [{"id": "../evil", "baseUrl": "http://x", "token": "t"}]},
            {"profiles": [{"id": "srv_ok", "baseUrl": "javascript:alert(1)", "token": "t"}]},
            {"profiles": [{"id": "srv_ok", "baseUrl": "http://x", "token": "line\nbreak"}]},
        ):
            r = await c.put("/api/client-servers", headers=H, json=bad)
            assert r.status_code in (400, 422), bad


async def test_api_update_disabled(home: Path, update_env, monkeypatch: pytest.MonkeyPatch):
    tmp, _origin, work, _other = update_env
    monkeypatch.setattr(update_mod, "__file__", str(work / "backend" / "salfa" / "update.py"))
    rt = mock_runtime(home)
    rt.sm.patch({"update": {"enabled": False}})
    async with make_client(rt) as c:
        r = await c.post("/api/update/apply", headers=H, json={"restart": False})
        assert r.status_code == 400 and "disabled" in r.json()["detail"]
