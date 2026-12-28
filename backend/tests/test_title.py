"""Auto-title generation: generic prompt, refusal guard, length retry, fallback."""

from __future__ import annotations

from pathlib import Path

import salfa.runtime as runtime_mod
from conftest import mock_runtime


def _fake_reply(text: str, finish: str = "stop"):
    async def fake(sm, purpose, task, *, system, user_text, max_tokens=256, capture=None):
        fake.calls.append({"purpose": purpose, "system": system, "user_text": user_text, "max_tokens": max_tokens})
        return {"text": text, "finish_reason": finish, "provider_id": "mock", "model_id": "mock-1", "usage": None}

    fake.calls = []
    return fake


async def test_title_prompt_is_general_and_allows_greetings(home: Path, monkeypatch):
    rt = mock_runtime(home)
    fake = _fake_reply("Greeting")
    monkeypatch.setattr(runtime_mod, "aux_complete", fake)
    task = rt.create_task(kind="quick")
    await rt._generate_title(task["id"], "hello there")
    assert rt.db.get_task(task["id"])["title"] == "Greeting"
    req = fake.calls[0]
    assert req["purpose"] == "title"
    assert "coding tasks" not in req["system"]
    assert "greeting" in req["system"].lower()
    assert "never reply that no task was provided" in req["system"].lower()


async def test_title_refusal_falls_back_to_first_message(home: Path, monkeypatch):
    rt = mock_runtime(home)
    monkeypatch.setattr(runtime_mod, "aux_complete", _fake_reply("No coding task provided"))
    task = rt.create_task(kind="quick")
    await rt._generate_title(task["id"], "hello there")
    # the model's refusal must not become the sidebar title
    assert rt.db.get_task(task["id"])["title"] == "hello there"


async def test_title_cleanup_and_refusal_variants(home: Path, monkeypatch):
    rt = mock_runtime(home)
    cases = [
        ("Title: Fix login bug.", "Fix login bug"),
        ('"Add dark mode"', "Add dark mode"),
        ("No task provided", "hello there"),
        ("N/A", "hello there"),
        ("untitled", "hello there"),
        ("Sure, here is the title: Ship it", "Sure, here is the title: Ship it"),
    ]
    for raw, want in cases:
        monkeypatch.setattr(runtime_mod, "aux_complete", _fake_reply(raw))
        task = rt.create_task(kind="quick")
        await rt._generate_title(task["id"], "hello there")
        assert rt.db.get_task(task["id"])["title"] == want, raw


async def test_title_length_retry_uses_larger_budget(home: Path, monkeypatch):
    rt = mock_runtime(home)
    calls: list[int] = []

    async def fake(sm, purpose, task, *, system, user_text, max_tokens=256, capture=None):
        calls.append(max_tokens)
        if len(calls) == 1:
            return {"text": "", "finish_reason": "length", "provider_id": "mock", "model_id": "mock-1", "usage": None}
        return {"text": "Count loaded folders", "finish_reason": "stop", "provider_id": "mock", "model_id": "mock-1", "usage": None}

    monkeypatch.setattr(runtime_mod, "aux_complete", fake)
    task = rt.create_task(kind="quick")
    await rt._generate_title(task["id"], "how many folders are loaded?")
    assert rt.db.get_task(task["id"])["title"] == "Count loaded folders"
    assert calls == [512, 1536]
