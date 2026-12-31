"""Unified-diff parsing and pure-Python hunk reverting (shared by task changes + review)."""

from __future__ import annotations

import difflib
import hashlib
import re
from typing import Any

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


def _unquote_git_path(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        out = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
                if nxt in mapping:
                    out.append(mapping[nxt])
                    i += 2
                    continue
                if nxt.isdigit() and i + 3 < len(inner):
                    try:
                        out.append(chr(int(inner[i + 1 : i + 4], 8)))
                        i += 4
                        continue
                    except ValueError:
                        pass
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _strip_diff_prefix(raw: str) -> str | None:
    """Path from a ``--- a/x`` / ``+++ b/x`` line (None for /dev/null)."""
    raw = raw.split("\t")[0].strip()
    if raw == "/dev/null":
        return None
    raw = _unquote_git_path(raw)
    if raw.startswith("a/") or raw.startswith("b/"):
        return raw[2:]
    return raw


def _paths_from_header(line: str) -> tuple[str, str]:
    rest = line[len("diff --git ") :].strip()
    if rest.startswith('"'):
        # quoted "a/..." "b/..." pair
        m = re.match(r'^("(?:[^"\\]|\\.)*")\s+("(?:[^"\\]|\\.)*")$', rest)
        if m:
            a = _unquote_git_path(m.group(1))
            b = _unquote_git_path(m.group(2))
            return (a[2:] if a.startswith("a/") else a), (b[2:] if b.startswith("b/") else b)
    if rest.startswith("a/"):
        # common case: identical old/new paths ("a/<p> b/<p>")
        if len(rest) > 5 and (len(rest) - 5) % 2 == 0:
            plen = (len(rest) - 5) // 2
            if rest[2 : 2 + plen] == rest[2 + plen + 3 :]:
                p = rest[2 : 2 + plen]
                return p, p
        idx = rest.find(" b/")
        if idx > 0:
            return rest[2:idx], rest[idx + 3 :]
    return rest, rest


def _hunk_hash(path: str, lines: list[dict[str, str]]) -> str:
    payload = path + "\n" + "\n".join(f"{ln['t']}{ln['text']}" for ln in lines)
    return hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()[:16]


def _parse_hunk(lines: list[str], i: int, path: str) -> tuple[dict[str, Any], int]:
    header = lines[i]
    m = HUNK_RE.match(header)
    if not m:
        return {"old_start": 0, "old_count": 0, "new_start": 0, "new_count": 0, "section": "", "lines": [], "hash": "bad"}, i + 1
    old_start = int(m.group(1))
    old_count = int(m.group(2)) if m.group(2) is not None else 1
    new_start = int(m.group(3))
    new_count = int(m.group(4)) if m.group(4) is not None else 1
    section = (m.group(5) or "").strip()
    body: list[dict[str, str]] = []
    i += 1
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("\\"):
            i += 1
            continue
        if ln.startswith("diff --git ") or ln.startswith("@@"):
            break
        if ln.startswith(" "):
            body.append({"t": " ", "text": ln[1:]})
        elif ln.startswith("+"):
            body.append({"t": "+", "text": ln[1:]})
        elif ln.startswith("-"):
            body.append({"t": "-", "text": ln[1:]})
        else:
            break
        i += 1
    hunk = {
        "old_start": old_start,
        "old_count": old_count,
        "new_start": new_start,
        "new_count": new_count,
        "section": section,
        "lines": body,
        "hash": _hunk_hash(path, body),
    }
    return hunk, i


def parse_unified_diff(text: str) -> list[dict[str, Any]]:
    """Parse ``git diff`` output into [FileDiff] with hunks."""
    files: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    # Normalize CRLF diff output (e.g. Windows git configs) so hunk lines never carry \r.
    lines = (text or "").replace("\r\n", "\n").split("\n")
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if line.startswith("diff --git "):
            old, new = _paths_from_header(line)
            cur = {
                "path": new,
                "old_path": old,
                "status": "M",
                "binary": False,
                "hunks": [],
                "old_sha": None,
                "new_sha": None,
            }
            files.append(cur)
            i += 1
            continue
        if cur is None:
            i += 1
            continue
        if line.startswith("new file mode"):
            cur["status"] = "A"
            cur["old_path"] = None
        elif line.startswith("deleted file mode"):
            cur["status"] = "D"
        elif line.startswith("rename from "):
            cur["old_path"] = _unquote_git_path(line[len("rename from ") :])
            cur["status"] = "R"
        elif line.startswith("rename to "):
            cur["path"] = _unquote_git_path(line[len("rename to ") :])
        elif line.startswith("copy from "):
            cur["old_path"] = _unquote_git_path(line[len("copy from ") :])
            cur["status"] = "C"
        elif line.startswith("copy to "):
            cur["path"] = _unquote_git_path(line[len("copy to ") :])
        elif line.startswith("index "):
            m = re.match(r"^index ([0-9a-f]+)\.\.([0-9a-f]+)", line)
            if m:
                cur["old_sha"], cur["new_sha"] = m.group(1), m.group(2)
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            cur["binary"] = True
        elif line.startswith("--- "):
            p = _strip_diff_prefix(line[4:])
            if p is None:
                cur["status"] = "A"
                cur["old_path"] = None
            else:
                cur["old_path"] = p
        elif line.startswith("+++ "):
            p = _strip_diff_prefix(line[4:])
            if p is None:
                cur["status"] = "D"
            else:
                cur["path"] = p
        elif line.startswith("@@"):
            hunk, i = _parse_hunk(lines, i, cur["path"])
            cur["hunks"].append(hunk)
            continue
        i += 1
    return [f for f in files if f.get("path")]


def file_adds_dels(f: dict[str, Any]) -> tuple[int, int]:
    adds = dels = 0
    for h in f.get("hunks") or []:
        for ln in h.get("lines") or []:
            if ln["t"] == "+":
                adds += 1
            elif ln["t"] == "-":
                dels += 1
    return adds, dels


def public_file(f: dict[str, Any]) -> dict[str, Any]:
    """The JSON shape the GUI consumes for one diff file."""
    adds, dels = file_adds_dels(f)
    return {
        "path": f["path"],
        "old_path": f.get("old_path"),
        "status": f.get("status", "M"),
        "binary": bool(f.get("binary")),
        "adds": adds,
        "dels": dels,
        "hunks": [
            {
                "hash": h["hash"],
                "old_start": h["old_start"],
                "old_count": h["old_count"],
                "new_start": h["new_start"],
                "new_count": h["new_count"],
                "section": h.get("section") or "",
                "header": f"@@ -{h['old_start']},{h['old_count']} +{h['new_start']},{h['new_count']} @@"
                + (f" {h['section']}" if h.get("section") else ""),
                "lines": h["lines"],
                "adds": sum(1 for ln in h["lines"] if ln["t"] == "+"),
                "dels": sum(1 for ln in h["lines"] if ln["t"] == "-"),
            }
            for h in f.get("hunks") or []
        ],
    }


# ---------------------------------------------------------------------------
# Reverse application (reject a hunk)
# ---------------------------------------------------------------------------

def _split_lines(text: str) -> tuple[list[str], bool]:
    if text == "":
        return [], False
    lines = text.split("\n")
    trailing = text.endswith("\n")
    if trailing:
        lines = lines[:-1]
    return lines, trailing


def _join_lines(lines: list[str], trailing: bool) -> str:
    if not lines:
        return ""
    return "\n".join(lines) + ("\n" if trailing else "")


def reverse_apply_hunk(content: str, hunk: dict[str, Any]) -> tuple[str | None, str | None]:
    """Revert one hunk against ``content`` by matching its post-image block.

    Returns (new_content, error). Line numbers are only a hint: the block is located
    by exact content match, so reverting works even after other hunks shifted lines.
    """
    lines = hunk.get("lines") or []
    new_block = [ln["text"] for ln in lines if ln["t"] in (" ", "+")]
    old_block = [ln["text"] for ln in lines if ln["t"] in (" ", "-")]
    cur, trailing = _split_lines(content)
    new_count = len(new_block)
    new_start = int(hunk.get("new_start") or 0)

    if new_count == 0:
        # The hunk deleted lines; re-insert the old block where the deletion happened.
        idx = max(0, min(new_start, len(cur)))
        merged = cur[:idx] + old_block + cur[idx:]
        return _join_lines(merged, trailing or bool(old_block)), None

    max_idx = len(cur) - new_count
    if max_idx < 0:
        return None, "This hunk no longer applies — the file changed since the diff was taken."
    expected = max(0, min(new_start - 1, max_idx))
    # Try expected position first, then outward (usually the first try matches).
    order = [expected]
    for d in range(1, max_idx + 1):
        if expected - d >= 0:
            order.append(expected - d)
        if expected + d <= max_idx:
            order.append(expected + d)
    for idx in order:
        if cur[idx : idx + new_count] == new_block:
            merged = cur[:idx] + old_block + cur[idx + new_count :]
            return _join_lines(merged, trailing), None
    return None, "This hunk no longer applies — the file changed since the diff was taken."


def make_added_file_hunks(path: str, text: str) -> list[dict[str, Any]]:
    """Synthesize a single '+' hunk for an untracked/new file."""
    lines, _ = _split_lines(text)
    body = [{"t": "+", "text": ln} for ln in lines]
    return [
        {
            "old_start": 0,
            "old_count": 0,
            "new_start": 1,
            "new_count": len(body),
            "section": "",
            "lines": body,
            "hash": _hunk_hash(path, body),
        }
    ] if body else []


def unified_diff_text(old: str, new: str, path: str) -> str:
    """Build a git-style unified diff for a single file (snapshot fallback)."""
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    out = [f"diff --git a/{path} b/{path}\n"]
    if not old and new:
        out.append("new file mode 100644\n")
        out.append("--- /dev/null\n")
    else:
        out.append(f"--- a/{path}\n")
    if not new and old:
        out.append("deleted file mode 100644\n")
        out.append("+++ /dev/null\n")
    else:
        out.append(f"+++ b/{path}\n")
    diff = difflib.unified_diff(old_lines, new_lines, n=3, lineterm="\n")
    for idx, line in enumerate(diff):
        if idx < 2:  # --- / +++ headers already emitted
            continue
        out.append(line if line.endswith("\n") else line + "\n")
    return "".join(out)
