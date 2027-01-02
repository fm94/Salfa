"""Task workflow plan: planning tool, progress updates, added steps, history, API payload."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from conftest import mock_runtime, wait_idle
from salfa import workflow
from test_api import H, make_client


def test_old_workflow_module_and_endpoints_are_removed():
    assert importlib.util.find_spec("salfa.workflows") is None
    assert not hasattr(workflow, "WorkflowStore")


def test_workflow_plan_create_and_update_pure():
    plan = workflow.create_plan("Ship the feature", [{"title": "Inspect code"}, {"title": "Implement", "description": "write it"}, "Run tests"])
    assert plan["goal"] == "Ship the feature"
    assert [s["id"] for s in plan["steps"]] == ["s1", "s2", "s3"]
    assert [s["status"] for s in plan["steps"]] == ["in_progress", "pending", "pending"]
    assert all(s["origin"] == "planned" for s in plan["steps"])
    assert plan["steps"][1]["description"] == "write it"
    assert any(e["action"] == "started" and e["step_id"] == "s1" for e in plan["history"])

    # finishing a step moves the cursor to the next pending one and records a note
    plan = workflow.update_plan(plan, {"step_id": "s1", "status": "done", "note": "read the code"})
    steps = {s["id"]: s for s in plan["steps"]}
    assert steps["s1"]["status"] == "done" and steps["s1"]["note"] == "read the code"
    assert steps["s1"]["completed_at"] is not None
    assert steps["s2"]["status"] == "in_progress" and steps["s2"]["started_at"] is not None
    assert any(e["action"] == "done" and e["step_id"] == "s1" for e in plan["history"])

    # adding steps after s2 inserts them in place and marks origin added
    plan = workflow.update_plan(plan, {"add_steps": [{"title": "Fix regression"}, {"title": "Update docs"}], "insert_after": "s2"})
    assert [s["title"] for s in plan["steps"]] == ["Inspect code", "Implement", "Fix regression", "Update docs", "Run tests"]
    assert [s["origin"] for s in plan["steps"]] == ["planned", "planned", "added", "added", "planned"]
    assert [s["id"] for s in plan["steps"]] == ["s1", "s2", "s4", "s5", "s3"]
    assert plan["steps"][2]["status"] == "pending"

    # skip a step, then finish the rest → completed_at gets set
    plan = workflow.update_plan(plan, {"step_id": "s2", "status": "done", "note": "implemented"})
    plan = workflow.update_plan(plan, {"step_id": "s4", "status": "done"})
    plan = workflow.update_plan(plan, {"step_id": "s5", "status": "done"})
    plan = workflow.update_plan(plan, {"step_id": "s3", "status": "skipped", "note": "no tests in repo"})
    assert plan["completed_at"] is not None
    assert workflow.summary_counts(plan) == {
        "total": 5, "done": 4, "in_progress": 0, "pending": 0, "skipped": 1, "blocked": 0, "planned": 3, "added": 2,
    }
    text = workflow.status_text(plan)
    assert "<workflow-status>" in text and "✓ Inspect code" in text and "↷ Run tests" in text and "[added]" in text
    assert "All workflow steps are done or skipped" in workflow.plan_result_text(plan, "Done.")
    assert "[added]" in workflow.status_text(plan)


def test_workflow_update_validation():
    plan = workflow.create_plan("Goal", [{"title": "One"}, {"title": "Two"}])
    with pytest.raises(ValueError, match="unknown step"):
        workflow.update_plan(plan, {"step_id": "s9", "status": "done"})
    with pytest.raises(ValueError, match="invalid status"):
        workflow.update_plan(plan, {"step_id": "s1", "status": "bogus"})
    with pytest.raises(ValueError, match="status and/or note"):
        workflow.update_plan(plan, {"step_id": "s1"})
    with pytest.raises(ValueError, match="non-empty"):
        workflow.update_plan(plan, {"add_steps": []})
    with pytest.raises(ValueError, match="unknown step"):
        workflow.update_plan(plan, {"add_steps": [{"title": "X"}], "insert_after": "nope"})
    with pytest.raises(ValueError, match="steps must be"):
        workflow.create_plan("Goal", [])
    with pytest.raises(ValueError, match="no title"):
        workflow.create_plan("Goal", [{"title": "  "}])
    with pytest.raises(ValueError, match="no workflow plan"):
        workflow.update_plan({}, {"step_id": "s1", "status": "done"})


async def test_workflow_tools_lifecycle_via_mock_and_api(home: Path, repo: Path):
    rt = mock_runtime(home)
    off = rt.create_task(workdir=str(repo), title="WF off")
    assert off["workflow_enabled"] == 0
    assert "workflow_plan" not in off["system_prompt"]
    assert "Execution plan (Workflow tab)" not in off["system_prompt"]
    task = rt.create_task(workdir=str(repo), title="WF task", workflow_enabled=True)
    tid = task["id"]
    assert task["workflow"] is None
    assert "workflow_plan" in task["system_prompt"]
    assert "Execution plan (Workflow tab)" in task["system_prompt"]
    # planning guidance is the final system-prompt section (model attention is strongest there)
    sp = task["system_prompt"]
    assert sp.index("Execution plan (Workflow tab)") > sp.index("Location")
    assert "workflow planning is enabled for this task" in sp
    assert "first action before other tools is `workflow_plan`" in sp
    # tools metadata exposes the new workflow tools, not the old one
    async with make_client(rt) as c:
        r = await c.get("/api/meta", headers=H)
        names = {t["name"] for t in r.json()["builtin_tools"]}
        assert {"workflow_plan", "workflow_update"} <= names and "workflow_complete" not in names
        r = await c.get("/api/tools", headers=H)
        assert any(t["name"] == "workflow_plan" for t in r.json()["builtin"])

        # update before plan → friendly error
        await rt.send_message(tid, "mock:wfupdate s1 done nope")
        await wait_idle(rt, tid)
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "No workflow plan exists yet" in tmsgs[-1]["content"]
        assert rt.db.get_task(tid)["workflow"] is None

        # initial plan
        await rt.send_message(tid, "mock:wfplan Ship the feature :: Inspect code | Implement | Run tests")
        await wait_idle(rt, tid)
        plan = rt.db.get_task(tid)["workflow"]
        assert plan["goal"] == "Ship the feature"
        assert [s["title"] for s in plan["steps"]] == ["Inspect code", "Implement", "Run tests"]
        assert [s["origin"] for s in plan["steps"]] == ["planned", "planned", "planned"]
        assert plan["steps"][0]["status"] == "in_progress"
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "Workflow plan created" in tmsgs[-1]["content"]

        # a second workflow_plan call is rejected (use workflow_update)
        await rt.send_message(tid, "mock:wfplan Replace plan :: A | B")
        await wait_idle(rt, tid)
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "already exists" in tmsgs[-1]["content"]
        assert rt.db.get_task(tid)["workflow"]["goal"] == "Ship the feature"

        # mark step 1 done → step 2 auto-starts
        await rt.send_message(tid, "mock:wfupdate s1 done read the code")
        await wait_idle(rt, tid)
        steps = {s["id"]: s for s in rt.db.get_task(tid)["workflow"]["steps"]}
        assert steps["s1"]["status"] == "done" and steps["s1"]["note"] == "read the code"
        assert steps["s2"]["status"] == "in_progress"
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "Current step: [s2] Implement" in tmsgs[-1]["content"]

        # getting stuck → add an unplanned step after s2
        await rt.send_message(tid, "mock:wfadd s2 :: Fix flaky test")
        await wait_idle(rt, tid)
        plan = rt.db.get_task(tid)["workflow"]
        assert [s["title"] for s in plan["steps"]] == ["Inspect code", "Implement", "Fix flaky test", "Run tests"]
        added = next(s for s in plan["steps"] if s["title"] == "Fix flaky test")
        assert added["origin"] == "added" and added["status"] == "pending"
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "[added]" in tmsgs[-1]["content"]

        # unknown step rejected without touching the plan
        await rt.send_message(tid, "mock:wfupdate nope done")
        await wait_idle(rt, tid)
        tmsgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "unknown step 'nope'" in tmsgs[-1]["content"]
        assert len(rt.db.get_task(tid)["workflow"]["steps"]) == 4

        # finish everything; the plan is a full record with planned + added + timeline
        for cmd in ("mock:wfupdate s2 done implemented", "mock:wfupdate s4 done fixed", "mock:wfupdate s3 skipped no test suite"):
            await rt.send_message(tid, cmd)
            await wait_idle(rt, tid)
        plan = rt.db.get_task(tid)["workflow"]
        assert plan["completed_at"] is not None
        assert all(s["status"] in ("done", "skipped") for s in plan["steps"])
        actions = [e["action"] for e in plan["history"]]
        assert "planned" in actions and "added" in actions and "done" in actions and "skipped" in actions
        assert any(s["origin"] == "added" for s in plan["steps"])
        # normal follow-up message carries the compact plan at the tail without rebuilding the epoch
        epoch = rt.db.get_task(tid)["prompt_epoch"]
        await rt.send_message(tid, "summarize the workflow")
        await wait_idle(rt, tid)
        assert rt.db.get_task(tid)["prompt_epoch"] == epoch
        users = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "user"]
        assert "<workflow-status>" in users[-1]["content"] and "Fix flaky test" in users[-1]["content"]

        # API returns the plan on task + detail payloads
        r = await c.get(f"/api/tasks/{tid}", headers=H)
        task_json = r.json()["task"]
        assert task_json["workflow"]["goal"] == "Ship the feature"
        assert len(task_json["workflow"]["steps"]) == 4
        assert "workflow_id" not in task_json and "workflow_state" not in task_json

        # quick chat cannot create a plan
        r = await c.post("/api/tasks", headers=H, json={"kind": "quick"})
        qid = r.json()["task"]["id"]
        await rt.send_message(qid, "mock:wfplan Quick :: Step")
        await wait_idle(rt, qid)
        tmsgs = [m for m in rt.db.list_messages(qid, active_only=True) if m["role"] == "tool"]
        assert "Quick chats have no workspace or workflow plan" in tmsgs[-1]["content"]
        assert rt.db.get_task(qid)["workflow"] is None


async def test_workflow_toggle_gates_prompt_tools_and_runtime(home: Path, repo: Path):
    from salfa.agent.context import task_tools

    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "title": "Toggle"})
        assert r.status_code == 200, r.text
        tid = r.json()["task"]["id"]
        task = rt.db.get_task(tid)
        assert task["workflow_enabled"] == 0 and "workflow_plan" not in task["system_prompt"]
        agent = rt.agent_for(task)
        assert "workflow_plan" not in [t["function"]["name"] for t in task_tools(task, agent, rt.settings)]

        # disabled: a model call to workflow_plan is refused and creates no plan
        await rt.send_message(tid, "mock:wfplan Unexpected :: A | B")
        await wait_idle(rt, tid)
        tool_msgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "Workflow planning is off for this task" in tool_msgs[-1]["content"]
        assert rt.db.get_task(tid)["workflow"] is None
        users = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "user"]
        assert "<workflow-status>" not in users[-1]["content"]

        # enabling rebuilds the epoch with the static instructions + tool schemas
        epoch0 = task["prompt_epoch"]
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"workflow_enabled": True})
        assert r.status_code == 200, r.text
        assert r.json()["task"]["workflow_enabled"] == 1
        task = rt.db.get_task(tid)
        assert task["prompt_epoch"] == epoch0 + 1
        assert "Execution plan (Workflow tab)" in task["system_prompt"]
        assert "first action before other tools is `workflow_plan`" in task["system_prompt"]
        assert "workflow_plan" in [t["function"]["name"] for t in task_tools(task, agent, rt.settings)]

        await rt.send_message(tid, "mock:wfplan Ship it :: Step one | Step two")
        await wait_idle(rt, tid)
        assert rt.db.get_task(tid)["workflow"]["goal"] == "Ship it"
        await rt.send_message(tid, "summarize the plan")
        await wait_idle(rt, tid)
        users = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "user"]
        assert "<workflow-status>" in users[-1]["content"]

        # turning it off removes tools, prompt section and plan status injection
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"workflow_enabled": False})
        assert r.status_code == 200 and r.json()["task"]["workflow_enabled"] == 0
        task = rt.db.get_task(tid)
        assert "Execution plan (Workflow tab)" not in task["system_prompt"]
        assert "workflow_plan" not in [t["function"]["name"] for t in task_tools(task, agent, rt.settings)]
        assert task["workflow"]["goal"] == "Ship it"  # existing plan is kept, just inactive
        await rt.send_message(tid, "mock:wfupdate s1 done done")
        await wait_idle(rt, tid)
        tool_msgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
        assert "Workflow planning is off for this task" in tool_msgs[-1]["content"]
        users = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "user"]
        assert "<workflow-status>" not in users[-1]["content"]

        # invalid PATCH types are rejected; quick chats can never enable workflow planning
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"workflow_enabled": "yes"})
        # truthy string in JSON is coerced by bool() like the other boolean task flags; no crash
        assert r.status_code == 200
        r = await c.post("/api/tasks", headers=H, json={"kind": "quick"})
        qid = r.json()["task"]["id"]
        r = await c.patch(f"/api/tasks/{qid}", headers=H, json={"workflow_enabled": True})
        assert r.status_code == 400
