#!/usr/bin/env python3
"""Print the CHANGELOG.md section for a version/tag (used for GitHub release notes).

Usage:
    python3 scripts/changelog_section.py v0.3.0 > release-notes.md
    python3 scripts/changelog_section.py 0.3.0

Exits 1 if the version has no ``## [<version>]`` section in CHANGELOG.md.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"


def extract_section(changelog_text: str, version: str) -> str:
    clean = version.strip().lstrip("v")
    if not clean:
        raise ValueError("empty version")
    heading = re.compile(rf"^## \[{re.escape(clean)}\](?: - .*)?$", re.M)
    match = heading.search(changelog_text)
    if match is None:
        raise KeyError(clean)
    start = match.end()
    next_heading = re.search(r"^## \[", changelog_text[start:], re.M)
    end = start + next_heading.start() if next_heading else len(changelog_text)
    body = changelog_text[start:end].strip()
    # Drop Markdown reference-style link definitions if the section sits at the file end.
    body = re.split(r"\n\n\[[^\]]+\]: https?://", body)[0].strip()
    return body


def main() -> int:
    ap = argparse.ArgumentParser(description="Print the CHANGELOG.md section for a release tag.")
    ap.add_argument("version", help="version or tag (v0.3.0 or 0.3.0)")
    ap.add_argument("--changelog", type=Path, default=CHANGELOG, help="path to CHANGELOG.md")
    args = ap.parse_args()
    try:
        text = args.changelog.read_text(encoding="utf-8")
        section = extract_section(text, args.version)
    except (OSError, KeyError, ValueError) as exc:
        print(f"error: no CHANGELOG section for {args.version!r}: {exc}", file=sys.stderr)
        return 1
    if not section:
        print(f"error: CHANGELOG section for {args.version!r} is empty", file=sys.stderr)
        return 1
    print(section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
