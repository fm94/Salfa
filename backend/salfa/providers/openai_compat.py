"""OpenAI-compatible Chat Completions client with true SSE streaming.

Covers DeepSeek (thinking mode, ``reasoning_content`` echo, cache usage fields),
OpenAI, OpenRouter, Ollama/LM Studio, CommandCode and any compatible gateway.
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
    openai_headers,
)


MAX_REASONING_REPLAY_CHARS = 1600
REASONING_TRUNCATION_MARKER = "\n…[reasoning truncated]…\n"


def clip_reasoning_for_replay(reasoning: str | None, max_chars: int = MAX_REASONING_REPLAY_CHARS) -> str:
    """Bound how much prior reasoning is echoed back on the wire.

    DeepSeek-family thinking routes require a non-empty ``reasoning_content`` on replayed
    tool-call assistant turns, but replaying the full chain-of-thought of every turn makes
    the prompt grow quadratically across long tool loops. Keep the opening plan and final
    conclusion of each stored block and drop the middle. The full reasoning stays in the
    DB/UI, and the clipped value is a pure function of the stored text so wire bytes stay
    prefix-cache stable.
    """
    text = reasoning or ""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    head = max_chars // 3
    tail = max_chars - head
    return text[:head] + REASONING_TRUNCATION_MARKER + text[-tail:]


def effort_for(provider_mode: str, effort: str | None) -> dict[str, Any]:
    """Translate a Salfa reasoning effort into wire parameters.

    Returns a dict of top-level body fields plus ``_extra`` for extra_body merges.
    """
    out: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    if not effort:
        return out
    effort = effort.lower()
    if provider_mode == "deepseek":
        if effort == "off":
            extra["thinking"] = {"type": "disabled"}
        elif effort in ("low", "high", "max"):
            out["reasoning_effort"] = effort
        elif effort == "medium":
            out["reasoning_effort"] = "high"
    elif provider_mode == "openai":
        if effort in ("low", "medium", "high"):
            out["reasoning_effort"] = effort
        elif effort == "max":
            out["reasoning_effort"] = "high"
    if extra:
        out["_extra"] = extra
    return out


def to_wire_messages(req: ChatRequest, *, reasoning_passthrough: bool) -> list[dict[str, Any]]:
    """Convert internal messages into Chat Completions messages.

    Byte-stability matters for prefix caching: field order and content are deterministic,
    and historical messages are never rewritten.
    """
    out: list[dict[str, Any]] = []
    if req.system:
        out.append({"role": "system", "content": req.system})
    passthrough = reasoning_passthrough and bool(req.tools)
    for m in req.messages:
        role = m.get("role")
        if role == "user":
            content = m.get("content")
            if isinstance(content, list):
                parts: list[dict[str, Any]] = []
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text":
                        parts.append({"type": "text", "text": str(part.get("text") or "")})
                    elif part.get("type") == "image_url":
                        iu = part.get("image_url")
                        url = iu.get("url") if isinstance(iu, dict) else iu
                        if isinstance(url, str) and url:
                            parts.append({"type": "image_url", "image_url": {"url": url}})
                out.append({"role": "user", "content": parts or [{"type": "text", "text": "(attached content)"}]})
            else:
                out.append({"role": "user", "content": content or ""})
        elif role == "assistant":
            content = m.get("content") or ""
            tcs = m.get("tool_calls") or []
            reasoning = m.get("reasoning")
            if not content and not tcs and not reasoning:
                continue
            msg: dict[str, Any] = {"role": "assistant", "content": content}
            if tcs:
                msg["tool_calls"] = [
                    {
                        "id": tc.get("id") or "call_0",
                        "type": "function",
                        "function": {"name": tc.get("name") or "", "arguments": tc.get("arguments") or "{}"},
                    }
                    for tc in tcs
                ]
            if passthrough:
                # DeepSeek/Kimi thinking routes require reasoning_content echoed back on
                # replayed tool-call turns (an empty string is rejected by DeepSeek v4).
                # Bound the echoed chain-of-thought: the full text stays stored for the UI,
                # but only a head+tail window rides the wire so long tool loops do not
                # re-bill every turn's complete reasoning on every request.
                msg["reasoning_content"] = clip_reasoning_for_replay(reasoning) or " "
            out.append(msg)
        elif role == "tool":
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id") or "",
                    "content": m.get("content") or "",
                }
            )
    return out


def build_body(cfg: ProviderConfig, model: dict[str, Any], req: ChatRequest) -> dict[str, Any]:
    mode = model.get("reasoning_mode") or "none"
    passthrough = mode == "deepseek"
    messages = to_wire_messages(req, reasoning_passthrough=passthrough)
    body: dict[str, Any] = {
        "model": model["id"],
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if req.tools:
        body["tools"] = req.tools
    max_tokens = req.max_tokens if req.max_tokens is not None else model.get("max_tokens")
    if max_tokens:
        body[cfg.max_tokens_param or "max_tokens"] = int(max_tokens)
    # Thinking mode ignores temperature on DeepSeek; only send it for non-reasoning models.
    if req.temperature is not None and mode == "none":
        body["temperature"] = float(req.temperature)
    extra = dict(cfg.extra_body or {})
    eff = effort_for(mode, req.effort)
    extra_merge = eff.pop("_extra", None)
    if extra_merge:
        extra.update(extra_merge)
    body.update(extra)
    body.update(eff)
    return body


class OpenAICompatClient:
    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport

    def _url(self) -> str:
        base = (self.cfg.base_url or "").rstrip("/")
        return f"{base}/chat/completions"

    async def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        body = build_body(self.cfg, model, req)
        headers = openai_headers(self.cfg)
        capture_request(capture, url=self._url(), headers=headers, body=body)
        timeout = httpx.Timeout(connect=20.0, read=float(self.cfg.timeout_s or 600), write=60.0, pool=20.0)
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_acc: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        usage: dict[str, int] | None = None
        raw_events: list[Any] = []
        http_status: int | None = None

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
                            chunk = json.loads(data)
                        except ValueError:
                            if len(raw_events) < 5000:
                                raw_events.append(data)
                            continue
                        if len(raw_events) < 5000:
                            raw_events.append(chunk)
                        if isinstance(chunk, dict) and chunk.get("error"):
                            err = chunk["error"]
                            detail = err.get("message") if isinstance(err, dict) else str(err)
                            capture_response(capture, {"http_status": http_status, "raw_events": raw_events, "error": str(detail)})
                            raise ProviderError(f"{self.cfg.name} stream error: {detail}", code="stream_error", detail=str(detail))
                        if isinstance(chunk.get("usage"), dict):
                            usage = normalize_openai_usage(chunk["usage"])
                        copilot_cost = extract_copilot_cost(chunk)
                        if copilot_cost is not None:
                            usage = {**(usage or empty_usage()), "cost_usd": copilot_cost}
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0] or {}
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                        delta = choice.get("delta") or {}
                        rc = delta.get("reasoning_content")
                        if not rc:
                            rc = delta.get("reasoning")
                        if isinstance(rc, str) and rc:
                            reasoning_parts.append(rc)
                            yield {"type": "reasoning", "text": rc}
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            text_parts.append(content)
                            yield {"type": "text", "text": content}
                        for tcd in delta.get("tool_calls") or []:
                            idx = int(tcd.get("index") or 0)
                            slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                            if tcd.get("id"):
                                slot["id"] = tcd["id"]
                            fn = tcd.get("function") or {}
                            if fn.get("name"):
                                slot["name"] = fn["name"]
                            args = fn.get("arguments")
                            if isinstance(args, str) and args:
                                slot["arguments"] += args
                                yield {"type": "tool_call_delta", "index": idx, "arguments_delta": args}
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

        tool_calls = []
        for idx in sorted(tool_acc):
            slot = tool_acc[idx]
            if not slot["name"]:
                continue
            tool_calls.append(
                {
                    "id": slot["id"] or f"call_{idx}",
                    "name": slot["name"],
                    "arguments": slot["arguments"] or "{}",
                }
            )
        capture_response(capture, {
            "http_status": http_status,
            "raw_events": raw_events,
            "finish_reason": finish_reason or ("tool_calls" if tool_calls else "stop"),
            "usage": usage or empty_usage(),
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        })
        yield {
            "type": "done",
            "finish_reason": finish_reason or ("tool_calls" if tool_calls else "stop"),
            "usage": usage or empty_usage(),
            "tool_calls": tool_calls,
            "text": "".join(text_parts),
            "reasoning": "".join(reasoning_parts),
        }

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await collect_completion(self.stream_chat(model, req, capture=capture))
