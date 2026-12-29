"""Agent loop end-to-end with the deterministic mock provider."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path


from conftest import active_contents, mock_runtime, wait_idle, wait_until
from salfa.agent.compact import compact_task


async def test_plain_reply_title_and_usage(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    assert task["title"] == "New task" and task["status"] == "idle"
    assert task["system_prompt"] and "Salfa" in task["system_prompt"]
    await rt.send_message(task["id"], "hello world")
    await wait_idle(rt, task["id"])
    # finished workers release their session state (no unbounded sessions dict growth)
    assert rt.sessions == {}
    msgs = rt.db.list_messages(task["id"])
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "Mock reply: hello world"
    await wait_until(lambda: (rt.db.get_task(task["id"]) or {}).get("title") == "Mock: hello world")
    t = rt.db.get_task(task["id"])
    assert t["tokens_in"] > 0 and t["tokens_out"] > 0
    assert t["context_tokens"] == t["last_usage"]["input_tokens"] + t["last_usage"]["output_tokens"]
    assert t["last_usage"]["cache_rate"] >= 0
    # second turn keeps accumulating, prefix stays identical (cache-first epoch)
    prompt_before = t["system_prompt"]
    await rt.send_message(task["id"], "second message")
    await wait_idle(rt, task["id"])
    t2 = rt.db.get_task(task["id"])
    assert t2["system_prompt"] == prompt_before and t2["prompt_epoch"] == t["prompt_epoch"]
    assert t2["tokens_in"] > t["tokens_in"] and t2["tokens_out"] > t["tokens_out"]
    # mock simulates cache hits for the non-tail portion
    assert t2["last_usage"]["cached_tokens"] > 0


async def test_tool_call_creates_file_and_reports_changes(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:edit hello.txt hello from salfa\\nsecond line")
    await wait_idle(rt, task["id"])
    assert (repo / "hello.txt").read_text() == "hello from salfa\nsecond line\n"
    msgs = rt.db.list_messages(task["id"])
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert msgs[1]["tool_calls"][0]["name"] == "write_file"
    assert msgs[2]["tool_name"] == "write_file" and msgs[2]["meta"]["ok"] is True
    assert "Done — write_file" in msgs[3]["content"]
    events = [e["type"] for e in rt.db.list_events(task["id"])]
    assert "files.changed" in events and "message.completed" in events
    changes = rt.tracker.changes(rt.db.get_task(task["id"]))
    assert [f["path"] for f in changes["files"]] == ["hello.txt"]


async def test_shell_tool_via_cli_bridge_not_available_directly(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:shell echo direct")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    tool_msg = next(m for m in msgs if m["role"] == "tool")
    assert tool_msg["meta"]["ok"] is True and "direct" in tool_msg["content"]
    assert tool_msg["meta"]["exit_code"] == 0


async def test_approval_deny_then_allow(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), approval_mode="auto")
    await rt.send_message(task["id"], "mock:edit note.txt first")
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    assert approval["tool"] == "write_file"
    assert approval["preview"]["kind"] == "diff" and approval["preview"]["created"] is True
    assert rt.db.get_task(task["id"])["status"] == "awaiting_approval"
    rt.resolve_approval(approval["id"], "deny", "not yet")
    await wait_idle(rt, task["id"])
    assert not (repo / "note.txt").exists()
    denied = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"][0]
    assert denied["meta"]["denied"] is True and "not yet" in denied["content"]
    # second attempt: approve with remember → rule stored, third edit needs no approval
    await rt.send_message(task["id"], "mock:edit note.txt second")
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    rt.resolve_approval(approval["id"], "allow", remember=True)
    await wait_idle(rt, task["id"])
    assert (repo / "note.txt").read_text() == "second\n"
    rules = [r.model_dump() for r in rt.settings.approvals.rules]
    assert any(r["tool"] == "write_file" for r in rules)
    await rt.send_message(task["id"], "mock:edit note.txt third")
    await wait_idle(rt, task["id"])
    assert (repo / "note.txt").read_text() == "third\n"
    assert rt.db.pending_approvals(task["id"]) == []


async def test_approval_allow_single(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), approval_mode="ask")
    await rt.send_message(task["id"], "mock:shell echo approved-ok")
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    assert approval["preview"] == {"kind": "command", "command": "echo approved-ok"}
    rt.resolve_approval(approval["id"], "allow")
    await wait_idle(rt, task["id"])
    tool_msg = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"][0]
    assert "approved-ok" in tool_msg["content"]


async def test_ask_user_blocks_until_answered(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:ask Which color?")
    q = await wait_until(lambda: (rt.db.pending_questions(task["id"]) or [None])[0])
    assert q["question"] == "Which color?" and q["options"] is None
    assert rt.db.get_task(task["id"])["status"] == "awaiting_input"
    rt.resolve_question(q["id"], "blue")
    await wait_idle(rt, task["id"])
    tool_msg = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"][0]
    assert tool_msg["content"] == "User answered: blue"
    assert rt.db.get_task(task["id"])["status"] == "idle"


async def test_steering_is_injected_before_turn_ends(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:slow 0.5 alpha beta gamma")
    await wait_until(lambda: (rt.db.get_task(task["id"])["status"] == "running"))
    await asyncio.sleep(0.1)
    res = await rt.send_message(task["id"], "steer: please also say hi", mode="steer")
    assert res["mode"] == "steer"
    steer_msg = rt.db.get_message(task["id"], res["seq"])
    assert not steer_msg["active"] and steer_msg["meta"]["steer"] and steer_msg["meta"]["pending"]
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    steer_final = msgs[2]
    assert steer_final["content"].startswith("steer:") and steer_final["active"] == 1
    assert steer_final["meta"]["steer"] is True and steer_final["meta"]["pending"] is False
    assert msgs[3]["content"] == "Mock reply: steer: please also say hi"
    assert rt.db.get_task(task["id"])["status"] == "idle"


async def test_queue_waits_for_current_turn(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:slow 0.4 first work")
    await wait_until(lambda: (rt.db.get_task(task["id"])["status"] == "running"))
    res = await rt.send_message(task["id"], "queued follow-up", mode="queue")
    assert res["mode"] == "queue"
    queued = rt.db.get_message(task["id"], res["seq"])
    assert queued["active"] == 0 and queued["meta"]["queued"] is True
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[2]["content"] == "queued follow-up" and msgs[2]["active"] == 1
    assert msgs[3]["content"] == "Mock reply: queued follow-up"
    # deleting a queued message works while idle? it's already promoted; test delete on a new queued one
    await rt.send_message(task["id"], "mock:slow 0.4 again")
    await wait_until(lambda: (rt.db.get_task(task["id"])["status"] == "running"))
    res2 = await rt.send_message(task["id"], "drop me", mode="queue")
    assert rt.delete_queued(task["id"], res2["seq"])["ok"] is True
    await wait_idle(rt, task["id"])
    assert all("drop me" not in (m["content"] or "") for m in rt.db.list_messages(task["id"]))


async def test_stop_interrupts_and_turns_partial_message(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:slow 3 long streaming text")
    await wait_until(lambda: (rt.sessions.get(task["id"]) and rt.sessions[task["id"]].live and len(rt.sessions[task["id"]].live.get("content") or "") > 2) or False)
    await rt.stop_task(task["id"])
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    assert t["status"] == "idle"
    msgs = rt.db.list_messages(task["id"])
    assert any(m["role"] == "assistant" and (m["meta"] or {}).get("interrupted") for m in msgs)
    # a new message still works after a stop
    await rt.send_message(task["id"], "after stop")
    await wait_idle(rt, task["id"])
    assert active_contents(rt, task["id"], "assistant")[-1] == "Mock reply: after stop"


async def test_parallel_tasks_run_concurrently(home: Path, repo: Path):
    rt = mock_runtime(home)
    t1 = rt.create_task(workdir=str(repo))
    t2 = rt.create_task(workdir=str(repo))
    start = time.time()
    # 0.8 s per task; run sequentially = ≥ 1.6 s, concurrently ≈ 0.8 s + overhead. The threshold
    # leaves generous slack for slow CI runners while still failing on serialised tasks.
    await asyncio.gather(
        rt.send_message(t1["id"], "mock:slow 0.8 one"),
        rt.send_message(t2["id"], "mock:slow 0.8 two"),
    )
    await wait_until(lambda: rt.db.get_task(t1["id"])["status"] == "running" and rt.db.get_task(t2["id"])["status"] == "running")
    await asyncio.gather(wait_idle(rt, t1["id"]), wait_idle(rt, t2["id"]))
    elapsed = time.time() - start
    assert elapsed < 1.5, f"tasks did not run in parallel ({elapsed:.2f}s)"
    assert "one" in active_contents(rt, t1["id"], "assistant")[-1]
    assert "two" in active_contents(rt, t2["id"], "assistant")[-1]


async def test_missing_model_error_then_resume(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    # break the provider configuration under the running runtime
    rt.sm.patch({"providers": {}})
    await rt.send_message(task["id"], "will fail")
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    assert t["status"] == "error" and "not configured" in (t["error"] or "")
    errs = [e for e in rt.db.list_events(task["id"]) if e["type"] == "run.error"]
    assert errs and errs[-1]["payload"]["code"] == "model_missing"
    # fix settings and resume the same turn
    rt.sm.patch({"providers": {"mock": {"name": "Mock", "type": "mock", "base_url": "", "models": [{"id": "mock-1"}]}}})
    res = await rt.resume_task(task["id"])
    assert res["ok"]
    await wait_idle(rt, task["id"])
    assert rt.db.get_task(task["id"])["status"] == "idle"
    assert active_contents(rt, task["id"], "assistant")[-1] == "Mock reply: will fail"


async def test_memory_tool_updates_store_but_not_running_prompt(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    prompt1 = task["system_prompt"]
    await rt.send_message(task["id"], "mock:memory Project uses tab indentation")
    await wait_idle(rt, task["id"])
    assert "Project uses tab indentation" in rt.memory.read("memory")
    t = rt.db.get_task(task["id"])
    assert t["system_prompt"] == prompt1 and "tab indentation" not in t["system_prompt"]
    # snapshot at the next task includes it
    t2 = rt.create_task(workdir=str(repo))
    assert "tab indentation" in t2["system_prompt"]
    # explicit refresh starts a new epoch for the old task
    reloaded = rt.build_epoch(task["id"])
    assert "tab indentation" in reloaded["system_prompt"] and reloaded["prompt_epoch"] == t["prompt_epoch"] + 1


async def test_epoch_drift_rebuild_when_setting_enabled(home: Path, repo: Path):
    rt = mock_runtime(home, memory={"refresh": "new_epoch"})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "first")
    await wait_idle(rt, task["id"])
    rt.memory.apply_ops([{"action": "add", "target": "memory", "content": "fresh fact"}], source="test")
    await rt.send_message(task["id"], "second")
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    assert "fresh fact" in t["system_prompt"] and t["prompt_epoch"] == 2


async def test_manual_compaction_summarizes_history(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"compaction": {"enabled": True, "auto_threshold": 0.99, "keep_recent_tokens": 1000}})
    task = rt.create_task(workdir=str(repo))
    for i in range(4):
        await rt.send_message(task["id"], "x" * 2400 + f" turn {i}")
        await wait_idle(rt, task["id"])
    res = await compact_task(rt, rt.db.get_task(task["id"]), manual=True)
    assert res["compacted"] is True and res["removed"] >= 1
    msgs = rt.db.list_messages(task["id"])
    summary = [m for m in msgs if (m["meta"] or {}).get("kind") == "summary"]
    assert len(summary) == 1 and summary[0]["active"] == 1
    assert summary[0]["content"].startswith("## Context summary")
    assert sum(1 for m in msgs if m["active"] == 0) == res["removed"]
    # the task continues normally after compaction
    await rt.send_message(task["id"], "after compact")
    await wait_idle(rt, task["id"])
    assert active_contents(rt, task["id"], "assistant")[-1] == "Mock reply: after compact"


async def test_auto_compaction_triggers_at_threshold(home: Path, repo: Path):
    rt = mock_runtime(
        home,
        providers={"mock": {"name": "Mock", "type": "mock", "base_url": "", "models": [
            {"id": "mock-1", "context_window": 200_000, "max_tokens": 8192, "reasoning": "none"},
            {"id": "mock-small", "context_window": 16_000, "max_tokens": 1024, "reasoning": "none"},
        ]}},
        agent={"compaction": {"enabled": True, "auto_threshold": 0.25, "keep_recent_tokens": 1000}},
    )
    task = rt.create_task(workdir=str(repo), model="mock-small")
    for i in range(3):
        await rt.send_message(task["id"], "y" * 2400 + f" long message {i}")
        await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert any((m["meta"] or {}).get("kind") == "summary" for m in msgs), "auto compaction did not trigger"
    assert any(m["active"] == 0 for m in msgs)
    events = [e["type"] for e in rt.db.list_events(task["id"])]
    assert "context.compacted" in events


async def test_title_falls_back_when_aux_disabled(home: Path, repo: Path):
    rt = mock_runtime(home, auxiliary={"title": {"enabled": False}})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "Fix the login page redirect bug please")
    await wait_idle(rt, task["id"])
    await wait_until(lambda: (rt.db.get_task(task["id"]) or {})["title"] != "New task")
    assert rt.db.get_task(task["id"])["title"] == "Fix the login page redirect bug please"
