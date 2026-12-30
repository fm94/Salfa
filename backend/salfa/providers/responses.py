"""OpenAI Responses API client (``POST /responses``, streaming SSE).

Used for GitHub Copilot models that only advertise ``/responses`` in
``supported_endpoints`` (newer GPT / Grok / MAI models). It converts Salfa's internal
Chat Completions-shaped messages and tools into Responses API input items and maps the
Responses SSE event stream (``response.output_text.delta``,
``response.reasoning_summary_text.delta``, ``response.function_call_arguments.delta``,
``response.completed`` …) back onto Salfa's stream events.
"""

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
    extract_copilot_cost,
    normalize_openai_usage,
)

# Salfa effort -> Responses ``reasoning.effort``.
_EFFORT_MAP = {"low": "low", "medium": "medium", "high": "high", "max": "xhigh"}


def _convert_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") if isinstance(t.get("function"), dict) else t
        name = fn.get("name") or t.get("name")
        if not name:
            continue
        out.append(
            {
                "type": "function",
                "name": str(name),
                "description": str(fn.get("description") or ""),
                "parameters": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}},
            }
        )
    return out


def _convert_input(req: ChatRequest) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for m in req.messages or []:
        role = m.get("role")
        if role == "user":
            content = m.get("content")
            if isinstance(content, list):
                parts: list[dict[str, Any]] = []
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text":
                        parts.append({"type": "input_text", "text": str(part.get("text") or "")})
                    elif part.get("type") == "image_url":
                        iu = part.get("image_url")
                        url = iu.get("url") if isinstance(iu, dict) else iu
                        if isinstance(url, str) and url:
                            parts.append({"type": "input_image", "image_url": url})
                items.append({"role": "user", "content": parts or [{"type": "input_text", "text": "(empty message)"}]})
            else:
                text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False) if content is not None else ""
                items.append({"role": "user", "content": [{"type": "input_text", "text": text}]})
        elif role == "assistant":
            text = m.get("content") or ""
            if text:
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": str(text)}]})
            for tc in m.get("tool_calls") or []:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(tc.get("id") or "call_0"),
                        "name": str(tc.get("name") or ""),
                        "arguments": str(tc.get("arguments") or "{}"),
                    }
                )
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": str(m.get("tool_call_id") or ""),
                    "output": m.get("content") if isinstance(m.get("content"), str) else str(m.get("content") or ""),
                }
            )
    return items


def build_body(cfg: ProviderConfig, model: dict[str, Any], req: ChatRequest) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model["id"],
        "input": _convert_input(req),
        "stream": True,
        # Stateless: do not make the server store response items (avoids item ownership errors
        # across turns and keeps favouring cache-friendly stateless requests).
        "store": False,
    }
    if req.system:
        body["instructions"] = req.system
    tools = _convert_tools(req.tools)
    if tools:
        body["tools"] = tools
    max_tokens = req.max_tokens if req.max_tokens is not None else model.get("max_tokens")
    if max_tokens:
        body["max_output_tokens"] = int(max_tokens)
    effort = (req.effort or "").lower()
    mapped = _EFFORT_MAP.get(effort)
    reasoning_mode = str(model.get("reasoning_mode") or "openai")
    use_reasoning = bool(mapped) and reasoning_mode != "none"
    if req.temperature is not None and not use_reasoning:
        body["temperature"] = float(req.temperature)
    if cfg.extra_body:
        body.update(dict(cfg.extra_body))
    if use_reasoning:
        body["reasoning"] = {"effort": mapped, "summary": "auto"}
    return body


def _normalize_usage(u: dict[str, Any] | None) -> dict[str, Any]:
    usage = normalize_openai_usage(u)
    if not usage.get("input_tokens") and not usage.get("output_tokens") and isinstance(u, dict):
        # Responses API reports input_tokens/output_tokens plus *_tokens_details.
        usage = {
            "input_tokens": int(u.get("input_tokens") or 0),
            "cached_tokens": int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0),
            "output_tokens": int(u.get("output_tokens") or 0),
            "reasoning_tokens": int((u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0),
        }
    return usage


class ResponsesClient:
    """OpenAI Responses API streaming client."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport

    def _url(self) -> str:
        base = (self.cfg.base_url or "").rstrip("/")
        return f"{base}/responses"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.cfg.api_key:
            headers["Authorization"] = f"Bearer {self.cfg.api_key}"
        headers.update(self.cfg.extra_headers or {})
        return headers

    async def stream_chat(
        self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        body = build_body(self.cfg, model, req)
        headers = self._headers()
        capture_request(capture, url=self._url(), headers=headers, body=body)
        timeout = httpx.Timeout(connect=20.0, read=float(self.cfg.timeout_s or 600), write=60.0, pool=20.0)
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_acc: dict[str, dict[str, str]] = {}
        item_index: dict[str, int] = {}
        finish_reason: str | None = None
        usage: dict[str, Any] | None = None
        raw_events: list[Any] = []
        http_status: int | None = None
        completed_response: dict[str, Any] | None = None

        def slot_for(item_id: str, call_id: str = "", name: str = "") -> tuple[int, dict[str, str]]:
            key = item_id or call_id or f"call_{len(tool_acc)}"
            if key not in tool_acc:
                item_index[key] = len(tool_acc)
                tool_acc[key] = {"id": call_id or key, "name": name, "arguments": ""}
            slot = tool_acc[key]
            if call_id:
                slot["id"] = call_id
            if name:
                slot["name"] = name
            return item_index[key], slot

        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport, verify=httpx_verify()) as client:
                async with client.stream("POST", self._url(), headers=headers, json=body) as resp:
                    http_status = resp.status_code
                    if resp.status_code >= 400:
                        raw = (await resp.aread()).decode("utf-8", errors="replace")
                        capture_response(capture, {"http_status": resp.status_code, "error": raw[:4000]})
                        raise classify_http_error(resp.status_code, raw, self.cfg.name)
                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line or line.startswith(":") or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            ev = json.loads(data)
                        except ValueError:
                            if len(raw_events) < 5000:
                                raw_events.append(data)
                            continue
                        if len(raw_events) < 5000:
                            raw_events.append(ev)
                        if not isinstance(ev, dict):
                            continue
                        etype = str(ev.get("type") or "")
                        if etype == "error" or ev.get("error"):
                            err = ev.get("error") if ev.get("error") is not None else ev.get("message")
                            detail = err.get("message") if isinstance(err, dict) else str(err or "stream error")
                            capture_response(capture, {"http_status": http_status, "raw_events": raw_events, "error": str(detail)})
                            raise ProviderError(f"{self.cfg.name} stream error: {detail}", code="stream_error", detail=str(detail))
                        if etype in ("response.output_text.delta", "response.text.delta"):
                            delta = ev.get("delta")
                            if isinstance(delta, str) and delta:
                                text_parts.append(delta)
                                yield {"type": "text", "text": delta}
                        elif etype in (
                            "response.reasoning_summary_text.delta",
                            "response.reasoning_text.delta",
                            "response.reasoning.delta",
                        ):
                            delta = ev.get("delta")
                            if isinstance(delta, str) and delta:
                                reasoning_parts.append(delta)
                                yield {"type": "reasoning", "text": delta}
                        elif etype == "response.output_item.added":
                            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                            if item.get("type") == "function_call":
                                slot_for(
                                    str(item.get("id") or item.get("call_id") or ""),
                                    str(item.get("call_id") or ""),
                                    str(item.get("name") or ""),
                                )
                        elif etype == "response.function_call_arguments.delta":
                            item_id = str(ev.get("item_id") or ev.get("call_id") or "")
                            delta = ev.get("delta")
                            if item_id and isinstance(delta, str) and delta:
                                idx, slot = slot_for(item_id)
                                slot["arguments"] += delta
                                yield {"type": "tool_call_delta", "index": idx, "arguments_delta": delta}
                        elif etype == "response.output_item.done":
                            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                            if item.get("type") == "function_call":
                                _, slot = slot_for(
                                    str(item.get("id") or item.get("call_id") or ""),
                                    str(item.get("call_id") or ""),
                                    str(item.get("name") or ""),
                                )
                                if isinstance(item.get("arguments"), str) and item["arguments"]:
                                    slot["arguments"] = item["arguments"]
                        elif etype == "response.completed":
                            resp_obj = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                            completed_response = resp_obj
                            status = str(resp_obj.get("status") or "")
                            details = resp_obj.get("incomplete_details") if isinstance(resp_obj.get("incomplete_details"), dict) else {}
                            if status == "incomplete" and str(details.get("reason") or "") in ("max_output_tokens", "length"):
                                finish_reason = "length"
                            u = resp_obj.get("usage") if isinstance(resp_obj.get("usage"), dict) else None
                            if u:
                                usage = _normalize_usage(u)
                            cost = extract_copilot_cost(ev)
                            if cost is None:
                                cost = extract_copilot_cost({"usage": u})
                            if cost is not None:
                                usage = {**(usage or empty_usage()), "cost_usd": cost}
                        elif etype == "response.failed":
                            resp_obj = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                            err = resp_obj.get("error") if isinstance(resp_obj.get("error"), dict) else {}
                            detail = str(err.get("message") or err.get("code") or "response failed")
                            capture_response(capture, {"http_status": http_status, "raw_events": raw_events, "error": detail})
                            raise ProviderError(f"{self.cfg.name} stream error: {detail}", code="stream_error", detail=detail)
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            capture_response(capture, {"error": f"timeout: {exc}"})
            raise ProviderError(
                f"{self.cfg.name} timed out after {int(self.cfg.timeout_s or 600)}s. The request may be too large or the provider is slow.",
                code="timeout", retryable=True, detail=str(exc),
            ) from exc
        except httpx.HTTPError as exc:
            capture_response(capture, {"error": f"connection error: {exc}"})
            raise ProviderError(with_ssl_hint(f"Could not reach {self.cfg.name}: {exc}", exc), code="connection", retryable=True, detail=str(exc)) from exc

        # Final function_call items from response.completed win over streamed fragments.
        if completed_response:
            for item in completed_response.get("output") or []:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    _, slot = slot_for(
                        str(item.get("id") or item.get("call_id") or ""),
                        str(item.get("call_id") or ""),
                        str(item.get("name") or ""),
                    )
                    if isinstance(item.get("arguments"), str) and item["arguments"]:
                        slot["arguments"] = item["arguments"]

        tool_calls = []
        for key in sorted(tool_acc, key=lambda k: item_index.get(k, 0)):
            slot = tool_acc[key]
            if not slot["name"]:
                continue
            tool_calls.append(
                {
                    "id": slot["id"] or f"call_{item_index.get(key, 0)}",
                    "name": slot["name"],
                    "arguments": slot["arguments"] or "{}",
                }
            )
        final_reason = finish_reason or ("tool_calls" if tool_calls else "stop")
        final_usage = usage or empty_usage()
        capture_response(capture, {
            "http_status": http_status,
            "raw_events": raw_events,
            "finish_reason": final_reason,
            "usage": final_usage,
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        })
        yield {
            "type": "done",
            "finish_reason": final_reason,
            "usage": final_usage,
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        }

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await collect_completion(self.stream_chat(model, req, capture=capture))
