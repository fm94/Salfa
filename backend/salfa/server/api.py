"""REST API for Salfa (all routes except /api/health require the bearer token)."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import platform
import secrets
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from .. import __version__
from .. import update as update_mod
from ..agent.compact import compact_task
from ..agent.learning import apply_learning, dismiss_learning, undo_learning
from ..agents import Agent
from ..attachments import SAFE_INLINE_MIMES
from ..client_servers import ClientServerError
from ..presets import PRESETS
from ..providers.base import ProviderConfig, ProviderError
from ..runtime import public_task
from ..providers.registry import discover_models, fetch_models, test_provider
from ..tools.custom import TEMPLATE_YAML, CustomToolError, run_custom_tool
from ..tools.schemas import BUILTIN_TOOLS, READ_ONLY_TOOLS, SAFE_TOOLS, WORKFLOW_TOOLS
from ..config import _env_slug
from ..skills.assist import skill_assist
from ..util import env_ref, now, slugify

router = APIRouter(prefix="/api")


def _copilot():
    """Import the Copilot provider lazily (it pulls httpx in at import time)."""
    from ..providers import copilot
    return copilot


# ---------------------------------------------------------------------------
# auth + small helpers
# ---------------------------------------------------------------------------

def extract_token(request: Request) -> str:
    """Read the API token from a header only.

    Tokens in query strings end up in browser history, proxy logs and referrers; REST clients
    must send ``x-salfa-token`` or ``Authorization: Bearer …`` (the WebSocket handshake is the
    only place a URL token is still accepted, for non-browser clients that cannot set headers).
    """
    token = request.headers.get("x-salfa-token") or ""
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    return token.strip()


async def require_auth(request: Request) -> None:
    rt = request.app.state.rt
    token = extract_token(request)
    if not token or not secrets.compare_digest(token, rt.token):
        raise HTTPException(status_code=401, detail="Unauthorized — a valid Salfa token is required.")


def rt_of(request: Request):
    return request.app.state.rt


def _bad(message: str, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=message)


def _task_or_404(rt, task_id: str) -> dict[str, Any]:
    task = rt.db.get_task(task_id)
    if task is None:
        raise _bad("task not found", 404)
    return task


# ---------------------------------------------------------------------------
# health / meta / auth
# ---------------------------------------------------------------------------

@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    return {
        "ok": True,
        "name": "salfa",
        "version": __version__,
        # Trusted source for phones/Mac when dictation is opened on a plain-HTTP origin:
        # Tailscale Serve publishes Salfa at its HTTPS tailnet hostname (empty when not set up).
        "trusted_url": getattr(rt, "tailscale_url", "") or "",
        "trusted_enable_url": getattr(rt, "tailscale_enable_url", "") or "",
    }


@router.get("/auth/verify", dependencies=[Depends(require_auth)])
async def auth_verify(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    return {"ok": True, "version": __version__, "home": str(rt.paths.home)}


@router.get("/meta", dependencies=[Depends(require_auth)])
async def meta(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    return {
        "version": __version__,
        "home": str(rt.paths.home),
        "platform": platform.system(),
        "presets": PRESETS,
        "builtin_tools": [t["function"] for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]],
        "safe_tools": sorted(SAFE_TOOLS),
        "custom_tool_template": TEMPLATE_YAML,
        "recent_dirs": rt.recent_dirs(),
    }


# ---------------------------------------------------------------------------
# settings + providers
# ---------------------------------------------------------------------------

@router.get("/settings", dependencies=[Depends(require_auth)])
async def get_settings(request: Request) -> dict[str, Any]:
    return rt_of(request).sm.export()


@router.patch("/settings", dependencies=[Depends(require_auth)])
async def patch_settings(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        rt.sm.patch(body)
    except Exception as exc:  # noqa: BLE001 - SettingsError / ValidationError
        raise _bad(f"Could not save settings: {exc}") from exc
    rt.on_settings_changed()
    rt.emit(None, "settings.updated", {}, persist=False)
    return rt.sm.export()


@router.get("/client-servers", dependencies=[Depends(require_auth)])
async def get_client_servers(request: Request, response: Response) -> dict[str, Any]:
    """Remote backends saved by this client (persists across desktop port changes/updates)."""
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(rt_of(request).client_servers.load)


@router.put("/client-servers", dependencies=[Depends(require_auth)])
async def put_client_servers(request: Request, response: Response, body: dict = Body(...)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await asyncio.to_thread(rt_of(request).client_servers.save, body)
    except ClientServerError as exc:
        raise _bad(str(exc)) from exc


@router.post("/providers/{pid}/test", dependencies=[Depends(require_auth)])
async def provider_test(request: Request, pid: str, body: dict = Body(default={})) -> dict[str, Any]:
    rt = rt_of(request)
    cfg = rt.sm.get_provider_config(pid)
    if cfg is None:
        raise _bad(f"unknown provider: {pid}", 404)
    return await test_provider(cfg, body.get("model") or None)


@router.post("/providers/{pid}/fetch-models", dependencies=[Depends(require_auth)])
async def provider_fetch_models(request: Request, pid: str) -> dict[str, Any]:
    rt = rt_of(request)
    cfg = rt.sm.get_provider_config(pid)
    if cfg is None:
        raise _bad(f"unknown provider: {pid}", 404)
    try:
        ids = await fetch_models(cfg)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(getattr(exc, "message", exc))) from exc
    return {"models": ids}


@router.post("/providers/discover", dependencies=[Depends(require_auth)])
async def provider_discover(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """List a provider's models with a suggested reasoning dialect — works for unsaved drafts.

    The GUI sends the editor's current values (type, base_url, api_key, models). An empty
    api_key falls back to the saved key for ``provider_id`` so editing an existing provider
    keeps working without re-typing the key.
    """
    rt = rt_of(request)
    pid = str(body.get("provider_id") or body.get("id") or "").strip()
    ps = rt.sm.settings.providers.get(pid) if pid else None
    ptype = str(body.get("type") or (ps.type if ps else "openai_chat"))
    base_url = str(body.get("base_url") or (ps.base_url if ps else "")).strip()
    draft_key = str(body.get("api_key") or "").strip()
    if not draft_key and ps is not None:
        draft_key = rt.sm.resolve_secret(ps.api_key)
    raw_headers = body.get("extra_headers")
    extra_headers = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else (dict(ps.extra_headers) if ps else {})
    existing = [m for m in (body.get("models") or []) if isinstance(m, dict)]
    if ptype == "mock":
        if not existing and ps is not None:
            existing = [m.model_dump(mode="json") for m in ps.models]
        if not existing:
            existing = [{"id": "mock", "context_window": 128_000, "max_tokens": 8_000, "reasoning": "none"}]
    if ptype != "mock" and not base_url:
        if ptype == "copilot":
            base_url = _copilot().DEFAULT_BASE
        else:
            raise _bad("Base URL is required to discover models.")
    if ptype == "copilot" and not draft_key:
        raise _bad("Sign in with GitHub first — Copilot model discovery needs a connected GitHub account.")
    cfg = ProviderConfig(
        id=pid or "draft", name=str(body.get("name") or (ps.name if ps else "") or "draft"), type=ptype,
        base_url=base_url, api_key=draft_key, models=existing,
        extra_headers=extra_headers,
    )
    try:
        models = await discover_models(cfg, existing=existing)
    except ProviderError as exc:
        raise _bad(exc.message) from exc
    except Exception as exc:  # noqa: BLE001
        raise _bad(f"Could not discover models: {exc}") from exc
    return {"models": models, "count": len(models), "provider": pid}


# ---------------------------------------------------------------------------
# self-update (git fast-forward + reinstall + rebuild + restart)
# ---------------------------------------------------------------------------

def _update_repo(rt):
    return update_mod.locate_repo(rt.sm.settings.update.repo_dir)


@router.get("/update/status", dependencies=[Depends(require_auth)])
async def update_status(request: Request, fetch: bool = True) -> dict[str, Any]:
    rt = rt_of(request)
    cfg = rt.sm.settings.update
    res = await asyncio.to_thread(rt.get_update_status, bool(fetch))
    res["enabled"] = cfg.enabled
    res["auto_restart"] = cfg.restart
    res["auto_check"] = cfg.auto_check
    res["last_update_at"] = cfg.last_update_at
    res["settings"] = {"remote": cfg.remote, "branch": cfg.branch, "repository": cfg.repository}
    return res


async def _finish_update_restart(rt) -> None:
    """Give the HTTP response time to flush, stop cleanly and exit with code 0.

    Exiting with 0 matters under the desktop shell: Electron ignores a clean child exit (older
    shells would show an error dialog and quit on a non-zero code), the window stays open and
    the page reconnects to the replacement process on the same port.
    """
    await asyncio.sleep(0.8)
    try:
        await asyncio.wait_for(rt.shutdown(), timeout=5.0)
    except BaseException:  # noqa: BLE001 - best effort cleanup; never block the restart
        pass
    os._exit(0)


@router.get("/stt/status", dependencies=[Depends(require_auth)])
async def stt_status(request: Request, response: Response) -> dict[str, Any]:
    rt = rt_of(request)
    response.headers["Cache-Control"] = "no-store"
    return rt.stt.status(enabled=bool(rt.sm.settings.stt.enabled))


@router.post("/stt/install", dependencies=[Depends(require_auth)])
async def stt_install(request: Request, response: Response) -> dict[str, Any]:
    rt = rt_of(request)
    response.headers["Cache-Control"] = "no-store"
    if not rt.sm.settings.stt.enabled:
        raise _bad("Dictation is disabled in Settings.")
    rt.stt.start_install()
    return rt.stt.status(enabled=True)


@router.get("/stt/asset/{name}", dependencies=[Depends(require_auth)])
async def stt_asset(request: Request, name: str):
    rt = rt_of(request)
    if not rt.sm.settings.stt.enabled:
        raise HTTPException(status_code=403, detail="Dictation is disabled in Settings.")
    path = rt.stt.asset_path(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Unknown speech model file.")
    try:
        await rt.stt.ensure_models()
    except Exception as exc:  # noqa: BLE001 - surface download/verify failures as 503
        raise HTTPException(status_code=503, detail=f"Speech model download failed: {exc}") from exc
    if not path.is_file():
        raise HTTPException(status_code=503, detail="Speech model file is missing.")
    return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/system/restart", dependencies=[Depends(require_auth)])
async def restart_backend(request: Request) -> dict[str, Any]:
    """Restart this backend process in place on the same host/port."""
    rt = rt_of(request)
    host, port = getattr(rt, "serve_host_port", None) or (rt.sm.settings.server.host, rt.sm.settings.server.port)
    desktop = os.environ.get("SALFA_DESKTOP") == "1"
    try:
        update_mod.spawn_restart(
            str(rt.paths.home), str(host), int(port),
            desktop=desktop,
            watch_parent_pid=update_mod.desktop_parent_pid() if desktop else None,
        )
    except Exception as exc:  # noqa: BLE001
        raise _bad(f"could not restart the backend: {exc}", 500) from exc
    asyncio.create_task(_finish_update_restart(rt))
    return {"ok": True, "restarting": True, "host": str(host), "port": int(port)}


@router.post("/update/apply", dependencies=[Depends(require_auth)])
async def update_apply(request: Request, body: dict = Body(default={})) -> dict[str, Any]:
    rt = rt_of(request)
    cfg = rt.sm.settings.update
    if not cfg.enabled:
        raise _bad("Self-update is disabled (Settings → Update).")
    if update_mod.is_desktop_update():
        raise _bad("Desktop app updates are installed by the desktop app itself.", 409)
    res = await asyncio.to_thread(update_mod.apply_update, _update_repo(rt), cfg, repository=cfg.repository)
    if res.get("ok"):
        rt.sm.patch({"update": {"last_update_at": now()}})
        status_after = res.get("status")
        if isinstance(status_after, dict):
            rt.save_update_cache(status_after)
            rt.emit(None, "update.status", {"status": status_after}, persist=False)
    res["restarting"] = False
    if res.get("ok") and cfg.restart and body.get("restart", True):
        host, port = getattr(rt, "serve_host_port", None) or (rt.sm.settings.server.host, rt.sm.settings.server.port)
        desktop = os.environ.get("SALFA_DESKTOP") == "1"
        try:
            update_mod.spawn_restart(
                str(rt.paths.home), str(host), int(port),
                desktop=desktop,
                watch_parent_pid=update_mod.desktop_parent_pid() if desktop else None,
            )
            res["restarting"] = True
            asyncio.create_task(_finish_update_restart(rt))
            res["restart_note"] = f"Restarting on {host}:{port} — the page reconnects automatically."
        except Exception as exc:  # noqa: BLE001
            res["restart_error"] = str(exc)
    return res


# ---------------------------------------------------------------------------
# agents
# ---------------------------------------------------------------------------

@router.get("/agents", dependencies=[Depends(require_auth)])
async def list_agents(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    return {"agents": [a.to_dict() for a in rt.agents.list()]}


def _agent_from_body(body: dict[str, Any], existing: Agent | None = None, agent_id: str | None = None) -> Agent:
    base = existing.to_dict() if existing else {}
    base.update({k: v for k, v in body.items() if k in {
        "name", "description", "soul", "model", "approval", "reasoning_effort",
        "tools", "mcp_servers", "custom_tools", "skills", "memory",
    }})
    name = str(base.get("name") or "Agent").strip()[:80] or "Agent"
    aid = agent_id or str(body.get("id") or slugify(name))
    aid = slugify(aid)
    if not base.get("tools"):
        base["tools"] = "all"
    if not base.get("mcp_servers"):
        base["mcp_servers"] = "all"
    if not base.get("custom_tools"):
        base["custom_tools"] = "all"
    if not base.get("skills"):
        base["skills"] = "all"
    if base.get("approval") not in ("ask", "auto", "yolo", None):
        base["approval"] = None
    return Agent(
        id=aid,
        name=name,
        description=str(base.get("description") or ""),
        soul=str(base.get("soul") or ""),
        model=base.get("model") or None,
        approval=base.get("approval") or None,
        reasoning_effort=base.get("reasoning_effort") or None,
        tools=base.get("tools") or "all",
        mcp_servers=base.get("mcp_servers") or "all",
        custom_tools=base.get("custom_tools") or "all",
        skills=base.get("skills") or "all",
        memory=bool(base.get("memory", True)),
    )


@router.post("/agents", dependencies=[Depends(require_auth)])
async def create_agent(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    agent = _agent_from_body(body)
    if rt.agents.get(agent.id) is not None:
        raise _bad(f"an agent with id '{agent.id}' already exists")
    rt.agents.save(agent)
    rt.emit(None, "agents.updated", {}, persist=False)
    return {"agent": rt.agents.get(agent.id).to_dict()}  # type: ignore[union-attr]


@router.put("/agents/{aid}", dependencies=[Depends(require_auth)])
async def update_agent(request: Request, aid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    existing = rt.agents.get(aid)
    if existing is None:
        raise _bad("agent not found", 404)
    agent = _agent_from_body(body, existing=existing, agent_id=aid)
    rt.agents.save(agent)
    rt.emit(None, "agents.updated", {}, persist=False)
    return {"agent": rt.agents.get(aid).to_dict()}  # type: ignore[union-attr]


@router.delete("/agents/{aid}", dependencies=[Depends(require_auth)])
async def delete_agent(request: Request, aid: str) -> dict[str, Any]:
    rt = rt_of(request)
    if aid == "default":
        raise _bad("the default agent cannot be deleted")
    if not rt.agents.delete(aid):
        raise _bad("agent not found", 404)
    rt.emit(None, "agents.updated", {}, persist=False)
    return {"ok": True}


# ---------------------------------------------------------------------------
# tools (built-in + custom + MCP catalog), CLI bridge
# ---------------------------------------------------------------------------

@router.get("/tools", dependencies=[Depends(require_auth)])
async def list_tools(request: Request, task_id: str | None = None) -> dict[str, Any]:
    rt = rt_of(request)
    agent = None
    if task_id:
        task = rt.db.get_task(task_id)
        if task:
            agent = rt.agent_for(task)
    builtin = []
    for t in [*BUILTIN_TOOLS, *WORKFLOW_TOOLS]:
        fn = t["function"]
        builtin.append({
            "name": fn["name"], "description": fn["description"], "source": "builtin",
            "read_only": fn["name"] in READ_ONLY_TOOLS or fn["name"] == "vision_analyze",
            "safe": fn["name"] in SAFE_TOOLS,
            "input_schema": fn["parameters"],
        })
    custom = rt.custom_tools.list()
    mcp_servers = []
    for sid, cfg in rt.settings.mcp_servers.items():
        entry = rt.mcp.cached(sid) or {}
        mcp_servers.append({
            "id": sid, "config": cfg.model_dump(mode="json"),
            "status": {"ok": bool(entry.get("ok")), "error": entry.get("error"), "checked_at": entry.get("checked_at"), "tools": len(entry.get("tools") or [])},
            "tools": entry.get("tools") or [],
        })
    return {"builtin": builtin, "custom": custom, "mcp_servers": mcp_servers, "agent_id": agent.id if agent else None}


@router.get("/tools/custom/template", dependencies=[Depends(require_auth)])
async def custom_tool_template() -> dict[str, str]:
    return {"yaml": TEMPLATE_YAML}


@router.put("/tools/custom/{name}", dependencies=[Depends(require_auth)])
async def save_custom_tool(request: Request, name: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    yaml_text = body.get("yaml")
    if not isinstance(yaml_text, str) or not yaml_text.strip():
        raise _bad("yaml is required")
    try:
        tool = rt.custom_tools.save_yaml(yaml_text, name=name)
    except CustomToolError as exc:
        raise _bad(str(exc)) from exc
    rt.emit(None, "tools.updated", {}, persist=False)
    return {"tool": tool}


@router.delete("/tools/custom/{name}", dependencies=[Depends(require_auth)])
async def delete_custom_tool(request: Request, name: str) -> dict[str, Any]:
    rt = rt_of(request)
    if not rt.custom_tools.delete(name):
        raise _bad("custom tool not found", 404)
    rt.emit(None, "tools.updated", {}, persist=False)
    return {"ok": True}


@router.post("/tools/test", dependencies=[Depends(require_auth)])
async def test_tool(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """Try a custom/MCP tool from the Tools page (no approval gate — the user clicked)."""
    rt = rt_of(request)
    name = str(body.get("name") or "")
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    workdir = Path(body.get("workdir") or rt.paths.home)
    if not workdir.is_dir():
        workdir = rt.paths.home
    if name.startswith("mcp."):
        sid, _, tool_name = name[4:].partition(".")
        cfg = rt.settings.mcp_servers.get(sid)
        if cfg is None:
            raise _bad(f"unknown MCP server: {sid}", 404)
        return await rt.mcp.call(sid, cfg, tool_name, args)
    ct = rt.custom_tools.get(name)
    if ct is None:
        raise _bad(f"unknown custom tool: {name}", 404)
    return await run_custom_tool(ct, args, workdir=workdir)


@router.post("/tools/call", dependencies=[Depends(require_auth)])
async def bridge_tool_call(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """Bridge endpoint used by `salfa tool call` inside agent shells."""
    rt = rt_of(request)
    task_id = str(body.get("task_id") or os.environ.get("SALFA_TASK_ID") or "")
    task = rt.db.get_task(task_id) if task_id else None
    if task is None:
        raise _bad("unknown or missing task_id for tool call")
    tool = str(body.get("tool") or "")
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    if not tool:
        raise _bad("tool is required")
    return await rt.call_extra_tool(task, tool, args)


@router.get("/tools/catalog", dependencies=[Depends(require_auth)])
async def tools_catalog(request: Request, task_id: str | None = None) -> dict[str, Any]:
    rt = rt_of(request)
    agent = None
    if task_id:
        task = rt.db.get_task(task_id)
        if task:
            agent = rt.agent_for(task)
    catalog = await rt.tool_catalog(agent)
    return {"tools": catalog}


# ---------------------------------------------------------------------------
# skills
# ---------------------------------------------------------------------------

@router.get("/skills", dependencies=[Depends(require_auth)])
async def list_skills(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    skills = [s.to_dict() for s in rt.skills.list(rt.settings.skills.disabled)]
    return {"skills": skills, "builtin_dir": str(rt.skills.dir)}


@router.post("/skills/install", dependencies=[Depends(require_auth)])
async def install_skill(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    source_type = str(body.get("source_type") or "")
    value = str(body.get("value") or "")
    try:
        installed = await asyncio.to_thread(rt.skills.install, source_type, value)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    rt.emit(None, "skills.updated", {}, persist=False)
    return {"installed": installed}


@router.post("/skills", dependencies=[Depends(require_auth)])
async def create_skill(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        sk = rt.skills.create(str(body.get("name") or ""), str(body.get("description") or ""), str(body.get("body") or ""), category=body.get("category") or None, origin="user")
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    rt.emit(None, "skills.updated", {}, persist=False)
    return {"skill": sk.to_dict(include_body=True)}


@router.get("/skills/{name}", dependencies=[Depends(require_auth)])
async def get_skill(request: Request, name: str, file: str | None = None) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        data = rt.skills.view(name, file, disabled=rt.settings.skills.disabled)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc), 404) from exc
    sk = rt.skills.get(name, rt.settings.skills.disabled)
    out = {**data, "category": sk.category if sk else None, "path": str(sk.path) if sk else None}
    if not file:
        out["meta"] = sk.meta if sk else {}
    return out


@router.put("/skills/{name}", dependencies=[Depends(require_auth)])
async def update_skill(request: Request, name: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        rt.skills.update(name, description=body.get("description"), body=body.get("body"))
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    if "enabled" in body:
        disabled = [d for d in rt.settings.skills.disabled if d != name]
        if not body["enabled"]:
            disabled.append(name)
        rt.sm.patch({"skills": {"disabled": disabled}})
        rt.on_settings_changed()
    rt.emit(None, "skills.updated", {}, persist=False)
    fresh = rt.skills.get(name, rt.settings.skills.disabled)
    return {"skill": fresh.to_dict(include_body=True) if fresh else None}


@router.delete("/skills/{name}", dependencies=[Depends(require_auth)])
async def delete_skill(request: Request, name: str) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        rt.skills.delete(name)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    rt.emit(None, "skills.updated", {}, persist=False)
    return {"ok": True}


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------

def _memory_payload(rt) -> dict[str, Any]:
    return {
        "memory": rt.memory.read("memory"),
        "user": rt.memory.read("user"),
        "limits": {"memory": rt.memory.limit("memory"), "user": rt.memory.limit("user")},
        "entries": {"memory": rt.memory.entries("memory"), "user": rt.memory.entries("user")},
        "history": rt.memory.history(limit=40),
    }


@router.get("/memory", dependencies=[Depends(require_auth)])
async def get_memory(request: Request) -> dict[str, Any]:
    return _memory_payload(rt_of(request))


@router.put("/memory/{target}", dependencies=[Depends(require_auth)])
async def put_memory(request: Request, target: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    if target not in ("memory", "user"):
        raise _bad("target must be 'memory' or 'user'")
    try:
        rt.memory.write_raw(target, str(body.get("content") or ""), source="manual")
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    rt.emit(None, "memory.updated", {"targets": [target]}, persist=False)
    return _memory_payload(rt)


@router.post("/memory/history/{hid}/restore", dependencies=[Depends(require_auth)])
async def restore_memory(request: Request, hid: int) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        rt.memory.restore_history(hid)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    rt.emit(None, "memory.updated", {"targets": ["memory", "user"]}, persist=False)
    return _memory_payload(rt)


# ---------------------------------------------------------------------------
# learnings
# ---------------------------------------------------------------------------

@router.get("/learnings", dependencies=[Depends(require_auth)])
async def list_learnings(request: Request, status: str | None = None, limit: int = 100) -> dict[str, Any]:
    rt = rt_of(request)
    return {"learnings": rt.db.list_learnings(status=status or None, limit=limit)}


def _learning_or_404(rt, lid: int) -> dict[str, Any]:
    learning = rt.db.get_learning(lid)
    if learning is None:
        raise _bad("learning not found", 404)
    return learning


@router.post("/learnings/{lid}/accept", dependencies=[Depends(require_auth)])
async def accept_learning(request: Request, lid: int) -> dict[str, Any]:
    rt = rt_of(request)
    learning = _learning_or_404(rt, lid)
    if learning["status"] != "pending":
        raise _bad("learning is not pending")
    task = rt.db.get_task(learning["task_id"]) if learning.get("task_id") else None
    return apply_learning(rt, learning, task)


@router.post("/learnings/{lid}/dismiss", dependencies=[Depends(require_auth)])
async def dismiss_learning_route(request: Request, lid: int) -> dict[str, Any]:
    rt = rt_of(request)
    return dismiss_learning(rt, _learning_or_404(rt, lid))


@router.post("/learnings/{lid}/undo", dependencies=[Depends(require_auth)])
async def undo_learning_route(request: Request, lid: int) -> dict[str, Any]:
    rt = rt_of(request)
    result = undo_learning(rt, _learning_or_404(rt, lid))
    if not result.get("ok"):
        raise _bad(result.get("error") or "could not undo")
    return result


# ---------------------------------------------------------------------------
# MCP servers
# ---------------------------------------------------------------------------

def _mcp_map(rt) -> dict[str, Any]:
    return {k: v.model_dump(mode="json") for k, v in rt.settings.mcp_servers.items()}


@router.get("/mcp", dependencies=[Depends(require_auth)])
async def list_mcp(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    servers = []
    for sid, cfg in rt.settings.mcp_servers.items():
        entry = rt.mcp.cached(sid) or {}
        servers.append({
            "id": sid, "config": cfg.model_dump(mode="json"),
            "status": {"ok": bool(entry.get("ok")), "error": entry.get("error"), "checked_at": entry.get("checked_at"), "tools": entry.get("tools") or []},
        })
    return {"servers": servers}


@router.put("/mcp/{sid}", dependencies=[Depends(require_auth)])
async def save_mcp(request: Request, sid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    sid = slugify(sid, max_len=40)
    if not sid:
        raise _bad("invalid server id")
    servers = _mcp_map(rt)
    body = {k: v for k, v in body.items() if v is not None}
    servers.setdefault(sid, {})
    servers[sid].update(body)
    servers[sid].setdefault("name", sid)
    try:
        rt.sm.patch({"mcp_servers": servers})
    except Exception as exc:  # noqa: BLE001
        raise _bad(f"invalid server settings: {exc}") from exc
    rt.on_settings_changed()
    rt.emit(None, "mcp.updated", {"server_id": sid}, persist=False)
    return {"ok": True, "id": sid}


@router.delete("/mcp/{sid}", dependencies=[Depends(require_auth)])
async def delete_mcp(request: Request, sid: str) -> dict[str, Any]:
    rt = rt_of(request)
    servers = _mcp_map(rt)
    if sid not in servers:
        raise _bad("MCP server not found", 404)
    servers.pop(sid)
    rt.sm.patch({"mcp_servers": servers})
    rt.on_settings_changed()
    rt.mcp.invalidate(sid)
    return {"ok": True}


@router.post("/mcp/{sid}/test", dependencies=[Depends(require_auth)])
async def test_mcp(request: Request, sid: str) -> dict[str, Any]:
    rt = rt_of(request)
    cfg = rt.settings.mcp_servers.get(sid)
    if cfg is None:
        raise _bad("MCP server not found", 404)
    return await rt.mcp.test(sid, cfg)


# ---------------------------------------------------------------------------
# tasks
# ---------------------------------------------------------------------------

@router.get("/tasks", dependencies=[Depends(require_auth)])
async def list_tasks(request: Request) -> dict[str, Any]:
    rt = rt_of(request)
    return {"tasks": rt.db.list_tasks()}


@router.post("/tasks", dependencies=[Depends(require_auth)])
async def create_task(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        kind = str(body.get("kind") or "task")
        if kind not in ("task", "quick"):
            raise _bad("kind must be 'task' or 'quick'")
        task = rt.create_task(
            agent_id=body.get("agent_id"),
            workdir=str(body.get("workdir") or ""),
            provider_id=body.get("provider_id") or None,
            model=body.get("model") or None,
            reasoning_effort=body.get("reasoning_effort") if "reasoning_effort" in body else None,
            approval_mode=body.get("approval_mode") or None,
            title=body.get("title") or None,
            send_mode=body.get("send_mode") or None,
            kind=kind,
            subagents_enabled=bool(body.get("subagents_enabled", True)),
            workflow_enabled=bool(body.get("workflow_enabled", False)),
            skills_enabled=body.get("skills_enabled") if "skills_enabled" in body else None,
            extra_dirs=body.get("extra_dirs") if isinstance(body.get("extra_dirs"), list) else None,
            defer_baseline=True,
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    if task.get("workdir"):
        rt.touch_recent_dir(task["workdir"])
    return {"task": public_task(task)}


@router.get("/tasks/{tid}", dependencies=[Depends(require_auth)])
async def get_task(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    detail = rt.task_detail(tid)
    if detail is None:
        raise _bad("task not found", 404)
    detail["task"] = public_task(detail["task"])
    return detail


@router.get("/tasks/{tid}/processes", dependencies=[Depends(require_auth)])
async def list_processes(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    if rt.db.get_task(tid) is None:
        raise _bad("task not found", 404)
    return {"processes": rt.processes.list_task(tid)}


@router.post("/tasks/{tid}/processes/{process_id}/kill", dependencies=[Depends(require_auth)])
async def kill_process(request: Request, tid: str, process_id: str) -> dict[str, Any]:
    rt = rt_of(request)
    if rt.db.get_task(tid) is None:
        raise _bad("task not found", 404)
    res = await rt.processes.kill(process_id, task_id=tid)
    if not res.get("ok"):
        raise _bad(str(res.get("error") or "could not stop process"), 404)
    return {"process": res.get("process")}


@router.patch("/tasks/{tid}", dependencies=[Depends(require_auth)])
async def patch_task(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        task = rt.update_task(
            tid,
            **{k: body[k] for k in ("title", "approval_mode", "send_mode", "reasoning_effort", "lifecycle", "extra_dirs", "workflow_enabled", "skills_enabled") if k in body},
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"task": public_task(task)}


@router.get("/tasks/{tid}/branches", dependencies=[Depends(require_auth)])
async def task_branches(request: Request, tid: str, refresh: bool = False) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    return await asyncio.to_thread(rt.task_branches, task, refresh=refresh)


@router.post("/tasks/{tid}/prs", dependencies=[Depends(require_auth)])
async def add_task_pr(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        task = rt.add_pr(
            tid,
            root=str(body.get("root") or ""),
            url=str(body.get("url") or ""),
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"task": public_task(task)}


@router.delete("/tasks/{tid}/prs/{pr_id}", dependencies=[Depends(require_auth)])
async def delete_task_pr(request: Request, tid: str, pr_id: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        task = rt.remove_pr(tid, pr_id)
    except ValueError as exc:
        raise _bad(str(exc), 404 if "not found" in str(exc) else 400) from exc
    return {"ok": True, "task": public_task(task)}


@router.post("/tasks/{tid}/notes", dependencies=[Depends(require_auth)])
async def add_task_note(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        task = rt.add_note(tid, text=str(body.get("text") or ""))
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"task": public_task(task)}


@router.patch("/tasks/{tid}/notes/{note_id}", dependencies=[Depends(require_auth)])
async def update_task_note(request: Request, tid: str, note_id: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        task = rt.update_note(tid, note_id, text=str(body.get("text") or ""))
    except ValueError as exc:
        raise _bad(str(exc), 404 if "not found" in str(exc) else 400) from exc
    return {"task": public_task(task)}


@router.delete("/tasks/{tid}/notes/{note_id}", dependencies=[Depends(require_auth)])
async def delete_task_note(request: Request, tid: str, note_id: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        task = rt.delete_note(tid, note_id)
    except ValueError as exc:
        raise _bad(str(exc), 404 if "not found" in str(exc) else 400) from exc
    return {"ok": True, "task": public_task(task)}


@router.get("/stats", dependencies=[Depends(require_auth)])
async def statistics(request: Request, days: int = Query(30)) -> dict[str, Any]:
    if days not in (0, 7, 30, 90, 365):
        raise _bad("days must be one of 7, 30, 90, 365, or 0 (all time)")
    rt = rt_of(request)
    return await asyncio.to_thread(rt.db.stats, days)


@router.post("/tasks/{tid}/model", dependencies=[Depends(require_auth)])
async def switch_model(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        task = rt.switch_model(tid, str(body.get("provider_id") or ""), str(body.get("model") or ""), body.get("reasoning_effort", "__keep__"))
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"task": public_task(task)}


@router.delete("/tasks/{tid}", dependencies=[Depends(require_auth)])
async def delete_task(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    await rt.delete_task(tid)
    return {"ok": True}


@router.get("/tasks/{tid}/messages", dependencies=[Depends(require_auth)])
async def list_messages(request: Request, tid: str, after_seq: int = 0) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    session = rt.sessions.get(tid)
    return {"messages": rt.db.list_messages(tid, after_seq=after_seq), "stream": session.live if session else None}


@router.post("/tasks/{tid}/messages", dependencies=[Depends(require_auth)])
async def send_message(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    raw_ids = body.get("attachment_ids")
    try:
        result = await rt.send_message(
            tid,
            str(body.get("text") or ""),
            body.get("mode") or None,
            attachment_ids=raw_ids if isinstance(raw_ids, list) else None,
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return result


@router.post("/tasks/{tid}/attachments", dependencies=[Depends(require_auth)])
async def upload_attachment(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        attachment = await asyncio.to_thread(rt.save_attachment_upload, tid, body)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"attachment": attachment}


@router.delete("/tasks/{tid}/attachments/{aid}", dependencies=[Depends(require_auth)])
async def delete_attachment(request: Request, tid: str, aid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    try:
        await asyncio.to_thread(rt.delete_attachment, tid, aid)
    except ValueError as exc:
        raise _bad(str(exc), 404) from exc
    return {"ok": True}


@router.get("/attachments/{aid}", dependencies=[Depends(require_auth)])
async def get_attachment(request: Request, aid: str, download: bool = False) -> FileResponse:
    rt = rt_of(request)
    found = rt.attachment_path(aid)
    if found is None:
        raise _bad("attachment not found", 404)
    row, path = found
    mime = str(row.get("mime") or "application/octet-stream").split(";")[0].strip().lower()
    inline = (not download) and mime in SAFE_INLINE_MIMES
    return FileResponse(
        path,
        media_type=mime,
        filename=str(row.get("name") or "attachment"),
        content_disposition_type="inline" if inline else "attachment",
        headers={
            "Cache-Control": "private, max-age=3600",
            # Never let an uploaded HTML/SVG/JS file run as a same-origin document.
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.post("/tasks/{tid}/stop", dependencies=[Depends(require_auth)])
async def stop_task(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    return await rt.stop_task(tid)


@router.post("/tasks/{tid}/resume", dependencies=[Depends(require_auth)])
async def resume_task(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        return await rt.resume_task(tid)
    except ValueError as exc:
        raise _bad(str(exc)) from exc


@router.post("/tasks/{tid}/compact", dependencies=[Depends(require_auth)])
async def compact_now(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    session = rt.sessions.get(tid)
    if session and session.is_running():
        raise _bad("stop the task before compacting manually")
    return await compact_task(rt, task, manual=True)


@router.post("/tasks/{tid}/learn", dependencies=[Depends(require_auth)])
async def learn_now(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        return await rt.learn_now(tid)
    except ValueError as exc:
        raise _bad(str(exc)) from exc


@router.post("/tasks/{tid}/reload-context", dependencies=[Depends(require_auth)])
async def reload_context(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    task = rt.build_epoch(tid, bump=True)
    return {"task": public_task(task), "ok": True}


@router.delete("/tasks/{tid}/queue/{seq}", dependencies=[Depends(require_auth)])
async def delete_queue_item(request: Request, tid: str, seq: int) -> dict[str, Any]:
    rt = rt_of(request)
    return rt.delete_queued(tid, seq)


@router.post("/tasks/{tid}/queue/{seq}/promote", dependencies=[Depends(require_auth)])
async def promote_queue_item(request: Request, tid: str, seq: int) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        return await rt.promote_queued(tid, seq)
    except ValueError as exc:
        raise _bad(str(exc)) from exc


# ---------------------------------------------------------------------------
# debug (captured model requests/responses — Debug tab)
# ---------------------------------------------------------------------------


@router.get("/tasks/{tid}/debug", dependencies=[Depends(require_auth)])
async def list_debug(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    return {"enabled": bool(rt.settings.debug.enabled), "entries": rt.db.list_debug_entries(tid)}


@router.get("/tasks/{tid}/debug/{entry_id}", dependencies=[Depends(require_auth)])
async def get_debug(request: Request, tid: str, entry_id: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    entry = rt.db.get_debug_entry(tid, entry_id)
    if entry is None:
        raise _bad("debug entry not found", 404)
    return {"entry": entry}


@router.delete("/tasks/{tid}/debug", dependencies=[Depends(require_auth)])
async def clear_debug(request: Request, tid: str) -> dict[str, Any]:
    rt = rt_of(request)
    _task_or_404(rt, tid)
    cleared = rt.db.clear_debug_entries(tid)
    rt.emit(tid, "debug.cleared", {"task_id": tid}, persist=False)
    return {"ok": True, "cleared": cleared}


# ---------------------------------------------------------------------------
# approvals + questions
# ---------------------------------------------------------------------------

@router.post("/approvals/{aid}", dependencies=[Depends(require_auth)])
async def resolve_approval(request: Request, aid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        return rt.resolve_approval(aid, str(body.get("decision") or ""), body.get("reason"), bool(body.get("remember")))
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc


@router.post("/questions/{qid}", dependencies=[Depends(require_auth)])
async def resolve_question(request: Request, qid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    try:
        return rt.resolve_question(qid, str(body.get("answer") or ""))
    except ValueError as exc:
        raise _bad(str(exc), 409) from exc


# ---------------------------------------------------------------------------
# changes (task) + hunk review
# ---------------------------------------------------------------------------

@router.get("/tasks/{tid}/changes", dependencies=[Depends(require_auth)])
async def task_changes(request: Request, tid: str, refresh: bool = False) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    if (task.get("baseline") or {}).get("kind") == "pending":
        # Baseline snapshot still building in the background; the GUI refreshes on files.changed.
        return {
            "task_id": tid,
            "files": [],
            "summary": {"files": 0, "adds": 0, "dels": 0},
            "baseline_kind": "pending",
            "baseline_pending": True,
        }
    try:
        # include_content: the Changes tab renders the full file with hunks inline
        return await asyncio.to_thread(
            rt.tracker.changes, task, include_content=True, use_cache=True, refresh=refresh,
        )
    except Exception as exc:  # noqa: BLE001
        raise _bad(f"could not compute changes: {exc}") from exc


@router.post("/tasks/{tid}/changes/hunk", dependencies=[Depends(require_auth)])
async def change_hunk_action(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    path = str(body.get("path") or "")
    hunk_hash = str(body.get("hunk_hash") or body.get("hash") or "")
    action = str(body.get("action") or "")
    if not path or not hunk_hash or action not in ("accept", "reject"):
        raise _bad("path, hunk_hash and action (accept|reject) are required")
    try:
        if action == "accept":
            result = await asyncio.to_thread(rt.tracker.accept, task, path, [hunk_hash])
        else:
            result = await asyncio.to_thread(rt.tracker.reject, task, path, [hunk_hash])
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    await asyncio.to_thread(rt.emit_files_changed, tid)
    return {"result": result, "changes": await asyncio.to_thread(rt.tracker.changes, task, include_content=True, use_cache=True)}


@router.post("/tasks/{tid}/changes/file", dependencies=[Depends(require_auth)])
async def change_file_action(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    path = str(body.get("path") or "")
    action = str(body.get("action") or "")
    if not path or action not in ("accept", "reject"):
        raise _bad("path and action (accept|reject) are required")
    try:
        if action == "accept":
            result = await asyncio.to_thread(rt.tracker.accept_file, task, path)
        else:
            result = await asyncio.to_thread(rt.tracker.reject_file, task, path)
    except Exception as exc:  # noqa: BLE001
        raise _bad(str(exc)) from exc
    await asyncio.to_thread(rt.emit_files_changed, tid)
    return {"result": result, "changes": await asyncio.to_thread(rt.tracker.changes, task, include_content=True, use_cache=True)}


# ---------------------------------------------------------------------------
# workdir files (Files tab)
# ---------------------------------------------------------------------------

@router.get("/tasks/{tid}/files", dependencies=[Depends(require_auth)])
async def task_files(request: Request, tid: str, path: str = "", root: str = "") -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    try:
        return await asyncio.to_thread(rt.list_dir, task, path, root=root)
    except ValueError as exc:
        raise _bad(str(exc)) from exc


@router.get("/tasks/{tid}/file", dependencies=[Depends(require_auth)])
async def task_file(request: Request, tid: str, path: str, root: str = "") -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    try:
        return await asyncio.to_thread(rt.read_workfile, task, path, root=root)
    except ValueError as exc:
        raise _bad(str(exc)) from exc


@router.get("/tasks/{tid}/file-raw", dependencies=[Depends(require_auth)])
async def task_file_raw(request: Request, tid: str, path: str, root: str = "") -> FileResponse:
    """Serve a workspace file as raw bytes (Files-tab image previews and binary downloads)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    try:
        target = await asyncio.to_thread(rt.workfile_path, task, path, root=root)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise _bad(f"could not read file: {exc}") from exc
    if size > 64 * 1024 * 1024:
        raise _bad("file is larger than the 64 MB raw preview limit")
    guessed = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    inline = guessed in SAFE_INLINE_MIMES
    return FileResponse(
        target,
        media_type=guessed if inline else "application/octet-stream",
        filename=target.name,
        content_disposition_type="inline" if inline else "attachment",
        headers={
            "Cache-Control": "no-store",
            # Active file types (HTML/SVG/JS) stay opaque downloads, never same-origin documents.
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.post("/tasks/{tid}/file/rename", dependencies=[Depends(require_auth)])
async def task_file_rename(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    """Rename a workspace file in place (Files tab context menu)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    path = str(body.get("path") or "")
    name = str(body.get("name") or "")
    root = str(body.get("root") or "")
    if not path or not name.strip():
        raise _bad("path and name are required")
    try:
        return await asyncio.to_thread(rt.file_rename, task, path, name, root)
    except (ValueError, OSError) as exc:
        raise _bad(str(exc)) from exc


@router.post("/tasks/{tid}/file/duplicate", dependencies=[Depends(require_auth)])
async def task_file_duplicate(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    """Duplicate a workspace file next to itself (Files tab context menu)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    path = str(body.get("path") or "")
    root = str(body.get("root") or "")
    if not path:
        raise _bad("path is required")
    try:
        return await asyncio.to_thread(rt.file_duplicate, task, path, root)
    except (ValueError, OSError) as exc:
        raise _bad(str(exc)) from exc


@router.delete("/tasks/{tid}/file", dependencies=[Depends(require_auth)])
async def task_file_delete(request: Request, tid: str, path: str, root: str = "") -> dict[str, Any]:
    """Delete a workspace file (Files tab context menu)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    if not path:
        raise _bad("path is required")
    try:
        return await asyncio.to_thread(rt.delete_workfile, task, path, root)
    except (ValueError, OSError) as exc:
        raise _bad(str(exc)) from exc


@router.put("/tasks/{tid}/file", dependencies=[Depends(require_auth)])
async def task_file_write(request: Request, tid: str, body: dict = Body(...)) -> dict[str, Any]:
    """Save the Files-tab editor buffer back to disk (inside one of the task's workspace folders)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    path = str(body.get("path") or "")
    content = body.get("content")
    root = str(body.get("root") or "")
    if not path or not isinstance(content, str):
        raise _bad("path and content (string) are required")
    try:
        res = await asyncio.to_thread(rt.write_workfile, task, path, content, root)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"ok": True, **res}


@router.get("/tasks/{tid}/search", dependencies=[Depends(require_auth)])
async def task_search(
    request: Request, tid: str, q: str = "", case_sensitive: bool = False, regex: bool = False, whole_word: bool = False, limit: int = 200,
) -> dict[str, Any]:
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    try:
        return await asyncio.to_thread(
            rt.search_text, task, q, case_sensitive=case_sensitive, regex=regex, whole_word=whole_word,
            max_results=max(1, min(int(limit or 200), 500)),
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc


@router.get("/tasks/{tid}/file-index", dependencies=[Depends(require_auth)])
async def task_file_index(request: Request, tid: str) -> dict[str, Any]:
    """Every file path in the workspace (for the Ctrl+Shift+P quick-open palette and @mentions)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    return await asyncio.to_thread(rt.list_files, task)


@router.get("/tasks/{tid}/symbols", dependencies=[Depends(require_auth)])
async def task_symbols(request: Request, tid: str, q: str = "", file: str = "", limit: int = 60) -> dict[str, Any]:
    """Function/class/type index for @file#symbol mentions (optionally scoped to one file)."""
    rt = rt_of(request)
    task = _task_or_404(rt, tid)
    try:
        return await asyncio.to_thread(rt.symbols, task, q=q, file=file, limit=max(1, min(int(limit or 60), 200)))
    except ValueError as exc:
        raise _bad(str(exc)) from exc


# ---------------------------------------------------------------------------
# review tab (SourceTree-style)
# ---------------------------------------------------------------------------

@router.get("/review/status", dependencies=[Depends(require_auth)])
async def review_status(request: Request, path: str, refresh: bool = False) -> dict[str, Any]:
    rt = rt_of(request)
    data = await asyncio.to_thread(rt.review_status, path, refresh=refresh)
    if data.get("is_git"):
        rt.touch_recent_dir(data["repo_root"])
    return data


@router.get("/review/diff", dependencies=[Depends(require_auth)])
async def review_diff(
    request: Request, path: str, mode: str = "working", base: str | None = None,
    head: str | None = None, ref: str | None = None, refresh: bool = False,
) -> dict[str, Any]:
    rt = rt_of(request)
    return await asyncio.to_thread(rt.review_diff, path, mode, base=base, head=head, ref=ref, refresh=refresh)


# ---------------------------------------------------------------------------
# filesystem browse (working directory / repo pickers)
# ---------------------------------------------------------------------------

@router.get("/fs/browse", dependencies=[Depends(require_auth)])
async def fs_browse(request: Request, path: str | None = None) -> dict[str, Any]:
    target = Path(path).expanduser() if path else Path.home()
    try:
        target = target.resolve()
    except OSError:
        raise _bad("invalid path") from None
    if not target.is_dir():
        raise _bad(f"not a directory: {target}")
    dirs = []
    try:
        for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if child.name.startswith(".") and child.name not in (".config",):
                continue
            try:
                if not child.is_dir() or child.is_symlink():
                    continue
            except OSError:
                continue
            dirs.append({
                "name": child.name,
                "path": str(child),
                "is_git": (child / ".git").exists(),
                "is_salfa_home": (child / "config.yaml").exists() and (child / "state.db").exists(),
            })
    except PermissionError:
        pass
    return {
        "path": str(target),
        "name": target.name or str(target),
        "parent": str(target.parent) if target.parent != target else None,
        "dirs": dirs[:500],
        "is_git": (target / ".git").exists(),
    }


@router.get("/fs/recent", dependencies=[Depends(require_auth)])
async def fs_recent(request: Request) -> dict[str, Any]:
    return {"recent": rt_of(request).recent_dirs()}


@router.post("/fs/mkdir", dependencies=[Depends(require_auth)])
async def fs_mkdir(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """Create a new folder inside an existing directory (used by the workspace folder browser)."""
    parent_raw = str(body.get("parent") or "").strip()
    name = str(body.get("name") or "").strip()
    if not name:
        raise _bad("folder name is required")
    if name in (".", "..") or any(ch in name for ch in ("/", "\\", "\x00")):
        raise _bad("folder name cannot contain path separators")
    parent = Path(parent_raw).expanduser() if parent_raw else Path.home()
    try:
        parent = parent.resolve()
    except OSError:
        raise _bad("invalid parent path") from None
    if not parent.is_dir():
        raise _bad(f"not a directory: {parent}")
    target = parent / name
    if target.exists():
        raise _bad(f"a file or folder named '{name}' already exists")
    try:
        target.mkdir()
    except OSError as exc:
        raise _bad(f"could not create folder: {exc}") from exc
    return {"path": str(target), "name": target.name, "parent": str(parent)}


# ---------------------------------------------------------------------------
# GitHub Copilot sign-in (OAuth device flow)
# ---------------------------------------------------------------------------

def _providers_dump(rt) -> dict[str, Any]:
    return {pid: p.model_dump(mode="json") for pid, p in rt.sm.settings.providers.items()}


@router.post("/providers/copilot/device", dependencies=[Depends(require_auth)])
async def copilot_device(request: Request) -> dict[str, Any]:
    """Start the GitHub device flow — returns the code + URL the user opens on github.com/login/device."""
    try:
        return await _copilot().start_device_flow()
    except ProviderError as exc:
        raise _bad(exc.message) from exc


@router.post("/providers/copilot/poll", dependencies=[Depends(require_auth)])
async def copilot_poll(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """Poll the device flow. On success the GitHub token is verified, stored in .env and wired to the provider."""
    rt = rt_of(request)
    device_code = str(body.get("device_code") or "").strip()
    pid = str(body.get("provider_id") or "").strip()
    if not device_code:
        raise _bad("device_code is required")
    try:
        res = await _copilot().poll_device_flow(device_code)
    except ProviderError as exc:
        raise _bad(exc.message) from exc
    if res.get("status") != "ok":
        return res
    token = str(res["access_token"])
    mod = _copilot()
    try:
        await mod.fetch_copilot_token(token, force=True)
    except ProviderError as exc:
        raise _bad(exc.message) from exc
    login = ""
    try:
        user = await mod.copilot_user(token)
        login = user.get("login") or ""
    except ProviderError:
        pass
    if pid:
        if rt.sm.settings.providers.get(pid) is None:
            raise _bad(f"unknown provider: {pid}", 404)
        env_var = f"SALFA_{_env_slug(pid)}_API_KEY"
        rt.sm._store_secret(env_var, token)
        providers = _providers_dump(rt)
        prov = providers[pid]
        prov["api_key"] = env_ref(env_var)
        prov["type"] = "copilot"
        if not prov.get("base_url"):
            prov["base_url"] = mod.DEFAULT_BASE
        prov["enabled"] = True
        rt.sm.patch({"providers": providers})
        rt.on_settings_changed()
        rt.emit(None, "settings.updated", {}, persist=False)
    return {"status": "ok", "user": login, "provider_id": pid, "connected": bool(pid)}


@router.get("/providers/copilot/status", dependencies=[Depends(require_auth)])
async def copilot_status(request: Request, provider_id: str = Query("")) -> dict[str, Any]:
    """Is this Copilot provider signed in and able to obtain a Copilot API token?"""
    rt = rt_of(request)
    cfg = rt.sm.get_provider_config(provider_id) if provider_id else None
    if cfg is None or cfg.type != "copilot":
        return {"connected": False, "error": "not a GitHub Copilot provider"}
    if not cfg.api_key:
        return {"connected": False, "error": ""}
    mod = _copilot()
    try:
        tok = await mod.fetch_copilot_token(cfg.api_key)
        login = ""
        try:
            login = (await mod.copilot_user(cfg.api_key)).get("login") or ""
        except ProviderError:
            pass
        return {"connected": True, "user": login, "base_url": tok.get("base_url") or mod.DEFAULT_BASE}
    except ProviderError as exc:
        return {"connected": False, "error": exc.message}


@router.post("/providers/copilot/disconnect", dependencies=[Depends(require_auth)])
async def copilot_disconnect(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """Forget the GitHub sign-in of a Copilot provider."""
    rt = rt_of(request)
    pid = str(body.get("provider_id") or "").strip()
    if rt.sm.settings.providers.get(pid) is None:
        raise _bad(f"unknown provider: {pid}", 404)
    providers = _providers_dump(rt)
    providers[pid]["api_key"] = "__clear__"
    rt.sm.patch({"providers": providers})
    rt.on_settings_changed()
    _copilot().clear_token_cache()
    rt.emit(None, "settings.updated", {}, persist=False)
    return {"ok": True, "connected": False}


# ---------------------------------------------------------------------------
# skill-creator assistant
# ---------------------------------------------------------------------------

@router.post("/skills/assist", dependencies=[Depends(require_auth)])
async def skills_assist(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """One turn of the skill-creator chat. Returns the reply plus an extracted draft when present."""
    rt = rt_of(request)
    messages = body.get("messages") if isinstance(body.get("messages"), list) else []
    task_id = body.get("task_id") or None
    try:
        return await skill_assist(rt, messages, task_id=str(task_id) if task_id else None)
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    except ProviderError as exc:
        raise _bad(exc.message) from exc
