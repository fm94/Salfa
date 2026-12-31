"""Task change tracking: baseline snapshot, diff vs baseline, per-hunk accept/reject.

Git repositories use a *baseline tree object* built with a throwaway index
(``GIT_INDEX_FILE`` + ``git add -A`` + ``git write-tree``) so the user's index and
working tree are never touched. Non-git folders fall back to a content snapshot under
``<SALFA_HOME>/snapshots/<task_id>/`` with a size-filtered manifest.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .diffutil import (
    make_added_file_hunks,
    parse_unified_diff,
    public_file,
    reverse_apply_hunk,
    unified_diff_text,
)
from .paths import Paths
from .util import clean_child_env, ensure_within, is_binary_bytes

SNAPSHOT_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".next", "target",
    ".idea", ".vscode", ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "coverage",
    ".playwright", "test-results", "playwright-report", ".cache", ".parcel-cache",
}
SNAPSHOT_MAX_FILE_BYTES = 512 * 1024
SNAPSHOT_MAX_FILES = 20_000
MAX_DIFF_CHARS = 3_000_000
# Inline full-file view in the Changes tab: cap the current content returned per file
# (matches the Files tab preview limit; the diff hunks are always complete).
MAX_CHANGE_CONTENT_BYTES = 600_000


class ChangeTracker:
    # Short TTL for API-level change/path caches. Mutations through Salfa invalidate
    # explicitly; the TTL only bounds staleness for edits made outside the app.
    CACHE_TTL_S = 10.0
    GIT_ROOT_TTL_S = 30.0

    def __init__(self, paths: Paths, db: Any = None):
        self.paths = paths
        self.db = db
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._cache_lock = threading.RLock()
        self._git_root_cache: dict[str, tuple[float, str | None]] = {}
        self._refresh_inflight: set[str] = set()
        self._task_locks: dict[str, threading.RLock] = {}
        self._epoch = 0
        # Deferred (background) baseline init: waiters block on the event until ready.
        self._baseline_events: dict[str, threading.Event] = {}

    # --- process helpers -------------------------------------------------
    @staticmethod
    def _run(args: list[str], *, cwd: str | None = None, env: dict[str, str] | None = None, input_text: str | None = None, timeout: float = 60.0) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                args,
                cwd=cwd,
                env=env if env is not None else clean_child_env(),
                input=input_text.encode("utf-8") if input_text is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
            )
            return proc.returncode, proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")
        except FileNotFoundError:
            return 127, "", "command not found"
        except subprocess.TimeoutExpired:
            return 124, "", "timed out"

    def _git(self, root: str, *args: str, env: dict[str, str] | None = None, timeout: float = 60.0) -> tuple[int, str, str]:
        return self._run(["git", "-C", root, "-c", "core.quotepath=false", "--no-pager", *args], env=env, timeout=timeout)

    @staticmethod
    def _has_git() -> bool:
        return shutil.which("git") is not None

    def git_root(self, workdir: str | Path) -> str | None:
        if not self._has_git():
            return None
        wd = Path(workdir)
        if not wd.is_dir():
            return None
        key = os.path.normcase(os.path.abspath(str(wd)))
        now = time.monotonic()
        with self._cache_lock:
            hit = self._git_root_cache.get(key)
        if hit and now - hit[0] < self.GIT_ROOT_TTL_S:
            return hit[1]
        rc, out, _ = self._run(["git", "-C", str(wd), "rev-parse", "--show-toplevel"])
        root = out.strip() if rc == 0 and out.strip() else None
        with self._cache_lock:
            self._git_root_cache[key] = (now, root)
        return root

    # --- cache / deferred baseline helpers -------------------------------
    def begin_baseline(self, task_id: str) -> None:
        """Mark a background baseline init as running for ``task_id``."""
        with self._cache_lock:
            self._baseline_events[task_id] = threading.Event()

    def finish_baseline(self, task_id: str, *, prime_empty: bool = False) -> None:
        """Release waiters; optionally seed the change cache with "no changes"."""
        with self._cache_lock:
            if prime_empty:
                self._cache[task_id] = (time.monotonic(), [])
            ev = self._baseline_events.pop(task_id, None)
        if ev is not None:
            ev.set()

    def wait_baseline(self, task_id: str, timeout: float = 180.0) -> None:
        with self._cache_lock:
            ev = self._baseline_events.get(task_id)
        if ev is not None:
            ev.wait(timeout)

    def invalidate(self, task_id: str | None = None) -> None:
        with self._cache_lock:
            self._epoch += 1
            self._refresh_inflight.clear()
            if task_id is None:
                self._cache.clear()
            else:
                self._cache.pop(task_id, None)

    def forget(self, task_id: str) -> None:
        """Drop all cached state for a deleted task (avoids retaining diffs forever)."""
        with self._cache_lock:
            self._cache.pop(task_id, None)
            self._baseline_events.pop(task_id, None)
            self._task_locks.pop(task_id, None)
            if len(self._git_root_cache) > 512:
                cutoff = time.monotonic() - self.GIT_ROOT_TTL_S
                for key, (seen, _root) in list(self._git_root_cache.items()):
                    if seen < cutoff:
                        self._git_root_cache.pop(key, None)

    # --- baseline --------------------------------------------------------
    def init_baseline(self, task_id: str, workdir: str) -> dict[str, Any]:
        wd = Path(workdir).expanduser().resolve()
        if not wd.is_dir():
            raise ValueError(f"working directory does not exist: {workdir}")
        root = self.git_root(wd)
        if root:
            base = self._git_baseline(root)
            if base:
                return base
        return self._snapshot_baseline(task_id, wd)

    def _git_baseline(self, root: str) -> dict[str, Any] | None:
        tmp = tempfile.mkdtemp(prefix="salfa-idx-")
        try:
            env = {**clean_child_env(), "GIT_INDEX_FILE": os.path.join(tmp, "index")}
            rc, _, _ = self._git(root, "add", "-A", env=env, timeout=120)
            if rc != 0:
                return None
            rc, out, _ = self._git(root, "write-tree", env=env)
            tree = out.strip()
            if rc != 0 or not tree:
                return None
            return {"kind": "git", "root": root, "tree": tree}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _walk_files(self, root: Path) -> list[Path]:
        out: list[Path] = []
        skip = SNAPSHOT_SKIP_DIRS
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            # Symlinks are not workspace content: following them would snapshot/read files outside.
            dirnames[:] = sorted(
                d for d in dirnames if d.lower() not in skip and not os.path.islink(os.path.join(dirpath, d))
            )
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                if p.is_symlink():
                    continue
                out.append(p)
                if len(out) >= SNAPSHOT_MAX_FILES:
                    return out
        return out

    def _snapshot_baseline(self, task_id: str, wd: Path) -> dict[str, Any]:
        snap_dir = self.paths.snapshots_dir / task_id
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)
        snap_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, dict[str, Any]] = {}
        made_dirs: set[Path] = set()
        for p in self._walk_files(wd):
            try:
                st = p.stat()
                if st.st_size > SNAPSHOT_MAX_FILE_BYTES:
                    continue
                raw = p.read_bytes()
            except OSError:
                continue
            if len(raw) > SNAPSHOT_MAX_FILE_BYTES or is_binary_bytes(raw):
                continue
            rel = str(p.relative_to(wd))
            manifest[rel] = {
                "hash": hashlib.sha256(raw).hexdigest(),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "ctime_ns": st.st_ctime_ns,
            }
            dest = snap_dir / "files" / rel
            parent = dest.parent
            if parent not in made_dirs:
                parent.mkdir(parents=True, exist_ok=True)
                made_dirs.add(parent)
            dest.write_bytes(raw)
        (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return {"kind": "snapshot", "root": str(wd), "snapshot_dir": str(snap_dir), "files": len(manifest)}

    # --- changes ---------------------------------------------------------
    def _task_lock(self, task_id: str) -> threading.RLock:
        with self._cache_lock:
            return self._task_locks.setdefault(task_id, threading.RLock())

    def _raw_files(
        self, task: dict[str, Any], *, use_cache: bool = False, refresh: bool = False, wait: bool = True,
    ) -> list[dict[str, Any]]:
        """All changed files vs the task baseline (no accepted-hunk filtering)."""
        task_id = task["id"]
        baseline = task.get("baseline") or {}
        if baseline.get("kind") == "pending":
            if not wait:
                return []
            self.wait_baseline(task_id)
            if self.db is not None:
                fresh = self.db.get_task(task_id)
                if fresh:
                    task = fresh
                    baseline = fresh.get("baseline") or {}
            if baseline.get("kind") == "pending":
                return []
        if use_cache and not refresh:
            with self._cache_lock:
                hit = self._cache.get(task_id)
            if hit and time.monotonic() - hit[0] < self.CACHE_TTL_S:
                return hit[1]
        # One full diff per task at a time: directory listings, the Changes tab and the
        # background refresh all share the result instead of running duplicate git scans.
        with self._task_lock(task_id):
            if use_cache and not refresh:
                with self._cache_lock:
                    hit = self._cache.get(task_id)
                if hit and time.monotonic() - hit[0] < self.CACHE_TTL_S:
                    return hit[1]
            if baseline.get("kind") == "git":
                data = self._git_changes(baseline)
            elif baseline.get("kind") == "snapshot":
                data = self._snapshot_changes(baseline)
            else:
                data = []
            if use_cache:
                with self._cache_lock:
                    self._cache[task_id] = (time.monotonic(), data)
            return data

    def _git_changes(self, baseline: dict[str, Any]) -> list[dict[str, Any]]:
        root, tree = baseline["root"], baseline["tree"]
        # Diff the baseline tree against a fresh tree of the working directory. Using a
        # throwaway empty index filled with `git add -A` means untracked files, deletions and
        # renames are all compared correctly (plain `git diff <tree>` treats files that were
        # untracked at baseline time as deleted, because the real index does not know them).
        # The index starts empty: `add -A` records the current worktree, and `diff --cached
        # tree` then compares tree → worktree (one subprocess fewer than seeding read-tree).
        tmp = tempfile.mkdtemp(prefix="salfa-cur-")
        try:
            env = {**clean_child_env(), "GIT_INDEX_FILE": os.path.join(tmp, "index")}
            rc_add, _, _ = self._git(root, "add", "-A", env=env, timeout=120)
            if rc_add == 0:
                rc, out, _err = self._git(
                    root, "diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", tree, "--",
                    env=env, timeout=120,
                )
                if rc == 0:
                    return parse_unified_diff(out) if out else []
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return self._git_changes_fallback(root, tree)

    def _git_changes_fallback(self, root: str, tree: str) -> list[dict[str, Any]]:
        rc, out, _err = self._git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3", "-M", tree, "--", timeout=120)
        files = parse_unified_diff(out) if rc == 0 and out else []
        known = {f["path"] for f in files} | {f.get("old_path") for f in files if f.get("old_path")}
        # Untracked files never appear in `git diff <tree>` — add them as new files.
        rc, st, _ = self._git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        if rc == 0 and st:
            for entry in st.split("\0"):
                if not entry.startswith("?? "):
                    continue
                rel = entry[3:]
                if rel in known:
                    continue
                p = Path(root) / rel
                if not p.is_file():
                    continue
                try:
                    raw = p.read_bytes()
                except OSError:
                    continue
                if len(raw) > SNAPSHOT_MAX_FILE_BYTES * 4:
                    files.append({"path": rel, "old_path": None, "status": "A", "binary": True, "hunks": []})
                    continue
                if is_binary_bytes(raw):
                    files.append({"path": rel, "old_path": None, "status": "A", "binary": True, "hunks": []})
                    continue
                text = raw.decode("utf-8", errors="replace")
                files.append({"path": rel, "old_path": None, "status": "A", "binary": False, "hunks": make_added_file_hunks(rel, text)})
        return files

    def _snapshot_changes(self, baseline: dict[str, Any]) -> list[dict[str, Any]]:
        root = Path(baseline["root"])
        snap_dir = Path(baseline["snapshot_dir"])
        try:
            manifest_raw: dict[str, Any] = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest_raw = {}
        # Old snapshots stored plain sha256 strings; new ones also carry stat metadata so
        # unchanged files are skipped without reading them (a stat-only pass is an order of
        # magnitude faster on Windows, where Defender scans every open/read).
        manifest: dict[str, str] = {}
        for rel, ent in manifest_raw.items():
            manifest[rel] = ent if isinstance(ent, str) else str((ent or {}).get("hash") or "")
        current: dict[str, tuple[Path, str, str | None]] = {}
        for p in self._walk_files(root):
            rel = str(p.relative_to(root))
            try:
                st = p.stat()
            except OSError:
                continue
            old_entry = manifest_raw.get(rel)
            if (
                isinstance(old_entry, dict)
                and old_entry.get("size") == st.st_size
                and old_entry.get("mtime_ns") == st.st_mtime_ns
                and old_entry.get("ctime_ns") == st.st_ctime_ns
            ):
                current[rel] = (p, str(old_entry.get("hash") or ""), None)
                continue
            if st.st_size > SNAPSHOT_MAX_FILE_BYTES:
                continue
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if len(raw) > SNAPSHOT_MAX_FILE_BYTES or is_binary_bytes(raw):
                continue
            current[rel] = (p, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8", errors="replace"))
        files: list[dict[str, Any]] = []
        for rel in sorted(set(manifest) | set(current)):
            old_hash = manifest.get(rel)
            cur = current.get(rel)
            p, new_hash, cached_text = (cur if cur is not None else (None, None, None))
            if old_hash == new_hash:
                continue
            status = "A" if old_hash is None else ("D" if new_hash is None else "M")
            old_path = snap_dir / "files" / rel
            try:
                old_text = old_path.read_text(encoding="utf-8", errors="replace") if old_path.exists() else ""
            except OSError:
                old_text = ""
            if p is None:
                new_text = ""
            elif cached_text is not None:
                new_text = cached_text
            else:
                try:
                    new_text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    new_text = ""
            diff_text = unified_diff_text(old_text, new_text, rel)
            parsed = parse_unified_diff(diff_text)
            entry = parsed[0] if parsed else {"path": rel, "old_path": None, "status": status, "binary": False, "hunks": []}
            entry["status"] = status
            files.append(entry)
        return files

    def _content_fields(self, task: dict[str, Any], pub: dict[str, Any]) -> dict[str, Any]:
        """Full current file content for the Changes tab's inline full-file view."""
        if pub.get("binary"):
            return {"content": None, "content_truncated": False, "content_error": ""}
        if pub.get("status") == "D":
            # Deleted file: the removed lines are all in its hunks; nothing on disk to show.
            return {"content": "", "content_truncated": False, "content_error": ""}
        try:
            raw = self._target_path(task, pub["path"]).read_bytes()
        except Exception as exc:  # noqa: BLE001 - show a message instead of failing the list
            return {"content": None, "content_truncated": False, "content_error": str(exc)}
        truncated = len(raw) > MAX_CHANGE_CONTENT_BYTES
        text = raw[:MAX_CHANGE_CONTENT_BYTES].decode("utf-8", errors="replace")
        return {"content": text, "content_truncated": truncated, "content_error": ""}

    def changes(
        self, task: dict[str, Any], *, include_accepted: bool = False, include_content: bool = False,
        use_cache: bool = False, refresh: bool = False, wait: bool = True,
    ) -> dict[str, Any]:
        """Pending changes for the task (accepted hunks filtered out by default).

        ``include_content`` adds the current full text of every non-binary file
        (``content``/``content_truncated``/``content_error``) so the Changes tab can show the
        whole file with the pending hunks inline. It is opt-in: periodic/lightweight callers
        (``emit_files_changed``, ``changed_paths``) do not read file contents.
        """
        accepted = set()
        if self.db is not None and not include_accepted:
            accepted = self.db.accepted_hunks(task["id"])
        raw = self._raw_files(task, use_cache=use_cache, refresh=refresh, wait=wait)
        out_files: list[dict[str, Any]] = []
        total_adds = total_dels = 0
        for f in raw:
            pub = public_file(f)
            had_hunks = bool(pub["hunks"])
            if not include_accepted and accepted:
                pub["hunks"] = [h for h in pub["hunks"] if (f["path"], h["hash"]) not in accepted]
                pub["adds"] = sum(h["adds"] for h in pub["hunks"])
                pub["dels"] = sum(h["dels"] for h in pub["hunks"])
                # Every hunk was accepted → nothing left to review for this file.
                if had_hunks and not pub["hunks"]:
                    continue
            pub["hunks"].sort(key=lambda h: (int(h.get("new_start") or 0), int(h.get("old_start") or 0)))
            if include_content:
                pub.update(self._content_fields(task, pub))
            out_files.append(pub)
            total_adds += pub["adds"]
            total_dels += pub["dels"]
        out_files.sort(key=lambda x: x["path"])
        return {
            "task_id": task["id"],
            "files": out_files,
            "summary": {"files": len(out_files), "adds": total_adds, "dels": total_dels},
            "baseline_kind": (task.get("baseline") or {}).get("kind"),
        }

    def changed_paths(
        self, task: dict[str, Any], *, use_cache: bool = False, refresh: bool = False, wait: bool = True,
    ) -> set[str]:
        return {
            f["path"]
            for f in self._raw_files(task, use_cache=use_cache, refresh=refresh, wait=wait)
        }

    def changed_paths_cached(self, task: dict[str, Any]) -> set[str]:
        """Changed paths for latency-sensitive directory listings.

        Returns the fresh cache when possible, otherwise the last known stale value
        immediately and refreshes the diff vs baseline in a daemon thread. Directory
        listings must never wait for a full-repository git diff (seconds on Windows).
        """
        task_id = task["id"]
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(task_id)
            if hit and now - hit[0] < self.CACHE_TTL_S:
                return {f["path"] for f in hit[1]}
            stale = {f["path"] for f in hit[1]} if hit else set()
            if task_id in self._refresh_inflight:
                return stale
            self._refresh_inflight.add(task_id)
            epoch = self._epoch

        def _refresh() -> None:
            try:
                data = self._raw_files(task, use_cache=True)
                with self._cache_lock:
                    if self._epoch == epoch:
                        self._cache[task_id] = (time.monotonic(), data)
            except Exception:  # noqa: BLE001 - listings stay usable without change dots
                pass
            finally:
                with self._cache_lock:
                    self._refresh_inflight.discard(task_id)

        threading.Thread(target=_refresh, name=f"salfa-changes-{task_id}", daemon=True).start()
        return stale

    # --- accept / reject -------------------------------------------------
    def _target_path(self, task: dict[str, Any], path: str) -> Path:
        baseline = task.get("baseline") or {}
        root = baseline.get("root") or task["workdir"]
        return ensure_within(Path(root), Path(path))

    def accept(self, task: dict[str, Any], path: str, hashes: list[str]) -> dict[str, Any]:
        if self.db is None:
            return {"ok": False, "error": "persistence unavailable"}
        raw = self._find_raw(task, path)
        if raw is None:
            return {"ok": False, "error": f"{path} has no pending changes"}
        known = {h["hash"] for h in raw.get("hunks") or []}
        to_accept = [h for h in hashes if h in known]
        if not to_accept:
            return {"ok": False, "error": "no matching hunks to accept"}
        self.db.accept_hunks(task["id"], path, to_accept)
        return {"ok": True, "accepted": len(to_accept)}

    def accept_file(self, task: dict[str, Any], path: str) -> dict[str, Any]:
        raw = self._find_raw(task, path)
        if raw is None:
            return {"ok": False, "error": f"{path} has no pending changes"}
        hashes = [h["hash"] for h in raw.get("hunks") or []]
        if self.db is not None:
            self.db.accept_hunks(task["id"], path, hashes)
        return {"ok": True, "accepted": len(hashes)}

    def reject(self, task: dict[str, Any], path: str, hashes: list[str]) -> dict[str, Any]:
        """Reverse-apply selected hunks to the working file."""
        raw = self._find_raw(task, path)
        if raw is None:
            return {"ok": False, "error": f"{path} has no pending changes"}
        wanted = set(hashes)
        hunks = [h for h in raw.get("hunks") or [] if h["hash"] in wanted]
        if not hunks:
            return {"ok": False, "error": "no matching hunks to reject"}
        target = self._target_path(task, path)
        exists = target.is_file()
        if not exists and raw.get("status") != "D":
            return {"ok": False, "error": f"file not found: {path}"}
        try:
            raw_bytes = target.read_bytes() if exists else b""
        except OSError as exc:
            return {"ok": False, "error": f"could not read {path}: {exc}"}
        # Work in LF space for hunk matching, then write back with the file's original
        # dominant line ending (Path.read_text/write_text would silently rewrite CRLF files).
        original = raw_bytes.decode("utf-8", errors="replace")
        crlf = "\r\n" in original
        content = original.replace("\r\n", "\n") if crlf else original
        reverted = 0
        errors: list[str] = []
        for h in sorted(hunks, key=lambda x: (-int(x["new_start"]), x["hash"]), reverse=False):
            new_content, err = reverse_apply_hunk(content, h)
            if err:
                errors.append(err)
                continue
            content = new_content
            reverted += 1
        if reverted:
            if raw.get("status") == "A" and not content.strip():
                try:
                    target.unlink()
                except OSError:
                    pass
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                out = content.replace("\n", "\r\n") if crlf else content
                target.write_bytes(out.encode("utf-8"))
            self.invalidate(task["id"])
        return {"ok": not errors, "reverted": reverted, "errors": errors}

    def reject_file(self, task: dict[str, Any], path: str) -> dict[str, Any]:
        """Restore a file to its exact baseline content (or delete it if it was added)."""
        raw = self._find_raw(task, path)
        if raw is None:
            return {"ok": False, "error": f"{path} has no pending changes"}
        baseline = task.get("baseline") or {}
        target = self._target_path(task, path)
        if baseline.get("kind") == "git":
            rc, out, _ = self._run(["git", "-C", baseline["root"], "-c", "core.quotepath=false", "show", f"{baseline['tree']}:{path}"], timeout=60)
            existed = rc == 0
            data = out.encode("utf-8") if existed else b""
            if raw.get("old_path") and raw.get("old_path") != path:
                # rename: restore old path, drop new path
                old_target = self._target_path(task, raw["old_path"])
                rc2, out2, _ = self._run(["git", "-C", baseline["root"], "-c", "core.quotepath=false", "show", f"{baseline['tree']}:{raw['old_path']}"], timeout=60)
                if rc2 == 0:
                    old_target.parent.mkdir(parents=True, exist_ok=True)
                    old_target.write_bytes(out2.encode("utf-8"))
                try:
                    target.unlink()
                except OSError:
                    pass
                return {"ok": True}
        else:
            src = Path(baseline.get("snapshot_dir") or "") / "files" / path
            existed = src.is_file()
            data = src.read_bytes() if existed else b""
        if existed:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        else:
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
        self.invalidate(task["id"])
        return {"ok": True}

    def _find_raw(self, task: dict[str, Any], path: str) -> dict[str, Any] | None:
        for f in self._raw_files(task):
            if f["path"] == path:
                return f
        return None
