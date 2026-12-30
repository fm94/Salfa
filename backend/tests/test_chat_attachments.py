"""Complex chats (configured tools + workspace) and chat attachments / inline images."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from conftest import mock_runtime, wait_idle, wait_until
from salfa import attachments as att
from salfa.agent.context import task_tools, to_wire_internal
from salfa.providers.anthropic import to_anthropic_messages
from salfa.providers.base import ChatRequest
from salfa.providers.openai_compat import to_wire_messages
from salfa.providers.responses import _convert_input
from salfa.server.app import create_app
from salfa.tool_sets import DEFAULT_CHAT_TOOLS

TOKEN = "test-token"
H = {"x-salfa-token": TOKEN}

# 1x1 opaque red PNG (real zlib-compressed image; browsers decode it).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
)


def make_client(rt) -> httpx.AsyncClient:
    app = create_app(rt, dist_dir=None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


# --------------------------------------------------------------------------- complex chat mode


async def test_chat_kind_settings_tools_and_workspace(home: Path, repo: Path):
    rt = mock_runtime(home)
    assert rt.settings.chat.tools == list(DEFAULT_CHAT_TOOLS)

    # Settings validation keeps only known non-workflow tools, deduped.
    rt.sm.patch({"chat": {"tools": ["read_file", "write_file", "workflow_plan", "bogus", "read_file", "web_search"]}})
    assert rt.settings.chat.tools == ["read_file", "write_file", "web_search"]

    task = rt.create_task(kind="chat", workdir=str(repo))
    assert task["kind"] == "chat" and task["workdir"] == str(repo.resolve())
    assert task["baseline"] is None and task["title"] == "New chat"
    agent = rt.agent_for(task)
    names = [t["function"]["name"] for t in task_tools(task, agent, rt.settings)]
    assert names == ["read_file", "write_file", "web_search"]

    # web.enabled still gates the web tools in complex chats
    rt.sm.patch({"web": {"enabled": False}})
    names = [t["function"]["name"] for t in task_tools(task, agent, rt.settings)]
    assert names == ["read_file", "write_file"]
    rt.sm.patch({"web": {"enabled": True}})

    # quick chats stay web-only regardless of the complex-chat selection
    quick = rt.create_task(kind="quick", workdir="")
    qnames = [t["function"]["name"] for t in task_tools(quick, agent, rt.settings)]
    assert qnames == ["web_search", "web_extract"]

    # regular tasks still get workspace tools + workflow planning
    normal = rt.create_task(workdir=str(repo))
    nnames = [t["function"]["name"] for t in task_tools(normal, agent, rt.settings)]
    assert "workflow_plan" in nnames and "workflow_update" in nnames and "read_file" in nnames

    # extra dirs are allowed on complex chats
    extra = repo.parent / "extra"
    extra.mkdir()
    updated = rt.update_task(task["id"], extra_dirs=[str(extra)])
    assert updated and [e["path"] for e in updated["extra_dirs"]] == [str(extra.resolve())]
    branches = rt.task_branches(updated)
    assert len(branches["roots"]) == 2 and branches["roots"][0]["is_git"] is True


async def test_complex_chat_configured_tool_enforced_and_no_workflow(home: Path, repo: Path):
    rt = mock_runtime(home, chat={"tools": ["read_file", "web_search"]})
    task = rt.create_task(kind="chat", workdir=str(repo), title="Tool-limited chat")
    # mock:shell asks the model to call shell, which is not configured for complex chats.
    await rt.send_message(task["id"], "mock:shell echo hi")
    settled = await wait_idle(rt, task["id"])
    assert settled["status"] != "error"
    tool_msgs = [m for m in rt.db.list_messages(task["id"]) if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0]["meta"].get("ok") is False
    assert "not enabled for complex chats" in tool_msgs[0]["content"]

    # workflow tools are never offered / accepted in complex chats
    chat2 = rt.create_task(kind="chat", workdir=str(repo), title="Plan-free chat")
    await rt.send_message(chat2["id"], "mock:wfplan Goal :: Step one")
    await wait_idle(rt, chat2["id"])
    wf_tool = next(m for m in rt.db.list_messages(chat2["id"]) if m["role"] == "tool" and m["tool_name"] == "workflow_plan")
    assert wf_tool["meta"].get("ok") is False and "no task workflow plan" in wf_tool["content"]
    assert (rt.db.get_task(chat2["id"]) or {}).get("workflow") is None


async def test_complex_chat_http_create_and_settings_roundtrip(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"kind": "chat", "workdir": str(repo)})
        assert r.status_code == 200, r.text
        task = r.json()["task"]
        assert task["kind"] == "chat" and "system_prompt" not in task
        r = await c.patch("/api/settings", headers=H, json={"chat": {"tools": ["shell", "read_file", "workflow_plan"]}})
        assert r.status_code == 200
        assert r.json()["chat"]["tools"] == ["shell", "read_file"]
        # complex chat without a workspace is rejected
        r = await c.post("/api/tasks", headers=H, json={"kind": "chat"})
        assert r.status_code == 400


# --------------------------------------------------------------------------- attachments: upload / serve


async def test_attachment_upload_list_serve_delete(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post("/api/tasks", headers=H, json={"kind": "quick"})
        tid = r.json()["task"]["id"]

        # text file -> extracted text, public metadata hides storage details
        text_bytes = b"# Notes\n\nhello attachment 42\n"
        r = await c.post(
            f"/api/tasks/{tid}/attachments", headers=H,
            json={"name": "../evil/notes.md", "mime": "text/markdown", "data": b64(text_bytes)},
        )
        assert r.status_code == 200, r.text
        a_file = r.json()["attachment"]
        assert a_file["kind"] == "file" and a_file["name"] == "notes.md"
        assert a_file["mime"].startswith("text/")
        assert "path" not in a_file and "text_content" not in a_file
        row = rt.db.get_attachment(a_file["id"])
        assert "hello attachment 42" in (row or {}).get("text_content", "")
        assert row["path"].startswith(f"attachments/{tid}/") and "evil" not in row["path"]

        # image -> image/png (sniffed), served inline with Cache-Control
        r = await c.post(
            f"/api/tasks/{tid}/attachments", headers=H,
            json={"name": "pixel.png", "mime": "image/png", "data": f"data:image/png;base64,{b64(PNG_1X1)}"},
        )
        assert r.status_code == 200, r.text
        a_img = r.json()["attachment"]
        assert a_img["kind"] == "image" and a_img["mime"] == "image/png" and a_img["size"] == len(PNG_1X1)

        r = await c.get(f"/api/attachments/{a_img['id']}", headers=H)
        assert r.status_code == 200 and r.content == PNG_1X1
        assert r.headers["content-type"].startswith("image/png")
        assert "inline" in r.headers.get("content-disposition", "")
        r = await c.get(f"/api/attachments/{a_img['id']}?download=1", headers=H)
        assert "attachment" in r.headers.get("content-disposition", "")
        # auth required on the blob endpoint
        assert (await c.get(f"/api/attachments/{a_img['id']}")).status_code == 401

        # bad uploads
        bad = await c.post(f"/api/tasks/{tid}/attachments", headers=H, json={"name": "x.txt", "data": "!!!notbase64!!!"})
        assert bad.status_code == 400
        empty = await c.post(f"/api/tasks/{tid}/attachments", headers=H, json={"name": "x.txt"})
        assert empty.status_code == 400
        missing = await c.post("/api/tasks/nope/attachments", headers=H, json={"name": "x.txt", "data": b64(b"x")})
        assert missing.status_code == 404

        # delete removes row + file
        path = rt.paths.home / row["path"]
        r = await c.delete(f"/api/tasks/{tid}/attachments/{a_file['id']}", headers=H)
        assert r.status_code == 200 and not path.exists()
        assert (await c.get(f"/api/attachments/{a_file['id']}", headers=H)).status_code == 404
        # an attachment from another conversation cannot be sent here
        other = (await c.post("/api/tasks", headers=H, json={"kind": "quick"})).json()["task"]["id"]
        r = await c.post(f"/api/tasks/{other}/messages", headers=H, json={"text": "hi", "attachment_ids": [a_img["id"]]})
        assert r.status_code == 400 and "attachment not found" in r.json()["detail"]


async def test_attachments_in_quick_complex_and_task_messages(home: Path, repo: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        # quick chat: image + file -> model sees native image part + inlined text
        quick = (await c.post("/api/tasks", headers=H, json={"kind": "quick"})).json()["task"]
        qid = quick["id"]
        img_id = (await c.post(
            f"/api/tasks/{qid}/attachments", headers=H,
            json={"name": "pixel.png", "mime": "image/png", "data": b64(PNG_1X1)},
        )).json()["attachment"]["id"]
        file_id = (await c.post(
            f"/api/tasks/{qid}/attachments", headers=H,
            json={"name": "notes.txt", "mime": "text/plain", "data": b64(b"secret-ish file body")},
        )).json()["attachment"]["id"]
        r = await c.post(f"/api/tasks/{qid}/messages", headers=H, json={"text": "mock:hello", "attachment_ids": [img_id, file_id]})
        assert r.status_code == 200, r.text
        detail = await wait_until(lambda: _settled(c, qid))
        user_msg = next(m for m in detail["messages"] if m["role"] == "user")
        assert "<attachments>" in user_msg["content"] and "secret-ish file body" in user_msg["content"]
        assert "[Image attached: pixel.png" in user_msg["content"]
        assert {a["id"] for a in user_msg["meta"]["attachments"]} == {img_id, file_id}
        assert user_msg["content"].startswith("mock:hello")
        assert rt.db.get_attachment(img_id)["message_seq"] == user_msg["seq"]
        # reuse of a sent attachment is refused
        r = await c.post(f"/api/tasks/{qid}/messages", headers=H, json={"text": "again", "attachment_ids": [img_id]})
        assert r.status_code == 400 and "already sent" in r.json()["detail"]
        r = await c.post(f"/api/tasks/{qid}/messages", headers=H, json={"text": ""})
        assert r.status_code == 400

        # wire format: user content becomes text + image_url data URL (newest images)
        rows = rt.db.list_messages(qid, active_only=True)
        wire = to_wire_internal(rows, attachment_lookup=rt.attachment_by_id, attachment_home=rt.paths.home)
        wuser = next(m for m in wire if m["role"] == "user")
        assert isinstance(wuser["content"], list)
        assert wuser["content"][0]["type"] == "text" and "secret-ish file body" in wuser["content"][0]["text"]
        assert wuser["content"][1]["type"] == "image_url"
        assert wuser["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        req = ChatRequest(system="sys", messages=wire)
        oa = to_wire_messages(req, reasoning_passthrough=False)
        oa_user = next(m for m in oa if m.get("role") == "user")
        assert oa_user["content"][1]["type"] == "image_url"
        ant = to_anthropic_messages(req)
        ant_user = next(m for m in ant if m.get("role") == "user")
        assert ant_user["content"][1]["type"] == "image"
        assert ant_user["content"][1]["source"]["media_type"] == "image/png"
        resp = _convert_input(req)
        resp_user = next(m for m in resp if m.get("role") == "user")
        assert resp_user["content"][1]["type"] == "input_image"

        # complex chat: text file attachment
        chat = (await c.post("/api/tasks", headers=H, json={"kind": "chat", "workdir": str(repo)})).json()["task"]
        cid = chat["id"]
        c_file = (await c.post(
            f"/api/tasks/{cid}/attachments", headers=H,
            json={"name": "spec.txt", "mime": "text/plain", "data": b64(b"complex chat spec body")},
        )).json()["attachment"]["id"]
        r = await c.post(f"/api/tasks/{cid}/messages", headers=H, json={"text": "mock:hello", "attachment_ids": [c_file]})
        assert r.status_code == 200, r.text
        cdetail = await wait_until(lambda: _settled(c, cid))
        cuser = next(m for m in cdetail["messages"] if m["role"] == "user")
        assert "complex chat spec body" in cuser["content"]

        # regular task: image attachment works too
        task = (await c.post("/api/tasks", headers=H, json={"workdir": str(repo)})).json()["task"]
        tid = task["id"]
        t_img = (await c.post(
            f"/api/tasks/{tid}/attachments", headers=H,
            json={"name": "pixel.png", "data": b64(PNG_1X1)},
        )).json()["attachment"]["id"]
        r = await c.post(f"/api/tasks/{tid}/messages", headers=H, json={"text": "mock:hello", "attachment_ids": [t_img]})
        assert r.status_code == 200, r.text
        tdetail = await wait_until(lambda: _settled(c, tid))
        tuser = next(m for m in tdetail["messages"] if m["role"] == "user")
        assert "[Image attached: pixel.png" in tuser["content"]


async def _settled(c: httpx.AsyncClient, tid: str) -> dict | None:
    r = await c.get(f"/api/tasks/{tid}", headers=H)
    data = r.json()
    if data["task"]["status"] in ("idle", "error", "interrupted") and not data["running"]:
        return data
    return None


def test_newest_three_images_are_replayed_natively(tmp_path: Path):
    home = tmp_path / "home"
    rel = "attachments/t/a.png"
    (home / rel).parent.mkdir(parents=True)
    (home / rel).write_bytes(PNG_1X1)
    row = {"id": "a1", "path": rel, "mime": "image/png", "kind": "image", "name": "pixel.png", "size": len(PNG_1X1)}
    rows = []
    for i in range(4):
        rows.append({
            "role": "user", "content": f"msg {i}\n\n<attachments>\n[Image attached: pixel.png (image/png, 68 B)]\n</attachments>",
            "meta": {"attachments": [{"id": f"a{i}", "kind": "image", "name": "pixel.png", "mime": "image/png", "size": len(PNG_1X1)}]},
        })
    wire = to_wire_internal(rows, attachment_lookup=lambda _id: row, attachment_home=home)
    assert isinstance(wire[0]["content"], str) and "[Image attached" in wire[0]["content"]
    for i in (1, 2, 3):
        assert isinstance(wire[i]["content"], list)
        assert any(p.get("type") == "image_url" for p in wire[i]["content"])
        assert wire[i]["content"][0]["text"].startswith(f"msg {i}")


# --------------------------------------------------------------------------- inline generated images


def test_extract_media_refs_and_text_extraction(tmp_path: Path):
    img = tmp_path / "shot.png"
    img.write_bytes(PNG_1X1)
    other = tmp_path / "notes.txt"
    other.write_text("hi")

    refs = att.extract_media_refs(f"Done.\nMEDIA:{img}\nAlso ![x]({img})")
    assert refs == [str(img.resolve())]
    assert att.extract_media_refs(f"look: MEDIA:{other}") == []

    tool_json = json.dumps({"ok": True, "result": {"screenshot_path": str(img)}})
    assert att.extract_media_refs(tool_json, tool_result=True) == [str(img.resolve())]
    assert att.extract_media_refs(f"image_path: {img}\n", tool_result=True) == [str(img.resolve())]
    # missing / non-image paths are ignored
    assert att.extract_media_refs("MEDIA:/nope/does-not-exist.png") == []

    # text extraction caps size and notes binary files
    assert att.extract_text("a.txt", "text/plain", b"hello world") == "hello world"
    assert "truncated" in (att.extract_text("big.txt", "text/plain", b"x" * 500, limit=100) or "")
    assert att.extract_text("blob.bin", "application/octet-stream", b"\x00\x01\x02") is None
    assert att.sanitize_filename("../../evil\\name.txt") == "name.txt"
    # sniffing overrides a lying mime
    mime, kind = att.classify("looks-like.txt", "text/plain", PNG_1X1)
    assert (mime, kind) == ("image/png", "image")


async def test_inline_generated_images_from_assistant_and_tool(home: Path, repo: Path):
    rt = mock_runtime(home)
    shot = repo / "screenshot.png"
    shot.write_bytes(PNG_1X1)
    task = rt.create_task(workdir=str(repo), title="Show screenshot")
    tile = str(task["id"])

    # 1) assistant answer with a MEDIA: line -> copied into attachments, meta.images, served inline
    await rt.send_message(tile, f"mock:show {shot}")
    await wait_idle(rt, tile)
    msgs = rt.db.list_messages(tile)
    answer = [m for m in msgs if m["role"] == "assistant"][-1]
    assert f"MEDIA:{shot}" in answer["content"]
    images = answer["meta"].get("images") or []
    assert len(images) == 1
    img = images[0]
    assert img["kind"] == "image" and img["mime"] == "image/png" and img["source_path"] == str(shot.resolve())
    assert img["source"] == "generated"
    row = rt.db.get_attachment(img["id"])
    assert row is not None and row["message_seq"] == answer["seq"]
    stored = rt.paths.home / row["path"]
    assert stored.read_bytes() == PNG_1X1
    assert not str(stored).startswith(str(repo.resolve()))  # copied out of the project

    async with make_client(rt) as c:
        r = await c.get(f"/api/attachments/{img['id']}", headers=H)
        assert r.status_code == 200 and r.content == PNG_1X1
        # next turn does not duplicate the same image; new screenshot gets a second entry
        await c.post(f"/api/tasks/{tile}/messages", headers=H, json={"text": "thanks"})
        await wait_idle(rt, tile)
        msgs2 = rt.db.list_messages(tile)
        assert len([m for m in msgs2 if m["role"] == "assistant"]) == 2
        assert (rt.db.get_attachment(img["id"]) is not None)

    # 2) tool result with a named image path (JSON) -> meta.images on the tool message
    tool_task = rt.create_task(workdir=str(repo), title="Tool screenshot")
    tool_msg = rt.db.add_message(
        tool_task["id"], "tool", json.dumps({"ok": True, "screenshot_path": str(shot)}),
        tool_call_id="call_1", tool_name="shell", meta={"ok": True},
    )
    updated = rt.attach_message_images(tool_task, tool_msg, source="tool", tool_name="shell", ok=True)
    timgs = (updated or {}).get("meta", {}).get("images") or []
    assert len(timgs) == 1 and timgs[0]["source"] == "tool" and timgs[0]["tool"] == "shell"
    assert (rt.paths.home / rt.db.get_attachment(timgs[0]["id"])["path"]).is_file()
    # failed tool results are never harvested
    failed = rt.db.add_message(tool_task["id"], "tool", f"MEDIA:{shot}", tool_call_id="call_2", tool_name="shell", meta={"ok": False})
    assert not (rt.attach_message_images(tool_task, failed, source="tool", ok=False) or {}).get("meta", {}).get("images")

    # 3) deleting the task removes stored attachments + files
    stored_dir = rt.paths.attachments_dir / tile
    assert stored_dir.is_dir()
    await rt.delete_task(tile)
    assert not stored_dir.exists()
    assert rt.db.get_attachment(img["id"]) is None
