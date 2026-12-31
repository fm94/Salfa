#!/usr/bin/env python3
"""Bump Salfa's version in the single source of truth + every package manifest/lockfile.

The Python package version comes from ``backend/salfa/__init__.py`` (setuptools reads it via
``[tool.setuptools.dynamic]``); the npm manifests (``frontend/``, ``desktop/``, ``e2e/``) and
their ``package-lock.json`` files are kept in sync for tooling and packaging.

Usage:
    python3 scripts/bump_version.py 0.2.0            # set the version
    python3 scripts/bump_version.py 0.2.0 --dry-run  # show what would change
    python3 scripts/bump_version.py patch|minor|major
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "backend" / "salfa" / "__init__.py"
JSON_FILES = [
    ROOT / "frontend" / "package.json",
    ROOT / "desktop" / "package.json",
    ROOT / "e2e" / "package.json",
]
LOCK_FILES = [
    ROOT / "frontend" / "package-lock.json",
    ROOT / "desktop" / "package-lock.json",
    ROOT / "e2e" / "package-lock.json",
]
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
VERSION_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')
TOP_VERSION_RE = re.compile(r'("version"\s*:\s*")[^"]+(")')
PACKAGES_VERSION_RE = re.compile(
    r'("packages"\s*:\s*\{\s*""\s*:\s*\{[^}]*?"version"\s*:\s*")[^"]+(")'
)


def current() -> str:
    m = VERSION_RE.search(INIT.read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"could not find __version__ in {INIT}")
    return m.group(1)


def next_from(cur: str, part: str) -> str:
    core = cur.split("-", 1)[0]
    major, minor, patch = (int(x) for x in core.split("."))
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def _bump_top_version(text: str, new: str) -> str | None:
    out, n = TOP_VERSION_RE.subn(lambda m: f"{m.group(1)}{new}{m.group(2)}", text, count=1)
    return out if n == 1 else None


def _bump_lock_versions(text: str, new: str) -> str | None:
    out = _bump_top_version(text, new)
    if out is None:
        return None
    out, n = PACKAGES_VERSION_RE.subn(lambda m: f"{m.group(1)}{new}{m.group(2)}", out, count=1)
    return out if n == 1 else None


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Bump the Salfa version (backend/salfa/__init__.py + npm package manifests and lockfiles)",
    )
    ap.add_argument("version", help="new version (X.Y.Z or X.Y.Z-rc1), or one of: patch, minor, major")
    ap.add_argument("--dry-run", action="store_true", help="print the change without writing files")
    args = ap.parse_args()

    old = current()
    if args.version in ("patch", "minor", "major"):
        new = next_from(old, args.version)
    else:
        new = args.version.lstrip("v")
    if not SEMVER.match(new):
        print(f"error: '{args.version}' is not a semver version (expected X.Y.Z or X.Y.Z-prerelease)", file=sys.stderr)
        return 2
    if new == old:
        print(f"version is already {old} — nothing to do")
        return 0

    init_text = INIT.read_text(encoding="utf-8")
    init_new, n = VERSION_RE.subn(f'__version__ = "{new}"', init_text, count=1)
    if n != 1:
        print(f"error: could not update __version__ in {INIT}", file=sys.stderr)
        return 1

    updates: list[tuple[Path, str]] = [(INIT, init_new)]
    for path in JSON_FILES:
        if not path.exists():
            continue
        patched = _bump_top_version(path.read_text(encoding="utf-8"), new)
        if patched is None:
            print(f"error: could not update the top-level version in {path}", file=sys.stderr)
            return 1
        updates.append((path, patched))
    for path in LOCK_FILES:
        if not path.exists():
            continue
        patched = _bump_lock_versions(path.read_text(encoding="utf-8"), new)
        if patched is None:
            print(f"warning: could not sync {path} — run `npm install` to refresh it", file=sys.stderr)
            continue
        updates.append((path, patched))

    files = ", ".join(str(p.relative_to(ROOT)) for p, _ in updates)
    print(f"{old} -> {new}  ({files})")
    if args.dry_run:
        return 0
    for path, text in updates:
        path.write_text(text, encoding="utf-8")
    print(
        "\nNext steps:\n"
        f"  1. move the CHANGELOG.md [Unreleased] entries under [{new}] with today's date\n"
        "  2. git add -A && git commit -m \"chore(release): v" + new + "\"\n"
        f"  3. ONLY when the maintainer asked for a release: git tag -a v{new} -m \"Salfa v{new}\" && git push origin main v{new}\n"
        "  The Release workflow builds the desktop installers (Linux AppImage, Windows Setup, macOS dmg) and creates the GitHub Release."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
