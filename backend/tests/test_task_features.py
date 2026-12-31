"""Task lifecycle states, PR links, workspace branch info and usage statistics."""

from __future__ import annotations

import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from conftest import mock_runtime
from salfa.config import DEFAULT_STATUS_ITEMS, SettingsManager
from salfa.paths import Paths
from salfa.runtime import Runtime
from test_api import H, make_client


def _second_repo(tmp_path: Path, *, branch: str = "feature/x", dirty: bool = True, remote: str = "git@github.com:acme/other.git") -> Path:
    r = tmp_path / "other-repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=r, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=r, check=True)
    subprocess.run(["git", "config", "user.name", "Salfa Test"], cwd=r, check=True)
    (r / "lib.js").write_text("function greet(name) { return 'hi ' + name; }\n")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=r, check=True)
    if remote:
        subprocess.run(["git", "remote", "add", "origin", remote], cwd=r, check=True)
    if dirty:
        (r / "lib.js").write_text("function greet(name) { return 'hello ' + name; }\n")
    return r


def test_status_bar_and_learning_migrations(tmp_path: Path):
    assert "branches" in DEFAULT_STATUS_ITEMS and DEFAULT_STATUS_ITEMS.index("branches") == 1
    paths = Paths(home=tmp_path / "cfg-home").ensure()
    old = {
        "ui": {"status_bar": ["status", "backend", "model"]},
        "learning": {"mode": "suggest", "trigger": "turn_end", "max_writes_per_task": 4},
    }
    paths.config.write_text(yaml.safe_dump(old, sort_keys=False), encoding="utf-8")
    sm = SettingsManager(paths)
    s = sm.load()
    assert s.ui.status_bar == ["status", "branches", "model"]
    assert s.learning.mode == "suggest" and s.learning.max_writes_per_task == 4
    assert not hasattr(s.learning, "trigger")
    assert {"branches-status-segment", "learning-manual-only", "drop-statusbar-backend"} <= set(s.migrations)
    saved = yaml.safe_load(paths.config.read_text(encoding="utf-8"))
    assert "trigger" not in (saved.get("learning") or {})
    assert saved["ui"]["status_bar"] == ["status", "branches", "model"]
    # loading again is idempotent
    s2 = SettingsManager(paths).load()
    assert s2.ui.status_bar == ["status", "branches", "model"]
    # a migrated config that later drops "branches" manually stays dropped
    sm.patch({"ui": {"status_bar": ["status", "model"]}})
    assert SettingsManager(paths).load().ui.status_bar == ["status", "model"]


async def test_task_lifecycle_and_pr_links_api(home: Path, repo: Path, tmp_path: Path):
    other = _second_repo(tmp_path)
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "extra_dirs": [str(other)], "title": "States"})
        assert r.status_code == 200, r.text
        task = r.json()["task"]
        tid = task["id"]
        assert task["lifecycle"] == "active" and task["prs"] == [] and task["notes"] == []

        # lifecycle transitions
        for life in ("done", "abandoned", "active"):
            r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"lifecycle": life})
            assert r.status_code == 200
            assert r.json()["task"]["lifecycle"] == life
            assert rt.db.get_task(tid)["lifecycle"] == life
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"lifecycle": "nonsense"})
        assert r.status_code == 400
        # a fresh task defaults to active; lifecycle survives reloads in the list endpoint
        r = await c.get("/api/tasks", headers=H)
        assert next(t for t in r.json()["tasks"] if t["id"] == tid)["lifecycle"] == "active"

        # PR links: validation first
        for bad in (
            {"root": "repo", "url": "ftp://example.com/x"},
            {"root": "repo", "url": "javascript:alert(1)"},
            {"root": "repo", "url": ""},
            {"root": "nope", "url": "https://github.com/acme/repo/pull/1"},
        ):
            r = await c.post(f"/api/tasks/{tid}/prs", headers=H, json=bad)
            assert r.status_code == 400, (bad, r.text)
        # valid PR for primary repo (auto title) + another for the extra workspace folder
        r = await c.post(f"/api/tasks/{tid}/prs", headers=H, json={"root": "repo", "url": "https://github.com/acme/repo/pull/42"})
        assert r.status_code == 200, r.text
        prs = r.json()["task"]["prs"]
        assert len(prs) == 1
        assert prs[0]["root"] == "repo" and prs[0]["url"] == "https://github.com/acme/repo/pull/42"
        assert prs[0]["title"] == "#42"
        # the title always comes from the URL — a client-sent label is ignored
        r = await c.post(f"/api/tasks/{tid}/prs", headers=H, json={"root": "other-repo", "url": "https://github.com/acme/other/pull/7", "title": "Add greet"})
        assert r.status_code == 200, r.text
        prs = r.json()["task"]["prs"]
        assert len(prs) == 2 and prs[1]["title"] == "#7" and prs[1]["root"] == "other-repo"
        # duplicate for same root rejected; same URL on a different root allowed
        r = await c.post(f"/api/tasks/{tid}/prs", headers=H, json={"root": "repo", "url": "https://github.com/acme/repo/pull/42"})
        assert r.status_code == 400
        r = await c.post(f"/api/tasks/{tid}/prs", headers=H, json={"root": "other-repo", "url": "https://github.com/acme/repo/pull/42"})
        assert r.status_code == 200
        # persisted + returned on the task detail
        r = await c.get(f"/api/tasks/{tid}", headers=H)
        assert len(r.json()["task"]["prs"]) == 3
        # delete one PR
        pr_id = r.json()["task"]["prs"][0]["id"]
        r = await c.delete(f"/api/tasks/{tid}/prs/{pr_id}", headers=H)
        assert r.status_code == 200 and len(r.json()["task"]["prs"]) == 2
        r = await c.delete(f"/api/tasks/{tid}/prs/{pr_id}", headers=H)
        assert r.status_code == 404

        # quick chats have no workspace/PRs
        r = await c.post("/api/tasks", headers=H, json={"kind": "quick"})
        qid = r.json()["task"]["id"]
        r = await c.post(f"/api/tasks/{qid}/prs", headers=H, json={"root": "", "url": "https://github.com/acme/repo/pull/1"})
        assert r.status_code == 400


def test_pr_title_from_url_handles_all_hosts():
    cases = {
        "https://github.com/acme/repo/pull/42": "#42",
        "https://github.com/acme/repo/pull/42/": "#42",
        "https://github.com/acme/repo/pull/42/files?w=1": "#42",
        "https://bitbucket.org/team/repo/pull-requests/123": "#123",
        "https://bitbucket.org/team/repo/pull-requests/123/overview": "#123",
        "https://gitlab.com/group/proj/-/merge_requests/45": "#45",
        "https://gitea.example.org/org/repo/pulls/9": "#9",
        "https://dev.azure.com/org/proj/_git/repo/pullrequest/77": "#77",
        "https://example.com/some/page": "example.com PR",
    }
    for url, expected in cases.items():
        assert Runtime._pr_default_title(url) == expected, url


def test_pr_title_backfill_fixes_existing_links(tmp_path: Path, repo: Path):
    rt = mock_runtime(tmp_path)
    task = rt.create_task(workdir=str(repo), title="Backfill")
    rt.db.update_task(
        task["id"],
        prs=[{"id": "pr_1", "root": "repo", "url": "https://bitbucket.org/team/repo/pull-requests/88", "title": "bitbucket.org PR"}],
    )
    rt._refresh_pr_titles()
    saved = rt.db.get_task(task["id"])
    assert saved and saved["prs"][0]["title"] == "#88"
    # idempotent and leaves custom/non-PR entries alone
    rt._refresh_pr_titles()
    assert rt.db.get_task(task["id"])["prs"][0]["title"] == "#88"


async def test_task_notes_api(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "title": "Notes"})
        assert r.status_code == 200, r.text
        tid = r.json()["task"]["id"]
        assert r.json()["task"]["notes"] == []

        # add two notes
        r = await c.post(f"/api/tasks/{tid}/notes", headers=H, json={"text": "  First note\nline two  "})
        assert r.status_code == 200, r.text
        notes = r.json()["task"]["notes"]
        assert len(notes) == 1 and notes[0]["text"] == "First note\nline two"
        note_id = notes[0]["id"]
        assert notes[0]["created_at"] and notes[0]["updated_at"] and note_id.startswith("note_")
        r = await c.post(f"/api/tasks/{tid}/notes", headers=H, json={"text": "Second note"})
        assert r.status_code == 200 and len(r.json()["task"]["notes"]) == 2

        # empty / too long rejected
        r = await c.post(f"/api/tasks/{tid}/notes", headers=H, json={"text": "   "})
        assert r.status_code == 400
        r = await c.post(f"/api/tasks/{tid}/notes", headers=H, json={"text": "x" * 20_001})
        assert r.status_code == 400

        # edit
        r = await c.patch(f"/api/tasks/{tid}/notes/{note_id}", headers=H, json={"text": "Edited note"})
        assert r.status_code == 200, r.text
        notes = r.json()["task"]["notes"]
        assert notes[0]["text"] == "Edited note" and notes[0]["id"] == note_id and notes[1]["text"] == "Second note"
        assert notes[0]["updated_at"] >= notes[0]["created_at"]
        r = await c.patch(f"/api/tasks/{tid}/notes/note_missing", headers=H, json={"text": "nope"})
        assert r.status_code == 404
        r = await c.patch(f"/api/tasks/{tid}/notes/{note_id}", headers=H, json={"text": ""})
        assert r.status_code == 400

        # persisted on the task detail and task list
        r = await c.get(f"/api/tasks/{tid}", headers=H)
        assert [n["text"] for n in r.json()["task"]["notes"]] == ["Edited note", "Second note"]
        r = await c.get("/api/tasks", headers=H)
        assert "notes" not in next(t for t in r.json()["tasks"] if t["id"] == tid)

        # delete
        r = await c.delete(f"/api/tasks/{tid}/notes/{note_id}", headers=H)
        assert r.status_code == 200 and [n["text"] for n in r.json()["task"]["notes"]] == ["Second note"]
        r = await c.delete(f"/api/tasks/{tid}/notes/{note_id}", headers=H)
        assert r.status_code == 404
        r = await c.delete(f"/api/tasks/{tid}/notes/note_missing", headers=H)
        assert r.status_code == 404


async def test_task_branches_endpoint_and_status_bar_info(home: Path, repo: Path, tmp_path: Path):
    other = _second_repo(tmp_path, branch="feature/x", dirty=True, remote="git@github.com:acme/other.git")
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/acme/demo.git"], cwd=repo, check=True)
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), extra_dirs=[str(other)], title="Branches")
    info = rt.task_branches(task)
    assert [r["name"] for r in info["roots"]] == ["repo", "other-repo"]
    primary, second = info["roots"]
    assert primary["primary"] is True and primary["is_git"] is True and primary["branch"] == "main"
    assert primary["remote_url"] == "https://github.com/acme/demo" and primary["branch_url"] == "https://github.com/acme/demo/tree/main"
    assert primary["dirty"] is False
    assert second["primary"] is False and second["is_git"] is True
    assert second["branch"] == "feature/x" and second["repo"] == "other-repo"
    assert second["dirty"] is True and second["dirty_count"] >= 1
    assert second["remote_url"] == "https://github.com/acme/other" and second["branch_url"] == "https://github.com/acme/other/tree/feature/x"

    async with make_client(rt) as c:
        r = await c.get(f"/api/tasks/{task['id']}/branches", headers=H)
        assert r.status_code == 200
        roots = r.json()["roots"]
        assert len(roots) == 2 and roots[1]["branch"] == "feature/x"
        # refresh forces a fresh read (new branch seen)
        subprocess.run(["git", "checkout", "-q", "-b", "release/1.0"], cwd=other, check=True)
        r = await c.get(f"/api/tasks/{task['id']}/branches", headers=H, params={"refresh": True})
        assert r.json()["roots"][1]["branch"] == "release/1.0"

        # non-git extra folder is reported honestly, quick chats have no roots
        plain = tmp_path / "plain"
        plain.mkdir()
        t2 = rt.create_task(workdir=str(repo), extra_dirs=[str(plain)], title="Plain")
        r = await c.get(f"/api/tasks/{t2['id']}/branches", headers=H)
        root = next(x for x in r.json()["roots"] if x["name"] == "plain")
        assert root["is_git"] is False and root["branch"] == ""
        q = rt.create_task(kind="quick", workdir="")
        r = await c.get(f"/api/tasks/{q['id']}/branches", headers=H)
        assert r.json()["roots"] == []


def test_db_stats_aggregates(home: Path, repo: Path):
    rt = mock_runtime(home)
    t1 = rt.create_task(workdir=str(repo), title="Task one")
    t2 = rt.create_task(workdir=str(repo), title="Task two")
    rt.update_task(t1["id"], lifecycle="done")
    rt.update_task(t2["id"], lifecycle="abandoned")
    rt.db.log_usage(t1["id"], "main", "mock", "mock-1", {"input_tokens": 1000, "cached_tokens": 600, "output_tokens": 200}, 120, 0.10)
    rt.db.log_usage(t1["id"], "main", "mock", "mock-1", {"input_tokens": 500, "cached_tokens": 400, "output_tokens": 50}, 80, 0.02)
    rt.db.log_usage(t2["id"], "title", "mock", "mock-small", {"input_tokens": 100, "cached_tokens": 0, "output_tokens": 10}, 30, 0.001)
    rt.db.log_usage(None, "reflection", "mock", "mock-1", {"input_tokens": 300, "cached_tokens": 100, "output_tokens": 50}, 50, 0.01)

    s = rt.db.stats(30)
    tot = s["totals"]
    assert tot["tokens_in"] == 1900 and tot["tokens_cached"] == 1100 and tot["tokens_out"] == 310
    assert tot["tokens_total"] == 2210 and tot["uncached_tokens"] == 800
    assert tot["requests"] == 4
    assert abs(tot["cache_hit_rate"] - 1100 / 1900) < 1e-3
    assert abs(tot["cost_usd"] - 0.131) < 1e-6
    assert tot["tasks_created"] == 2 and tot["tasks_total"] == 2
    assert abs(tot["tokens_per_task"] - 1105.0) < 1e-6
    assert s["tasks"]["by_lifecycle"] == {"active": 0, "done": 1, "abandoned": 1}
    assert s["tasks"]["created_in_period"] == 2
    assert len(s["by_model"]) == 2
    main_model = next(m for m in s["by_model"] if m["model"] == "mock-1")
    assert main_model["requests"] == 3 and main_model["tokens_in"] == 1800 and main_model["tokens_out"] == 300
    purposes = {p["purpose"]: p for p in s["by_purpose"]}
    assert purposes["main"]["requests"] == 2 and purposes["title"]["requests"] == 1 and purposes["reflection"]["requests"] == 1
    assert [t["id"] for t in s["top_tasks"]] == [t1["id"], t2["id"]]
    assert s["top_tasks"][0]["title"] == "Task one" and s["top_tasks"][0]["lifecycle"] == "done"
    # 30-day daily series is continuous and ends today
    assert len(s["daily"]) == 30
    today = datetime.now().strftime("%Y-%m-%d")
    assert s["daily"][-1]["date"] == today
    assert s["daily"][-1]["tokens_total"] == 2210 and s["daily"][-1]["tasks_created"] == 2
    # 7-day view + all-time view
    assert len(rt.db.stats(7)["daily"]) == 7
    assert rt.db.stats(0)["totals"]["tokens_total"] == 2210
    # old usage is excluded from short windows (simulate a 40-day-old call)
    old = (datetime.now() - timedelta(days=40)).timestamp()
    rt.db._exec(
        "INSERT INTO usage_log (task_id, purpose, provider_id, model, input_tokens, cached_tokens, output_tokens, cost_usd, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (t1["id"], "main", "mock", "mock-1", 9999, 0, 1, 1.0, 10, old),
    )
    assert rt.db.stats(30)["totals"]["tokens_in"] == 1900
    assert rt.db.stats(0)["totals"]["tokens_in"] == 11899


async def test_stats_api(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), title="Stats task")
    rt.db.log_usage(task["id"], "main", "mock", "mock-1", {"input_tokens": 400, "cached_tokens": 300, "output_tokens": 100}, 90, 0.05)
    async with make_client(rt) as c:
        r = await c.get("/api/stats", headers=H, params={"days": 30})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["days"] == 30 and data["totals"]["tokens_total"] == 500
        assert data["totals"]["cache_hit_rate"] == 0.75
        assert data["by_model"][0]["model"] == "mock-1"
        assert data["top_tasks"][0]["title"] == "Stats task"
        assert data["tasks"]["created_in_period"] == 1
        assert len(data["daily"]) == 30
        r = await c.get("/api/stats", headers=H, params={"days": 0})
        assert r.status_code == 200 and r.json()["days"] == 0 and len(r.json()["daily"]) >= 1
        r = await c.get("/api/stats", headers=H, params={"days": 13})
        assert r.status_code == 400
        r = await c.get("/api/stats")
        assert r.status_code == 401


def test_list_dir_never_waits_for_slow_change_diff(home: Path, repo: Path, monkeypatch):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), title="Fast files")
    # Pretend the change cache is stale but has a known changed path.
    with rt.tracker._cache_lock:
        rt.tracker._cache[task["id"]] = (time.monotonic() - 60.0, [{"path": "README.md"}])
    started = threading.Event()
    release = threading.Event()
    calls: list[int] = []

    def slow_raw(*_args, **_kwargs):
        calls.append(1)
        started.set()
        release.wait(3.0)
        return [{"path": "README.md"}]

    monkeypatch.setattr(rt.tracker, "_raw_files", slow_raw)
    try:
        t0 = time.monotonic()
        listing = rt.list_dir(task, "")
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5, f"list_dir blocked for {elapsed:.2f}s"
        assert started.wait(1.0), "background refresh did not start"
        entries = {e["name"]: e for e in listing["entries"]}
        # stale change flags still render immediately
        assert entries["README.md"]["changed"] is True
        # a second listing while the refresh runs also returns instantly, no duplicate refresh
        t1 = time.monotonic()
        rt.list_dir(task, "")
        assert time.monotonic() - t1 < 0.5
        assert len(calls) == 1
        release.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with rt.tracker._cache_lock:
                hit = rt.tracker._cache.get(task["id"])
            if hit and time.monotonic() - hit[0] < 1.0:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("background refresh did not update the cache")
    finally:
        release.set()
