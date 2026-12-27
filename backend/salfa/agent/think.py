"""Split inline ``<think>…</think>`` blocks out of streamed content deltas.

DeepSeek's own API returns reasoning in a separate ``reasoning_content`` channel, but
many OpenAI-compatible gateways inline the thinking at the start of ``content`` as
``<think>…</think>``. ``ThinkSplitter.feed`` routes such a leading block into the
reasoning channel while streaming and passes ordinary content through untouched.
"""

from __future__ import annotations

OPEN_TAGS = ("<think>", "<thinking>")


class ThinkSplitter:
    """Stateful stream splitter yielding ``(channel, text)`` with channel ``"text" | "reasoning"``."""

    def __init__(self) -> None:
        self.state = "start"  # start → think → text
        self.buf = ""         # text not yet classified/emitted
        self.tag = ""         # the opening tag that started a think block

    def feed(self, delta: str) -> list[tuple[str, str]]:
        self.buf += delta or ""
        out: list[tuple[str, str]] = []
        while self.buf:
            if self.state == "start":
                stripped = self.buf.lstrip()
                low = stripped.lower()
                if not stripped:
                    break  # whitespace only so far — need more input to decide
                if any(tag.startswith(low) and len(low) < len(tag) for tag in OPEN_TAGS):
                    break  # partial opening tag — wait for the next delta
                matched = next((tag for tag in OPEN_TAGS if low.startswith(tag)), None)
                if matched:
                    self.tag = matched
                    self.buf = stripped[len(matched):]
                    self.state = "think"
                    continue
                out.append(("text", self.buf))
                self.buf = ""
                self.state = "text"
                break
            if self.state == "think":
                close = f"</{self.tag[1:]}"  # "<think>" → "</think"
                low = self.buf.lower()
                idx = low.find(close)
                if idx >= 0:
                    end = low.find(">", idx)
                    if end < 0:
                        break  # closing ">" not here yet
                    inner = self.buf[:idx]
                    if inner:
                        out.append(("reasoning", inner))
                    self.buf = self.buf[end + 1:]
                    self.state = "text"
                    continue
                keep = len(close) + 1  # a tail that could still become the closing tag
                if len(self.buf) > keep:
                    out.append(("reasoning", self.buf[:-keep]))
                    self.buf = self.buf[-keep:]
                break
            # text state
            out.append(("text", self.buf))
            self.buf = ""
            break
        return out

    def flush(self) -> list[tuple[str, str]]:
        """Flush whatever is still buffered when the stream ends."""
        out: list[tuple[str, str]] = []
        if self.buf:
            out.append(("reasoning" if self.state == "think" else "text", self.buf))
            self.buf = ""
        return out
