#!/usr/bin/env python3
"""Bump Salfa's version in the single source of truth + the frontend package metadata.

The Python package version comes from ``backend/salfa/__init__.py`` (setuptools reads it via
``[tool.setuptools.dynamic]``); ``frontend/package.json`` is kept in sync for tooling.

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
PKG_JSON = ROOT / "frontend" / "package.json"
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
VERSION_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')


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


def main() -> int:
    ap = argparse.ArgumentParser(description="Bump the Salfa version (backend/salfa/__init__.py + frontend/package.json)")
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

    pkg_text = PKG_JSON.read_text(encoding="utf-8")
    pkg_new, n = re.subn(r'("version"\s*:\s*")[^"]+(")', lambda m: f"{m.group(1)}{new}{m.group(2)}", pkg_text, count=1)
    if n != 1:
        print(f"error: could not update the top-level version in {PKG_JSON}", file=sys.stderr)
        return 1

    print(f"{old} -> {new}  (backend/salfa/__init__.py, frontend/package.json)")
    if args.dry_run:
        return 0
    INIT.write_text(init_new, encoding="utf-8")
    PKG_JSON.write_text(pkg_new, encoding="utf-8")
    print(
        "\nNext steps:\n"
        f"  1. add a CHANGELOG.md entry for [{new}]\n"
        "  2. git add -A && git commit -m \"release: v" + new + "\"\n"
        f"  3. git tag -a v{new} -m \"Salfa v{new}\" && git push origin main v{new}\n"
        "  The Release workflow builds the wheel/sdist + binaries and creates the GitHub Release."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
