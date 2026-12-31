"""Git branch information for every folder in a task workspace.

Powers the status-bar branch dropdown: one row per opened directory (primary + extra_dirs)
with the repository it belongs to, its current branch, dirty state and a GitHub branch link
when the repo has a github.com remote.
"""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .util import clean_child_env


def _git(cwd: str, *args: str, timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "-c", "core.quotepath=false", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=clean_child_env(),
        )
        return proc.returncode, proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")
    except FileNotFoundError:
        return 127, "", "git is not installed"
    except (subprocess.TimeoutExpired, OSError):
        return 1, "", "git failed"


def github_web_url(remote: str) -> str:
    """Normalize a git remote (https or ssh) to a browsable https://github.com/... URL."""
    raw = (remote or "").strip()
    if not raw:
        return ""
    if raw.startswith("git@github.com:"):
        path = raw[len("git@github.com:"):]
    elif raw.startswith("ssh://git@github.com/"):
        path = raw[len("ssh://git@github.com/"):]
    elif raw.startswith("https://") or raw.startswith("http://"):
        parsed = urlparse(raw)
        if (parsed.hostname or "").lower() not in ("github.com", "www.github.com"):
            return ""
        path = parsed.path.lstrip("/")
    else:
        return ""
    if path.endswith(".git"):
        path = path[:-4]
    path = path.strip("/")
    if not path or "/" not in path:
        return ""
    owner, repo = path.split("/", 1)
    return f"https://github.com/{owner}/{repo}"


def branch_info(root: dict[str, Any]) -> dict[str, Any]:
    path = str(root.get("path") or "")
    info: dict[str, Any] = {
        "name": str(root.get("name") or Path(path).name or "root"),
        "path": path,
        "primary": bool(root.get("primary")),
        "is_git": False,
        "repo": "",
        "repo_root": "",
        "branch": "",
        "detached": False,
        "head": "",
        "dirty": False,
        "dirty_count": 0,
        "remote_url": "",
        "branch_url": "",
        "error": "",
    }
    if not path or not Path(path).is_dir():
        info["error"] = "folder not found"
        return info
    rc, out, _ = _git(path, "rev-parse", "--show-toplevel")
    if rc != 0 or not out.strip():
        return info
    repo_root = out.strip().splitlines()[0].strip()
    info["is_git"] = True
    info["repo_root"] = repo_root
    info["repo"] = Path(repo_root).name or info["name"]
    rc_sym, sym, _ = _git(repo_root, "symbolic-ref", "--short", "-q", "HEAD")
    if rc_sym == 0 and sym.strip():
        info["branch"] = sym.strip()
    else:
        rc_head, head, _ = _git(repo_root, "rev-parse", "--short", "HEAD")
        if rc_head == 0 and head.strip():
            info["head"] = head.strip()
            info["detached"] = True
    rc_st, status, _ = _git(repo_root, "status", "--porcelain=v1")
    if rc_st == 0:
        lines = [ln for ln in status.splitlines() if ln.strip()]
        info["dirty_count"] = len(lines)
        info["dirty"] = bool(lines)
    rc_rem, rem, _ = _git(repo_root, "remote", "get-url", "origin")
    if rc_rem == 0 and rem.strip():
        web = github_web_url(rem.strip().splitlines()[0])
        info["remote_url"] = web
        if web and info["branch"]:
            info["branch_url"] = f"{web}/tree/{info['branch']}"
    return info


def workspace_branches(roots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Branch info for all workspace folders, fetched concurrently."""
    if not roots:
        return []
    workers = max(1, min(len(roots), 8))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="salfa-branches") as pool:
        return list(pool.map(branch_info, roots))
