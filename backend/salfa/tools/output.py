"""One output contract for every tool result: line/byte caps, head+tail elision, spill-over.

Learned from OpenCode (2000 lines / 50 KiB, full text saved to a file, cut note naming the
saved path) and Hermes Agent (head+tail split so both the banner and the final error line
survive). A tool result never dumps megabytes into the cached prompt: the model sees the
beginning and the end plus a note saying exactly what was cut and where the full text lives.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

MAX_LINES = 2_000
MAX_BYTES = 50 * 1024
# Slightly more tail than head: error messages and stack traces live at the end.
HEAD_SHARE = 0.45


@dataclass
class Limited:
    text: str
    truncated: bool
    original_chars: int
    original_lines: int
    elided_chars: int = 0
    saved_path: str | None = None

    def meta(self) -> dict:
        out: dict = {"truncated": self.truncated, "original_chars": self.original_chars}
        if self.truncated:
            out["elided_chars"] = self.elided_chars
        if self.saved_path:
            out["output_path"] = self.saved_path
        return out


def _cut_at_newline(text: str, at: int, *, from_end: bool) -> str:
    """Slice text to roughly ``at`` chars, preferring a line boundary (loses < 25%)."""
    if at <= 0:
        return ""
    if len(text) <= at:
        return text
    if from_end:
        piece = text[-at:]
        nl = piece.find("\n")
        if 0 <= nl < max(1, at // 4):
            piece = piece[nl + 1 :]
        return piece
    piece = text[:at]
    nl = piece.rfind("\n")
    if nl > at - max(1, at // 4):
        piece = piece[: nl + 1]
    return piece


def _spill(text: str, spill_dir: str | Path | None, label: str) -> str | None:
    if not spill_dir:
        return None
    try:
        d = Path(spill_dir)
        d.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)[:32] or "output"
        path = d / f"{safe}_{uuid.uuid4().hex[:8]}.txt"
        path.write_text(text, encoding="utf-8", errors="replace")
        return str(path)
    except OSError:
        return None


def limit_output(
    text: str,
    *,
    max_lines: int = MAX_LINES,
    max_bytes: int = MAX_BYTES,
    spill_dir: str | Path | None = None,
    label: str = "output",
    read_hint: bool = True,
) -> Limited:
    """Cap ``text`` at ``max_lines`` lines and ``max_bytes`` bytes, keeping head + tail.

    Over budget: the full text is saved (when ``spill_dir`` is set) and the returned text is
    ``head + cut note + tail``. Under budget: returned unchanged with ``truncated=False``.
    """
    if text is None:
        text = ""
    orig_chars = len(text)
    data = text.encode("utf-8", errors="replace")
    lines = text.split("\n")
    orig_lines = len(lines)
    if orig_lines <= max_lines and len(data) <= max_bytes:
        return Limited(text=text, truncated=False, original_chars=orig_chars, original_lines=orig_lines)

    saved = _spill(text, spill_dir, label)
    budget = max(200, int(max_bytes * 0.6))  # leave room for the note and keep assembled size < max_bytes
    head_budget = int(budget * HEAD_SHARE)
    tail_budget = budget - head_budget
    cut_info = ""
    if orig_lines > max_lines:
        head_lines = max_lines // 2
        tail_lines = max_lines - head_lines
        head = "\n".join(lines[:head_lines])
        tail = "\n".join(lines[-tail_lines:])
        head = _cut_at_newline(head, head_budget, from_end=False)
        tail = _cut_at_newline(tail, tail_budget, from_end=True)
        first_cut = lines.index(lines[head_lines]) if head_lines < orig_lines else orig_lines
        cut_lines = orig_lines - (head.count("\n") + 1 if head else 0) - (tail.count("\n") + 1 if tail else 0)
        first_elided = (head.count("\n") + 1 if head else 1)
        last_elided = orig_lines - (tail.count("\n") + 1 if tail else 0)
        cut_info = f"lines {first_elided}-{last_elided} of {orig_lines} cut"
    else:
        head = _cut_at_newline(text, head_budget, from_end=False)
        tail = _cut_at_newline(text, tail_budget, from_end=True)
        if head and tail and len(head) + len(tail) >= orig_chars:
            # line-boundary snapping closed the gap; trim strictly
            head, tail = text[:head_budget], text[-tail_budget:]
        cut_info = f"{orig_chars - len(head) - len(tail):,} of {orig_chars:,} chars cut"
    elided = max(0, orig_chars - len(head) - len(tail))
    where = ""
    if saved:
        where = "; full output saved to " + saved
        if read_hint:
            where += " — read it with read_file(path, start_line=…, end_line=…)"
    note = f"\n\n[... output truncated: {cut_info}{where} ...]\n\n"
    out = head + note + tail
    return Limited(
        text=out,
        truncated=True,
        original_chars=orig_chars,
        original_lines=orig_lines,
        elided_chars=elided,
        saved_path=saved,
    )
