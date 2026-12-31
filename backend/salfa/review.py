"""Repository review (SourceTree-style): status, branches, stashes, commits, diffs."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .diffutil import make_added_file_hunks, parse_unified_diff, public_file
from .util import clean_child_env, truncate_text

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_DIFF_CHARS = 3_000_000


def _git(root: str, *args: str, timeout: float = 60.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", root, "-c", "core.quotepath=false", "--no-pager", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=clean_child_env(),
        )
        return proc.returncode, proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")
    except FileNotFoundError:
        return 127, "", "git is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def _git_many(root: str, commands: list[tuple[str, ...]]) -> list[tuple[int, str, str]]:
    """Run independent read-only git commands concurrently (one process-spawn wave)."""
    if not commands:
        return []
    workers = max(1, min(len(commands), 8))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="salfa-review") as pool:
        futures = [pool.submit(_git, root, *args) for args in commands]
        return [f.result() for f in futures]


def _ref_ok(root: str, ref: str) -> bool:
    if not ref or ref.startswith("-"):
        return False
    rc, _, _ = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return rc == 0


def _parse_working_copy(out: str) -> tuple[list[dict[str, Any]], bool]:
    if not out:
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


class ReviewService:
    CACHE_TTL_S = 6.0
    ROOT_TTL_S = 15.0

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
        self._roots: dict[str, tuple[float, tuple[str | None, str | None]]] = {}

    # --- cache -----------------------------------------------------------
    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()
            self._roots.clear()

    def _cached(self, key: tuple[Any, ...], refresh: bool) -> dict[str, Any] | None:
        if refresh:
            return None
        with self._lock:
            hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.CACHE_TTL_S:
            return hit[1]
        return None

    def _store(self, key: tuple[Any, ...], value: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._cache[key] = (time.monotonic(), value)
        return value

    def _repo_root(self, path: str) -> tuple[str | None, str | None]:
        """Return (repo_root, error). Cached briefly: tabs ask for status and diff separately."""
        raw = path or ""
        key = os.path.normcase(os.path.abspath(os.path.expanduser(raw))) if raw else ""
        if key:
            with self._lock:
                hit = self._roots.get(key)
            if hit and time.monotonic() - hit[0] < self.ROOT_TTL_S:
                return hit[1]
        result = self._repo_root_uncached(raw)
        if key:
            with self._lock:
                self._roots[key] = (time.monotonic(), result)
        return result

    def _repo_root_uncached(self, path: str) -> tuple[str | None, str | None]:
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
    def status(self, path: str, *, refresh: bool = False) -> dict[str, Any]:
        key = ("status", str(Path(path).expanduser()) if path else "")
        cached = self._cached(key, refresh)
        if cached is not None:
            return cached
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
            return self._store(key, base)
        base["is_git"] = True
        base["repo_root"] = root
        base["error"] = None

        # One parallel wave instead of 7 sequential git processes (on Windows each spawn costs
        # a few hundred ms with Defender scanning).
        results = _git_many(
            root,
            [
                ("symbolic-ref", "--short", "-q", "HEAD"),
                ("rev-parse", "--short", "HEAD"),
                ("log", "-1", "--format=%s"),
                ("status", "--porcelain=v1", "-z", "--untracked-files=all"),
                (
                    "for-each-ref",
                    "refs/heads",
                    "--format=%(refname:short)	%(objectname:short)	%(committerdate:unix)	%(subject)	%(HEAD)",
                    "--sort=-committerdate",
                ),
                ("stash", "list", "--format=%gd	%ct	%gs"),
                ("log", "-n", "60", "--format=%H	%h	%ct	%an	%s	%D"),
            ],
        )
        (rc, out, _), (rc_h, out_h, _), (rc_s, out_s, _), (rc_w, out_w, _), \
            (rc_b, out_b, _), (rc_st, out_st, _), (rc_c, out_c, _) = results

        if rc == 0 and out.strip():
            base["branch"] = out.strip()
        else:
            base["detached"] = True
        if rc_h == 0 and out_h.strip():
            base["head"] = out_h.strip()
            if rc_s == 0:
                base["head_subject"] = out_s.strip()

        working: list[dict[str, Any]] = []
        dirty = False
        if rc_w == 0:
            working, dirty = _parse_working_copy(out_w)
        base["working_copy"] = working
        base["dirty"] = dirty

        if rc_b == 0:
            for line in out_b.splitlines():
                parts = line.split("	")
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
        if rc_st == 0:
            for line in out_st.splitlines():
                parts = line.split("	")
                if len(parts) < 3:
                    continue
                base["stashes"].append({"ref": parts[0], "date": float(parts[1] or 0), "message": parts[2]})
        if rc_c == 0:
            for line in out_c.splitlines():
                parts = line.split("	")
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
        return self._store(key, base)

    def _working_copy(self, root: str) -> tuple[list[dict[str, Any]], bool]:
        rc, out, _ = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        if rc != 0 or not out:
            return [], False
        return _parse_working_copy(out)

    # --- diffs -----------------------------------------------------------
    def diff(
        self, path: str, mode: str, *, base: str | None = None, head: str | None = None, ref: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        mode = (mode or "working").lower()
        key = ("diff", str(Path(path).expanduser()) if path else "", mode, base or "", head or "", ref or "")
        cached = self._cached(key, refresh)
        if cached is not None:
            return cached
        root, err = self._repo_root(path)
        if not root:
            return self._store(key, {"ok": False, "error": err or "not a git repository", "files": [], "label": "", "mode": mode})
        if mode == "working":
            return self._store(key, self._diff_working(root))
        if mode == "branch":
            return self._store(key, self._diff_branch(root, base or "", head or ""))
        if mode == "stash":
            return self._store(key, self._diff_stash(root, ref or "stash@{0}"))
        if mode == "commit":
            return self._store(key, self._diff_commit(root, ref or ""))
        return self._store(key, {"ok": False, "error": f"unknown diff mode: {mode}", "files": [], "label": "", "mode": mode})

    def _diff_working(self, root: str) -> dict[str, Any]:
        diff_args = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", "HEAD", "--")
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="salfa-review") as pool:
            fut_diff = pool.submit(_git, root, *diff_args, timeout=120)
            fut_status = pool.submit(_git, root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
            rc, out, err = fut_diff.result()
            rc_w, out_w, _ = fut_status.result()
        base_ref = "HEAD"
        if rc != 0:
            # Unborn HEAD (no commits yet): diff against Git's empty tree.
            rc_e, out_e, err_e = _git(
                root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", EMPTY_TREE, "--", timeout=120,
            )
            if rc_e == 0:
                rc, out, err = rc_e, out_e, err_e
                base_ref = EMPTY_TREE
            else:
                return {"ok": False, "error": err.strip() or "git diff failed", "files": [], "label": "Working copy", "mode": "working"}
        files = parse_unified_diff(truncate_text(out, MAX_DIFF_CHARS)[0])
        # untracked files → new-file diffs
        working, _ = _parse_working_copy(out_w) if rc_w == 0 else ([], False)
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
