"""Task change tracking: git baseline, untracked files, accept/reject hunks."""

from __future__ import annotations

import subprocess
from pathlib import Path

from conftest import mock_runtime


def _files(changes: dict) -> dict[str, dict]:
    return {f["path"]: f for f in changes["files"]}


def test_git_baseline_untracked_modified_deleted(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    assert task["baseline"]["kind"] == "git"

    # modify README (2 separate hunks), add a new untracked file, delete app.py
    (repo / "README.md").write_text("# Demo\n\nhello\n\nmore lines\n\n## Section\n\ntext\n")
    (repo / "new.txt").write_text("one\ntwo\n")
    (repo / "app.py").unlink()

    data = rt.tracker.changes(task)
    files = _files(data)
    assert files["README.md"]["status"] == "M" and files["README.md"]["adds"] >= 3
    assert files["new.txt"]["status"] == "A" and files["new.txt"]["adds"] == 2
    assert files["app.py"]["status"] == "D" and files["app.py"]["dels"] == 2
    assert data["summary"]["files"] == 3
    # the user's index was never touched
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    assert "README.md" in status  # modified in worktree, real index unaffected
    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=repo, capture_output=True, text=True).stdout
    assert staged.strip() == ""

    # accept one hunk of new.txt → hidden from pending changes
    hunk = files["new.txt"]["hunks"][0]
    res = rt.tracker.accept(task, "new.txt", [hunk["hash"]])
    assert res["ok"]
    pending = _files(rt.tracker.changes(task))
    assert "new.txt" not in pending

    # reject the whole new file → removed from disk
    res = rt.tracker.reject_file(task, "new.txt")
    assert res["ok"]
    assert not (repo / "new.txt").exists()

    # reject deleted file → restored to baseline content
    res = rt.tracker.reject_file(task, "app.py")
    assert res["ok"]
    assert (repo / "app.py").read_text() == "def add(a, b):\n    return a + b\n"

    # reject all README hunks individually → back to HEAD version
    files = _files(rt.tracker.changes(task))
    all_hashes = [h["hash"] for h in files["README.md"]["hunks"]]
    res = rt.tracker.reject(task, "README.md", all_hashes)
    assert res["ok"] and res["reverted"] == len(all_hashes), res
    assert (repo / "README.md").read_text() == "# Demo\n\nhello\n"
    assert rt.tracker.changes(task)["files"] == []


def test_untracked_file_in_baseline_does_not_show_as_deleted(home: Path, repo: Path):
    """A file that was untracked when a task started belongs to its baseline.

    Regression: `git diff <baseline-tree>` alone reported such files as deleted because the
    real index never knew them; changes() now diffs through a throwaway index seeded from
    the baseline tree.
    """
    rt = mock_runtime(home)
    task1 = rt.create_task(workdir=str(repo))
    (repo / "extra.txt").write_text("hello\n")
    task2 = rt.create_task(workdir=str(repo))

    assert rt.tracker.changes(task2)["files"] == []
    files1 = _files(rt.tracker.changes(task1))
    assert files1["extra.txt"]["status"] == "A" and files1["extra.txt"]["adds"] == 1

    (repo / "extra.txt").write_text("hello\nworld\n")
    files2 = _files(rt.tracker.changes(task2))
    assert files2["extra.txt"]["status"] == "M" and files2["extra.txt"]["adds"] == 1
    assert files2["extra.txt"]["dels"] == 0


def test_reject_single_hunk_keeps_other_changes(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    base_lines = [f"line {i}" for i in range(1, 16)]
    (repo / "app.py").write_text("\n".join(base_lines) + "\n")
    subprocess.run(["git", "commit", "-qam", "longer file"], cwd=repo, check=True)
    # new baseline after the extra commit
    rt.tracker_rebaseline = None  # noqa: attribute only documents intent
    task = rt.create_task(workdir=str(repo))
    changed = list(base_lines)
    changed[1] = "line 2 changed"
    changed[12] = "line 13 changed"
    (repo / "app.py").write_text("\n".join(changed) + "\n")
    files = _files(rt.tracker.changes(task))
    hunks = files["app.py"]["hunks"]
    assert len(hunks) == 2
    res = rt.tracker.reject(task, "app.py", [hunks[0]["hash"]])
    assert res["ok"] and res["reverted"] == 1
    after = (repo / "app.py").read_text()
    assert "line 2\n" in after and "line 13 changed" in after


def test_changes_after_tool_edits_via_runtime(home: Path, repo: Path):
    """End-to-end: the mock model edits files → changes accumulate."""
    import asyncio

    from conftest import wait_idle

    async def run():
        rt = mock_runtime(home)
        task = rt.create_task(workdir=str(repo))
        await rt.send_message(task["id"], "mock:edit notes.md first line\\nsecond line")
        await wait_idle(rt, task["id"])
        files = _files(rt.tracker.changes(rt.db.get_task(task["id"])))
        assert files["notes.md"]["status"] == "A"
        assert (repo / "notes.md").read_text() == "first line\nsecond line\n"

    asyncio.run(run())


def test_snapshot_fallback_for_non_git_dir(home: Path):
    import asyncio

    rt = mock_runtime(home)
    proj = home.parent / "plain"
    proj.mkdir()
    (proj / "a.txt").write_text("alpha\n")
    (proj / "skip.bin").write_bytes(b"\x00\x01\x02")
    task = rt.create_task(workdir=str(proj))
    assert task["baseline"]["kind"] == "snapshot"
    (proj / "a.txt").write_text("alpha\nbeta\n")
    (proj / "b.txt").write_text("new file\n")
    files = _files(rt.tracker.changes(task))
    assert files["a.txt"]["status"] == "M" and files["a.txt"]["adds"] == 1
    assert files["b.txt"]["status"] == "A"
    newest = files["b.txt"]["hunks"][0]
    res = rt.tracker.reject(task, "b.txt", [newest["hash"]])
    assert res["ok"] and not (proj / "b.txt").exists()
    res = rt.tracker.reject_file(task, "a.txt")
    assert res["ok"] and (proj / "a.txt").read_text() == "alpha\n"
