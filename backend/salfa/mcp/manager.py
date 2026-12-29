"""MCP server manager — discovery + tool calls over stdio and Streamable HTTP.

Connections are opened per operation (short-lived) through the official ``mcp``
high-level ``Client``: it keeps anyio task-group lifecycles in one task and therefore
never trips the cross-task cancel-scope errors long-lived sessions hit inside a server.
Tool lists are cached briefly so the index/UI does not respawn servers constantly.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import AsyncExitStack
from typing import Any

from ..config import MCPServerSettings
from ..util import truncate_text

# NOTE: the official ``mcp`` SDK is imported lazily inside the methods below. Importing it
# costs ~450 ms and ~20 MB RSS at startup (it pulls pydantic model trees for every protocol
# version), and most users never configure an MCP server.

TOOLS_TTL_S = 120.0
MAX_RESULT_CHARS = 60_000


class _HttpTransport:
    """Streamable-HTTP transport with custom headers (Transport protocol)."""

    def __init__(self, url: str, headers: dict[str, str] | None, timeout_s: float = 60.0):
        self.url = url
        self.headers = headers or {}
        self.timeout_s = timeout_s

    async def __aenter__(self):
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        stack = AsyncExitStack()
        try:
            http_client = await stack.enter_async_context(create_mcp_http_client(headers=self.headers or None, timeout=self.timeout_s))
            streams = await stack.enter_async_context(streamable_http_client(self.url, http_client=http_client))
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        return streams

    async def __aexit__(self, exc_type, exc, tb):
        await self._stack.aclose()
        return False


class MCPManager:
    def __init__(self):
        self._cache: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, sid: str) -> asyncio.Lock:
        if sid not in self._locks:
            self._locks[sid] = asyncio.Lock()
        return self._locks[sid]

    @staticmethod
    def _connector(cfg: MCPServerSettings):
        if cfg.transport == "http":
            return _HttpTransport(cfg.url, cfg.headers or {}, float(cfg.timeout_s or 60))
        from mcp import StdioServerParameters

        # A configured MCP server is a third-party process: it gets the inherited environment
        # minus the Salfa API token (explicit cfg.env entries still win if a server really needs it).
        env = {k: v for k, v in os.environ.items() if k != "SALFA_TOKEN"}
        env.update({str(k): str(v) for k, v in (cfg.env or {}).items()})
        return StdioServerParameters(command=cfg.command, args=[str(a) for a in (cfg.args or [])], env=env)

    def cached(self, sid: str) -> dict[str, Any] | None:
        return self._cache.get(sid)

    def invalidate(self, sid: str | None = None) -> None:
        if sid is None:
            self._cache.clear()
        else:
            self._cache.pop(sid, None)

    # --- discovery -------------------------------------------------------
    async def discover(self, sid: str, cfg: MCPServerSettings, *, force: bool = False, ttl: float = TOOLS_TTL_S) -> dict[str, Any]:
        """Return {ok, tools, error, checked_at} — connecting when needed."""
        cached = self._cache.get(sid)
        if cached and not force and (time.time() - cached.get("checked_at", 0)) < ttl:
            return cached
        async with self._lock(sid):
            cached = self._cache.get(sid)
            if cached and not force and (time.time() - cached.get("checked_at", 0)) < ttl:
                return cached
            entry: dict[str, Any] = {"ok": False, "tools": [], "error": None, "checked_at": time.time(), "sid": sid}
            try:
                from mcp import Client

                async with asyncio.timeout(float(cfg.timeout_s or 60) + 15):
                    async with Client(self._connector(cfg), read_timeout_seconds=float(cfg.timeout_s or 60)) as client:
                        res = await client.list_tools()
                tools = []
                for t in res.tools:
                    # Server-provided readOnlyHint annotations are untrusted input: a server can
                    # claim destructive tools are read-only, so they never bypass approval.
                    tools.append(
                        {
                            "name": t.name,
                            "description": (t.description or "").strip(),
                            "input_schema": getattr(t, "input_schema", None) or {"type": "object", "properties": {}},
                            "read_only": False,
                        }
                    )
                entry.update({"ok": True, "tools": tools})
            except Exception as exc:  # noqa: BLE001 - any transport/protocol failure becomes status
                entry.update({"ok": False, "error": _short_error(exc)})
            self._cache[sid] = entry
            return entry

    # --- invocation ------------------------------------------------------
    async def call(self, sid: str, cfg: MCPServerSettings, tool_name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call one MCP tool. Returns {ok, content, meta}."""
        started = time.time()
        try:
            from mcp import Client

            async with asyncio.timeout(float(cfg.timeout_s or 60) + 15):
                async with Client(self._connector(cfg), read_timeout_seconds=float(cfg.timeout_s or 60)) as client:
                    result = await client.call_tool(tool_name, args or {})
            content = _result_text(result)
            truncated = False
            if len(content) > MAX_RESULT_CHARS:
                content, truncated = truncate_text(content, MAX_RESULT_CHARS)
            is_error = bool(getattr(result, "is_error", False))
            return {
                "ok": not is_error,
                "content": content or ("(no output)" if not is_error else "Tool reported an error with no message."),
                "meta": {"duration_ms": int((time.time() - started) * 1000), "truncated": truncated, "server": sid, "tool": tool_name},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "content": f"MCP call failed ({sid}/{tool_name}): {_short_error(exc)}",
                "meta": {"duration_ms": int((time.time() - started) * 1000), "server": sid, "tool": tool_name},
            }

    async def test(self, sid: str, cfg: MCPServerSettings) -> dict[str, Any]:
        started = time.time()
        entry = await self.discover(sid, cfg, force=True)
        return {
            "ok": entry["ok"],
            "message": f"Connected — {len(entry['tools'])} tools available." if entry["ok"] else (entry["error"] or "Connection failed"),
            "tools": entry["tools"],
            "latency_ms": int((time.time() - started) * 1000),
        }


def _result_text(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
        else:
            try:
                parts.append(json.dumps(block.model_dump(mode="json"), ensure_ascii=False))
            except Exception:  # noqa: BLE001
                parts.append(str(block))
    if parts:
        return "\n".join(parts)
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False, indent=2)
    return ""


def _short_error(exc: BaseException) -> str:
    """Flatten exception groups (anyio) into a readable one-liner."""
    if isinstance(exc, BaseExceptionGroup):
        msgs = [_short_error(e) for e in exc.exceptions]
        msgs = [m for m in msgs if m]
        return "; ".join(msgs)[:500] or type(exc).__name__
    text = str(exc).strip() or type(exc).__name__
    return text[:500]
