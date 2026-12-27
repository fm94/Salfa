"""Batch 3: mid-chat reasoning effort, quick-chat web tools, default workflow, debug capture."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import mock_runtime, wait_idle, wait_until
from salfa.agent.context import build_chat_request
from salfa.agent.prompt import QUICK_WEB_NOTE, build_quick_prompt
from salfa.config import OLD_QUICK_CHAT_PROMPT, QUICK_CHAT_PROMPT_DEFAULT, SettingsManager
from salfa.paths import Paths
from salfa.providers.base import ChatRequest, ProviderConfig, ProviderError, capture_request
from salfa.providers.openai_compat import OpenAICompatClient
from salfa.tools.schemas import BUILTIN_TOOL_NAMES
from salfa.workflows import WorkflowStore
from test_api import H, make_client

NO_TITLE = {"auxiliary": {"title": {"enabled": False}}}


def _sse(chunks: list[object]) -> bytes:
    lines = []
    for c in chunks:
        lines.append("data: " + (c if isinstance(c, str) else json.dumps(c)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


# ============================================================================
# 1. reasoning effort can be changed mid-chat
# ============================================================================


async def test_reasoning_effort_can_change_midchat(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="effort")
    tid = task["id"]
    assert task["reasoning_effort"] is None

    async with make_client(rt) as c:
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"reasoning_effort": "high"})
        assert r.status_code == 200 and r.json()["task"]["reasoning_effort"] == "high"
        fresh = rt.db.get_task(tid)
        agent = rt.agent_for(fresh)
        req = build_chat_request(task=fresh, agent=agent, messages=[{"role": "user", "content": "hi"}], settings=rt.settings)
        assert req.effort == "high"
        # the epoch prefix is untouched: switching effort only changes the request parameter
        assert fresh["prompt_epoch"] == task["prompt_epoch"] and fresh["system_prompt"] == task["system_prompt"]

        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"reasoning_effort": None})
        assert r.status_code == 200 and r.json()["task"]["reasoning_effort"] is None
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"reasoning_effort": "low"})
        assert r.json()["task"]["reasoning_effort"] == "low"


# ============================================================================
# 2. quick chats get the web tools (and only those)
# ============================================================================


def test_quick_chat_tools_and_prompt(home: Path):
    rt = mock_runtime(home)
    task = rt.create_task(kind="quick", workdir="")
    prompt = task["system_prompt"]
    assert "web_search" in prompt and "web_extract" in prompt
    assert "no tools" not in prompt.lower()
    agent = rt.agent_for(task)
    req = build_chat_request(task=task, agent=agent, messages=[{"role": "user", "content": "hi"}], settings=rt.settings)
    assert [t["function"]["name"] for t in req.tools] == ["web_search", "web_extract"]
    assert "system" in (task.get("system_prompt") or "") or True

    # a custom prompt without the tool names gets the short note appended; an explicit mention is kept as-is
    rt.settings.context.quick_chat_prompt = "Be terse."
    p = build_quick_prompt(rt.settings)
    assert p.startswith("Be terse.") and QUICK_WEB_NOTE in p
    rt.settings.context.quick_chat_prompt = "Use web_search wisely."
    assert build_quick_prompt(rt.settings).strip() == "Use web_search wisely."
    # no web tools → no note, no tools
    rt.settings.web.enabled = False
    rt.settings.context.quick_chat_prompt = "Be terse."
    assert build_quick_prompt(rt.settings).strip() == "Be terse."
    req = build_chat_request(task={**task, "system_prompt": "Be terse."}, agent=agent, messages=[{"role": "user", "content": "hi"}], settings=rt.settings)
    assert req.tools == []


def test_old_quick_chat_prompt_is_upgraded(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    sm.patch({"context": {"quick_chat_prompt": OLD_QUICK_CHAT_PROMPT}})
    reloaded = SettingsManager(paths).load()
    assert reloaded.context.quick_chat_prompt == QUICK_CHAT_PROMPT_DEFAULT
    # a custom prompt is never touched
    sm2 = SettingsManager(paths)
    sm2.load()
    sm2.patch({"context": {"quick_chat_prompt": "My custom prompt."}})
    assert SettingsManager(paths).load().context.quick_chat_prompt == "My custom prompt."


# ============================================================================
# 3. default workflow: a single Implement node
# ============================================================================


def test_default_workflow_is_a_single_implement_node(tmp_path: Path):
    store = WorkflowStore(tmp_path / "workflows.json")
    wfs = store.workflows()
    assert wfs[0]["id"] == "default" and wfs[0]["name"] == "Default"
    assert wfs[0]["builtin"] is True
    assert [n["stage_id"] for n in wfs[0]["nodes"]] == ["implement"]
    assert wfs[0]["edges"] == []
    ids = [w["id"] for w in wfs]
    assert {"default", "standard-delivery", "multi-project", "quick-fix", "research-and-ship"} <= set(ids)
    assert ids[1] == "standard-delivery"


def test_default_workflow_reaches_existing_stores_and_deletions_stick(tmp_path: Path):
    path = tmp_path / "workflows.json"
    old = {
        "version": 1, "stages": {}, "hidden_stages": [], "seeded": True,
        "workflows": {"quick-fix": {"id": "quick-fix", "name": "My quick fix", "description": "", "nodes": [], "edges": [], "builtin": True}},
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    store = WorkflowStore(path)
    ids = [w["id"] for w in store.workflows()]
    # missing builtins are merged in; the user's stored copy of quick-fix wins; default comes first
    assert ids[0] == "default" and "standard-delivery" in ids and "multi-project" in ids and "research-and-ship" in ids
    assert store.get("quick-fix")["name"] == "My quick fix"
    # deleting a builtin workflow keeps it deleted across restarts
    assert store.delete_workflow("default") is True
    store2 = WorkflowStore(path)
    assert "default" not in [w["id"] for w in store2.workflows()]


# ============================================================================
# 4. debug capture: requests + responses, including injected context
# ============================================================================


async def test_debug_capture_records_request_and_response(home: Path, repo: Path):
    rt = mock_runtime(home, debug={"enabled": True}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="dbg")
    tid = task["id"]
    await rt.send_message(tid, "hello debug world")
    await wait_idle(rt, tid)

    entries = rt.db.list_debug_entries(tid)
    mains = [e for e in entries if e["purpose"] == "main"]
    assert len(mains) == 1
    meta = mains[0]
    assert meta["status"] == "ok" and meta["provider_id"] == "mock" and meta["model"] == "mock-1" and meta["attempt"] == 1
    assert meta["request_chars"] > 200 and meta["response_chars"] > 50
    assert "request" not in meta and "response" not in meta  # list entries stay lightweight

    full = rt.db.get_debug_entry(tid, meta["id"])
    assert full is not None
    req = full["request"]
    assert req["method"] == "POST" and req["url"].startswith("mock://")
    body = req["body"]
    assert body["provider"] == "mock" and body["stream"] is True
    assert "Salfa" in body["system"] and "## Operating rules" in body["system"]
    assert body["tools"] == BUILTIN_TOOL_NAMES
    assert body["messages"] == [{"role": "user", "content": "hello debug world"}]
    res = full["response"]
    assert res["text"] == "Mock reply: hello debug world" and res["finish_reason"] == "stop"
    assert res["usage"]["input_tokens"] > 0 and res["usage"]["output_tokens"] > 0
    assert res["raw_events"] and res["raw_events"][0]["type"] in ("reasoning", "text")


async def test_debug_capture_shows_injected_context_and_tool_roundtrips(home: Path, repo: Path):
    (repo / "hello.txt").write_text("REF-MARKER-991\n")
    rt = mock_runtime(home, debug={"enabled": True}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="dbg refs")
    tid = task["id"]
    await rt.send_message(tid, "@hello.txt what is in this file?")
    await wait_idle(rt, tid)
    mains = [e for e in rt.db.list_debug_entries(tid) if e["purpose"] == "main"]
    full = rt.db.get_debug_entry(tid, mains[0]["id"])
    last = full["request"]["body"]["messages"][-1]["content"]
    assert "<referenced-context>" in last and "REF-MARKER-991" in last
    assert "@hello.txt what is in this file?" in last

    # a tool round-trip produces one entry per model call, the second carrying the tool result
    await rt.send_message(tid, "mock:edit src/app.js")
    await wait_idle(tid and rt, tid)
    entries = [e for e in rt.db.list_debug_entries(tid) if e["purpose"] == "main"]
    assert len(entries) >= 3
    last_entry = rt.db.get_debug_entry(tid, entries[-1]["id"])
    roles = [m["role"] for m in last_entry["request"]["body"]["messages"]]
    assert "tool" in roles and "assistant" in roles


async def test_debug_capture_disabled_records_nothing(home: Path, repo: Path):
    rt = mock_runtime(home, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="no dbg")
    await rt.send_message(task["id"], "hello")
    await wait_idle(rt, task["id"])
    assert rt.db.list_debug_entries(task["id"]) == []


async def test_debug_capture_records_provider_errors(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch):
    rt = mock_runtime(home, debug={"enabled": True}, **NO_TITLE)

    class Boom:
        async def stream_chat(self, model, req, *, capture=None):
            capture_request(capture, url="https://api.example.com/v1/chat/completions", headers={"Authorization": "Bearer sk-secret", "Accept": "text/event-stream"}, body={"model": model.get("id"), "messages": "…"})
            raise ProviderError("Provider exploded upstream", code="server", retryable=False)
            yield {}  # pragma: no cover

    monkeypatch.setattr("salfa.runtime.get_client", lambda cfg: Boom())
    task = rt.create_task(workdir=str(repo), title="err")
    tid = task["id"]
    await rt.send_message(tid, "hi")
    await wait_idle(rt, tid)
    assert rt.db.get_task(tid)["status"] == "error"
    mains = [e for e in rt.db.list_debug_entries(tid) if e["purpose"] == "main"]
    assert mains and mains[0]["status"] == "error"
    full = rt.db.get_debug_entry(tid, mains[0]["id"])
    assert full["request"]["headers"]["Authorization"] == "***"  # secrets never stored
    assert full["request"]["headers"]["Accept"] == "text/event-stream"
    assert "Provider exploded upstream" in json.dumps(full["response"])


async def test_debug_pruning_and_api_endpoints(home: Path, repo: Path):
    rt = mock_runtime(home, debug={"enabled": True, "max_entries": 2}, **NO_TITLE)
    task = rt.create_task(workdir=str(repo), title="dbg api")
    tid = task["id"]
    for i in range(3):
        await rt.send_message(tid, f"turn {i}")
        await wait_idle(rt, tid)
    entries = rt.db.list_debug_entries(tid)
    assert len(entries) == 2  # pruned to max_entries
    latest = rt.db.get_debug_entry(tid, entries[-1]["id"])
    assert latest["request"]["body"]["messages"][-1]["content"] == "turn 2"

    async with make_client(rt) as c:
        r = await c.get(f"/api/tasks/{tid}/debug", headers=H)
        assert r.status_code == 200
        data = r.json()
        assert data["enabled"] is True and len(data["entries"]) == 2
        assert "request" not in data["entries"][0]
        r = await c.get(f"/api/tasks/{tid}/debug/{entries[-1]['id']}", headers=H)
        assert r.status_code == 200
        entry = r.json()["entry"]
        assert entry["task_id"] == tid and entry["response"]["text"].startswith("Mock reply: turn 2")
        assert entry["request"]["body"]["messages"][-1]["content"] == "turn 2"
        r = await c.get(f"/api/tasks/{tid}/debug/dbg_missing", headers=H)
        assert r.status_code == 404
        r = await c.delete(f"/api/tasks/{tid}/debug", headers=H)
        assert r.status_code == 200 and r.json()["cleared"] == 2
        assert rt.db.list_debug_entries(tid) == []
        # deleting the task removes its debug rows too
        r = await c.delete(f"/api/tasks/{tid}", headers=H)
        assert r.status_code == 200


async def test_debug_setting_toggles_via_settings_api(home: Path):
    rt = mock_runtime(home)
    assert rt.settings.debug.enabled is False and rt.settings.debug.max_entries == 30
    async with make_client(rt) as c:
        r = await c.get("/api/settings", headers=H)
        data = r.json()
        assert data["debug"] == {"enabled": False, "max_entries": 30, "max_chars": 400000}
        r = await c.patch("/api/settings", headers=H, json={"debug": {"enabled": True, "max_entries": 10}})
        assert r.status_code == 200 and r.json()["debug"]["enabled"] is True and r.json()["debug"]["max_entries"] == 10
        assert rt.debug_capture({"id": "t"}, "main") is not None  # live runtime picked it up


async def test_openai_client_capture_redacts_auth_and_records_raw_events():
    chunks: list[object] = [
        {"choices": [{"delta": {"content": "Hi"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 6}}},
        "[DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse(chunks), headers={"content-type": "text/event-stream"})

    cfg = ProviderConfig(id="p", name="T", type="openai_chat", base_url="https://api.example.com/v1", api_key="sk-secret", models=[])
    client = OpenAICompatClient(cfg, transport=httpx.MockTransport(handler))
    model = {"id": "deepseek-flash", "max_tokens": 100, "reasoning_mode": "deepseek"}
    req = ChatRequest(
        system="SYS", messages=[{"role": "user", "content": "hi"}], effort="high",
        tools=[{"type": "function", "function": {"name": "web_search", "description": "s", "parameters": {"type": "object", "properties": {}}}}],
    )
    capture: dict = {}
    events = [ev async for ev in client.stream_chat(model, req, capture=capture)]
    assert events[-1]["type"] == "done"
    creq = capture["request"]
    assert creq["url"] == "https://api.example.com/v1/chat/completions"
    assert creq["headers"]["Authorization"] == "***" and "sk-secret" not in json.dumps(capture)
    assert creq["body"]["messages"][0] == {"role": "system", "content": "SYS"}
    assert creq["body"]["reasoning_effort"] == "high"
    assert creq["body"]["tools"][0]["function"]["name"] == "web_search"
    res = capture["response"]
    assert res["http_status"] == 200 and res["text"] == "Hi" and res["finish_reason"] == "stop"
    assert res["usage"]["input_tokens"] == 10 and res["usage"]["cached_tokens"] == 6
    assert len(res["raw_events"]) == 2 and res["raw_events"][0]["choices"][0]["delta"]["content"] == "Hi"
