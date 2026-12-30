"""Anthropic Messages API client (native wire format, SSE streaming, cache markers)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from ..tls import httpx_verify, with_ssl_hint
from .base import (
    ChatRequest,
    ProviderConfig,
    ProviderError,
    capture_request,
    capture_response,
    classify_http_error,
    collect_completion,
    empty_usage,
)


def _parse_args(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except ValueError:
        return {}


def to_anthropic_messages(req: ChatRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in req.messages:
        role = m.get("role")
        if role == "user":
            content = m.get("content")
            if isinstance(content, list):
                blocks: list[dict[str, Any]] = []
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text":
                        blocks.append({"type": "text", "text": str(part.get("text") or "")})
                    elif part.get("type") == "image_url":
                        iu = part.get("image_url")
                        url = iu.get("url") if isinstance(iu, dict) else iu
                        if not isinstance(url, str) or not url:
                            continue
                        if url.startswith("data:"):
                            header, _, data = url.partition(",")
                            mime = header[5:].split(";", 1)[0] or "image/png"
                            if data:
                                blocks.append({
                                    "type": "image",
                                    "source": {"type": "base64", "media_type": mime, "data": data},
                                })
                        elif url.startswith(("http://", "https://")):
                            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
                push("user", blocks or [{"type": "text", "text": "(empty message)"}])
            else:
                push("user", [{"type": "text", "text": content or "(empty message)"}])
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls") or []:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id") or "call_0",
                        "name": tc.get("name") or "",
                        "input": _parse_args(tc.get("arguments")),
                    }
                )
            push("assistant", blocks)
        elif role == "tool":
            push(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id") or "",
                        "content": m.get("content") or "",
                    }
                ],
            )
    # Mark the last content block for prompt caching (Anthropic caches the prefix).
    if out and out[-1]["content"]:
        out[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    return out


def build_body(model: dict[str, Any], req: ChatRequest) -> dict[str, Any]:
    system_blocks = []
    if req.system:
        system_blocks.append({"type": "text", "text": req.system, "cache_control": {"type": "ephemeral"}})
    tools = []
    for t in req.tools:
        fn = t.get("function") or {}
        tools.append(
            {
                "name": fn.get("name") or t.get("name"),
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    if tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    body: dict[str, Any] = {
        "model": model["id"],
        "max_tokens": int(req.max_tokens or min(int(model.get("max_tokens") or 8192), 32000)),
        "messages": to_anthropic_messages(req),
        "stream": True,
    }
    if system_blocks:
        body["system"] = system_blocks
    if tools:
        body["tools"] = tools
    if req.temperature is not None:
        body["temperature"] = float(req.temperature)
    return body


class AnthropicClient:
    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport

    def _url(self) -> str:
        base = (self.cfg.base_url or "https://api.anthropic.com").rstrip("/")
        if base.endswith("/v1/messages"):
            return base
        if base.endswith("/v1"):
            return f"{base}/messages"
        return f"{base}/v1/messages"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if self.cfg.api_key:
            headers["x-api-key"] = self.cfg.api_key
        headers.update(self.cfg.extra_headers or {})
        return headers

    async def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        body = build_body(model, req)
        capture_request(capture, url=self._url(), headers=self._headers(), body=body)
        raw_events: list[Any] = []
        http_status: int | None = None
        timeout = httpx.Timeout(connect=20.0, read=float(self.cfg.timeout_s or 600), write=60.0, pool=20.0)
        blocks: dict[int, dict[str, Any]] = {}
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage = empty_usage()
        finish_reason = "stop"
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport, verify=httpx_verify()) as client:
            try:
                async with client.stream("POST", self._url(), headers=self._headers(), json=body) as resp:
                    http_status = resp.status_code
                    if resp.status_code >= 400:
                        raw = (await resp.aread()).decode("utf-8", errors="replace")
                        capture_response(capture, {"http_status": resp.status_code, "error": raw[:4000]})
                        raise classify_http_error(resp.status_code, raw, self.cfg.name)
                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            if len(raw_events) < 5000:
                                raw_events.append(line[5:].strip())
                            continue
                        if len(raw_events) < 5000:
                            raw_events.append(ev)
                        etype = ev.get("type")
                        if etype == "message_start":
                            u = (ev.get("message") or {}).get("usage") or {}
                            read = int(u.get("cache_read_input_tokens") or 0)
                            write = int(u.get("cache_creation_input_tokens") or 0)
                            usage["cached_tokens"] = read
                            usage["input_tokens"] = int(u.get("input_tokens") or 0) + read + write
                        elif etype == "content_block_start":
                            idx = int(ev.get("index") or 0)
                            cb = ev.get("content_block") or {}
                            blocks[idx] = {"type": cb.get("type"), "id": cb.get("id"), "name": cb.get("name"), "json": ""}
                            if cb.get("type") == "text" and cb.get("text"):
                                text_parts.append(cb["text"])
                                yield {"type": "text", "text": cb["text"]}
                            elif cb.get("type") == "thinking" and cb.get("thinking"):
                                reasoning_parts.append(cb["thinking"])
                                yield {"type": "reasoning", "text": cb["thinking"]}
                        elif etype == "content_block_delta":
                            idx = int(ev.get("index") or 0)
                            delta = ev.get("delta") or {}
                            dtype = delta.get("type")
                            if dtype == "text_delta" and delta.get("text"):
                                text_parts.append(delta["text"])
                                yield {"type": "text", "text": delta["text"]}
                            elif dtype == "thinking_delta" and delta.get("thinking"):
                                reasoning_parts.append(delta["thinking"])
                                yield {"type": "reasoning", "text": delta["thinking"]}
                            elif dtype == "input_json_delta":
                                partial = delta.get("partial_json") or ""
                                if idx in blocks:
                                    blocks[idx]["json"] += partial
                                if partial:
                                    yield {"type": "tool_call_delta", "index": idx, "arguments_delta": partial}
                        elif etype == "message_delta":
                            sr = (ev.get("delta") or {}).get("stop_reason")
                            if sr:
                                finish_reason = {"tool_use": "tool_calls", "max_tokens": "length", "end_turn": "stop", "stop_sequence": "stop"}.get(sr, sr)
                            u = ev.get("usage") or {}
                            if u.get("output_tokens") is not None:
                                usage["output_tokens"] = int(u["output_tokens"])
                        elif etype == "error":
                            err = ev.get("error") or {}
                            capture_response(capture, {"http_status": http_status, "raw_events": raw_events, "error": str(err.get("message") or err)})
                            raise ProviderError(f"{self.cfg.name} stream error: {err.get('message') or err}", code="stream_error", detail=str(err))
            except ProviderError:
                raise
            except httpx.TimeoutException as exc:
                capture_response(capture, {"error": f"timeout: {exc}"})
                raise ProviderError(f"{self.cfg.name} timed out. The request may be too large.", code="timeout", retryable=True, detail=str(exc)) from exc
            except httpx.HTTPError as exc:
                capture_response(capture, {"error": f"connection error: {exc}"})
                raise ProviderError(with_ssl_hint(f"Could not reach {self.cfg.name}: {exc}", exc), code="connection", retryable=True, detail=str(exc)) from exc

        tool_calls = []
        for idx in sorted(blocks):
            b = blocks[idx]
            if b.get("type") == "tool_use" and b.get("name"):
                tool_calls.append({"id": b.get("id") or f"call_{idx}", "name": b["name"], "arguments": b.get("json") or "{}"})
        capture_response(capture, {
            "http_status": http_status,
            "raw_events": raw_events,
            "finish_reason": finish_reason if not tool_calls else "tool_calls",
            "usage": usage,
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        })
        yield {
            "type": "done",
            "finish_reason": finish_reason if not tool_calls else "tool_calls",
            "usage": usage,
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        }

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await collect_completion(self.stream_chat(model, req, capture=capture))
