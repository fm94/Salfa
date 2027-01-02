"""REST API integration tests through the real FastAPI app (ASGI transport)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import mock_runtime, wait_until
from salfa.server.app import create_app

TOKEN = "test-token"
H = {"x-salfa-token": TOKEN}


def make_client(rt) -> httpx.AsyncClient:
    app = create_app(rt, dist_dir=None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_auth_required_except_health(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/health")
        assert r.status_code == 200 and r.json()["ok"] is True
        r = await c.get("/api/tasks")
        assert r.status_code == 401
        r = await c.get("/api/tasks", headers={"x-salfa-token": "wrong"})
        assert r.status_code == 401
        r = await c.get("/api/auth/verify", headers=H)
        assert r.status_code == 200 and r.json()["ok"] is True


async def test_large_json_responses_are_gzipped_and_small_ones_are_not(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        for i in range(15):
            r = await c.post("/api/tasks", headers=H, json={"kind": "quick", "title": f"Task {i}"})
            assert r.status_code == 200
        r = await c.get("/api/tasks", headers={**H, "accept-encoding": "gzip"})
        assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"
        assert len(r.json()["tasks"]) == 15
        r = await c.get("/api/health", headers={"accept-encoding": "gzip"})
        assert r.status_code == 200 and "content-encoding" not in r.headers


async def test_settings_and_provider_endpoints(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/settings", headers=H)
        data = r.json()
        assert data["providers"]["mock"]["api_key_set"] is False
        assert data["agent"]["approval_mode"] == "yolo"  # patched by the fixture
        r = await c.patch("/api/settings", headers=H, json={"agent": {"max_steps": 42}})
        assert r.status_code == 200 and r.json()["agent"]["max_steps"] == 42
        r = await c.post("/api/providers/mock/test", headers=H, json={})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert "replied" in r.json()["message"]
        r = await c.post("/api/providers/nope/test", headers=H, json={})
        assert r.status_code == 404
        r = await c.get("/api/meta", headers=H)
        assert any(p["id"] == "commandcode" for p in r.json()["presets"])


async def test_agent_crud(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/agents", headers=H)
        assert [a["id"] for a in r.json()["agents"]] == ["default"]
        r = await c.post("/api/agents", headers=H, json={"name": "Reviewer", "soul": "You review code.", "tools": ["read_file", "shell"]})
        assert r.status_code == 200
        aid = r.json()["agent"]["id"]
        assert aid == "reviewer" and r.json()["agent"]["tools"] == ["read_file", "shell"]
        r = await c.post("/api/agents", headers=H, json={"name": "Reviewer"})
        assert r.status_code == 400
        r = await c.put(f"/api/agents/{aid}", headers=H, json={"description": "Reviews PRs", "soul": "Be strict."})
        assert r.json()["agent"]["description"] == "Reviews PRs" and r.json()["agent"]["soul"] == "Be strict."
        r = await c.delete("/api/agents/default", headers=H)
        assert r.status_code == 400
        r = await c.delete(f"/api/agents/{aid}", headers=H)
        assert r.status_code == 200
        assert [a["id"] for a in (await c.get("/api/agents", headers=H)).json()["agents"]] == ["default"]


async def test_task_flow_over_http(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "agent_id": "default"})
        assert r.status_code == 200, r.text
        task = r.json()["task"]
        tid = task["id"]
        assert task["provider_id"] == "mock" and task["model"] == "mock-1"
        # Heavy server-only fields stay out of API payloads (system_prompt can be tens of KB)
        assert "system_prompt" not in task and "baseline" not in task
        r = await c.post(f"/api/tasks/{tid}/messages", headers=H, json={"text": "hello via api"})
        assert r.status_code == 200 and r.json()["mode"] == "sent"
        detail = await wait_until(lambda: _idle_detail(c, tid))
        assert "system_prompt" not in detail["task"]
        roles = [m["role"] for m in detail["messages"]]
        assert roles == ["user", "assistant"]
        assert detail["messages"][1]["content"] == "Mock reply: hello via api"
        # title generated asynchronously
        t = await wait_until(lambda: _titled(c, tid))
        assert t["title"] == "Mock: hello via api"
        # model switch (rejects unknown models)
        r = await c.post(f"/api/tasks/{tid}/model", headers=H, json={"provider_id": "mock", "model": "mock-small"})
        assert r.status_code == 200 and r.json()["task"]["model"] == "mock-small"
        r = await c.post(f"/api/tasks/{tid}/model", headers=H, json={"provider_id": "mock", "model": "nope"})
        assert r.status_code == 400
        # rename + settings patch
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"title": "Renamed", "send_mode": "steer"})
        assert r.json()["task"]["title"] == "Renamed" and r.json()["task"]["title_source"] == "user"
        r = await c.patch(f"/api/tasks/{tid}", headers=H, json={"approval_mode": "ask"})
        assert r.json()["task"]["approval_mode"] == "ask"
        # list + delete (the list omits heavy server-only columns too)
        r = await c.get("/api/tasks", headers=H)
        listed = r.json()["tasks"]
        assert [t["id"] for t in listed] == [tid]
        assert "system_prompt" not in listed[0] and "baseline" not in listed[0]
        r = await c.delete(f"/api/tasks/{tid}", headers=H)
        assert r.status_code == 200
        r = await c.get(f"/api/tasks/{tid}", headers=H)
        assert r.status_code == 404


async def _idle_detail(c: httpx.AsyncClient, tid: str):
    r = await c.get(f"/api/tasks/{tid}", headers=H)
    d = r.json()
    if d["task"]["status"] in ("idle", "error") and not d["running"]:
        return d
    return None


async def _titled(c: httpx.AsyncClient, tid: str):
    r = await c.get(f"/api/tasks/{tid}", headers=H)
    t = r.json()["task"]
    return t if t["title"] != "New task" else None


async def test_approval_and_question_http_flow(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo), "approval_mode": "auto"})
        tid = r.json()["task"]["id"]
        await c.post(f"/api/tasks/{tid}/messages", headers=H, json={"text": "mock:edit a.txt hi"})
        approval = await wait_until(lambda: _pending(c, tid, "pending_approvals"))
        r = await c.post(f"/api/approvals/{approval['id']}", headers=H, json={"decision": "allow"})
        assert r.status_code == 200
        await wait_until(lambda: _idle_detail(c, tid))
        assert (repo / "a.txt").read_text() == "hi\n"
        # resolving again → 409
        r = await c.post(f"/api/approvals/{approval['id']}", headers=H, json={"decision": "allow"})
        assert r.status_code == 409
        # question flow
        await c.post(f"/api/tasks/{tid}/messages", headers=H, json={"text": "mock:ask Name please"})
        q = await wait_until(lambda: _pending(c, tid, "pending_questions"))
        r = await c.post(f"/api/questions/{q['id']}", headers=H, json={"answer": "Fares"})
        assert r.status_code == 200
        detail = await wait_until(lambda: _idle_detail(c, tid))
        assert any("Fares" in m["content"] for m in detail["messages"] if m["role"] == "tool")


async def _pending(c: httpx.AsyncClient, tid: str, key: str):
    r = await c.get(f"/api/tasks/{tid}", headers=H)
    items = r.json()[key]
    return items[0] if items else None


async def test_changes_hunk_api(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})
        tid = r.json()["task"]["id"]
        await c.post(f"/api/tasks/{tid}/messages", headers=H, json={"text": "mock:edit api.txt line one\\nline two"})
        await wait_until(lambda: _idle_detail(c, tid))
        r = await c.get(f"/api/tasks/{tid}/changes", headers=H)
        data = r.json()
        assert [f["path"] for f in data["files"]] == ["api.txt"]
        hunk = data["files"][0]["hunks"][0]
        # reject the hunk via API → file deleted (it was newly added and all its lines reverted)
        r = await c.post(f"/api/tasks/{tid}/changes/hunk", headers=H, json={"path": "api.txt", "hunk_hash": hunk["hash"], "action": "reject"})
        assert r.status_code == 200 and r.json()["result"]["ok"] is True
        assert r.json()["changes"]["files"] == []
        assert not (repo / "api.txt").exists()


async def test_files_and_changes_listing(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        tid = (await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})).json()["task"]["id"]
        (repo / "sub").mkdir()
        (repo / "sub" / "file.txt").write_text("hello")
        r = await c.get(f"/api/tasks/{tid}/files", headers=H, params={"path": ""})
        entries = {e["name"]: e for e in r.json()["entries"]}
        assert entries["sub"]["type"] == "dir" and entries["README.md"]["type"] == "file"
        r = await c.get(f"/api/tasks/{tid}/files", headers=H, params={"path": "sub"})
        assert [e["name"] for e in r.json()["entries"]] == ["file.txt"]
        r = await c.get(f"/api/tasks/{tid}/file", headers=H, params={"path": "sub/file.txt"})
        assert r.json()["content"] == "hello" and r.json()["binary"] is False
        r = await c.get(f"/api/tasks/{tid}/file", headers=H, params={"path": "../etc/passwd"})
        assert r.status_code == 400
        r = await c.get(f"/api/tasks/{tid}/file", headers=H, params={"path": "missing.txt"})
        assert r.status_code == 400


async def test_memory_skills_learnings_http(home: Path):
    rt = mock_runtime(home, learning={"mode": "suggest"})
    async with make_client(rt) as c:
        r = await c.get("/api/memory", headers=H)
        assert r.json()["memory"] == "" and r.json()["limits"]["memory"] == 2200
        r = await c.put("/api/memory/user", headers=H, json={"content": "Prefers terse replies"})
        assert "Prefers terse replies" in r.json()["user"]
        hist = r.json()["history"]
        assert len(hist) == 1
        r = await c.post(f"/api/memory/history/{hist[0]['id']}/restore", headers=H)
        assert r.json()["user"] == ""
        r = await c.get("/api/memory", headers=H)
        assert r.json()["user"] == ""
        # skills
        r = await c.post("/api/skills", headers=H, json={"name": "my-skill", "description": "Does things", "body": "# My skill\nStep 1."})
        assert r.status_code == 200 and r.json()["skill"]["name"] == "my-skill"
        r = await c.get("/api/skills/my-skill", headers=H)
        assert "Step 1." in r.json()["content"]
        r = await c.put("/api/skills/my-skill", headers=H, json={"enabled": False})
        assert r.json()["skill"]["enabled"] is False
        r = await c.get("/api/skills", headers=H)
        sk = next(s for s in r.json()["skills"] if s["name"] == "my-skill")
        assert sk["enabled"] is False
        r = await c.delete("/api/skills/my-skill", headers=H)
        assert r.status_code == 200
        r = await c.delete("/api/skills/debugging", headers=H)
        assert r.status_code == 400
        # learnings empty list
        r = await c.get("/api/learnings", headers=H)
        assert r.json()["learnings"] == []


async def test_review_and_fs_endpoints(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.get("/api/review/status", headers=H, params={"path": str(repo)})
        assert r.json()["is_git"] is True and r.json()["branch"] == "main"
        (repo / "README.md").write_text("# Changed\n")
        r = await c.get("/api/review/diff", headers=H, params={"path": str(repo), "mode": "working"})
        assert r.json()["ok"] and r.json()["files"][0]["path"] == "README.md"
        r = await c.get("/api/fs/browse", headers=H, params={"path": str(repo.parent)})
        names = [d["name"] for d in r.json()["dirs"]]
        assert "repo" in names and next(d for d in r.json()["dirs"] if d["name"] == "repo")["is_git"] is True
        r = await c.get("/api/fs/recent", headers=H)
        assert str(repo) in r.json()["recent"]


async def test_tool_catalog_and_bridge_endpoints(home: Path, repo: Path):
    rt = mock_runtime(home)
    rt.custom_tools.save_yaml("name: shout\ndescription: Shout a word\nread_only: true\nargv: [\"echo\", \"{{word}}\"]\nparams:\n  type: object\n  properties:\n    word: {type: string}\n  required: [word]\n")
    async with make_client(rt) as c:
        tid = (await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})).json()["task"]["id"]
        r = await c.get("/api/tools/catalog", headers=H, params={"task_id": tid})
        names = [t["name"] for t in r.json()["tools"]]
        assert "shell" in names and "shout" in names
        r = await c.post("/api/tools/call", headers=H, json={"task_id": tid, "tool": "shout", "args": {"word": "yo"}})
        assert r.status_code == 200 and r.json()["ok"] and "yo" in r.json()["content"]
        r = await c.post("/api/tools/test", headers=H, json={"name": "shout", "args": {"word": "test"}})
        assert r.json()["ok"] is True
        r = await c.get("/api/tools", headers=H)
        assert any(t["name"] == "shout" for t in r.json()["custom"])
        r = await c.put("/api/tools/custom/shout", headers=H, json={"yaml": "name: shell\ndescription: bad\nargv: [echo]"})
        assert r.status_code == 400
        r = await c.delete("/api/tools/custom/shout", headers=H)
        assert r.status_code == 200


async def test_mcp_endpoints(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.put("/api/mcp/demo", headers=H, json={"transport": "stdio", "command": "echo", "args": ["hi"]})
        assert r.status_code == 200 and r.json()["id"] == "demo"
        r = await c.get("/api/mcp", headers=H)
        assert r.json()["servers"][0]["id"] == "demo"
        r = await c.delete("/api/mcp/demo", headers=H)
        assert r.status_code == 200
        assert (await c.get("/api/mcp", headers=H)).json()["servers"] == []


async def test_task_creation_defers_baseline_snapshot(home: Path, tmp_path: Path):
    """POST /api/tasks must return immediately; the baseline is captured in a background thread."""
    import asyncio
    import threading

    rt = mock_runtime(home)
    proj = tmp_path / "big"
    proj.mkdir()
    (proj / "a.txt").write_text("a\n")
    gate = threading.Event()
    original = rt.tracker.init_baseline

    def slow_baseline(task_id: str, workdir: str):
        assert gate.wait(5), "test never released the baseline gate"
        return original(task_id, workdir)

    rt.tracker.init_baseline = slow_baseline  # type: ignore[method-assign]
    async with make_client(rt) as c:
        r = await asyncio.wait_for(
            c.post("/api/tasks", headers=H, json={"workdir": str(proj), "provider_id": "mock", "model": "mock-1"}),
            timeout=2.0,
        )
        assert r.status_code == 200, r.text
        tid = r.json()["task"]["id"]
        assert rt.db.get_task(tid)["baseline"]["kind"] == "pending"
        ch = await asyncio.wait_for(c.get(f"/api/tasks/{tid}/changes", headers=H), timeout=2.0)
        assert ch.status_code == 200 and ch.json()["baseline_pending"] is True
        gate.set()
        for _ in range(200):
            task = rt.db.get_task(tid)
            if (task.get("baseline") or {}).get("kind") == "snapshot":
                break
            await asyncio.sleep(0.01)
        assert rt.db.get_task(tid)["baseline"]["kind"] == "snapshot"
        # once the baseline is ready the cache is primed and edits are detected after invalidation
        ch = await c.get(f"/api/tasks/{tid}/changes", headers=H)
        assert ch.json()["files"] == []
        (proj / "b.txt").write_text("b\n")
        rt.emit_files_changed(tid)
        ch = await c.get(f"/api/tasks/{tid}/changes", headers=H)
        assert [f["path"] for f in ch.json()["files"]] == ["b.txt"]


def test_spa_serves_index_with_local_token_injection(home: Path, tmp_path: Path):
    rt = mock_runtime(home)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><html><head><title>Salfa</title></head><body></body></html>")
    app = create_app(rt, dist_dir=dist)
    client = TestClient(app, base_url="http://127.0.0.1:8788")
    r = client.get("/")
    assert r.status_code == 200 and '__SALFA_TOKEN__="test-token"' in r.text
    # CSP allows the injected script via a per-response nonce (plus WebAssembly for local
    # dictation) and blocks framing/objects/base; same-origin microphone is allowed.
    csp = r.headers["content-security-policy"]
    assert "script-src 'self' 'wasm-unsafe-eval' 'nonce-" in csp and "frame-ancestors 'none'" in csp
    assert "microphone=(self)" in r.headers["permissions-policy"] and "camera=()" in r.headers["permissions-policy"]
    assert "nonce=" in r.text and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer"
    r = client.get("/tasks/xyz")  # SPA fallback
    assert r.status_code == 200 and "<title>Salfa</title>" in r.text
    r = client.get("/api/unknown")
    assert r.status_code == 404


def test_spa_does_not_inject_local_token_for_foreign_or_remote_hosts(home: Path, tmp_path: Path):
    rt = mock_runtime(home)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><html><head><title>Salfa</title></head><body></body></html>")
    app = create_app(rt, dist_dir=dist)
    # DNS-rebinding shape: the TCP peer is local (TestClient) but the browser's Host is not.
    c = TestClient(app)
    r = c.get("/", headers={"host": "evil.example:8788"})
    assert r.status_code == 200 and "__SALFA_TOKEN__" not in r.text
    # A genuinely remote peer never receives the token, even with a loopback Host header.
    c2 = TestClient(app, client=("203.0.113.9", 40000), base_url="http://127.0.0.1:8788")
    r = c2.get("/", headers={"host": "127.0.0.1:8788"})
    assert r.status_code == 200 and "__SALFA_TOKEN__" not in r.text


def test_auth_rejects_query_token_and_cors_is_restricted(home: Path):
    rt = mock_runtime(home)
    app = create_app(rt, dist_dir=None)
    c = TestClient(app)
    assert c.get("/api/settings?token=test-token").status_code == 401
    assert c.get("/api/settings", headers={"authorization": f"Bearer {TOKEN}"}).status_code == 200
    evil = c.get("/api/health", headers={"origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers
    local = c.get("/api/health", headers={"origin": "http://localhost:5173"})
    assert local.headers.get("access-control-allow-origin") == "http://localhost:5173"
    preflight = c.options(
        "/api/tasks",
        headers={"origin": "https://evil.example", "access-control-request-method": "POST", "access-control-request-headers": "x-salfa-token"},
    )
    assert "access-control-allow-origin" not in preflight.headers


def test_ws_rejects_bad_token_and_says_hello(home: Path):
    rt = mock_runtime(home)
    app = create_app(rt, dist_dir=None)
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
    with client.websocket_connect("/ws?token=test-token") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
    # Token via Sec-WebSocket-Protocol (what the browser UI uses) and Origin validation.
    with client.websocket_connect(
        "/ws", subprotocols=["salfa", TOKEN], headers={"host": "127.0.0.1:8788", "origin": "http://127.0.0.1:8788"}
    ) as ws:
        assert ws.receive_json()["type"] == "hello"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws", subprotocols=["salfa", TOKEN], headers={"host": "127.0.0.1:8788", "origin": "https://evil.example"}
        ) as ws:
            ws.receive_json()
    # A local GUI (loopback origin) switching its default server to a remote backend over LAN
    # must be able to open the live WebSocket on that remote host.
    with client.websocket_connect(
        "/ws", subprotocols=["salfa", TOKEN], headers={"host": "192.168.1.20:8788", "origin": "http://127.0.0.1:54321"}
    ) as ws:
        assert ws.receive_json()["type"] == "hello"
    with client.websocket_connect(
        "/ws", subprotocols=["salfa", TOKEN], headers={"host": "192.168.1.20:8788", "origin": "http://localhost:5173"}
    ) as ws:
        assert ws.receive_json()["type"] == "hello"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws", subprotocols=["salfa", TOKEN], headers={"host": "192.168.1.20:8788", "origin": "https://evil.example"}
        ) as ws:
            ws.receive_json()
