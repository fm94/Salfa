"""Quick chats, context injection settings, multi-root workspaces, @references, workflows, skill assistant."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import active_contents, mock_runtime, wait_idle
from salfa.agent.refs import extract_symbols, find_symbol_block, parse_refs, strip_refs
from salfa.providers.base import ProviderConfig
from salfa.skills.assist import extract_skill_draft
from salfa.tools.schemas import tools_for_task
from salfa.workflows import WorkflowStore, topological_order
from test_api import H, make_client


def _second_repo(tmp_path: Path) -> Path:
    r = tmp_path / "other-project"
    r.mkdir()
    (r / "lib.js").write_text("function greet(name) {\n  return 'hi ' + name;\n}\n")
    (r / "notes.md").write_text("shared needle phrase\n")
    return r


# ---------------------------------------------------------------------------
# quick chats
# ---------------------------------------------------------------------------

async def test_quick_chat_has_only_the_system_prompt(home: Path, repo: Path):
    rt = mock_runtime(home)
    # put memory + standards in place; they must NOT leak into a quick chat
    rt.memory.write_raw("memory", "secret-memory-entry", source="test")
    (repo / "AGENTS.md").write_text("PROJECT RULES XYZ")
    task = rt.create_task(kind="quick", workdir="", title="Quick chat")
    assert task["kind"] == "quick"
    assert task["workdir"] == ""
    prompt = task["system_prompt"]
    assert prompt.startswith("You are Salfa in quick-chat mode")
    for forbidden in ("## Environment", "## Location", "PROJECT RULES XYZ", "secret-memory-entry", "Skill index", "Operating rules"):
        assert forbidden not in prompt
    assert rt.settings.context.quick_chat_prompt.strip() in prompt
    # quick chats get the web tools only — no shell/files/memory/skills tools
    from salfa.agent.context import task_tools

    agent = rt.agent_for(task)
    quick_names = [t["function"]["name"] for t in task_tools(task, agent)]
    assert quick_names == ["web_search", "web_extract"]
    assert [t["function"]["name"] for t in tools_for_task(agent, kind="quick")] == ["web_search", "web_extract"]
    assert tools_for_task(agent, kind="quick", web_enabled=False) == []
    rt.settings.web.enabled = False
    assert task_tools(task, agent, rt.settings) == []
    rt.settings.web.enabled = True
    # quick chats have no workspace endpoints
    with pytest.raises(ValueError):
        rt.list_dir(task, "")

    await rt.send_message(task["id"], "hello there")
    await wait_idle(rt, task["id"])
    replies = active_contents(rt, task["id"], "assistant")
    assert any("Mock reply: hello there" in r for r in replies)
    tools = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "tool"]
    assert tools == []


async def test_quick_chat_prompt_is_configurable(home: Path):
    rt = mock_runtime(home)
    rt.sm.patch({"context": {"quick_chat_prompt": "Be terse."}})
    rt.on_settings_changed()
    task = rt.create_task(kind="quick", workdir="")
    # a custom prompt that doesn't mention the tools gets the short web note appended
    assert task["system_prompt"].startswith("Be terse.")
    assert "web_search" in task["system_prompt"]
    rt.sm.patch({"web": {"enabled": False}})
    rt.on_settings_changed()
    task2 = rt.create_task(kind="quick", workdir="")
    assert task2["system_prompt"].strip() == "Be terse."


# ---------------------------------------------------------------------------
# context injection settings
# ---------------------------------------------------------------------------

async def test_context_injection_defaults_and_toggles(home: Path, repo: Path):
    rt = mock_runtime(home)
    rt.memory.write_raw("memory", "mem-note-123", source="test")
    (repo / "AGENTS.md").write_text("STANDARD-MARKER-456")
    task = rt.create_task(workdir=str(repo), title="ctx")
    p = task["system_prompt"]
    assert "You are Salfa, an agentic assistant" in p
    assert "## Agent profile" in p
    assert "## Operating rules" in p
    assert "## Environment" in p and "OS:" in p and "Date:" in p and "Git branch: main" in p
    assert "## Location" in p and "Working directory:" in p and str(repo) in p and "Host:" in p
    assert "STANDARD-MARKER-456" in p
    assert "mem-note-123" in p
    assert "# Skill index" in p
    assert "Workflow plan" not in p

    # custom instructions appended
    rt.sm.patch({"context": {"custom_instructions": "Always answer in pirate speak.", "location": False, "standards": False, "memory": False}})
    rt.on_settings_changed()
    rt.build_epoch(task["id"])
    p2 = rt.db.get_task(task["id"])["system_prompt"]
    assert "Always answer in pirate speak." in p2
    assert "## Location" not in p2
    assert "STANDARD-MARKER-456" not in p2
    assert "mem-note-123" not in p2
    assert "## Environment" in p2  # untouched toggles stay on

    rt.sm.patch({"context": {"environment": False, "skills": False, "rules": False, "identity": False, "agent_profile": False}})
    rt.on_settings_changed()
    rt.build_epoch(task["id"])
    p3 = rt.db.get_task(task["id"])["system_prompt"]
    for gone in ("You are Salfa, an agentic assistant", "## Agent profile", "## Operating rules", "## Environment", "# Skill index"):
        assert gone not in p3
    assert "Always answer in pirate speak." in p3


# ---------------------------------------------------------------------------
# multi-root workspace
# ---------------------------------------------------------------------------

async def test_workspace_extra_dirs_prompt_and_files(home: Path, repo: Path, tmp_path: Path):
    other = _second_repo(tmp_path)
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), extra_dirs=[str(other)])
    roots = rt.workspace(task)
    assert [r["name"] for r in roots] == [repo.name, other.name]
    assert roots[0]["primary"] is True and roots[1]["primary"] is False
    assert task["extra_dirs"] and task["extra_dirs"][0]["path"] == str(other.resolve())
    prompt = task["system_prompt"]
    assert "Additional workspace folders" in prompt
    assert f"{other.name}: {other.resolve()}" in prompt

    # tree, read, write, search, index, symbols across roots
    listing = rt.list_dir(task, "", root=other.name)
    names = [e["name"] for e in listing["entries"]]
    assert "lib.js" in names and "notes.md" in names
    f = rt.read_workfile(task, "lib.js", root=other.name)
    assert "function greet" in f["content"] and f["root"] == other.name
    rt.write_workfile(task, "lib.js", f["content"] + "// edited\n", root=other.name)
    assert (other / "lib.js").read_text().endswith("// edited\n")

    res = rt.search_text(task, "needle")
    assert any(fr["path"] == f"{other.name}/notes.md" and fr["root"] == other.name for fr in res["files"])
    idx = rt.list_files(task)
    assert "README.md" in idx["files"] and f"{other.name}/lib.js" in idx["files"]
    syms = rt.symbols(task, q="greet")
    assert any(s["name"] == "greet" and s["path"] == f"{other.name}/lib.js" for s in syms["symbols"])

    # dropping the folder bumps the epoch and removes it from the prompt
    epoch_before = rt.db.get_task(task["id"])["prompt_epoch"]
    rt.update_task(task["id"], extra_dirs=[])
    fresh = rt.db.get_task(task["id"])
    assert fresh["prompt_epoch"] == epoch_before + 1
    assert "Additional workspace folders" not in fresh["system_prompt"]

    with pytest.raises(ValueError):
        rt.create_task(workdir=str(repo), extra_dirs=["/definitely/not/here"])


# ---------------------------------------------------------------------------
# @references in chat
# ---------------------------------------------------------------------------

async def test_references_expand_file_and_symbol_context(home: Path, repo: Path, tmp_path: Path):
    other = _second_repo(tmp_path)
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), extra_dirs=[str(other)])
    await rt.send_message(task["id"], "Look at @app.py#add and @README.md and @other-project/lib.js#greet, mail me at a@b.com")
    await wait_idle(rt, task["id"])
    msgs = rt.db.list_messages(task["id"], active_only=True)
    user = next(m for m in msgs if m["role"] == "user")
    content = user["content"]
    assert "<referenced-context>" in content
    assert "@app.py#add (lines 1-2)" in content and "def add(a, b):" in content
    assert "@README.md" in content and "# Demo" in content
    assert "@other-project/lib.js#greet (lines 1-3)" in content and "function greet" in content
    assert "a@b.com" in content and "@b.com" not in content.split("<referenced-context>")[1]
    refs = user["meta"]["refs"]
    paths = {(r["path"], r.get("symbol")) for r in refs}
    assert ("app.py", "add") in paths
    assert ("README.md", None) in paths
    assert (f"{other.name}/lib.js", "greet") in paths
    assert strip_refs("see @app.py#add please") == "see please"

    api = rt.symbols(task, q="add")
    assert any(s["name"] == "add" and s["path"] == "app.py" for s in api["symbols"])


def test_symbol_extraction_and_parse_refs():
    py = "# c\nclass Foo:\n    def bar(self):\n        return 1\n\ndef top(x):\n    return x\n"
    syms = extract_symbols(py, "m.py")
    assert [s["name"] for s in syms] == ["Foo", "bar", "top"]
    assert find_symbol_block(py, "bar", "m.py") == (3, 4)
    assert find_symbol_block(py, "top", "m.py") == (6, 7)
    js = "export async function fetchData(a) {\n  const t = `x${a}`;\n  return t;\n}\nconst arrow = (x) => x * 2;\n"
    names = [s["name"] for s in extract_symbols(js, "a.ts")]
    assert "fetchData" in names and "arrow" in names
    assert find_symbol_block(js, "fetchData", "a.ts") == (1, 4)
    tokens = parse_refs("fix @src/a.ts and @src/a.ts#foo, not mail@x.io")
    assert tokens == [{"path": "src/a.ts", "symbol": "", "token": "@src/a.ts"}, {"path": "src/a.ts", "symbol": "foo", "token": "@src/a.ts#foo"}]


# ---------------------------------------------------------------------------
# workflows: store + prompt injection + progress tool
# ---------------------------------------------------------------------------

def test_workflow_store_stages_and_prompt(home: Path):
    store = WorkflowStore(home / "workflows.json")
    wfs = store.workflows()
    ids = {w["id"] for w in wfs}
    assert {"standard-delivery", "multi-project", "quick-fix", "research-and-ship"} <= ids
    stages = {s["id"]: s for s in store.stages()}
    assert {"plan", "implement", "build", "test", "deploy"} <= set(stages)
    # create a custom stage and use it in a custom workflow
    st = store.save_stage("lint", {"name": "Lint", "description": "Run the linter", "kind": "text", "instructions": "Run the linter and fix issues."})
    assert st["id"] == "lint" and st["builtin"] is False
    with pytest.raises(ValueError):
        store.save_stage("bad", {"name": "Bad", "kind": "text", "instructions": ""})
    wf = store.save_workflow("ship-it", {
        "name": "Ship it", "description": "plan → lint → test",
        "nodes": [{"id": "a", "stage_id": "plan", "x": 0, "y": 0}, {"id": "b", "stage_id": "lint", "x": 1, "y": 0}, {"id": "c", "stage_id": "test", "x": 2, "y": 0}],
        "edges": [{"from": "a", "to": "c"}, {"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "a", "to": "ghost"}],
    })
    assert [e["to"] for e in wf["edges"]] == ["c", "b", "c"]  # ghost edge dropped
    assert [n["id"] for n in topological_order(wf)][-1] == "c"
    plan = store.plan_text(wf)
    assert "## Workflow plan: Ship it" in plan
    assert "[a] Plan" in plan and "[b] Lint — Run the linter and fix issues." in plan
    assert "workflow_complete" in plan
    with pytest.raises(ValueError):
        store.save_workflow("bad-wf", {"name": "X", "nodes": [{"id": "n1", "stage_id": "nope", "x": 0, "y": 0}], "edges": []})
    # multi-project premade uses labels and reuses the implement stage
    mp = store.get("multi-project")
    labels = [n.get("label") for n in topological_order(mp)]
    assert "Implement project 1" in labels and "Implement project 2" in labels
    assert store.delete_workflow("ship-it") is True
    assert store.delete_stage("lint") is True


async def test_workflow_binding_prompt_tool_and_progress(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo), title="wf")
    agent = rt.agent_for(task)
    assert "Workflow plan" not in task["system_prompt"]
    assert all(t["function"]["name"] != "workflow_complete" for t in tools_for_task(agent, kind="task", workflow_active=bool(task.get("workflow_id"))))

    # bind the quick-fix workflow (implement → test); the epoch is rebuilt
    epoch0 = task["prompt_epoch"]
    task = rt.update_task(task["id"], workflow_id="quick-fix")
    assert task["prompt_epoch"] == epoch0 + 1
    assert "## Workflow plan: Quick fix" in task["system_prompt"]
    assert "[n1] Implement" in task["system_prompt"] and "[n2] Test" in task["system_prompt"]
    assert any(t["function"]["name"] == "workflow_complete" for t in tools_for_task(agent, kind="task", workflow_active=True))

    await rt.send_message(task["id"], "mock:workflow n1 implemented the feature")
    await wait_idle(rt, task["id"])
    t1 = rt.db.get_task(task["id"])
    assert t1["workflow_state"]["completed"] == ["n1"]
    assert t1["workflow_state"]["notes"]["n1"] == "implemented the feature"
    tool_msgs = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "tool"]
    assert "Stage 'Implement' marked complete" in tool_msgs[0]["content"]
    assert "Next stage: Test" in tool_msgs[0]["content"]

    await rt.send_message(task["id"], "mock:workflow n2 all green")
    await wait_idle(rt, task["id"])
    t2 = rt.db.get_task(task["id"])
    assert t2["workflow_state"]["completed"] == ["n1", "n2"]
    tool_msgs = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "tool"]
    assert "All workflow stages are complete" in tool_msgs[-1]["content"]

    # a plain follow-up message carries the workflow status block (tail of the message)
    await rt.send_message(task["id"], "anything else?")
    await wait_idle(rt, task["id"])
    users = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "user"]
    assert "<workflow-status>" in users[-1]["content"]
    assert "✓ Implement · ✓ Test" in users[-1]["content"]

    # unknown stage id → friendly tool error, state unchanged
    await rt.send_message(task["id"], "mock:workflow nope x")
    await wait_idle(rt, task["id"])
    tool_msgs = [m for m in rt.db.list_messages(task["id"], active_only=True) if m["role"] == "tool"]
    assert "Unknown workflow stage 'nope'" in tool_msgs[-1]["content"]
    assert rt.db.get_task(task["id"])["workflow_state"]["completed"] == ["n1", "n2"]

    # unbinding removes the plan and resets progress
    task3 = rt.update_task(task["id"], workflow_id="")
    assert "Workflow plan" not in task3["system_prompt"]
    assert task3["workflow_state"].get("completed", []) == []


# ---------------------------------------------------------------------------
# skill creator assistant
# ---------------------------------------------------------------------------

def test_extract_skill_draft():
    reply = "Here you go:\n\n```skill\n---\nname: deploy-check\ndescription: Use when deploying\ntags: [ops]\n---\n# Deploy\n\n1. Build\n```\nDone."
    draft = extract_skill_draft(reply)
    assert draft == {"name": "deploy-check", "description": "Use when deploying", "category": None, "body": "# Deploy\n\n1. Build"}
    assert extract_skill_draft("No draft here, what is the trigger?") is None
    assert extract_skill_draft("```md\n# not a skill\n```") is None


async def test_skill_assist_endpoint_and_save(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/skills/assist", headers=H, json={"messages": [{"role": "user", "content": "deploy checklist"}]})
        assert r.status_code == 200, r.text
        data = r.json()
        assert "```skill" in data["reply"]
        draft = data["skill"]
        assert draft["name"] == "deploy-checklist"
        assert "deploy checklist" in draft["description"]
        assert "# deploy checklist" in draft["body"].lower()
        # the draft can be saved through the normal skills API
        r2 = await c.post("/api/skills", headers=H, json={"name": draft["name"], "description": draft["description"], "body": draft["body"]})
        assert r2.status_code == 200, r2.text
        r3 = await c.get("/api/skills/deploy-checklist", headers=H)
        assert r3.status_code == 200 and "deploy checklist" in r3.json()["content"].lower()

        r4 = await c.post("/api/skills/assist", headers=H, json={"messages": []})
        assert r4.status_code == 400


# ---------------------------------------------------------------------------
# workflow + quick + context endpoints
# ---------------------------------------------------------------------------

async def test_workflow_and_quick_task_endpoints(home: Path, repo: Path, tmp_path: Path):
    other = _second_repo(tmp_path)
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/workflows", headers=H)
        assert r.status_code == 200
        data = r.json()
        assert any(w["id"] == "quick-fix" for w in data["workflows"])
        assert any(s["id"] == "build" for s in data["stages"])
        # create, edit, delete a custom workflow
        r = await c.post("/api/workflows", headers=H, json={"name": "My flow"})
        wf = r.json()["workflow"]
        assert wf["name"] == "My flow" and wf["nodes"] == []
        wid = wf["id"]
        r = await c.put(f"/api/workflows/{wid}", headers=H, json={
            "name": "My flow v2", "description": "two steps",
            "nodes": [{"id": "n1", "stage_id": "implement", "x": 10, "y": 20}, {"id": "n2", "stage_id": "test", "x": 200, "y": 20}],
            "edges": [{"from": "n1", "to": "n2"}],
        })
        assert r.status_code == 200 and r.json()["workflow"]["name"] == "My flow v2"
        r = await c.put("/api/workflows/stages/custom-stage", headers=H, json={"name": "Custom", "kind": "text", "instructions": "Do the custom thing."})
        assert r.status_code == 200 and r.json()["stage"]["id"] == "custom-stage"
        r = await c.delete("/api/workflows/stages/custom-stage", headers=H)
        assert r.status_code == 200

        # quick task endpoint
        r = await c.post("/api/tasks", headers=H, json={"kind": "quick"})
        assert r.status_code == 200, r.text
        quick = r.json()["task"]
        assert quick["kind"] == "quick" and quick["workdir"] == ""
        r = await c.patch(f"/api/tasks/{quick['id']}", headers=H, json={"workflow_id": wid})
        assert r.status_code == 400  # quick chats cannot take a workflow? (they can be bound but no plan is injected)
        # task with extra dirs + workflow
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "extra_dirs": [str(other)], "workflow_id": wid})
        assert r.status_code == 200, r.text
        task = r.json()["task"]
        assert len(task["extra_dirs"]) == 1
        # system_prompt is server-only (stripped from API/WS task payloads to keep them small)
        stored_task = rt.db.get_task(task["id"])
        assert "## Workflow plan: My flow v2" in stored_task["system_prompt"]
        assert "Additional workspace folders" in stored_task["system_prompt"]
        r = await c.get(f"/api/tasks/{task['id']}/files", headers=H, params={"root": other.name})
        assert r.status_code == 200 and any(e["name"] == "lib.js" for e in r.json()["entries"])
        r = await c.get(f"/api/tasks/{task['id']}/symbols", headers=H, params={"q": "greet", "file": f"{other.name}/lib.js"})
        assert r.status_code == 200 and r.json()["symbols"][0]["name"] == "greet"
        # deleting the workflow clears it from bound tasks
        r = await c.delete(f"/api/workflows/{wid}", headers=H)
        assert r.status_code == 200
        r = await c.get(f"/api/tasks/{task['id']}", headers=H)
        assert r.json()["task"]["workflow_id"] is None


# ---------------------------------------------------------------------------
# Copilot device flow + token exchange (httpx MockTransport, no network)
# ---------------------------------------------------------------------------

def _copilot_transport(state: dict):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://github.com/login/device/code":
            body = request.content.decode()
            assert "client_id=" in body
            return httpx.Response(200, json={"device_code": "dev-123", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "expires_in": 900, "interval": 5})
        if url == "https://github.com/login/oauth/access_token":
            state["polls"] = state.get("polls", 0) + 1
            if state["polls"] < 2:
                return httpx.Response(200, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"access_token": "ghu_test_token", "token_type": "bearer", "scope": "read:user"})
        if url == "https://api.github.com/copilot_internal/v2/token":
            assert request.headers["authorization"] == "Bearer ghu_test_token"
            assert "editor-version" in {k.lower() for k in request.headers}
            return httpx.Response(200, json={"token": "copilot-api-token", "expires_at": 9999999999, "endpoints": {"api": "https://api.githubcopilot.com"}})
        if url == "https://api.github.com/user":
            return httpx.Response(200, json={"login": "octocat", "name": "The Octocat"})
        if url == "https://api.githubcopilot.com/models":
            assert request.headers["authorization"] == "Bearer copilot-api-token"
            assert request.headers.get("copilot-integration-id") == "copilot-developer-cli"
            assert request.headers.get("x-github-api-version") == "2026-08-01"
            return httpx.Response(200, json={
                "data": [
                    {"id": "gpt-5.4", "supported_endpoints": ["/chat/completions"], "capabilities": {"supports": {"reasoning_effort": ["low", "medium", "high"]}, "limits": {"max_context_window_tokens": 400000, "max_output_tokens": 64000}}},
                    {"id": "gpt-6-astra", "supported_endpoints": ["/responses"], "capabilities": {"supports": {"reasoning_effort": ["low", "high"]}, "limits": {"max_context_window_tokens": 1000000, "max_output_tokens": 128000}}},
                    {"id": "claude-sonnet-5", "supported_endpoints": ["/v1/messages"], "capabilities": {"limits": {"max_context_window_tokens": 200000, "max_output_tokens": 64000}}},
                    {"id": "embeddings-only", "supported_endpoints": ["/embeddings"]},
                    {"id": "gpt-5.3-codex-disabled", "supported_endpoints": ["/responses"], "policy": {"state": "disabled"}},
                    {"id": "claude-opus-4.6", "supported_endpoints": ["/chat/completions"]},
                ]
            })
        if url == "https://api.githubcopilot.com/chat/completions":
            assert request.headers["authorization"] == "Bearer copilot-api-token"
            assert request.headers.get("copilot-integration-id") == "copilot-developer-cli"
            assert request.headers.get("x-github-api-version") == "2026-08-01"
            body = json.loads(request.content.decode())
            if body["model"] != "gpt-5.4":
                return httpx.Response(400, json={"error": {"message": f"model_not_supported: {body['model']} is not available on chat completions"}})
            sse = (
                'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"Copilot"}}]}\n\n'
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":2}}\n\n'
                'data: [DONE]\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        if url == "https://api.githubcopilot.com/responses":
            assert request.headers["authorization"] == "Bearer copilot-api-token"
            assert request.headers.get("copilot-integration-id") == "copilot-developer-cli"
            body = json.loads(request.content.decode())
            assert body["model"] in ("gpt-6-astra", "gpt-6-manual") and body["store"] is False
            assert body["instructions"] == "s"
            assert body["input"][0] == {"role": "user", "content": [{"type": "input_text", "text": "hi"}]}
            assert body["tools"][0]["type"] == "function" and body["tools"][0]["name"] == "read_file"
            sse = (
                'data: {"type":"response.reasoning_summary_text.delta","delta":"think "}\n\n'
                'data: {"type":"response.output_text.delta","delta":"Hello "}\n\n'
                'data: {"type":"response.output_item.added","item":{"type":"function_call","id":"fc_1","call_id":"call_1","name":"read_file","arguments":""}}\n\n'
                'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"{\\"path\\":\\"a.txt\\"}"}\n\n'
                'data: {"type":"response.completed","response":{"status":"completed","output":[{"type":"function_call","id":"fc_1","call_id":"call_1","name":"read_file","arguments":"{\\"path\\":\\"a.txt\\"}"}],"usage":{"input_tokens":20,"output_tokens":7,"input_tokens_details":{"cached_tokens":4},"output_tokens_details":{"reasoning_tokens":3}}}} \n\n'
                'data: [DONE]\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        if url == "https://api.githubcopilot.com/v1/messages":
            assert request.headers["authorization"] == "Bearer copilot-api-token"
            assert request.headers.get("copilot-integration-id") == "copilot-developer-cli"
            body = json.loads(request.content.decode())
            assert body["model"] == "claude-sonnet-5"
            sse = (
                'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}}}\n\n'
                'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Claude "}}\n\n'
                'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"here"}}\n\n'
                'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}\n\n'
                'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        raise AssertionError(f"unexpected request: {url}")

    return httpx.MockTransport(handler)


async def test_copilot_device_flow_token_and_client(home: Path):
    import httpx

    from salfa.providers import copilot

    copilot.clear_token_cache()
    state: dict = {}
    tr = _copilot_transport(state)

    flow = await copilot.start_device_flow(transport=tr)
    assert flow["user_code"] == "ABCD-1234" and flow["device_code"] == "dev-123" and flow["interval"] == 5
    assert (await copilot.poll_device_flow("dev-123", transport=tr))["status"] == "pending"
    ok = await copilot.poll_device_flow("dev-123", transport=tr)
    assert ok["status"] == "ok" and ok["access_token"] == "ghu_test_token"

    tok = await copilot.fetch_copilot_token("ghu_test_token", transport=tr)
    assert tok["token"] == "copilot-api-token" and tok["base_url"] == "https://api.githubcopilot.com"
    # cached: a second call does not hit the network (force=True does)
    assert (await copilot.fetch_copilot_token("ghu_test_token", transport=tr))["token"] == "copilot-api-token"

    user = await copilot.copilot_user("ghu_test_token", transport=tr)
    assert user["login"] == "octocat"

    models = await copilot.copilot_models("ghu_test_token", transport=tr)
    ids = [m["id"] for m in models]
    assert ids == ["gpt-5.4", "gpt-6-astra", "claude-sonnet-5", "claude-opus-4.6"]  # embeddings + disabled filtered out
    by_model = {m["id"]: m for m in models}
    assert by_model["gpt-5.4"]["context_window"] == 400000 and by_model["gpt-5.4"]["api"] == "chat"
    assert by_model["gpt-6-astra"]["api"] == "responses" and by_model["gpt-6-astra"]["reasoning"] == "openai"
    assert by_model["claude-sonnet-5"]["api"] == "messages"

    # CopilotClient streams through the exchanged token + editor headers
    from salfa.providers.base import ChatRequest

    cfg = ProviderConfig(id="copilot", name="GitHub Copilot", type="copilot", api_key="ghu_test_token", models=[{"id": "gpt-5.4", "context_window": 400000, "max_tokens": 64000, "reasoning_mode": "openai"}])
    client = copilot.CopilotClient(cfg, transport=tr)
    out = await client.complete(cfg.models[0], ChatRequest(system="s", messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert out["text"] == "Hello Copilot"
    assert out["usage"]["input_tokens"] == 5

    # Models discovered with api="responses" go through POST /responses and map reasoning/text/tool calls/usage.
    tools = [{"type": "function", "function": {"name": "read_file", "description": "read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]
    cfg.models.append({"id": "gpt-6-astra", "context_window": 1000000, "max_tokens": 128000, "reasoning_mode": "openai", "api": "responses"})
    out = await client.complete(
        cfg.models[1],
        ChatRequest(system="s", messages=[{"role": "user", "content": "hi"}], tools=tools, effort="high"),
    )
    assert out["text"] == "Hello " and out["reasoning"] == "think "
    assert out["tool_calls"] == [{"id": "call_1", "name": "read_file", "arguments": "{\"path\":\"a.txt\"}"}]
    assert out["usage"]["input_tokens"] == 20 and out["usage"]["cached_tokens"] == 4
    assert out["usage"]["reasoning_tokens"] == 3 and out["finish_reason"] == "tool_calls"

    # Legacy/manual model spec without `api`: chat is tried first, then Responses for GPT-5+-like ids.
    manual_model = {"id": "gpt-6-manual", "context_window": 1000000, "max_tokens": 128000, "reasoning_mode": "openai"}
    out = await client.complete(manual_model, ChatRequest(system="s", messages=[{"role": "user", "content": "hi"}], tools=tools, effort="off"))
    assert out["text"] == "Hello " and out["tool_calls"][0]["name"] == "read_file"

    # Models discovered with api="messages" go through Copilot's Anthropic /v1/messages endpoint.
    cfg.models.append({"id": "claude-sonnet-5", "context_window": 200000, "max_tokens": 64000, "reasoning_mode": "none", "api": "messages"})
    out = await client.complete(cfg.models[2], ChatRequest(system="s", messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert out["text"] == "Claude here" and out["usage"]["output_tokens"] == 3

    # registry discovery path uses the copilot model list (limits preserved) — via the test transport
    from salfa.providers import registry

    copilot._transport_override = tr
    try:
        discovered = await registry.discover_models(ProviderConfig(id="copilot", name="GitHub Copilot", type="copilot", api_key="ghu_test_token"))
    finally:
        copilot._transport_override = None
        copilot.clear_token_cache()
    by_id = {m["id"]: m for m in discovered}
    assert by_id["gpt-5.4"]["reasoning"] == "openai"
    assert by_id["gpt-6-astra"]["api"] == "responses" and by_id["gpt-6-astra"]["reasoning"] == "openai"
    assert by_id["claude-sonnet-5"]["api"] == "messages"
    assert by_id["claude-opus-4.6"]["context_window"] == 200000
    _ = httpx


async def test_copilot_models_falls_back_to_vscode_identity(home: Path):
    """When the Copilot CLI identity is rejected, /models retries with the VS Code identity."""
    import httpx

    from salfa.providers import copilot

    copilot.clear_token_cache()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/copilot_internal/v2/token"):
            return httpx.Response(200, json={"token": "cp-tok", "expires_at": 9999999999, "endpoints": {"api": "https://api.githubcopilot.com"}})
        if url == "https://api.githubcopilot.com/models":
            ident = request.headers.get("copilot-integration-id")
            seen.append(ident or "")
            if ident == "copilot-developer-cli":
                return httpx.Response(403, json={"error": {"message": "integration not allowed"}})
            assert ident == "vscode-chat"
            return httpx.Response(200, json={"data": [{"id": "gpt-4o", "supported_endpoints": ["/chat/completions"]}]})
        raise AssertionError(f"unexpected request: {url}")

    try:
        models = await copilot.copilot_models("ghu_tok", transport=httpx.MockTransport(handler))
    finally:
        copilot.clear_token_cache()
    assert seen == ["copilot-developer-cli", "vscode-chat"]
    assert models == [{"id": "gpt-4o", "api": "chat"}]


async def test_copilot_auth_endpoints(home: Path):
    from salfa.providers import copilot

    rt = mock_runtime(home)
    rt.sm.patch({"providers": {
        "mock": {"name": "Mock", "type": "mock", "base_url": "", "models": [{"id": "mock-1", "context_window": 200000, "max_tokens": 8192, "reasoning": "none"}]},
        "copilot": {"name": "GitHub Copilot", "type": "copilot", "base_url": "", "models": []},
    }})

    async def fake_device():
        return {"device_code": "d1", "user_code": "WXYZ-0001", "verification_uri": "https://github.com/login/device", "expires_in": 900, "interval": 3}

    async def fake_poll(device_code):
        assert device_code == "d1"
        return {"status": "ok", "access_token": "ghu_live_token"}

    async def fake_token(gh_token, *, force=False):
        assert gh_token == "ghu_live_token"
        return {"token": "cp-token", "expires_at": 9e9, "base_url": "https://api.githubcopilot.com"}

    async def fake_user(gh_token):
        return {"login": "octocat", "name": "", "avatar_url": ""}

    mp = pytest.MonkeyPatch()
    mp.setattr(copilot, "start_device_flow", fake_device)
    mp.setattr(copilot, "poll_device_flow", fake_poll)
    mp.setattr(copilot, "fetch_copilot_token", fake_token)
    mp.setattr(copilot, "copilot_user", fake_user)
    try:
        async with make_client(rt) as c:
            r = await c.post("/api/providers/copilot/device", headers=H)
            assert r.status_code == 200 and r.json()["user_code"] == "WXYZ-0001"
            r = await c.post("/api/providers/copilot/poll", headers=H, json={"device_code": "d1", "provider_id": "copilot"})
            assert r.status_code == 200, r.text
            assert r.json() == {"status": "ok", "user": "octocat", "provider_id": "copilot", "connected": True}
            prov = rt.sm.settings.providers["copilot"]
            assert prov.type == "copilot" and prov.api_key.startswith("${SALFA_COPILOT_")
            assert prov.base_url == "https://api.githubcopilot.com"
            assert rt.sm.resolve_secret(prov.api_key) == "ghu_live_token"
            assert "SALFA_COPILOT_API_KEY=ghu_live_token" in (rt.paths.env_file.read_text())
            exported = rt.sm.export()["providers"]["copilot"]
            assert exported["api_key_set"] is True and exported["api_key"] == ""

            r = await c.get("/api/providers/copilot/status", headers=H, params={"provider_id": "copilot"})
            assert r.json()["connected"] is True and r.json()["user"] == "octocat"

            r = await c.post("/api/providers/copilot/disconnect", headers=H, json={"provider_id": "copilot"})
            assert r.status_code == 200 and r.json()["connected"] is False
            assert rt.sm.settings.providers["copilot"].api_key == ""
            r = await c.get("/api/providers/copilot/status", headers=H, params={"provider_id": "copilot"})
            assert r.json()["connected"] is False and r.json()["error"] == ""
    finally:
        mp.undo()
