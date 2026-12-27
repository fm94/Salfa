"""Self-update: git status vs remote, fast-forward apply, guards, API endpoints."""

from __future__ import annotations

import subprocess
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


def test_status_not_a_repo_and_missing_remote(update_env, tmp_path: Path):
    st = update_mod.check_status(tmp_path, fetch=False)
    assert st["available"] is False and st["reason"] == "no_repo"
    st = update_mod.check_status(tmp_path, fetch=False)
    assert "git checkout" in st["error"]
    _tmp, _origin, work, _other = update_env
    st = update_mod.check_status(work, remote="nope", fetch=False)
    assert st["available"] is True and st["reason"] == "no_remote" and "nope" in st["error"]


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


async def test_api_update_disabled(home: Path, update_env, monkeypatch: pytest.MonkeyPatch):
    tmp, _origin, work, _other = update_env
    monkeypatch.setattr(update_mod, "__file__", str(work / "backend" / "salfa" / "update.py"))
    rt = mock_runtime(home)
    rt.sm.patch({"update": {"enabled": False}})
    async with make_client(rt) as c:
        r = await c.post("/api/update/apply", headers=H, json={"restart": False})
        assert r.status_code == 400 and "disabled" in r.json()["detail"]
