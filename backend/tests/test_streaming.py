"""Streaming behaviour: inline <think> splitting, single-chunk bursts, reasoning channel."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from conftest import mock_runtime, wait_idle
from salfa.agent.think import ThinkSplitter


def _run_splitter(chunks: list[str]) -> tuple[str, str]:
    sp = ThinkSplitter()
    text, reasoning = "", ""
    for ch in chunks:
        for chan, piece in sp.feed(ch):
            if chan == "reasoning":
                reasoning += piece
            else:
                text += piece
    for chan, piece in sp.flush():
        if chan == "reasoning":
            reasoning += piece
        else:
            text += piece
    return text, reasoning


def test_think_splitter_inline_block():
    # one chunk with a complete block
    assert _run_splitter(["<think>let me think</think>The answer."]) == ("The answer.", "let me think")
    # tags split across arbitrary chunk boundaries
    payload = "<think>step one, step two</think>Final answer here."
    for size in (1, 2, 3, 5, 7):
        chunks = [payload[i : i + size] for i in range(0, len(payload), size)]
        assert _run_splitter(chunks) == ("Final answer here.", "step one, step two"), f"chunk size {size}"
    # canonical <thinking> tag + whitespace before it
    assert _run_splitter(["  <thinking>hmm</thinking>ok"]) == ("ok", "hmm")
    # plain content is untouched (even when it contains '<' later)
    assert _run_splitter(["plain text ", "with <angle> bits"]) == ("plain text with <angle> bits", "")
    # no closing tag: everything after the opener is reasoning (flushed at end)
    assert _run_splitter(["<think>never closed"]) == ("", "never closed")
    # a partial opening tag that never completes is treated as text at flush time
    assert _run_splitter(["<thi"]) == ("<thi", "")
    # text before any think tag means no think handling at all
    assert _run_splitter(["intro <think>x</think> tail"]) == ("intro <think>x</think> tail", "")


async def _collect_events(rt: Any, task_id: str, text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    q = rt.events.subscribe()
    try:
        await rt.send_message(task_id, text)
        task = await wait_idle(rt, task_id)
        events: list[dict[str, Any]] = []
        while not q.empty():
            events.append(q.get_nowait())
        return events, task
    finally:
        rt.events.unsubscribe(q)


def _deltas(events: list[dict[str, Any]], task_id: str, channel: str) -> list[str]:
    return [
        str(ev["payload"].get("delta") or "")
        for ev in events
        if ev.get("task_id") == task_id and ev.get("type") == "message.delta" and (ev.get("payload") or {}).get("channel") == channel
    ]


@pytest.mark.asyncio
async def test_inline_think_is_routed_to_reasoning_channel(home: Path):
    rt = mock_runtime(home)
    task = rt.create_task(kind="quick", workdir="")
    events, settled = await _collect_events(rt, task["id"], "mock:inline because the sky scatters blue light | The sky is blue.")
    assert settled["status"] == "idle"
    reasoning_deltas = _deltas(events, task["id"], "reasoning")
    text_deltas = _deltas(events, task["id"], "text")
    assert "".join(reasoning_deltas) == "because the sky scatters blue light"
    assert "".join(text_deltas) == "The sky is blue."
    assert len(reasoning_deltas) > 1 and len(text_deltas) >= 1  # streamed, not one lump
    msgs = rt.db.list_messages(task["id"], active_only=True)
    assistant = [m for m in msgs if m["role"] == "assistant"][-1]
    assert assistant["content"] == "The sky is blue."
    assert assistant["reasoning"] == "because the sky scatters blue light"
    assert "<think>" not in assistant["content"]


@pytest.mark.asyncio
async def test_burst_reply_arrives_as_a_single_text_delta(home: Path):
    rt = mock_runtime(home)
    task = rt.create_task(kind="quick", workdir="")
    events, settled = await _collect_events(rt, task["id"], "mock:burst hello burst world")
    assert settled["status"] == "idle"
    text_deltas = _deltas(events, task["id"], "text")
    assert text_deltas == ["hello burst world"]
    assert _deltas(events, task["id"], "reasoning") == []
    msgs = rt.db.list_messages(task["id"], active_only=True)
    assistant = [m for m in msgs if m["role"] == "assistant"][-1]
    assert assistant["content"] == "hello burst world"


@pytest.mark.asyncio
async def test_burst_with_reasoning_channel(home: Path):
    rt = mock_runtime(home)
    task = rt.create_task(kind="quick", workdir="")
    events, settled = await _collect_events(rt, task["id"], "mock:burst mock:reason hi there")
    assert settled["status"] == "idle"
    assert _deltas(events, task["id"], "text") == ["hi there"]
    assert "".join(_deltas(events, task["id"], "reasoning")) == "Thinking about the request."
    assistant = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "assistant"][-1]
    assert assistant["content"] == "hi there"
    assert assistant["reasoning"] == "Thinking about the request."
    # live snapshots reset when done
    assert rt.session(task["id"]).live is None
    await asyncio.sleep(0)
