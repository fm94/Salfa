"""Self-update from a git checkout: check, fast-forward pull, reinstall, rebuild, restart.

The GUI's Settings → Update section calls these through ``/api/update/status`` and
``/api/update/apply``. Everything git-related runs in a subprocess with prompts disabled,
so a failed fetch can never hang the server on a credential question.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__

MAX_STEP_OUTPUT = 4000

BINARY_UPDATE_ERROR = (
    "Salfa is running as a standalone binary — download the newest release from "
    "https://github.com/fm94/Salfa/releases and replace the binary (your data in SALFA_HOME stays)."
)


def is_frozen() -> bool:
    """True inside a PyInstaller-built standalone binary (no Python / git checkout)."""
    return bool(getattr(sys, "frozen", False))


# ---------------------------------------------------------------------------
# process helpers
# ---------------------------------------------------------------------------

def _run(cmd: list[str] | str, *, cwd: Path | None = None, timeout: float = 120.0, shell: bool = False) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "echo", "npm_config_yes": "true"}
    try:
        proc = subprocess.run(
            cmd if shell or isinstance(cmd, str) else list(cmd),
            cwd=str(cwd) if cwd else None,
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError:
        name = cmd if isinstance(cmd, str) else str(cmd[0] if cmd else "")
        return 127, f"command not found: {name}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {int(timeout)}s"
    except OSError as exc:
        return 126, str(exc)
    out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    return proc.returncode, out


def _git(repo: Path, *args: str, timeout: float = 60.0) -> tuple[int, str]:
    return _run(["git", "-C", str(repo), "-c", "core.quotepath=false", "--no-pager", *args], timeout=timeout)


# ---------------------------------------------------------------------------
# locating the checkout
# ---------------------------------------------------------------------------

def locate_repo(configured: str = "") -> Path | None:
    """Return the git checkout to update: ``configured`` or the one Salfa runs from."""
    if configured and str(configured).strip():
        p = Path(str(configured).strip())
        try:
            p = p.expanduser().resolve()
        except OSError:
            return None
        return p if (p / ".git").exists() else None
    here = Path(__file__).resolve()
    for cand in (here.parent, *here.parents):
        if (cand / ".git").exists() and (cand / "backend").is_dir():
            return cand
    return None


# ---------------------------------------------------------------------------
# status / check for updates
# ---------------------------------------------------------------------------

def check_status(repo: Path | None, *, remote: str = "origin", branch: str = "", fetch: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": False, "version": __version__, "repo": str(repo) if repo else "",
        "checked_at": time.time(), "behind": 0, "ahead": 0, "commits": [], "can_update": False,
        "dirty": False, "dirty_files": [], "dirty_count": 0, "reason": "", "error": "",
    }
    if repo is None or not (repo / ".git").exists():
        if is_frozen():
            out["error"] = BINARY_UPDATE_ERROR
            out["reason"] = "binary_install"
        else:
            out["error"] = "Salfa is not running from a git checkout — self-update is unavailable."
            out["reason"] = "no_repo"
        return out
    out["available"] = True

    rc, cur = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    current = cur.strip() if rc == 0 else ""
    out["current_branch"] = current
    out["detached"] = (not current) or current == "HEAD"
    target = (branch or "").strip() or (current if not out["detached"] else "main")
    out["branch"] = target

    rc, sha = _git(repo, "rev-parse", "HEAD")
    out["sha"] = sha.strip()[:12] if rc == 0 else ""
    out["sha_full"] = sha.strip() if rc == 0 else ""

    rc, st = _git(repo, "status", "--porcelain=v1")
    if rc == 0 and st:
        dirty = [line[3:] if len(line) > 3 else line.strip() for line in st.splitlines() if line.strip()]
    else:
        dirty = []
    out["dirty_files"] = dirty[:30]
    out["dirty_count"] = len(dirty)
    out["dirty"] = bool(dirty)

    remote = (remote or "origin").strip()
    out["remote"] = remote
    rc, remotes = _git(repo, "remote")
    if rc != 0 or remote not in remotes.split():
        out["error"] = f"git remote '{remote}' was not found in {repo}."
        out["reason"] = "no_remote"
        return out

    upstream = f"{remote}/{target}"
    out["upstream"] = upstream
    if fetch:
        rc, fout = _git(repo, "fetch", "--quiet", remote, timeout=90)
        out["fetched"] = rc == 0
        if rc != 0:
            out["error"] = f"git fetch {remote} failed: {fout[:300] or 'check your network / credentials'}"
            out["reason"] = "fetch_failed"
            return out
    else:
        out["fetched"] = True

    rc, ref = _git(repo, "rev-parse", "--verify", "--quiet", f"{upstream}^{{commit}}")
    if rc != 0:
        out["error"] = f"Remote branch '{upstream}' was not found — push it or change the branch in settings."
        out["reason"] = "no_branch"
        return out
    out["remote_sha"] = ref.strip()[:12]

    rc, counts = _git(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
    if rc == 0 and counts.strip():
        parts = counts.split()
        if len(parts) == 2:
            out["ahead"], out["behind"] = int(parts[0]), int(parts[1])

    if out["behind"] > 0:
        rc, log = _git(repo, "log", "--format=%H%x1f%h%x1f%s%x1f%an%x1f%aI", "-n", "30", f"HEAD..{upstream}")
        commits = []
        if rc == 0:
            for line in log.splitlines():
                parts = line.split("\x1f")
                if len(parts) == 5:
                    commits.append({"sha": parts[0], "short": parts[1], "subject": parts[2], "author": parts[3], "date": parts[4]})
        out["commits"] = commits

    if out["behind"] == 0:
        out["reason"] = "up_to_date" if out["ahead"] == 0 else "ahead"
    elif out["dirty"]:
        out["reason"] = "dirty"
    elif out["ahead"] > 0:
        out["reason"] = "diverged"
    else:
        out["reason"] = "update_available"
    out["can_update"] = out["reason"] == "update_available"
    return out


# ---------------------------------------------------------------------------
# applying an update
# ---------------------------------------------------------------------------

def _install_argv(repo: Path) -> list[str] | None:
    backend = str(repo / "backend")
    rc, _ = _run([sys.executable, "-m", "pip", "--version"], timeout=30)
    if rc == 0:
        return [sys.executable, "-m", "pip", "install", "-q", "-e", backend]
    uv = shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "-q", "-e", backend, "--python", sys.executable]
    return None


def apply_update(repo: Path | None, cfg: Any, *, fetch: bool = True, run_install: bool = True, run_build: bool = True) -> dict[str, Any]:
    """Fast-forward the checkout to the remote branch, reinstall and rebuild.

    ``cfg`` is an ``UpdateSettings`` (or a dict). Returns ``{ok, error, status, before, after, steps}``.
    Never touches a dirty working tree and never creates a merge commit.
    """
    def cget(key: str, default: Any = "") -> Any:
        if isinstance(cfg, dict):
            return cfg.get(key, default)
        return getattr(cfg, key, default)

    remote = str(cget("remote", "origin") or "origin")
    branch = str(cget("branch", "") or "")
    steps: list[dict[str, Any]] = []

    if is_frozen():
        st = check_status(None, fetch=False)
        return {"ok": False, "error": st.get("error") or BINARY_UPDATE_ERROR, "status": st, "steps": [], "before": "", "after": ""}

    def step(name: str, ok: bool, output: str) -> bool:
        steps.append({"name": name, "ok": bool(ok), "output": (output or "")[-MAX_STEP_OUTPUT:]})
        return bool(ok)

    def fail(error: str, status: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": error, "status": status, "steps": steps, "before": status.get("sha", ""), "after": status.get("sha", "")}

    st = check_status(repo, remote=remote, branch=branch, fetch=fetch)
    if not st.get("available"):
        return fail(st.get("error") or "Not a git checkout.", st)
    if st.get("reason") == "fetch_failed":
        return fail(st.get("error") or "git fetch failed.", st)
    if st.get("dirty"):
        return fail("The working tree has uncommitted changes — commit or stash them before updating.", st)
    if st.get("behind", 0) == 0:
        return fail("Already up to date.", st)
    if st.get("ahead", 0) > 0:
        return fail("Local branch has commits that are not on the remote — fast-forward is not possible.", st)
    assert repo is not None
    upstream = st["upstream"]

    rc, out = _git(repo, "merge", "--ff-only", upstream, timeout=180)
    if not step(f"git merge --ff-only {upstream}", rc == 0, out):
        return fail("git merge --ff-only failed — resolve the checkout manually.", check_status(repo, remote=remote, branch=branch, fetch=False))
    rc, sha = _git(repo, "rev-parse", "HEAD")
    after = sha.strip()[:12] if rc == 0 else ""

    if run_install:
        custom = str(cget("install_command", "") or "").strip()
        if custom:
            rc, out = _run(custom, cwd=repo, timeout=900, shell=True)
            if not step(f"install: {custom}", rc == 0, out):
                return {**fail("Dependency install failed — the updated code is checked out but the environment was not refreshed.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}
        else:
            argv = _install_argv(repo)
            if argv is None:
                step("install Python package", False, "Neither pip (for this interpreter) nor uv was found on PATH.")
                return {**fail("Dependency install failed — no pip or uv available for this Python.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}
            rc, out = _run(argv, cwd=repo, timeout=900)
            if not step("install backend package (editable)", rc == 0, out):
                return {**fail("Dependency install failed.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}

    if run_build:
        custom = str(cget("build_command", "") or "").strip()
        fe = repo / "frontend"
        if custom:
            build_cwd = fe if fe.is_dir() else repo
            rc, out = _run(custom, cwd=build_cwd, timeout=900, shell=True)
            if not step(f"build: {custom}", rc == 0, out):
                return {**fail("Web UI build failed.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}
        elif (fe / "package.json").exists():
            npm = shutil.which("npm") or shutil.which("npm.cmd")
            if npm is None:
                step("rebuild web UI", False, "npm was not found on PATH — the UI was not rebuilt (the existing dist still loads).")
            else:
                rc, out = _run([npm, "install", "--no-fund", "--no-audit", "--silent"], cwd=fe, timeout=900)
                if not step("npm install (frontend)", rc == 0, out):
                    return {**fail("npm install failed.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}
                rc, out = _run([npm, "run", "build", "--silent"], cwd=fe, timeout=900)
                if not step("npm run build (frontend)", rc == 0, out):
                    return {**fail("Web UI build failed.", check_status(repo, remote=remote, branch=branch, fetch=False)), "after": after}

    final = check_status(repo, remote=remote, branch=branch, fetch=False)
    return {"ok": True, "error": "", "status": final, "before": st.get("sha", ""), "after": after, "steps": steps}


# ---------------------------------------------------------------------------
# restart
# ---------------------------------------------------------------------------

_RESTART_LAUNCHER = (
    "import subprocess, sys, time\n"
    "time.sleep(1.5)\n"
    "subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)\n"
)


def spawn_restart(home: str, host: str, port: int) -> None:
    """Start a detached launcher that re-runs ``salfa serve`` once this process exits."""
    log_dir = Path(home) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    serve_args = ["serve", "--host", str(host), "--port", str(int(port)), "--home", str(home), "--no-open"]
    if is_frozen():
        # no Python interpreter for the `-c` launcher — start the binary itself
        launch = [sys.executable, *serve_args]
    else:
        launch = [sys.executable, "-c", _RESTART_LAUNCHER, sys.executable, "-m", "salfa", *serve_args]
    env = {**os.environ, "SALFA_NO_OPEN": "1"}
    with open(log_dir / "restart.log", "ab") as log:
        subprocess.Popen(
            launch,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=env,
            cwd=str(home),
            start_new_session=True,
        )


__all__ = ["locate_repo", "check_status", "apply_update", "spawn_restart"]
