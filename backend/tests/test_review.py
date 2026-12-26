"""Review service: repo status, working diff, branches, stash, commits."""

from __future__ import annotations

import subprocess
from pathlib import Path

from salfa.review import ReviewService


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def test_status_and_diffs(repo: Path):
    # feature branch with a commit
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "feature.txt").write_text("feature work\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add feature")
    git(repo, "checkout", "-q", "main")
    (repo / "main.txt").write_text("main work\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main commit")
    # stash on main
    (repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n")
    git(repo, "stash", "push", "-q", "-m", "wip tweak")
    # working copy changes: modified tracked + untracked
    (repo / "README.md").write_text("# Demo\n\nhello world\n")
    (repo / "scratch.txt").write_text("untracked\n")

    svc = ReviewService()
    st = svc.status(str(repo))
    assert st["is_git"] and st["error"] is None
    assert st["branch"] == "main" and st["head"]
    assert st["dirty"] is True
    wc = {e["path"]: e for e in st["working_copy"]}
    assert wc["README.md"]["status"] == "M"
    assert wc["scratch.txt"]["untracked"] is True and wc["scratch.txt"]["status"] == "A"
    branches = {b["name"] for b in st["branches"]}
    assert {"main", "feature"} <= branches
    assert next(b for b in st["branches"] if b["name"] == "main")["current"] is True
    assert len(st["stashes"]) == 1 and "wip tweak" in st["stashes"][0]["message"]
    assert st["commits"] and st["commits"][0]["subject"] == "main commit"

    # working diff includes tracked + untracked
    d = svc.diff(str(repo), "working")
    assert d["ok"]
    paths = {f["path"] for f in d["files"]}
    assert {"README.md", "scratch.txt"} <= paths
    scratch = next(f for f in d["files"] if f["path"] == "scratch.txt")
    assert scratch["status"] == "A" and scratch["hunks"][0]["lines"][0]["text"] == "untracked"

    # branch compare
    d = svc.diff(str(repo), "branch", base="main", head="feature")
    assert d["ok"], d
    paths = {f["path"] for f in d["files"]}
    assert "feature.txt" in paths and "main.txt" not in paths
    assert "1 commit" in d["label"]

    # invalid branch
    d = svc.diff(str(repo), "branch", base="main", head="nope")
    assert not d["ok"] and "unknown branch" in d["error"]

    # stash diff
    d = svc.diff(str(repo), "stash", ref=st["stashes"][0]["ref"])
    assert d["ok"]
    stash_file = next(f for f in d["files"] if f["path"] == "app.py")
    assert any("+ 1" in ln["text"] or "return a + b + 1" in ln["text"] for h in stash_file["hunks"] for ln in h["lines"])

    # commit diff + metadata
    sha = st["commits"][0]["sha"]
    d = svc.diff(str(repo), "commit", ref=sha)
    assert d["ok"] and d["commit"]["subject"] == "main commit"
    assert {f["path"] for f in d["files"]} == {"main.txt"}


def test_non_git_directory(tmp_path: Path):
    svc = ReviewService()
    st = svc.status(str(tmp_path))
    assert st["is_git"] is False
    assert "not a git repository" in (st["error"] or "")
    d = svc.diff(str(tmp_path), "working")
    assert d["ok"] is False


def test_missing_path(tmp_path: Path):
    st = ReviewService().status(str(tmp_path / "missing"))
    assert st["is_git"] is False and "does not exist" in st["error"]
