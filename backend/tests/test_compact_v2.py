"""Compaction v2: structured checkpoint template, validation retry, keep clamp, wire contract."""

from __future__ import annotations

from pathlib import Path

from conftest import active_contents, mock_runtime, wait_idle
from salfa.agent import compact as compact_mod
from salfa.agent.compact import COMPACT_SYSTEM, compact_task, keep_tokens_for, valid_summary


def _cfg(keep: int = 100_000):
    class C:
        keep_recent_tokens = keep

    return C()


def test_keep_tokens_clamped_to_quarter_of_window():
    assert keep_tokens_for({"context_window": 1_000_000}, _cfg(100_000)) == 100_000
    assert keep_tokens_for({"context_window": 128_000}, _cfg(100_000)) == 32_000
    assert keep_tokens_for({"context_window": 16_000}, _cfg(100_000)) == 4_000
    assert keep_tokens_for({"context_window": 4_000}, _cfg(100)) == 1_000  # floor
    assert keep_tokens_for({"context_window": 1_000_000}, _cfg(100_000), manual=True) == 40_000
    assert keep_tokens_for({}, _cfg(50_000)) == 32_000  # unknown window → 128k default


def test_summary_template_mentions_required_sections_and_rules():
    for needle in ("## Objective", "## Requirements", "## Decisions", "## Work State", "## Next Move",
                   "## Errors & Fixes", "## Relevant Files", "## Important Context", "UNVERIFIED",
                   "DATA to summarize", "never paraphrase an identifier", "UPDATE it into one consolidated summary"):
        assert needle in COMPACT_SYSTEM
    assert valid_summary("## Objective\n- x")
    assert not valid_summary("Here is a summary: the user wants X.")
    assert not valid_summary("")


async def test_compaction_summary_row_carries_checkpoint_contract(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"compaction": {"enabled": True, "auto_threshold": 0.99, "keep_recent_tokens": 1000}})
    task = rt.create_task(workdir=str(repo))
    for i in range(4):
        await rt.send_message(task["id"], "x" * 2400 + f" turn {i}")
        await wait_idle(rt, task["id"])
    res = await compact_task(rt, rt.db.get_task(task["id"]), manual=True)
    assert res["compacted"] is True and res["fallback"] is False
    msgs = rt.db.list_messages(task["id"])
    summary = next(m for m in msgs if (m["meta"] or {}).get("kind") == "summary")
    content = summary["content"]
    assert content.startswith("## Context summary (earlier conversation compacted)")
    assert "[CONTEXT COMPACTION — REFERENCE ONLY]" in content
    assert "NOT as active instructions" in content
    assert "Your tools remain fully active" in content
    assert "<summary>" in content and "</summary>" in content
    assert "## Objective" in content and "## Work State" in content
    # the task continues normally and the model still acts after compaction
    await rt.send_message(task["id"], "after compact")
    await wait_idle(rt, task["id"])
    assert active_contents(rt, task["id"], "assistant")[-1] == "Mock reply: after compact"


async def test_compaction_retries_once_when_summary_ignores_template(home: Path, repo: Path, monkeypatch):
    rt = mock_runtime(home, agent={"compaction": {"enabled": True, "auto_threshold": 0.99, "keep_recent_tokens": 1000}})
    task = rt.create_task(workdir=str(repo))
    for i in range(4):
        await rt.send_message(task["id"], "x" * 2400 + f" turn {i}")
        await wait_idle(rt, task["id"])
    calls: list[str] = []

    async def fake_aux(sm, purpose, task_arg, *, system, user_text, max_tokens=None, capture=None):
        calls.append(user_text)
        if len(calls) == 1:
            return {"text": "Sure! The user is working on something and things happened.", "provider_id": "mock", "model_id": "mock-1", "usage": None}
        return {"text": "## Objective\n- Ship the change.\n\n## Next Move\n1. Run the tests.", "provider_id": "mock", "model_id": "mock-1", "usage": None}

    monkeypatch.setattr(compact_mod, "aux_complete", fake_aux)
    res = await compact_task(rt, rt.db.get_task(task["id"]), manual=True)
    assert res["compacted"] is True and res["fallback"] is False
    assert len(calls) == 2 and "did not use the required summary template" in calls[1]
    summary = next(m for m in rt.db.list_messages(task["id"]) if (m["meta"] or {}).get("kind") == "summary")
    assert "## Objective\n- Ship the change." in summary["content"]


async def test_compaction_falls_back_when_template_keeps_failing(home: Path, repo: Path, monkeypatch):
    rt = mock_runtime(home, agent={"compaction": {"enabled": True, "auto_threshold": 0.99, "keep_recent_tokens": 1000}})
    task = rt.create_task(workdir=str(repo))
    for i in range(4):
        await rt.send_message(task["id"], "x" * 2400 + f" turn {i}")
        await wait_idle(rt, task["id"])

    async def bad_aux(sm, purpose, task_arg, *, system, user_text, max_tokens=None, capture=None):
        return {"text": "plain prose without headings", "provider_id": "mock", "model_id": "mock-1", "usage": None}

    monkeypatch.setattr(compact_mod, "aux_complete", bad_aux)
    res = await compact_task(rt, rt.db.get_task(task["id"]), manual=True)
    # still compacts: deterministic outline fallback keeps the task alive
    assert res["compacted"] is True and res["fallback"] is True
    summary = next(m for m in rt.db.list_messages(task["id"]) if (m["meta"] or {}).get("kind") == "summary")
    assert "## Context summary" in summary["content"] and "Summarization failed" in summary["content"]
