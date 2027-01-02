"""Agent-loop v2: parallel read batches, guardrails, budget wrap-up, continuations, verify nudge."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from conftest import active_contents, mock_runtime, wait_idle


def _events(rt, task_id: str) -> list[str]:
    return [e["type"] for e in rt.db.list_events(task_id)]


def _errors(rt, task_id: str) -> list[dict]:
    return [e for e in rt.db.list_events(task_id) if e["type"] == "run.error"]


# --------------------------------------------------------------------------- parallel reads

async def test_independent_read_calls_run_in_parallel_and_persist_in_order(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch):
    import salfa.runtime as runtime_mod

    orig = runtime_mod.execute_builtin
    # Deterministic concurrency proof: each read waits until the other one has also started.
    # A sequential batch would block the first call until the 2 s barrier timeout.
    started = 0
    both_started = asyncio.Event()

    async def coordinated_reads(ctx, name, args):
        nonlocal started
        if name == "read_file":
            started += 1
            if started >= 2:
                both_started.set()
            try:
                await asyncio.wait_for(both_started.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                raise AssertionError("consecutive read_file calls did not run concurrently") from None
        return await orig(ctx, name, args)

    monkeypatch.setattr(runtime_mod, "execute_builtin", coordinated_reads)
    (repo / "a.txt").write_text("alpha-content\n")
    (repo / "b.txt").write_text("beta-content\n")
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:reads a.txt|b.txt")
    await wait_idle(rt, task["id"])
    assert started >= 2
    msgs = rt.db.list_messages(task["id"])
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == [m["tool_calls"][0]["id"] for m in msgs if m.get("tool_calls")][:1] + [m["tool_calls"][1]["id"] for m in msgs if m.get("tool_calls")][:1]
    assert "alpha-content" in tool_msgs[0]["content"] and "beta-content" in tool_msgs[1]["content"]
    assert [m["seq"] for m in tool_msgs] == sorted(m["seq"] for m in tool_msgs)
    # the batch was one assistant step: both tool calls in the same assistant message
    call_msg = next(m for m in msgs if m.get("tool_calls"))
    assert len(call_msg["tool_calls"]) == 2
    assert active_contents(rt, task["id"], "assistant")[-1].startswith("Done — read_file")
    # no run error and the events show both tools started before either completed
    assert _errors(rt, task["id"]) == []


async def test_write_is_a_barrier_between_read_runs(home: Path, repo: Path):
    (repo / "a.txt").write_text("alpha\n")
    (repo / "b.txt").write_text("beta\n")
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    sess = rt.session(task["id"])
    agent = rt.agent_for(task)
    calls = [
        {"id": "c1", "name": "read_file", "arguments": json.dumps({"path": "a.txt"})},
        {"id": "c2", "name": "read_file", "arguments": json.dumps({"path": "b.txt"})},
        {"id": "c3", "name": "write_file", "arguments": json.dumps({"path": "c.txt", "content": "gamma\n"})},
        {"id": "c4", "name": "read_file", "arguments": json.dumps({"path": "c.txt"})},
    ]
    await sess._run_tool_batch(task, agent, calls)
    msgs = rt.db.list_messages(task["id"])
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_msgs] == ["read_file", "read_file", "write_file", "read_file"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2", "c3", "c4"]
    assert "gamma" in tool_msgs[3]["content"]  # the last read sees the write from the barrier


# --------------------------------------------------------------------------- guardrails

async def test_repeated_identical_calls_get_warned_then_blocked(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"max_steps": 6})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:always_shell echo tick")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    executed = [m for m in tool_msgs if m["meta"].get("ok") is True]
    blocked = [m for m in tool_msgs if m["meta"].get("guardrail")]
    assert len(executed) == 3, "the identical shell call should run three times at most"
    assert any("identical call repeated 3 times" in m["content"] for m in executed)
    assert blocked and all("Not run again" in m["content"] for m in blocked)
    assert all("identical arguments" in m["content"] for m in blocked)
    # the blocked call did not execute: only the 3 executed runs carry a shell exit code
    assert sum("exit_code: 0" in m["content"] for m in tool_msgs) == 3
    assert rt.db.get_task(task["id"])["status"] == "idle"


# --------------------------------------------------------------------------- step budget

async def test_step_budget_checkpoint_and_graceful_wrap_up(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"max_steps": 5})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:always_shell echo tick")
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    # never a failed run: the turn ends with a tool-free summary instead of an error
    assert t["status"] == "idle" and not _errors(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert any("iteration budget checkpoint" in m["content"] and "5 steps" in m["content"] for m in tool_msgs)
    nudge = [m for m in msgs if m["role"] == "user" and (m["meta"] or {}).get("nudge") == "step_limit"]
    assert len(nudge) == 1 and "Tools are disabled now" in nudge[0]["content"]
    final = active_contents(rt, task["id"], "assistant")[-1]
    assert final == "Step budget wrap-up: work summarized without tools."
    # events mention no step_limit failure
    assert "run.error" not in _events(rt, task["id"])


# --------------------------------------------------------------------------- continuations

async def test_truncated_reply_gets_a_continue_nudge(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:length partial answer")
    await wait_idle(rt, task["id"])
    assert rt.db.get_task(task["id"])["status"] == "idle"
    msgs = rt.db.list_messages(task["id"])
    assert msgs[1]["role"] == "assistant" and msgs[1]["content"] == "partial answer"
    assert (msgs[2]["meta"] or {}).get("nudge") == "length" and "output token limit" in msgs[2]["content"]
    assert msgs[3]["role"] == "assistant" and "Mock reply:" in msgs[3]["content"]
    assert len([m for m in msgs if (m["meta"] or {}).get("nudge") == "length"]) == 1


async def test_truncation_continuation_gives_up_after_two_nudges(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:always_length")
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    assert t["status"] == "error" and "output token limit" in (t["error"] or "")
    errs = _errors(rt, task["id"])
    assert errs and errs[-1]["payload"]["code"] == "output_limit"
    msgs = rt.db.list_messages(task["id"])
    assert len([m for m in msgs if (m["meta"] or {}).get("nudge") == "length"]) == 2


async def test_empty_reply_gets_a_nudge_and_is_not_kept_in_history(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:empty")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert not any(m["role"] == "assistant" and not (m["content"] or "").strip() for m in msgs)
    assert any((m["meta"] or {}).get("nudge") == "empty" for m in msgs if m["role"] == "user")
    assert "Mock reply:" in active_contents(rt, task["id"], "assistant")[-1]
    assert rt.db.get_task(task["id"])["status"] == "idle"


async def test_empty_continuation_gives_up_after_two_nudges(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:always_empty")
    await wait_idle(rt, task["id"])
    t = rt.db.get_task(task["id"])
    assert t["status"] == "error" and "empty responses" in (t["error"] or "")
    errs = _errors(rt, task["id"])
    assert errs and errs[-1]["payload"]["code"] == "empty_response"
    assert len([m for m in rt.db.list_messages(task["id"]) if (m["meta"] or {}).get("nudge") == "empty"]) == 2


# --------------------------------------------------------------------------- verify-on-stop nudge

async def test_verify_nudge_reminds_after_unverified_edit(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"verify_nudge": True})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:edit mod.py value = 1")
    await wait_idle(rt, task["id"])
    assert (repo / "mod.py").exists()
    msgs = rt.db.list_messages(task["id"])
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool", "assistant", "user", "assistant"]
    nudge = msgs[4]
    assert (nudge["meta"] or {}).get("nudge") == "verify" and "fresh passing test" in nudge["content"] and "mod.py" in nudge["content"]
    assert msgs[5]["content"].startswith("Mock reply:")
    assert len([m for m in msgs if (m["meta"] or {}).get("nudge") == "verify"]) == 1


async def test_verify_nudge_skipped_when_tests_ran_after_the_edit(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"verify_nudge": True})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:verifyflow flow.py")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert not any((m["meta"] or {}).get("nudge") == "verify" for m in msgs)
    assert active_contents(rt, task["id"], "assistant")[-1] == "Implemented and verified."
    assert (repo / "flow.py").exists()


async def test_verify_nudge_ignores_documentation_only_edits(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"verify_nudge": True})
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:edit NOTES.md hello docs")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"])
    assert not any((m["meta"] or {}).get("nudge") == "verify" for m in msgs)


def test_verify_command_detection_covers_ad_hoc_python_checks():
    from salfa.runtime import _looks_like_verify_command

    # named runners / compilers
    assert _looks_like_verify_command("python3 -m py_compile tictactoe.py")
    assert _looks_like_verify_command("node --check app.js")
    assert _looks_like_verify_command("pytest -q")
    # ad-hoc verification of the edited module (inline heredoc, direct run, -c probe)
    cmd_heredoc = "python3 - <<'EOF'\nimport tictactoe as t\nassert t.winner(['X'] * 3) == 'X'\nEOF"
    assert _looks_like_verify_command(cmd_heredoc, {"tictactoe.py"})
    assert _looks_like_verify_command("printf '1\\n5\\n' | python3 tictactoe.py", {"tictactoe.py"})
    assert _looks_like_verify_command('node -e "require(\'./app.js\')"', {"src/app.js"})
    assert _looks_like_verify_command("g++ -std=c++17 -O2 -o app main.cpp user.cpp")
    assert _looks_like_verify_command("Rscript /app/analysis.R")
    assert _looks_like_verify_command("valgrind --leak-check=full --error-exitcode=99 ./app")
    assert _looks_like_verify_command("rustc main.rs && ./main")
    # unrelated inspection / unrelated scripts are still not verification
    assert not _looks_like_verify_command("ls -la tictactoe.py", {"tictactoe.py"})
    assert not _looks_like_verify_command("cat tictactoe.py", {"tictactoe.py"})
    assert not _looks_like_verify_command("python3 - <<'EOF'\nprint('hello')\nEOF", {"tictactoe.py"})
    assert not _looks_like_verify_command("rg minimax tictactoe.py", {"tictactoe.py"})


async def test_verify_nudge_skipped_after_ad_hoc_python_check(home: Path, repo: Path):
    rt = mock_runtime(home, agent={"verify_nudge": True})
    task = rt.create_task(workdir=str(repo))
    sess = rt.session(task["id"])
    sess._begin_turn()
    sess.steps_since_turn = 1
    sess._verification_ledger("edit_file", {"path": "tictactoe.py"}, True, {"path": "tictactoe.py"})
    assert sess._last_edit_step == 1
    sess.steps_since_turn = 2
    sess._verification_ledger(
        "shell",
        {"command": "python3 - <<'EOF'\nimport tictactoe as t\nassert t.winner(['X', 'X', 'X', ' ', ' ', ' ', ' ', ' ', ' ']) == 'X'\nEOF"},
        True,
        {"exit_code": 0},
    )
    assert sess._verify_ok_step > sess._last_edit_step
    assert not sess._maybe_verify_nudge(task["id"], {"role": "assistant", "content": "Done"})


# --------------------------------------------------------------------------- tool-call repair

async def test_tool_call_alias_and_argument_repair_through_the_runtime(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    sess = rt.session(task["id"])
    agent = rt.agent_for(task)
    tc = {"id": "call_alias", "name": "bash", "arguments": json.dumps({"command": "echo repaired-alias", "cwd": ".", "timeout": "5000"})}
    await sess._handle_tool_call(task, agent, tc)
    tool = next(m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool")
    assert tool["tool_name"] == "shell" and tool["meta"]["ok"] is True
    assert tool["content"].startswith("<tool-repair>")
    assert 'There is no "bash" tool, so this ran as "shell"' in tool["content"]
    assert "repaired-alias" in tool["content"]
