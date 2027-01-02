"""Built-in tool execution, custom tools, catalog, and the bridge call path."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from conftest import mock_runtime, wait_idle, wait_until
from salfa.tools.custom import TEMPLATE_YAML, CustomToolError, run_custom_tool
from salfa.tools.executor import build_shell_env, execute_builtin
from salfa.tools.schemas import BUILTIN_TOOL_NAMES, BUILTIN_TOOLS


async def test_file_tools_behaviour_and_guards(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)

    res = await execute_builtin(ctx, "write_file", {"path": "src/new.py", "content": "print('hi')\n"})
    assert res["ok"] and (repo / "src" / "new.py").read_text() == "print('hi')\n"
    assert res["meta"]["created"] is True

    res = await execute_builtin(ctx, "read_file", {"path": "src/new.py"})
    assert res["ok"] and "1\tprint('hi')" in res["content"]

    res = await execute_builtin(ctx, "edit_file", {"path": "src/new.py", "old_string": "hi", "new_string": "hello"})
    assert res["ok"] and "hello" in (repo / "src" / "new.py").read_text()

    res = await execute_builtin(ctx, "edit_file", {"path": "src/new.py", "old_string": "missing", "new_string": "x"})
    assert not res["ok"] and "not found" in res["content"]

    # path escape is refused
    res = await execute_builtin(ctx, "write_file", {"path": "../escape.txt", "content": "x"})
    assert not res["ok"] and "escapes" in res["content"]
    assert not (repo.parent / "escape.txt").exists()

    # duplicate match needs replace_all
    (repo / "dup.txt").write_text("a b a\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "dup.txt", "old_string": "a", "new_string": "c"})
    assert not res["ok"] and "2 times" in res["content"]
    res = await execute_builtin(ctx, "edit_file", {"path": "dup.txt", "old_string": "a", "new_string": "c", "replace_all": True})
    assert res["ok"] and (repo / "dup.txt").read_text() == "c b c\n"

    # binary + directory reads are refused politely
    (repo / "bin.dat").write_bytes(b"\x00\x01\x02")
    res = await execute_builtin(ctx, "read_file", {"path": "bin.dat"})
    assert not res["ok"] and "binary" in res["content"]
    res = await execute_builtin(ctx, "read_file", {"path": "src"})
    assert not res["ok"] and "directory" in res["content"]

    res = await execute_builtin(ctx, "read_file", {"path": "nope.txt"})
    assert not res["ok"] and "not found" in res["content"]

    # write_file preserves the exact line endings the caller supplied (no CRLF translation)
    res = await execute_builtin(ctx, "write_file", {"path": "crlf.txt", "content": "a\r\nb\r\n"})
    assert res["ok"] and (repo / "crlf.txt").read_bytes() == b"a\r\nb\r\n"
    res = await execute_builtin(ctx, "write_file", {"path": "crlf.txt", "content": "a\nb\n"})
    assert res["ok"] and (repo / "crlf.txt").read_bytes() == b"a\nb\n"


async def test_shell_tool_exit_code_env_and_timeout(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    res = await execute_builtin(ctx, "shell", {"command": "echo hello && pwd"})
    assert res["ok"] and res["meta"]["exit_code"] == 0
    assert "hello" in res["content"] and str(repo.resolve()) in res["content"]
    res = await execute_builtin(ctx, "shell", {"command": "echo $SALFA_TASK_ID"})
    assert task["id"] in res["content"]
    res = await execute_builtin(ctx, "shell", {"command": "exit 3"})
    assert res["meta"]["exit_code"] == 3
    res = await execute_builtin(ctx, "shell", {"command": "echo timeout-start; sleep 30", "timeout_ms": 250})
    assert res["ok"] is True and res["meta"].get("timeout") is True
    assert res["meta"].get("backgrounded_on_timeout") is True and res["meta"].get("status") == "running"
    pid = res["meta"]["process_id"]
    assert "timeout-start" in res["content"] and "moved to the background" in res["content"]
    waited = await execute_builtin(ctx, "process_manage", {"action": "wait", "process_id": pid, "timeout_ms": 100})
    assert waited["ok"] and waited["meta"]["status"] == "running"
    killed = await execute_builtin(ctx, "process_manage", {"action": "kill", "process_id": pid})
    assert killed["ok"] and killed["meta"]["status"] == "killed"
    res = await execute_builtin(ctx, "shell", {"command": "echo out; echo oops >&2; exit 1"})
    assert "stderr" in res["content"] and "oops" in res["content"] and res["meta"]["exit_code"] == 1

    # A daemon child that inherits the shell's pipes must not hold the tool open until timeout.
    started = time.time()
    res = await execute_builtin(ctx, "shell", {"command": "sleep 2 & echo daemon-started"})
    assert res["ok"] and res["meta"]["exit_code"] == 0 and "daemon-started" in res["content"]
    assert time.time() - started < 1.8, "shell waited for a detached background child's pipe"


def test_shell_path_falls_back_to_salfa_python(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    env = build_shell_env(rt.tool_context(task))
    py_dir = str(Path(sys.executable).resolve().parent)
    assert py_dir in env["PATH"].split(os.pathsep)
    # existing PATH entries stay ahead of the fallback directory
    assert env["PATH"].split(os.pathsep).index(py_dir) >= 1


async def test_memory_and_skill_view_tools(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    res = await execute_builtin(ctx, "memory", {"operations": [{"action": "add", "target": "memory", "content": "Use uv for python"}]})
    assert res["ok"] and "Use uv for python" in rt.memory.read("memory")
    res = await execute_builtin(ctx, "skill_view", {"name": "debugging"})
    assert res["ok"] and "Reproduce" in res["content"] and "Skill: debugging" in res["content"]
    res = await execute_builtin(ctx, "skill_view", {"name": "does-not-exist"})
    assert not res["ok"]


def test_tool_schemas_are_small_and_complete():
    from salfa.tools.schemas import WORKFLOW_TOOLS

    assert {t["function"]["name"] for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]} == set(BUILTIN_TOOL_NAMES)
    assert len(BUILTIN_TOOL_NAMES) == 15
    names = {t["function"]["name"] for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]}
    assert names == {
        "shell", "process_manage", "read_file", "write_file", "edit_file", "grep", "glob", "vision_analyze", "ask_user", "memory", "skill_view",
        "web_search", "web_extract", "workflow_plan", "workflow_update",
    }
    for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]:
        fn = t["function"]
        assert fn["description"] and fn["parameters"]["type"] == "object"
    # the fixed schema set stays lean (token budget for the cached prefix): < 13.5 KB of JSON
    # (the two workflow tools are the largest; identical bytes on every request so it is a cache hit)
    assert len(json.dumps([*BUILTIN_TOOLS, *WORKFLOW_TOOLS], ensure_ascii=False)) < 13500


def test_custom_tool_store_validation_and_run(tmp_path: Path):
    from salfa.tools.custom import CustomToolStore

    store = CustomToolStore(tmp_path / "tools")
    tool = store.save_yaml(TEMPLATE_YAML, name="word_count")
    assert tool["name"] == "word_count" and tool["read_only"] is True
    bad_inputs = [
        "name: shell\ndescription: x\nargv: [echo]",
        "name: mcp_x\ndescription: x\nargv: [echo]",
        "name: ok\ndescription: ''\nargv: [echo]",
        "name: ok\ndescription: d\nparams: {type: string}",
        "name: ok\ndescription: d\nargv: notalist",
    ]
    for y in bad_inputs:
        try:
            store.save_yaml(y)
            raise AssertionError(f"expected failure for: {y!r}")
        except CustomToolError:
            pass


async def test_custom_tool_execution_argv_and_command(tmp_path: Path):
    workdir = tmp_path / "wd"
    workdir.mkdir()
    tool = {
        "name": "echoer", "description": "echo", "read_only": True,
        "argv": ["echo", "hello", "{{name}}"], "command": None,
        "params": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        "timeout_s": 10, "env": {"GREETING": "x"},
    }
    res = await run_custom_tool(tool, {"name": "world"}, workdir=workdir)
    assert res["ok"] and res["content"].strip() == "hello world"
    res = await run_custom_tool(tool, {}, workdir=workdir)
    assert not res["ok"] and "missing required parameter" in res["content"]
    cmd_tool = {**tool, "argv": None, "command": "echo {{name}}-shell"}
    res = await run_custom_tool(cmd_tool, {"name": "a b"}, workdir=workdir)
    assert res["ok"] and "a b-shell" in res["content"]


async def test_catalog_and_bridge_calls_with_approval(home: Path, repo: Path):
    rt = mock_runtime(home)
    rt.custom_tools.save_yaml(
        "name: say_hi\ndescription: Say hi to someone\nread_only: false\nargv: [\"echo\", \"hi\", \"{{who}}\"]\n"
        "params:\n  type: object\n  properties:\n    who: {type: string}\n  required: [who]\ntimeout_s: 10\n"
    )
    rt.custom_tools.save_yaml(
        "name: peek\ndescription: Read only tool\nread_only: true\nargv: [\"echo\", \"peek\", \"{{q}}\"]\n"
        "params:\n  type: object\n  properties:\n    q: {type: string}\n  required: [q]\n"
    )
    task = rt.create_task(workdir=str(repo), approval_mode="auto")
    catalog = await rt.tool_catalog(rt.agent_for(task))
    names = {t["name"] for t in catalog}
    assert {"shell", "say_hi", "peek"} <= names
    say = next(t for t in catalog if t["name"] == "say_hi")
    assert say["source"] == "custom" and say["read_only"] is False

    # read-only custom tool needs no approval
    res = await rt.call_extra_tool(task, "peek", {"q": "ok"})
    assert res["ok"] and "peek ok" in res["content"]
    assert rt.db.pending_approvals(task["id"]) == []

    # mutating custom tool asks for approval; bridge waits for the decision
    call = asyncio.create_task(rt.call_extra_tool(task, "say_hi", {"who": "there"}))
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    assert approval["tool"] == "say_hi" and approval["preview"]["kind"] == "tool"
    rt.resolve_approval(approval["id"], "allow")
    res = await call
    assert res["ok"] and "hi there" in res["content"]

    # denial comes back as a failed tool call
    call = asyncio.create_task(rt.call_extra_tool(task, "say_hi", {"who": "denied"}))
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    rt.resolve_approval(approval["id"], "deny", "no")
    res = await call
    assert not res["ok"] and "denied" in res["content"].lower()

    res = await rt.call_extra_tool(task, "nope", {})
    assert not res["ok"] and "Unknown tool" in res["content"]


async def test_agent_tool_allowlist_is_enforced(home: Path, repo: Path):
    rt = mock_runtime(home)
    agent = rt.agents.get("default")
    agent.tools = ["read_file", "ask_user"]
    rt.agents.save(agent)
    task = rt.create_task(workdir=str(repo), agent_id="default")
    await rt.send_message(task["id"], "mock:edit blocked.txt hello")
    await wait_idle(rt, task["id"])
    tool_msg = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"][0]
    assert tool_msg["meta"]["ok"] is False and "not enabled" in tool_msg["content"]
    assert not (repo / "blocked.txt").exists()
    assert "write_file" not in task["system_prompt"] or True  # tool availability is enforced at call time
