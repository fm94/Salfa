"""Title generation retries, transcript-detail setting, efficiency prompt rules."""

from __future__ import annotations

import pytest

import salfa.runtime as runtime_mod
from conftest import build_runtime


async def test_title_generation_retries_when_reasoning_eats_the_budget(home, repo, monkeypatch: pytest.MonkeyPatch):
    rt = build_runtime(home)
    task = rt.create_task(workdir=str(repo))
    assert task["title"] == "New task" and task["title_source"] == "auto"

    calls: list[dict] = []

    async def fake_aux(settings, purpose, task_, *, system, user_text, max_tokens=None, capture=None):
        calls.append({"purpose": purpose, "max_tokens": max_tokens, "system": system, "user_text": user_text})
        if len(calls) == 1:
            # what a reasoning gateway does when the budget is too small: all reasoning, no text
            return {"text": "", "reasoning": "We need a title...", "finish_reason": "length",
                    "usage": {"input_tokens": 70, "output_tokens": 512, "cached_tokens": 0}}
        return {"text": "Title: “Retry helper for the http client”.\n", "reasoning": "", "finish_reason": "stop",
                "usage": {"input_tokens": 70, "output_tokens": 30, "cached_tokens": 0}}

    monkeypatch.setattr(runtime_mod, "aux_complete", fake_aux)
    await rt._generate_title(task["id"], "Add a retry helper with exponential backoff to the http client")

    updated = rt.db.get_task(task["id"])
    assert updated["title"] == "Retry helper for the http client"
    assert updated["title_source"] == "auto"
    assert [c["max_tokens"] for c in calls] == [512, 1536]
    assert all(c["purpose"] == "title" for c in calls)
    assert "only the title" in calls[0]["system"]
    # both aux calls are accounted in usage_log
    rows = rt.db._conn.execute("SELECT purpose FROM usage_log WHERE task_id = ?", (task["id"],)).fetchall()
    assert sum(1 for r in rows if r["purpose"] == "title") == 2


async def test_title_generation_single_call_when_text_arrives(home, repo, monkeypatch: pytest.MonkeyPatch):
    rt = build_runtime(home)
    task = rt.create_task(workdir=str(repo))
    calls: list[dict] = []

    async def fake_aux(settings, purpose, task_, *, system, user_text, max_tokens=None, capture=None):
        calls.append({"max_tokens": max_tokens})
        return {"text": "- Fix flaky login test.\n", "reasoning": "", "finish_reason": "stop",
                "usage": {"input_tokens": 40, "output_tokens": 10, "cached_tokens": 0}}

    monkeypatch.setattr(runtime_mod, "aux_complete", fake_aux)
    await rt._generate_title(task["id"], "the login test is flaky, please fix it")
    assert rt.db.get_task(task["id"])["title"] == "Fix flaky login test"
    assert len(calls) == 1 and calls[0]["max_tokens"] == 512


async def test_title_generation_falls_back_to_message_text(home, repo, monkeypatch: pytest.MonkeyPatch):
    rt = build_runtime(home)
    task = rt.create_task(workdir=str(repo))

    async def boom(*args, **kwargs):
        raise RuntimeError("aux model unavailable")

    monkeypatch.setattr(runtime_mod, "aux_complete", boom)
    await rt._generate_title(task["id"], "Refactor the billing module to use the new tax table")
    title = rt.db.get_task(task["id"])["title"]
    assert title.startswith("Refactor the billing module") and title.endswith("…")


def test_ui_chat_detail_setting(home):
    rt = build_runtime(home)
    assert rt.settings.ui.chat_detail == "everything"
    rt.sm.patch({"ui": {"chat_detail": "thinking"}})
    assert rt.sm.settings.ui.chat_detail == "thinking"
    rt.sm.patch({"ui": {"chat_detail": "answer"}})
    assert rt.sm.settings.ui.chat_detail == "answer"
    # persisted (reload from disk)
    from salfa.config import SettingsManager
    sm2 = SettingsManager(rt.sm.paths)
    sm2.load()
    assert sm2.settings.ui.chat_detail == "answer"


def test_prompt_rules_encourage_batching_and_few_steps(home, repo):
    rt = build_runtime(home)
    task = rt.create_task(workdir=str(repo))
    prompt = task["system_prompt"]
    assert "Batch independent work into a single step" in prompt
    assert "as few steps as possible" in prompt
    assert "don't re-read files that haven't changed" in prompt
