"""Repository review (SourceTree-style): status, branches, stashes, commits, diffs."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from .diffutil import make_added_file_hunks, parse_unified_diff, public_file
from .util import truncate_text

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_DIFF_CHARS = 3_000_000
_MISSING = object()


def _git(root: str, *args: str, timeout: float = 60.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", root, "-c", "core.quotepath=false", "--no-pager", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")
    except FileNotFoundError:
        return 127, "", "git is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def _ref_ok(root: str, ref: str) -> bool:
    if not ref or ref.startswith("-"):
        return False
    rc, _, _ = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return rc == 0


class ReviewService:
    def __init__(self) -> None:
        pass

    def _repo_root(self, path: str) -> tuple[str | None, str | None]:
        """Return (repo_root, error)."""
        if shutil.which("git") is None:
            return None, "git is not installed on the backend host"
        p = Path(path or "").expanduser()
        if not p.exists():
            return None, f"path does not exist: {path}"
        if not p.is_dir():
            return None, f"not a directory: {path}"
        rc, out, err = _git(str(p), "rev-parse", "--show-toplevel")
        if rc != 0 or not out.strip():
            return None, "not a git repository"
        return out.strip(), None

    # --- status ----------------------------------------------------------
    def status(self, path: str) -> dict[str, Any]:
        root, err = self._repo_root(path)
        base: dict[str, Any] = {
            "path": str(Path(path).expanduser()) if path else "",
            "is_git": False,
            "repo_root": None,
            "error": err,
            "branch": None,
            "detached": False,
            "head": None,
            "head_subject": None,
            "dirty": False,
            "working_copy": [],
            "branches": [],
            "stashes": [],
            "commits": [],
        }
        if not root:
            return base
        base["is_git"] = True
        base["repo_root"] = root
        base["error"] = None

        rc, out, _ = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
        if rc == 0 and out.strip():
            base["branch"] = out.strip()
        else:
            base["detached"] = True

        rc, out, _ = _git(root, "rev-parse", "--short", "HEAD")
        if rc == 0 and out.strip():
            base["head"] = out.strip()
            rc2, subj, _ = _git(root, "log", "-1", "--format=%s")
            if rc2 == 0:
                base["head_subject"] = subj.strip()

        working, dirty = self._working_copy(root)
        base["working_copy"] = working
        base["dirty"] = dirty

        # branches
        rc, out, _ = _git(root, "for-each-ref", "refs/heads", "--format=%(refname:short)	%(objectname:short)	%(committerdate:unix)	%(subject)	%(HEAD)", "--sort=-committerdate")
        if rc == 0:
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) < 5:
                    continue
                base["branches"].append(
                    {
                        "name": parts[0],
                        "sha": parts[1],
                        "date": float(parts[2] or 0),
                        "subject": parts[3],
                        "current": parts[4].strip() == "*",
                    }
                )

        # stashes
        rc, out, _ = _git(root, "stash", "list", "--format=%gd	%ct	%gs")
        if rc == 0:
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                base["stashes"].append({"ref": parts[0], "date": float(parts[1] or 0), "message": parts[2]})

        # recent commits
        rc, out, _ = _git(root, "log", "-n", "60", "--format=%H	%h	%ct	%an	%s	%D")
        if rc == 0:
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) < 6:
                    continue
                base["commits"].append(
                    {
                        "sha": parts[0],
                        "short": parts[1],
                        "date": float(parts[2] or 0),
                        "author": parts[3],
                        "subject": parts[4],
                        "refs": [r.strip() for r in parts[5].split(",") if r.strip()],
                    }
                )
        return base

    def _working_copy(self, root: str) -> tuple[list[dict[str, Any]], bool]:
        rc, out, _ = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        if rc != 0 or not out:
            return [], False
        parts = out.split("\0")
        entries: list[dict[str, Any]] = []
        i = 0
        while i < len(parts):
            item = parts[i]
            i += 1
            if len(item) < 4:
                continue
            x, y, path = item[0], item[1], item[3:]
            old_path = None
            if x in ("R", "C") or y in ("R", "C"):
                if i < len(parts):
                    old_path = parts[i]
                    i += 1
            untracked = x == "?" and y == "?"
            ignored = x == "!" and y == "!"
            if ignored:
                continue
            if untracked:
                status = "A"
            elif "D" in (x, y):
                status = "D"
            elif "R" in (x, y):
                status = "R"
            elif "A" in (x, y) or "C" in (x, y):
                status = "A"
            else:
                status = "M"
            staged = (not untracked) and x not in (" ", "?")
            entries.append(
                {
                    "path": path,
                    "old_path": old_path,
                    "status": status,
                    "xy": x + y,
                    "staged": bool(staged),
                    "untracked": untracked,
                    "has_worktree_changes": y not in (" ", "?"),
                }
            )
        return entries, bool(entries)

    # --- diffs -----------------------------------------------------------
    def diff(self, path: str, mode: str, *, base: str | None = None, head: str | None = None, ref: str | None = None) -> dict[str, Any]:
        root, err = self._repo_root(path)
        if not root:
            return {"ok": False, "error": err or "not a git repository", "files": [], "label": "", "mode": mode}
        mode = (mode or "working").lower()
        if mode == "working":
            return self._diff_working(root)
        if mode == "branch":
            return self._diff_branch(root, base or "", head or "")
        if mode == "stash":
            return self._diff_stash(root, ref or "stash@{0}")
        if mode == "commit":
            return self._diff_commit(root, ref or "")
        return {"ok": False, "error": f"unknown diff mode: {mode}", "files": [], "label": "", "mode": mode}

    def _diff_working(self, root: str) -> dict[str, Any]:
        base_ref = "HEAD" if _ref_ok(root, "HEAD") else EMPTY_TREE
        rc, out, err = _git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", base_ref, "--", timeout=120)
        if rc != 0:
            return {"ok": False, "error": err.strip() or "git diff failed", "files": [], "label": "Working copy", "mode": "working"}
        files = parse_unified_diff(truncate_text(out, MAX_DIFF_CHARS)[0])
        # untracked files → new-file diffs
        working, _ = self._working_copy(root)
        known = {f["path"] for f in files}
        for entry in working:
            if not entry["untracked"] or entry["path"] in known:
                continue
            p = Path(root) / entry["path"]
            try:
                raw = p.read_bytes() if p.is_file() else b""
            except OSError:
                continue
            if b"\x00" in raw[:8192] or len(raw) > 2_000_000:
                files.append({"path": entry["path"], "old_path": None, "status": "A", "binary": True, "hunks": []})
                continue
            text = raw.decode("utf-8", errors="replace")
            files.append({"path": entry["path"], "old_path": None, "status": "A", "binary": False, "hunks": make_added_file_hunks(entry["path"], text)})
        files.sort(key=lambda f: f["path"])
        label = f"Working copy — {len(files)} file{'s' if len(files) != 1 else ''} vs {'HEAD' if base_ref == 'HEAD' else 'empty tree'}"
        return {"ok": True, "label": label, "mode": "working", "files": [public_file(f) for f in files], "summary": _summary(files)}

    def _diff_branch(self, root: str, base: str, head: str) -> dict[str, Any]:
        if not base or not head:
            return {"ok": False, "error": "pick a base branch and a branch to compare", "files": [], "label": "", "mode": "branch"}
        if not _ref_ok(root, base):
            return {"ok": False, "error": f"unknown branch or commit: {base}", "files": [], "label": "", "mode": "branch"}
        if not _ref_ok(root, head):
            return {"ok": False, "error": f"unknown branch or commit: {head}", "files": [], "label": "", "mode": "branch"}
        rc_mb, _, _ = _git(root, "merge-base", base, head)
        rng = f"{base}...{head}" if rc_mb == 0 else f"{base}..{head}"
        rc, out, err = _git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", rng, "--", timeout=120)
        if rc != 0:
            return {"ok": False, "error": err.strip() or "git diff failed", "files": [], "label": "", "mode": "branch"}
        files = parse_unified_diff(truncate_text(out, MAX_DIFF_CHARS)[0])
        rc_c, count, _ = _git(root, "rev-list", "--count", f"{base}..{head}")
        label = f"{base} → {head}" + (f" · {count.strip()} commit{'s' if count.strip() != '1' else ''}" if rc_c == 0 else "")
        return {"ok": True, "label": label, "mode": "branch", "base": base, "head": head, "files": [public_file(f) for f in files], "summary": _summary(files)}

    def _diff_stash(self, root: str, ref: str) -> dict[str, Any]:
        if not ref or ref.startswith("-"):
            return {"ok": False, "error": "invalid stash reference", "files": [], "label": "", "mode": "stash"}
        rc, out, err = _git(root, "stash", "show", "-p", "--no-color", "--include-untracked", ref, timeout=120)
        if rc != 0:
            rc, out, err = _git(root, "stash", "show", "-p", "--no-color", ref, timeout=120)
        if rc != 0:
            return {"ok": False, "error": err.strip() or "git stash show failed", "files": [], "label": ref, "mode": "stash"}
        files = parse_unified_diff(truncate_text(out, MAX_DIFF_CHARS)[0])
        message = ref
        rc_l, lst, _ = _git(root, "stash", "list", "--format=%gd	%gs")
        if rc_l == 0:
            for line in lst.splitlines():
                parts = line.split("\t", 1)
                if len(parts) == 2 and parts[0] == ref:
                    message = f"{ref} — {parts[1]}"
        return {"ok": True, "label": message, "mode": "stash", "ref": ref, "files": [public_file(f) for f in files], "summary": _summary(files)}

    def _diff_commit(self, root: str, sha: str) -> dict[str, Any]:
        if not sha or sha.startswith("-") or not _ref_ok(root, sha):
            return {"ok": False, "error": f"unknown commit: {sha}", "files": [], "label": "", "mode": "commit"}
        rc, out, err = _git(root, "show", "--no-color", "--no-ext-diff", "--no-textconv", "--format=", "--patch", "-U3", "-M", sha, "--", timeout=120)
        if rc != 0:
            return {"ok": False, "error": err.strip() or "git show failed", "files": [], "label": "", "mode": "commit"}
        files = parse_unified_diff(truncate_text(out, MAX_DIFF_CHARS)[0])
        meta: dict[str, Any] = {"sha": sha}
        rc_m, m, _ = _git(root, "show", "-s", "--format=%H	%h	%ct	%an	%s", sha)
        if rc_m == 0 and m.strip():
            parts = m.strip("\n").split("\t")
            if len(parts) >= 5:
                meta = {"sha": parts[0], "short": parts[1], "date": float(parts[2] or 0), "author": parts[3], "subject": parts[4]}
        rc_b, body, _ = _git(root, "show", "-s", "--format=%b", sha)
        if rc_b == 0 and body.strip():
            meta["body"] = body.strip()
        label = f"{meta.get('short', sha[:7])} — {meta.get('subject', '')}".strip(" —")
        return {"ok": True, "label": label, "mode": "commit", "ref": sha, "commit": meta, "files": [public_file(f) for f in files], "summary": _summary(files)}


def _summary(files: list[dict[str, Any]]) -> dict[str, int]:
    adds = dels = 0
    for f in files:
        for h in f.get("hunks") or []:
            adds += sum(1 for ln in h["lines"] if ln["t"] == "+")
            dels += sum(1 for ln in h["lines"] if ln["t"] == "-")
    return {"files": len(files), "adds": adds, "dels": dels}
