"""Self-update for every install kind.

- **git checkout** — check the remote, fast-forward pull, reinstall, rebuild, restart.
- **standalone binary** — check GitHub Releases, download the platform asset + SHA256SUMS.txt,
  verify the checksum, replace the running executable in place and restart.
- **pip wheel install** — check GitHub Releases, upgrade the wheel with pip and restart.

The GUI's Settings → Update section calls these through ``/api/update/status`` and
``/api/update/apply``. Everything git-related runs in a subprocess with prompts disabled,
so a failed fetch can never hang the server on a credential question.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from . import __version__
from .tls import httpx_verify

MAX_STEP_OUTPUT = 4000
MAX_ASSET_BYTES = 512 * 1024 * 1024
DEFAULT_REPOSITORY = "fm94/Salfa"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GITHUB_API = "https://api.github.com"
RELEASE_CACHE_TTL = 120.0
_RELEASE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


class UpdateHttpError(Exception):
    """Raised when GitHub (API or asset download) cannot be reached or answers with an error."""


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

def check_status(repo: Path | None, *, remote: str = "origin", branch: str = "", fetch: bool = True, repository: str = "") -> dict[str, Any]:
    if repo is None or not (repo / ".git").exists():
        # Not a git checkout: stay connected to the GitHub repository through Releases
        # (binary installs replace the executable; wheel installs pip-upgrade the wheel).
        return check_release_status(mode="binary" if is_frozen() else "package", repository=repository, fetch=fetch)
    repo_slug = (repository or DEFAULT_REPOSITORY).strip() or DEFAULT_REPOSITORY
    out: dict[str, Any] = {
        "mode": "git", "available": False, "version": __version__, "repo": str(repo),
        "repository": repo_slug, "repo_url": f"https://github.com/{repo_slug}",
        "checked_at": time.time(), "behind": 0, "ahead": 0, "commits": [], "can_update": False,
        "dirty": False, "dirty_files": [], "dirty_count": 0, "reason": "", "error": "",
    }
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
# GitHub Releases (standalone binary + pip wheel installs)
# ---------------------------------------------------------------------------

def _http_get_json(url: str, *, timeout: float = 20.0) -> Any:
    import httpx

    try:
        resp = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"salfa/{__version__}"},
            verify=httpx_verify(),
        )
    except httpx.HTTPError as exc:
        raise UpdateHttpError(f"could not reach GitHub: {exc}") from exc
    if resp.status_code != 200:
        detail = ""
        try:
            detail = str(resp.json().get("message") or "")[:200]
        except Exception:  # noqa: BLE001 - non-JSON error body
            detail = resp.text[:200]
        raise UpdateHttpError(f"GitHub API returned HTTP {resp.status_code}" + (f" — {detail}" if detail else ""))
    return resp.json()


def _http_get_text(url: str, *, timeout: float = 20.0) -> str:
    import httpx

    try:
        resp = httpx.get(url, timeout=timeout, follow_redirects=True, headers={"User-Agent": f"salfa/{__version__}"}, verify=httpx_verify())
    except httpx.HTTPError as exc:
        raise UpdateHttpError(f"could not download {url}: {exc}") from exc
    if resp.status_code != 200:
        raise UpdateHttpError(f"GET {url} failed: HTTP {resp.status_code}")
    return resp.text


def _download_asset(url: str, dest: Path, *, timeout: float = 300.0) -> tuple[int, str]:
    """Stream ``url`` into ``dest``; returns ``(bytes, sha256 hex)``.

    Refuses downloads larger than ``MAX_ASSET_BYTES`` so a misbehaving release or mirror cannot
    fill the disk.
    """
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    try:
        with httpx.stream(
            "GET", url, timeout=timeout, follow_redirects=True,
            headers={"User-Agent": f"salfa/{__version__}"},
            verify=httpx_verify(),
        ) as resp:
            if resp.status_code != 200:
                raise UpdateHttpError(f"download failed: HTTP {resp.status_code} for {url}")
            try:
                declared = int(resp.headers.get("content-length") or 0)
            except ValueError:
                declared = 0
            if declared > MAX_ASSET_BYTES:
                raise UpdateHttpError(f"download refused: asset is larger than {MAX_ASSET_BYTES // (1024 * 1024)} MB")
            with dest.open("wb") as fh:
                for chunk in resp.iter_bytes(1024 * 256):
                    if chunk:
                        size += len(chunk)
                        if size > MAX_ASSET_BYTES:
                            raise UpdateHttpError(f"download refused: asset is larger than {MAX_ASSET_BYTES // (1024 * 1024)} MB")
                        fh.write(chunk)
                        digest.update(chunk)
    except httpx.HTTPError as exc:
        raise UpdateHttpError(f"download failed: {exc}") from exc
    return size, digest.hexdigest()


def _version_key(v: str) -> tuple[tuple[int, int, int], int, str]:
    core, _, pre = v.strip().lstrip("v").partition("-")
    nums: list[int] = []
    for part in core.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2]), (1 if not pre else 0), pre


def release_asset_for_platform(system: str | None = None, machine: str | None = None) -> str:
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if system == "windows":
        return "salfa-windows-x86_64.exe"
    if system == "darwin":
        return "salfa-macos-arm64" if machine in ("arm64", "aarch64") else ""
    if system == "linux":
        return "salfa-linux-x86_64" if machine in ("x86_64", "amd64") else ""
    return ""


def fetch_latest_release(repository: str = "", *, timeout: float = 20.0, use_cache: bool = True) -> dict[str, Any]:
    repo = (repository or DEFAULT_REPOSITORY).strip() or DEFAULT_REPOSITORY
    if not _REPO_RE.match(repo):
        raise UpdateHttpError(f"invalid GitHub repository {repo!r} (expected owner/name)")
    now = time.time()
    if use_cache:
        cached = _RELEASE_CACHE.get(repo)
        if cached and now - cached[0] < RELEASE_CACHE_TTL:
            return cached[1]
    data = _http_get_json(f"{GITHUB_API}/repos/{repo}/releases/latest", timeout=timeout)
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateHttpError("GitHub returned an unexpected release payload")
    _RELEASE_CACHE[repo] = (now, data)
    return data


def check_release_status(*, mode: str = "binary", repository: str = "", fetch: bool = True, timeout: float = 20.0) -> dict[str, Any]:
    """Status of a GitHub Releases install (``mode``: ``binary`` or ``package``)."""
    repo = (repository or DEFAULT_REPOSITORY).strip() or DEFAULT_REPOSITORY
    out: dict[str, Any] = {
        "mode": mode, "available": True, "version": __version__, "repository": repo,
        "repo": f"https://github.com/{repo}", "repo_url": f"https://github.com/{repo}",
        "branch": "releases", "current_branch": "releases", "upstream": f"{repo} releases",
        "sha": "", "sha_full": "", "remote_sha": "", "ahead": 0, "behind": 0, "commits": [],
        "dirty": False, "dirty_files": [], "dirty_count": 0,
        "latest_version": "", "latest_tag": "", "release_url": f"https://github.com/{repo}/releases",
        "published_at": "", "release_notes": "", "asset": "", "asset_url": "", "sha256_url": "",
        "asset_digest": "",
        "asset_kind": "binary" if mode == "binary" else "wheel",
        "executable": str(sys.executable), "fetched": False, "checked_at": None,
        "reason": "not_checked", "error": "", "can_update": False,
    }
    if mode == "binary":
        out["asset"] = release_asset_for_platform()
    cached = _RELEASE_CACHE.get(repo)
    if not fetch and not cached:
        return out
    try:
        rel = cached[1] if (not fetch and cached) else fetch_latest_release(repo, timeout=timeout, use_cache=False)
    except UpdateHttpError as exc:
        out["error"] = str(exc)
        out["reason"] = "fetch_failed"
        out["checked_at"] = time.time()
        return out
    tag = str(rel.get("tag_name") or "")
    latest = tag.lstrip("v")
    out.update(
        {
            "latest_tag": tag, "latest_version": latest, "fetched": True, "checked_at": time.time(),
            "published_at": str(rel.get("published_at") or ""),
            "release_url": str(rel.get("html_url") or out["release_url"]),
            "release_notes": str(rel.get("body") or "")[:4000],
        }
    )
    assets = {str(a.get("name")): a for a in (rel.get("assets") or []) if isinstance(a, dict)}
    if not out["asset"]:
        out["asset"] = f"salfa-{latest}-py3-none-any.whl" if mode == "package" else ""
    asset_info = assets.get(out["asset"] or "")
    if _version_key(latest) <= _version_key(__version__):
        out["reason"] = "up_to_date"
        if asset_info:
            out["asset_url"] = str(asset_info.get("browser_download_url") or "")
            out["asset_size"] = int(asset_info.get("size") or 0)
        return out
    out["behind"] = 1
    if not asset_info:
        out["reason"] = "unsupported_platform"
        out["error"] = (
            f"Release {tag} has no {out['asset'] or 'binary asset'} for this platform — "
            "use the Python wheel or the source install from the Releases page."
        )
        return out
    sums = assets.get("SHA256SUMS.txt") or {}
    out["asset_url"] = str(asset_info.get("browser_download_url") or "")
    out["asset_size"] = int(asset_info.get("size") or 0)
    out["sha256_url"] = str(sums.get("browser_download_url") or "")
    digest = str(asset_info.get("digest") or "").strip().lower()
    if digest.startswith("sha256:") and _SHA256_RE.match(digest.split(":", 1)[1]):
        out["asset_digest"] = digest
    if not out["asset_url"]:
        out["reason"] = "unsupported_platform"
        out["error"] = f"Release {tag} has no download URL for {out['asset'] or 'asset'}."
        return out
    if not out["sha256_url"] and not out["asset_digest"]:
        # Fail closed: installing an unverified binary/wheel is worse than leaving the old one.
        out["reason"] = "missing_checksum"
        out["error"] = f"Release {tag} ships no SHA256SUMS.txt or asset digest — refusing to update without checksum verification."
        return out
    out["reason"] = "update_available"
    out["can_update"] = True
    return out


def _release_step(steps: list[dict[str, Any]], name: str, ok: bool, output: str) -> bool:
    steps.append({"name": name, "ok": bool(ok), "output": (output or "")[-MAX_STEP_OUTPUT:]})
    return bool(ok)


def _expected_sha_from_sums(sums: str, asset: str) -> str:
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        sha, name = parts[0].strip().lower(), parts[1].strip()
        if name.startswith("*"):  # sha256sum binary-mode marker
            name = name[1:]
        if name == asset and _SHA256_RE.match(sha):
            return sha
    return ""


def _release_fail(status: dict[str, Any], steps: list[dict[str, Any]], before: str, error: str) -> dict[str, Any]:
    return {"ok": False, "error": error, "status": status, "steps": steps, "before": before, "after": before}


def _verify_asset_checksum(
    steps: list[dict[str, Any]], asset: str, sum_url: str, got_sha: str, asset_digest: str = ""
) -> bool:
    """Compare a downloaded asset against SHA256SUMS.txt or the GitHub API asset digest.

    Returns True only when an expected SHA-256 was obtained and matches. Missing sums, a fetch
    failure, an asset absent from the sums file, or a malformed hash all return False — the
    callers treat anything other than True as fatal, so an unverified update is never installed.
    """
    got = (got_sha or "").strip().lower()
    want = ""
    detail = ""
    if sum_url:
        try:
            sums = _http_get_text(sum_url, timeout=30.0)
        except UpdateHttpError as exc:
            _release_step(steps, "download SHA256SUMS.txt", False, str(exc))
        else:
            want = _expected_sha_from_sums(sums, asset)
            if want:
                detail = f"expected {want}\ngot      {got}"
            else:
                _release_step(steps, f"look up {asset} in SHA256SUMS.txt", False, "asset is not listed in SHA256SUMS.txt")
    if not want and asset_digest:
        m = re.fullmatch(r"sha256:([0-9a-f]{64})", asset_digest.strip().lower())
        if m:
            want = m.group(1)
            detail = f"expected {want} (GitHub asset digest)\ngot      {got}"
    if not want:
        _release_step(steps, f"verify SHA-256 of {asset}", False, "no checksum available (SHA256SUMS.txt missing or unusable)")
        return False
    ok = bool(_SHA256_RE.match(got)) and secrets.compare_digest(got, want)
    _release_step(steps, f"verify SHA-256 of {asset}", ok, detail)
    return ok


def _replace_running_binary(exe: Path, new_file: Path) -> tuple[bool, str]:
    """Install ``new_file`` at ``exe`` (same directory), handling a running executable."""
    try:
        new_file.chmod(new_file.stat().st_mode | 0o111)
    except OSError:
        pass
    for old in exe.parent.glob(f"{exe.name}.old-*"):
        try:
            old.unlink()
        except OSError:
            pass
    try:
        os.replace(new_file, exe)
        return True, f"replaced {exe}"
    except OSError as first:
        # Windows cannot overwrite a running executable, but it can rename it out of the way.
        backup = exe.with_name(f"{exe.name}.old-{int(time.time())}")
        try:
            os.replace(exe, backup)
        except OSError as exc:
            return False, f"could not rename the running binary {exe}: {exc} (replace error: {first})"
        try:
            os.replace(new_file, exe)
        except OSError as exc:
            try:
                os.replace(backup, exe)  # restore the original
            except OSError:
                pass
            return False, f"could not install the new binary at {exe}: {exc}"
        return True, f"replaced {exe} (previous binary kept as {backup.name})"


def apply_release_update(*, repository: str = "", exe_path: str | None = None, timeout: float = 300.0) -> dict[str, Any]:
    """Download the newest release binary, verify it and replace the running executable."""
    steps: list[dict[str, Any]] = []
    before = __version__
    st = check_release_status(mode="binary", repository=repository, fetch=True)

    def fail(error: str) -> dict[str, Any]:
        return _release_fail(st, steps, before, error)

    if st.get("reason") == "fetch_failed":
        return fail(st.get("error") or "Could not reach GitHub Releases.")
    if not st.get("can_update"):
        return fail(st.get("error") or ("Already up to date." if st.get("reason") == "up_to_date" else "No update available for this platform."))
    exe = Path(exe_path or sys.executable).resolve()
    if not exe.is_file():
        return fail(f"Installed binary not found at {exe}.")
    asset = str(st.get("asset") or "")
    latest = str(st.get("latest_version") or "")
    # Stage the new binary next to the old one: os.replace() is only atomic on one filesystem.
    staging = exe.parent / f".{exe.name}.new-{int(time.time())}"

    def cleanup(stage: Path) -> None:
        try:
            stage.unlink()
        except OSError:
            pass

    try:
        try:
            size, got_sha = _download_asset(str(st["asset_url"]), staging, timeout=timeout)
        except (UpdateHttpError, OSError) as exc:
            cleanup(staging)
            _release_step(steps, f"download {asset}", False, str(exc))
            return fail(f"Download failed or {exe.parent} is not writable: {exc}")
        _release_step(steps, f"download {asset}", True, f"{size} bytes")
        if not _verify_asset_checksum(steps, asset, str(st.get("sha256_url") or ""), got_sha, str(st.get("asset_digest") or "")):
            cleanup(staging)
            return fail("Checksum verification failed — the download was corrupted or unverified; the binary was not replaced.")
        ok, msg = _replace_running_binary(exe, staging)
        if not ok:
            cleanup(staging)
            _release_step(steps, f"replace {exe}", False, msg)
            return fail(
                f"Could not replace the binary at {exe}: {msg}. Download {asset} from {st.get('release_url')} "
                "and replace it manually (your data in SALFA_HOME stays)."
            )
        _release_step(steps, f"replace {exe}", True, msg)
    finally:
        cleanup(staging)
    final = check_release_status(mode="binary", repository=repository, fetch=False)
    final["executable"] = str(exe)
    return {"ok": True, "error": "", "status": final, "before": before, "after": latest, "steps": steps}


def apply_package_update(*, repository: str = "", timeout: float = 600.0) -> dict[str, Any]:
    """Download the newest release wheel and upgrade the current Python environment with pip."""
    steps: list[dict[str, Any]] = []
    before = __version__
    st = check_release_status(mode="package", repository=repository, fetch=True)

    def fail(error: str) -> dict[str, Any]:
        return _release_fail(st, steps, before, error)

    if st.get("reason") == "fetch_failed":
        return fail(st.get("error") or "Could not reach GitHub Releases.")
    if not st.get("can_update"):
        return fail(st.get("error") or ("Already up to date." if st.get("reason") == "up_to_date" else "No update available for this platform."))
    asset = str(st.get("asset") or "")
    tmpdir = Path(tempfile.mkdtemp(prefix="salfa-update-"))
    target = tmpdir / asset
    try:
        try:
            size, got_sha = _download_asset(str(st["asset_url"]), target, timeout=timeout)
        except UpdateHttpError as exc:
            _release_step(steps, f"download {asset}", False, str(exc))
            return fail(f"Download failed: {exc}")
        _release_step(steps, f"download {asset}", True, f"{size} bytes")
        if not _verify_asset_checksum(steps, asset, str(st.get("sha256_url") or ""), got_sha, str(st.get("asset_digest") or "")):
            return fail("Checksum verification failed — the download was corrupted or unverified; nothing was installed.")
        rc, out = _run([sys.executable, "-m", "pip", "install", "-q", "--upgrade", str(target)], timeout=timeout)
        if not _release_step(steps, "pip install --upgrade <wheel>", rc == 0, out):
            return fail("pip install failed — the package was not updated.")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    final = check_release_status(mode="package", repository=repository, fetch=False)
    return {"ok": True, "error": "", "status": final, "before": before, "after": str(st.get("latest_version") or ""), "steps": steps}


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


def apply_update(
    repo: Path | None, cfg: Any, *, fetch: bool = True, run_install: bool = True, run_build: bool = True, repository: str = "",
) -> dict[str, Any]:
    """Apply the pending update: fast-forward a git checkout, or install the newer release.

    ``cfg`` is an ``UpdateSettings`` (or a dict). Returns ``{ok, error, status, before, after, steps}``.
    Never touches a dirty working tree and never creates a merge commit.
    """
    def cget(key: str, default: Any = "") -> Any:
        if isinstance(cfg, dict):
            return cfg.get(key, default)
        return getattr(cfg, key, default)

    remote = str(cget("remote", "origin") or "origin")
    branch = str(cget("branch", "") or "")
    repo_slug = (str(cget("repository", "") or repository or "") or DEFAULT_REPOSITORY).strip() or DEFAULT_REPOSITORY
    steps: list[dict[str, Any]] = []

    if repo is None or not (repo / ".git").exists():
        if is_frozen():
            return apply_release_update(repository=repo_slug)
        return apply_package_update(repository=repo_slug)

    def step(name: str, ok: bool, output: str) -> bool:
        return _release_step(steps, name, ok, output)

    def fail(error: str, status: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": error, "status": status, "steps": steps, "before": status.get("sha", ""), "after": status.get("sha", "")}

    st = check_status(repo, remote=remote, branch=branch, fetch=fetch, repository=repo_slug)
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
        return fail("git merge --ff-only failed — resolve the checkout manually.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug))
    rc, sha = _git(repo, "rev-parse", "HEAD")
    after = sha.strip()[:12] if rc == 0 else ""

    if run_install:
        custom = str(cget("install_command", "") or "").strip()
        if custom:
            rc, out = _run(custom, cwd=repo, timeout=900, shell=True)
            if not step(f"install: {custom}", rc == 0, out):
                return {**fail("Dependency install failed — the updated code is checked out but the environment was not refreshed.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}
        else:
            argv = _install_argv(repo)
            if argv is None:
                step("install Python package", False, "Neither pip (for this interpreter) nor uv was found on PATH.")
                return {**fail("Dependency install failed — no pip or uv available for this Python.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}
            rc, out = _run(argv, cwd=repo, timeout=900)
            if not step("install backend package (editable)", rc == 0, out):
                return {**fail("Dependency install failed.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}

    if run_build:
        custom = str(cget("build_command", "") or "").strip()
        fe = repo / "frontend"
        if custom:
            build_cwd = fe if fe.is_dir() else repo
            rc, out = _run(custom, cwd=build_cwd, timeout=900, shell=True)
            if not step(f"build: {custom}", rc == 0, out):
                return {**fail("Web UI build failed.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}
        elif (fe / "package.json").exists():
            npm = shutil.which("npm") or shutil.which("npm.cmd")
            if npm is None:
                step("rebuild web UI", False, "npm was not found on PATH — the UI was not rebuilt (the existing dist still loads).")
            else:
                rc, out = _run([npm, "install", "--no-fund", "--no-audit", "--silent"], cwd=fe, timeout=900)
                if not step("npm install (frontend)", rc == 0, out):
                    return {**fail("npm install failed.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}
                rc, out = _run([npm, "run", "build", "--silent"], cwd=fe, timeout=900)
                if not step("npm run build (frontend)", rc == 0, out):
                    return {**fail("Web UI build failed.", check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)), "after": after}

    final = check_status(repo, remote=remote, branch=branch, fetch=False, repository=repo_slug)
    return {"ok": True, "error": "", "status": final, "before": st.get("sha", ""), "after": after, "steps": steps}


# ---------------------------------------------------------------------------
# restart
# ---------------------------------------------------------------------------

def _detached_popen(argv: list[str], *, env: dict[str, str], log_path: Path, cwd: Path) -> None:
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    with open(log_path, "ab") as log:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=env,
            cwd=str(cwd),
            **kwargs,
        )


def spawn_restart(home: str, host: str, port: int) -> None:
    """Start a detached ``salfa serve`` once this process exits.

    ``SALFA_RESTART_DELAY`` makes the new process wait a moment so the old server can release
    the port first — works for the frozen binary too (no Python launcher needed).
    """
    log_dir = Path(home) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    serve_args = ["serve", "--host", str(host), "--port", str(int(port)), "--home", str(home), "--no-open"]
    if is_frozen():
        launch = [sys.executable, *serve_args]
    else:
        launch = [sys.executable, "-m", "salfa", *serve_args]
    env = {**os.environ, "SALFA_NO_OPEN": "1", "SALFA_RESTART_DELAY": "2.0"}
    _detached_popen(launch, env=env, log_path=log_dir / "restart.log", cwd=Path(home))


__all__ = [
    "apply_package_update",
    "apply_release_update",
    "apply_update",
    "check_release_status",
    "check_status",
    "fetch_latest_release",
    "locate_repo",
    "release_asset_for_platform",
    "spawn_restart",
]
