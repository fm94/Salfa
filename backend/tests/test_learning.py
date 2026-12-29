"""Learning (reflection) is strictly manual: never scheduled, only via learn_now / the button."""

from __future__ import annotations

import asyncio
from pathlib import Path

from conftest import mock_runtime, wait_idle, wait_until
from salfa.agent.learning import apply_learning, dismiss_learning, undo_learning


async def test_reflection_runs_only_when_asked_and_auto_applies(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "auto"})
    task = rt.create_task(workdir=str(repo))
    prompt0 = task["system_prompt"]
    await rt.send_message(
        task["id"],
        "thanks! LEARN: Build with npm run build\nLEARN_USER: Prefers short answers\nSKILL: release-check | Steps to verify a release",
    )
    await wait_idle(rt, task["id"])
    await asyncio.sleep(0.25)  # give a (buggy) background reflection every chance to run
    assert rt.db.list_learnings() == []
    assert "Build with npm run build" not in rt.memory.read("memory")
    assert not hasattr(rt, "schedule_reflection")
    assert not hasattr(rt, "_reflections")

    res = await rt.learn_now(task["id"])
    assert res["proposals"] == 3
    learnings = rt.db.list_learnings(status="applied")
    kinds = sorted(item["kind"] for item in learnings)
    assert kinds == ["memory", "skill_create", "user"]
    assert "Build with npm run build" in rt.memory.read("memory")
    assert "Prefers short answers" in rt.memory.read("user")
    sk = rt.skills.get("release-check")
    assert sk is not None and sk.origin == "learned" and "Steps to verify a release" in sk.body
    # the running task's frozen prompt is untouched; a new task picks everything up
    assert rt.db.get_task(task["id"])["system_prompt"] == prompt0
    t2 = rt.create_task(workdir=str(repo))
    assert "Build with npm run build" in t2["system_prompt"]
    assert "release-check" in t2["system_prompt"]


async def test_reflection_no_proposals_is_quiet(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "auto"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "just a normal message")
    await wait_idle(rt, task["id"])
    await asyncio.sleep(0.2)
    assert rt.db.list_learnings() == []
    assert (rt.db.get_task(task["id"]) or {}).get("learned") == 0

    res = await rt.learn_now(task["id"])
    assert res["proposals"] == 0
    assert rt.db.list_learnings() == []
    assert rt.memory.read("memory") == ""


async def test_suggest_mode_then_accept_and_undo(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "suggest"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "LEARN_USER: Likes tabs over spaces")
    await wait_idle(rt, task["id"])
    assert rt.db.list_learnings() == []  # no automatic reflection
    await rt.learn_now(task["id"])
    pending = await wait_until(lambda: rt.db.list_learnings(status="pending") or None)
    learning = pending[0]
    assert learning["kind"] == "user" and learning["status"] == "pending"
    assert rt.memory.read("user") == ""  # nothing written until accepted

    res = apply_learning(rt, learning, rt.db.get_task(task["id"]))
    assert res["status"] == "applied"
    assert "Likes tabs over spaces" in rt.memory.read("user")

    res = undo_learning(rt, rt.db.get_learning(learning["id"]))
    assert res["ok"] and res["learning"]["status"] == "undone"
    assert "Likes tabs" not in rt.memory.read("user")


async def test_dismiss_learning(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "suggest"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "LEARN: some fact")
    await wait_idle(rt, task["id"])
    assert rt.db.list_learnings() == []
    await rt.learn_now(task["id"])
    learning = (await wait_until(lambda: rt.db.list_learnings(status="pending") or None))[0]
    dismiss_learning(rt, learning)
    assert rt.db.get_learning(learning["id"])["status"] == "dismissed"
    assert "some fact" not in rt.memory.read("memory")


async def test_skill_learning_can_be_undone(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "auto"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "SKILL: db-backup | Backing up the database safely")
    await wait_idle(rt, task["id"])
    assert rt.db.list_learnings() == []
    await rt.learn_now(task["id"])
    learning = (await wait_until(lambda: rt.db.list_learnings(status="applied") or None))[0]
    assert learning["kind"] == "skill_create" and rt.skills.get("db-backup") is not None
    res = undo_learning(rt, learning)
    assert res["ok"] and rt.skills.get("db-backup") is None


async def test_off_mode_disables_even_manual_reflection(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "off"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "LEARN: should never be learned")
    await wait_idle(rt, task["id"])
    res = await rt.learn_now(task["id"])
    assert res.get("skipped") == "learning is off"
    assert rt.db.list_learnings() == []
    assert "should never be learned" not in rt.memory.read("memory")


async def test_capped_writes_become_pending(home: Path, repo: Path):
    rt = mock_runtime(home, learning={"mode": "auto", "max_writes_per_task": 1})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "LEARN: First fact\nLEARN: Second fact")
    await wait_idle(rt, task["id"])
    assert rt.db.list_learnings() == []
    await rt.learn_now(task["id"])
    applied = await wait_until(lambda: rt.db.list_learnings(status="applied") or None)
    pending = await wait_until(lambda: rt.db.list_learnings(status="pending") or None)
    assert len(applied) == 1 and len(pending) == 1
