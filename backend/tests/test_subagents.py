"""Subagent delegation: fresh child conversations, parallel batches, limits, approvals, gates."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from conftest import mock_runtime, wait_idle, wait_until
from salfa.agent.context import build_chat_request
from salfa.agent.prompt import build_epoch_payload
from salfa.config import SettingsError, SubagentsSettings
from salfa.tools.schemas import SUBAGENT_TOOL_NAMES, tools_for_subagent, tools_for_task
from test_api import H, make_client

NO_TITLE = {"auxiliary": {"title": {"enabled": False}}}


def _tools(rt, task):
    agent = rt.agent_for(task)
    req = build_chat_request(task=task, agent=agent, messages=[{"role": "user", "content": "hi"}], settings=rt.settings)
    return [t["function"]["name"] for t in req.tools]


def test_subagents_settings_defaults_and_bounds():
    cfg = SubagentsSettings()
    assert cfg.enabled is True and cfg.max_parallel == 3
    with pytest.raises(ValidationError):
        SubagentsSettings(max_parallel=0)
    with pytest.raises(ValidationError):
        SubagentsSettings(max_parallel=11)


def test_subagent_tool_is_gated_by_task_and_settings(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    enabled = rt.create_task(workdir=str(repo), title="on")
    assert enabled["subagents_enabled"] == 1
    names = _tools(rt, enabled)
    assert "subagent" in names and "workflow_plan" not in names
    assert "Delegate self-contained work with `subagent`" in (enabled["system_prompt"] or "")
    # workflow planning is independent: it only enters the tool set when enabled on the task
    wf = rt.create_task(workdir=str(repo), title="wf", workflow_enabled=True)
    assert "subagent" in _tools(rt, wf) and "workflow_plan" in _tools(rt, wf)
    # quick chats never get it
    quick = rt.create_task(kind="quick")
    assert "subagent" not in _tools(rt, quick)
    assert "subagent" not in (quick["system_prompt"] or "")
    # per-task off
    off = rt.create_task(workdir=str(repo), title="off", subagents_enabled=False)
    assert off["subagents_enabled"] == 0
    assert "subagent" not in _tools(rt, off)
    assert "`subagent` tool" not in (off["system_prompt"] or "")
    # global off hides it for new epochs of enabled tasks too
    rt.settings.subagents.enabled = False
    assert "subagent" not in _tools(rt, enabled)
    rt.settings.subagents.enabled = True
    rt.sm.patch({"subagents": {"max_parallel": 5}})
    rebuilt = rt.build_epoch(enabled["id"], bump=True)
    assert "subagent" in _tools(rt, rebuilt)
    # child tool set never contains subagent/ask_user/memory/workflow tools
    agent = rt.agent_for(enabled)
    child = {t["function"]["name"] for t in tools_for_subagent(agent, web_enabled=True)}
    assert child.isdisjoint({"subagent", "ask_user", "memory", "workflow_plan", "workflow_update"})
    assert {"shell", "read_file", "write_file", "edit_file", "grep", "glob"} <= child
    assert tools_for_task(agent, subagents_enabled=True)


async def test_subagent_runs_fresh_conversation_and_records_usage(home: Path, repo: Path):
    rt = mock_runtime(home, debug={"enabled": True}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="fresh")
    tid = task["id"]

    # prior parent conversation history that the child must never see
    await rt.send_message(tid, "SECRET_PARENT_HISTORY_123")
    await wait_idle(rt, tid)
    await rt.send_message(tid, "mock:subagent inspect the repo")
    await wait_idle(rt, tid)

    msgs = rt.db.list_messages(tid, active_only=True)
    tool_msgs = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tool_msgs) == 1
    tm = tool_msgs[0]
    assert tm["meta"]["ok"] is True and tm["meta"]["subagent"] is True
    assert "Subagent result: inspect the repo" in tm["content"]
    assert tm["meta"]["description"] == "Delegated task"
    assert isinstance(tm["meta"]["steps"], int) and tm["meta"]["steps"] >= 1
    # only the single result came back — the child's own messages are not in the parent transcript
    assert not any("Additional context" in (m.get("content") or "") for m in msgs)
    final = [m for m in msgs if m["role"] == "assistant" and not m.get("tool_calls")]
    assert final and "Done — subagent" in final[-1]["content"]

    # token usage is logged under the subagent purpose and totaled on the task without
    # clobbering the main loop's last_usage/context_tokens
    stats = rt.db.stats(days=0)
    purposes = {p["purpose"]: p for p in stats["by_purpose"]}
    assert "subagent" in purposes and purposes["subagent"]["requests"] == 1
    fresh = rt.db.get_task(tid)
    assert fresh["tokens_in"] > 0 and fresh["tokens_out"] > 0
    assert fresh["context_tokens"] == fresh["last_usage"]["input_tokens"] + fresh["last_usage"]["output_tokens"]

    # the captured child request really starts from scratch: only its brief, no parent history
    entries = rt.db.list_debug_entries(tid)
    sub_entries = [e for e in entries if e["purpose"] == "subagent"]
    assert len(sub_entries) == 1
    full = rt.db.get_debug_entry(tid, sub_entries[0]["id"])
    assert full is not None
    body = full["request"]["body"]
    user_texts = [m["content"] for m in body["messages"] if m.get("role") == "user"]
    assert len(user_texts) == 1
    assert "inspect the repo" in user_texts[0] and "Mock context line." in user_texts[0]
    assert "SECRET_PARENT_HISTORY_123" not in user_texts[0]
    assert "You are Salfa, a subagent" in body["system"]
    assert "fresh conversation" in body["system"]
    # child tools exclude delegation, user questions, memory writes and workflow ownership
    assert "subagent" not in body["tools"] and "workflow_plan" not in body["tools"]
    assert "ask_user" not in body["tools"] and "memory" not in body["tools"]


async def test_subagent_parallel_limit_honored(home: Path, repo: Path):
    rt = mock_runtime(home, subagents={"max_parallel": 2}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="limit")
    tid = task["id"]
    await rt.send_message(tid, "mock:subagents 4 research topic")
    await wait_idle(rt, tid)
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 4
    oks = [m for m in tms if m["meta"]["ok"]]
    limited = [m for m in tms if m["meta"].get("limit_reached")]
    assert len(oks) == 2 and len(limited) == 2
    assert all("Subagent result: research topic" in m["content"] for m in oks)
    assert all("Subagent limit reached" in m["content"] and "at most 2" in m["content"] for m in limited)
    # results stay in the original call order
    assert "#1" in tms[0]["content"] and "#2" in tms[1]["content"]
    assert limited[0] is tms[2] and limited[1] is tms[3]


async def test_subagent_approvals_route_through_parent_task(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="approve", approval_mode="auto")
    tid = task["id"]
    await rt.send_message(tid, "mock:subagent mock:child_write child.txt")
    approval = await wait_until(
        lambda: (rt.db.pending_approvals(tid) or [None])[0], timeout=10.0, message="child write approval did not appear"
    )
    assert approval["tool"] == "write_file"
    assert approval["args"]["path"] == "child.txt"
    rt.resolve_approval(approval["id"], "allow")
    await wait_idle(rt, tid)
    assert (repo / "child.txt").read_text() == "subagent was here\n"
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 1 and tms[0]["meta"]["ok"] is True
    assert "Subagent result: wrote child.txt" in tms[0]["content"]
    # only the subagent tool call is in the parent transcript — not the child's write_file call
    assert not any(m.get("tool_name") == "write_file" for m in msgs)


async def test_subagent_cannot_spawn_nested_subagents(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="nested")
    tid = task["id"]
    await rt.send_message(tid, "mock:subagent mock:child_nested x")
    await wait_idle(rt, tid)
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 1 and tms[0]["meta"]["ok"] is True
    assert "nested tool error observed" in tms[0]["content"]


async def test_subagent_parallel_batch_runs_concurrently(home: Path, repo: Path):
    import time

    rt = mock_runtime(home, subagents={"max_parallel": 3}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="parallel")
    tid = task["id"]
    started = time.monotonic()
    # each child sleeps 0.5s; run sequentially this would take >1.0s
    await rt.send_message(tid, "mock:subagents 2 mock:sleep 0.5 item")
    await wait_idle(rt, tid)
    elapsed = time.monotonic() - started
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 2 and all(m["meta"]["ok"] for m in tms)
    assert all("Subagent result: item" in m["content"] for m in tms)
    assert elapsed < 0.95, f"subagents did not run concurrently (took {elapsed:.2f}s)"


async def test_subagent_continuation_after_length_cut(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="cut")
    tid = task["id"]
    await rt.send_message(tid, "mock:subagent mock:cut long")
    await wait_idle(rt, tid)
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 1 and tms[0]["meta"]["ok"] is True
    assert "part1" in tms[0]["content"] and "part2" in tms[0]["content"]
    assert tms[0]["meta"]["steps"] == 2


async def test_subagent_gate_rejects_when_task_disabled(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="off", subagents_enabled=False)
    tid = task["id"]
    await rt.send_message(tid, "mock:subagent hello")
    await wait_idle(rt, tid)
    msgs = rt.db.list_messages(tid, active_only=True)
    tms = [m for m in msgs if m["role"] == "tool" and m["tool_name"] == "subagent"]
    assert len(tms) == 1 and tms[0]["meta"]["ok"] is False
    assert "disabled for this task" in tms[0]["content"]


async def test_subagent_api_task_flag_and_settings_validation(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "title": "default-on"})
        assert r.status_code == 200, r.text
        assert r.json()["task"]["subagents_enabled"] == 1
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "title": "off", "subagents_enabled": False})
        assert r.status_code == 200, r.text
        assert r.json()["task"]["subagents_enabled"] == 0
    # settings validation rejects values outside 1..10 through the manager too
    with pytest.raises(SettingsError):
        rt.sm.patch({"subagents": {"max_parallel": 11}})
    rt.sm.patch({"subagents": {"max_parallel": 10, "enabled": True}})
    assert rt.settings.subagents.max_parallel == 10
    assert SUBAGENT_TOOL_NAMES == {"subagent"}
    # epoch payload hash changes when the subagent tool is included
    agent = rt.agent_for(rt.db.get_task(rt.db.list_tasks()[0]["id"]))
    a = build_epoch_payload(
        agent=agent, settings=rt.settings, paths=rt.paths, skills=rt.skills, memory_snapshot={"memory": "", "user": ""},
        workdir=repo, approval_mode="auto", has_git=True, workspace=None, git_branch="main", git_root=str(repo),
        workflow_text="", kind="task", subagents_enabled=False,
    )
    b = build_epoch_payload(
        agent=agent, settings=rt.settings, paths=rt.paths, skills=rt.skills, memory_snapshot={"memory": "", "user": ""},
        workdir=repo, approval_mode="auto", has_git=True, workspace=None, git_branch="main", git_root=str(repo),
        workflow_text="", kind="task", subagents_enabled=True,
    )
    assert a["tools_hash"] != b["tools_hash"]
