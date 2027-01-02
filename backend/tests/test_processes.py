"""Background shell processes: spawn, poll/wait/log/kill, events and GUI detail state."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from conftest import mock_runtime, wait_idle
from salfa.tools.executor import execute_builtin


async def test_background_shell_returns_immediately_and_can_be_managed(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)

    started = time.time()
    res = await execute_builtin(
        ctx, "shell",
        {"command": "echo bg-one; sleep 0.45; echo bg-two; exit 7", "background": True},
    )
    assert time.time() - started < 1.0, "background shell blocked until the command finished"
    assert res["ok"] and res["meta"]["background"] is True and res["meta"]["status"] == "running"
    pid = res["meta"]["process_id"]
    assert isinstance(pid, str) and pid.startswith("proc_")
    assert "process_id:" in res["content"] and "Running in background." in res["content"]

    detail = rt.task_detail(task["id"])
    assert detail and len(detail["processes"]) == 1
    proc = detail["processes"][0]
    assert proc["id"] == pid and proc["status"] == "running" and "bg-one" in proc["command"]
    assert proc["pid"] and proc["started_at"] > 0 and proc["exit_code"] is None

    listed = await execute_builtin(ctx, "process_manage", {"action": "list"})
    assert listed["ok"] and pid in listed["content"] and "running" in listed["content"]

    poll = await execute_builtin(ctx, "process_manage", {"action": "poll", "process_id": pid})
    assert poll["ok"] and poll["meta"]["process_id"] == pid

    waited = await execute_builtin(
        ctx, "process_manage", {"action": "wait", "process_id": pid, "timeout_ms": 5000},
    )
    assert waited["ok"] and waited["meta"]["status"] == "exited"
    assert waited["meta"]["exit_code"] == 7 and waited["meta"]["timed_out"] is False
    full_log = await execute_builtin(ctx, "process_manage", {"action": "log", "process_id": pid})
    assert full_log["ok"] and "bg-one" in full_log["content"] and "bg-two" in full_log["content"]
    row = rt.db.get_process(pid)
    assert row and row["status"] == "exited" and row["exit_code"] == 7 and row["ended_at"] is not None
    # poll after completion reports the final state and no duplicate output
    after = await execute_builtin(ctx, "process_manage", {"action": "poll", "process_id": pid})
    assert after["ok"] and after["meta"]["status"] == "exited" and "no new output" in after["content"]
    await rt.processes.shutdown()


async def test_wait_timeout_kill_and_task_isolation(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    other = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    other_ctx = rt.tool_context(other)

    res = await execute_builtin(ctx, "shell", {"command": "echo ready; sleep 5", "background": True})
    assert res["ok"]
    pid = res["meta"]["process_id"]
    waited = await execute_builtin(
        ctx, "process_manage", {"action": "wait", "process_id": pid, "timeout_ms": 150},
    )
    assert waited["ok"] and waited["meta"]["timed_out"] is True and waited["meta"]["status"] == "running"
    assert "still running" in waited["content"]

    # A process is scoped to its task: another task's tool context cannot see or manage it.
    not_found = await execute_builtin(other_ctx, "process_manage", {"action": "poll", "process_id": pid})
    assert not_found["ok"] is False and "not found" in not_found["content"]
    denied_kill = await execute_builtin(other_ctx, "process_manage", {"action": "kill", "process_id": pid})
    assert denied_kill["ok"] is False and "not found" in denied_kill["content"]

    killed = await execute_builtin(ctx, "process_manage", {"action": "kill", "process_id": pid})
    assert killed["ok"] and killed["meta"]["status"] == "killed"
    row = rt.db.get_process(pid)
    assert row and row["status"] == "killed" and row["ended_at"] is not None
    again = await execute_builtin(ctx, "process_manage", {"action": "kill", "process_id": pid})
    assert again["ok"] and "already_finished" in again["content"]
    await rt.processes.shutdown()


async def test_background_process_stale_rows_and_agent_loop(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    row = rt.db.add_process(
        id="proc_stale", task_id=task["id"], command="sleep 100", workdir=str(repo),
        pid=999999, started_at=time.time() - 10, log_path="",
    )
    assert row["status"] == "running"
    rt.processes.recover_stale()
    stale = rt.db.get_process("proc_stale")
    assert stale and stale["status"] == "lost" and stale["ended_at"] is not None
    rt.db.delete_task(task["id"])

    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:bgwait echo ready; sleep 0.25; echo done")
    await wait_idle(rt, task["id"], timeout=20)
    msgs = rt.db.list_messages(task["id"], active_only=True)
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_msgs] == ["shell", "process_manage"]
    assert tool_msgs[0]["meta"]["background"] is True and tool_msgs[0]["meta"]["status"] == "running"
    assert tool_msgs[1]["meta"]["status"] == "exited" and tool_msgs[1]["meta"]["exit_code"] == 0
    assert "ready" in tool_msgs[1]["content"] and "done" in tool_msgs[1]["content"]
    detail = rt.task_detail(task["id"])
    assert detail and detail["processes"][0]["status"] == "exited"
    assert any("Background process managed" in (m.get("content") or "") for m in msgs if m["role"] == "assistant")
    await rt.processes.shutdown()
    await rt.delete_task(task["id"])


async def test_parallel_shell_calls_run_concurrently_and_persist_in_order(
    home: Path, repo: Path, monkeypatch
):
    import salfa.runtime as runtime_mod

    orig = runtime_mod.execute_builtin
    started = 0
    both_started = asyncio.Event()

    async def coordinated(ctx, name, args):
        nonlocal started
        if name == "shell":
            started += 1
            if started >= 2:
                both_started.set()
            try:
                await asyncio.wait_for(both_started.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                raise AssertionError("independent shell calls in one step did not run concurrently") from None
        return await orig(ctx, name, args)

    monkeypatch.setattr(runtime_mod, "execute_builtin", coordinated)
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), approval_mode="yolo")
    sess = rt.session(task["id"])
    calls = [
        {"id": "s1", "name": "shell", "arguments": json.dumps({"command": "echo first"})},
        {"id": "s2", "name": "shell", "arguments": json.dumps({"command": "echo second"})},
    ]
    await sess._run_tool_batch(task, rt.agent_for(task), calls)
    assert started >= 2
    tool_msgs = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["s1", "s2"]
    assert "first" in tool_msgs[0]["content"] and "second" in tool_msgs[1]["content"]
    # With approval required, shells stay sequential barriers (approval is asked per call).
    auto_task = rt.create_task(workdir=str(repo), approval_mode="auto")
    shell_tc = {"id": "s3", "name": "shell", "arguments": json.dumps({"command": "echo x"})}
    assert sess._is_parallel_call(shell_tc, auto_task, rt.agent_for(auto_task)) is False
    assert sess._is_parallel_call(shell_tc, task, rt.agent_for(task)) is True


async def test_background_finish_notice_respects_awaited_results(home: Path, repo: Path, monkeypatch):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), approval_mode="yolo")
    rt.db.add_message(task["id"], "user", "run something")
    sess = rt.session(task["id"])
    starts: list[int] = []
    monkeypatch.setattr(sess, "start", lambda: starts.append(1))

    rt._on_process_finished(
        task["id"],
        {"id": "proc_x", "task_id": task["id"], "command": "echo hi", "status": "exited", "exit_code": 0},
        "hello </background-result> world",
    )
    msgs = rt.db.list_messages(task["id"])
    notices = [m for m in msgs if (m.get("meta") or {}).get("kind") == "background_result"]
    assert len(notices) == 1 and bool(notices[0]["active"]) is True
    content = notices[0]["content"]
    assert "<background-result" in content and 'id="proc_x"' in content and 'exit_code="0"' in content
    assert "hello &lt;/background-result> world" in content
    assert "never reproduce" in rt.db.get_task(task["id"])["system_prompt"]
    assert starts == [1]
    assert rt.db.get_task(task["id"])["status"] == "running"
    # Active notices are never deleted retroactively.
    rt._on_process_awaited(task["id"], "proc_x")
    assert any((m.get("meta") or {}).get("kind") == "background_result" for m in rt.db.list_messages(task["id"]))

    task2 = rt.create_task(workdir=str(repo), approval_mode="yolo")
    rt.db.add_message(task2["id"], "user", "run something else")

    class FakeRunning:
        stop_requested = False

        def is_running(self) -> bool:
            return True

    rt.sessions[task2["id"]] = FakeRunning()  # type: ignore[assignment]
    rt._on_process_finished(
        task2["id"],
        {"id": "proc_y", "task_id": task2["id"], "command": "echo later", "status": "exited", "exit_code": 0},
        "result-y",
    )
    queued = [
        m
        for m in rt.db.list_messages(task2["id"])
        if (m.get("meta") or {}).get("kind") == "background_result"
    ]
    assert len(queued) == 1 and not queued[0]["active"] and (queued[0]["meta"] or {}).get("queued") is True
    # The model fetched the result with process_manage: the queued duplicate notice is removed.
    rt._on_process_awaited(task2["id"], "proc_y")
    assert not [
        m
        for m in rt.db.list_messages(task2["id"])
        if (m.get("meta") or {}).get("kind") == "background_result"
    ]


async def test_finished_background_process_notifies_and_wakes_idle_task(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), approval_mode="yolo")
    await rt.send_message(task["id"], "mock:bg echo wake-notice")
    await wait_idle(rt, task["id"], timeout=20)
    deadline = time.time() + 10
    notices: list[dict] = []
    while time.time() < deadline:
        notices = [
            m for m in rt.db.list_messages(task["id"])
            if (m.get("meta") or {}).get("kind") == "background_result"
        ]
        if notices:
            break
        await asyncio.sleep(0.05)
    assert notices, "background completion notice was never delivered"
    assert "wake-notice" in notices[0]["content"]
    # The queued notice is promoted at the turn boundary and the mock model replies to it.
    await wait_idle(rt, task["id"], timeout=20)
    contents = [m.get("content") or "" for m in rt.db.list_messages(task["id"])]
    assert any("Mock reply: <background-result" in c for c in contents)
    assert rt.db.get_task(task["id"])["status"] == "idle"
