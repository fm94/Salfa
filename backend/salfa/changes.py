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
from .util import ensure_within

SNAPSHOT_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".next", "target",
    ".idea", ".vscode", ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "coverage",
    ".playwright", "test-results", "playwright-report", ".cache", ".parcel-cache",
}
SNAPSHOT_MAX_FILE_BYTES = 512 * 1024
SNAPSHOT_MAX_FILES = 20_000
BINARY_SNIFF = 8192
MAX_DIFF_CHARS = 3_000_000
# Inline full-file view in the Changes tab: cap the current content returned per file
# (matches the Files tab preview limit; the diff hunks are always complete).
MAX_CHANGE_CONTENT_BYTES = 600_000


class ChangeTracker:
    def __init__(self, paths: Paths, db: Any = None):
        self.paths = paths
        self.db = db

    # --- process helpers -------------------------------------------------
    @staticmethod
    def _run(args: list[str], *, cwd: str | None = None, env: dict[str, str] | None = None, input_text: str | None = None, timeout: float = 60.0) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                args,
                cwd=cwd,
                env=env,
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
        rc, out, _ = self._run(["git", "-C", str(wd), "rev-parse", "--show-toplevel"])
        if rc == 0 and out.strip():
            return out.strip()
        return None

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
            env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmp, "index")}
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
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SNAPSHOT_SKIP_DIRS)
            for fn in sorted(filenames):
                out.append(Path(dirpath) / fn)
                if len(out) >= SNAPSHOT_MAX_FILES:
                    return out
        return out

    @staticmethod
    def _is_binary_bytes(raw: bytes) -> bool:
        return b"\x00" in raw[:BINARY_SNIFF]

    def _snapshot_baseline(self, task_id: str, wd: Path) -> dict[str, Any]:
        snap_dir = self.paths.snapshots_dir / task_id
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)
        snap_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, str] = {}
        for p in self._walk_files(wd):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if len(raw) > SNAPSHOT_MAX_FILE_BYTES or self._is_binary_bytes(raw):
                continue
            rel = str(p.relative_to(wd))
            manifest[rel] = hashlib.sha256(raw).hexdigest()
            dest = snap_dir / "files" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        (snap_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return {"kind": "snapshot", "root": str(wd), "snapshot_dir": str(snap_dir), "files": len(manifest)}

    # --- changes ---------------------------------------------------------
    def _raw_files(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        """All changed files vs the task baseline (no accepted-hunk filtering)."""
        baseline = task.get("baseline") or {}
        if baseline.get("kind") == "git":
            return self._git_changes(baseline)
        if baseline.get("kind") == "snapshot":
            return self._snapshot_changes(baseline)
        return []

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
            env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmp, "index")}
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
                if self._is_binary_bytes(raw):
                    files.append({"path": rel, "old_path": None, "status": "A", "binary": True, "hunks": []})
                    continue
                text = raw.decode("utf-8", errors="replace")
                files.append({"path": rel, "old_path": None, "status": "A", "binary": False, "hunks": make_added_file_hunks(rel, text)})
        return files

    def _snapshot_changes(self, baseline: dict[str, Any]) -> list[dict[str, Any]]:
        root = Path(baseline["root"])
        snap_dir = Path(baseline["snapshot_dir"])
        try:
            manifest: dict[str, str] = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        # Hash while scanning so each file is read once here (previously hashes were recomputed
        # in a second pass over the whole tree).
        current: dict[str, tuple[Path, str]] = {}
        for p in self._walk_files(root):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if len(raw) > SNAPSHOT_MAX_FILE_BYTES or self._is_binary_bytes(raw):
                continue
            current[str(p.relative_to(root))] = (p, hashlib.sha256(raw).hexdigest())
        files: list[dict[str, Any]] = []
        for rel in sorted(set(manifest) | set(current)):
            old_hash = manifest.get(rel)
            cur = current.get(rel)
            p, new_hash = (cur if cur is not None else (None, None))
            if old_hash == new_hash:
                continue
            status = "A" if old_hash is None else ("D" if new_hash is None else "M")
            old_path = snap_dir / "files" / rel
            try:
                old_text = old_path.read_text(encoding="utf-8", errors="replace") if old_path.exists() else ""
            except OSError:
                old_text = ""
            try:
                new_text = p.read_text(encoding="utf-8", errors="replace") if p else ""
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
        raw = self._raw_files(task)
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

    def changed_paths(self, task: dict[str, Any]) -> set[str]:
        return {f["path"] for f in self.changes(task, include_accepted=True)["files"]}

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
            content = target.read_text(encoding="utf-8", errors="replace") if exists else ""
        except OSError as exc:
            return {"ok": False, "error": f"could not read {path}: {exc}"}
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
                target.write_text(content, encoding="utf-8")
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
        return {"ok": True}

    def _find_raw(self, task: dict[str, Any], path: str) -> dict[str, Any] | None:
        for f in self._raw_files(task):
            if f["path"] == path:
                return f
        return None
