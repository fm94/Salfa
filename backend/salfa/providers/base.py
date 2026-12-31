"""Shared provider types: request shape, usage accounting, error classification."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProviderConfig:
    id: str
    name: str
    type: str = "openai_chat"  # openai_chat | anthropic | mock
    base_url: str = ""
    api_key: str = ""
    models: list[dict[str, Any]] = field(default_factory=list)
    extra_headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)
    timeout_s: float = 600.0
    max_tokens_param: str = "max_tokens"
    enabled: bool = True

    def model(self, model_id: str) -> dict[str, Any] | None:
        for m in self.models:
            if m.get("id") == model_id:
                return m
        return None

    def default_model(self) -> dict[str, Any] | None:
        return self.models[0] if self.models else None


@dataclass
class ChatRequest:
    """One model call, in Salfa's internal message format."""

    system: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    effort: str | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    # mock-only hooks used by automated tests
    purpose: str = "main"


class ProviderError(Exception):
    """A classified provider failure with a message safe to show to the user."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        retryable: bool = False,
        status: int | None = None,
        detail: str = "",
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable
        self.status = status
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return {
            "message": self.message,
            "code": self.code,
            "retryable": self.retryable,
            "status": self.status,
            "detail": self.detail[:2000],
        }


def openai_headers(cfg: ProviderConfig, *, accept: str = "text/event-stream") -> dict[str, str]:
    """JSON + bearer auth headers shared by OpenAI-compatible providers."""
    headers = {"Content-Type": "application/json", "Accept": accept}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    headers.update(cfg.extra_headers or {})
    return headers


def resolve_reasoning_mode(provider_type: str, model_id: str, setting: str = "auto") -> str:
    """Map a model to a reasoning dialect: deepseek | openai | none."""
    if setting and setting != "auto":
        return setting
    if provider_type == "mock":
        return "none"
    low = (model_id or "").lower()
    if "deepseek" in low:
        return "deepseek"
    if any(tag in low for tag in ("gpt-5", "gpt-6", "gpt-7", "o1", "o3", "o4", "reasoner", "codex", "astra", "grok", "mai-code")):
        return "openai"
    return "none"


def normalize_openai_usage(u: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize OpenAI/DeepSeek/gateway usage fields into one shape.

    When the gateway reports a USD cost in its usage object (OpenRouter-style ``cost`` /
    ``total_cost`` / ``cost_usd`` or ``cost_details.upstream_inference_cost``) it is kept as
    ``cost_usd`` so the runtime can prefer the provider's own number over pricing estimates.
    """
    u = u or {}
    prompt = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
    completion = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
    cached = 0
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details")
    if isinstance(details, dict):
        cached = max(cached, int(details.get("cached_tokens") or 0))
    cached = max(cached, int(u.get("prompt_cache_hit_tokens") or 0), int(u.get("cache_read_input_tokens") or 0))
    reasoning = 0
    cdetails = u.get("completion_tokens_details") or u.get("output_tokens_details")
    if isinstance(cdetails, dict):
        reasoning = int(cdetails.get("reasoning_tokens") or 0)
    out: dict[str, Any] = {
        "input_tokens": prompt,
        "cached_tokens": min(cached, prompt) if prompt else cached,
        "output_tokens": completion,
        "reasoning_tokens": reasoning,
    }
    reported = reported_cost_usd(u)
    if reported is not None:
        out["cost_usd"] = reported
    return out


def reported_cost_usd(u: dict[str, Any] | None) -> float | None:
    """USD cost reported by a gateway inside its usage object, if any."""
    if not isinstance(u, dict):
        return None
    for key in ("cost", "total_cost", "cost_usd", "total_price"):
        v = u.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            return float(v)
    cd = u.get("cost_details")
    if isinstance(cd, dict):
        for key in ("upstream_inference_cost", "total_cost"):
            v = cd.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                return float(v)
    return None


# GitHub Copilot reports what each call cost as `copilot_usage.total_nano_aiu` (billionths of
# an AI unit; 1 AIU = US$0.01), on the final chat-completions chunk beside `usage`.
COPILOT_NANO_AIU_PER_USD = 1e11


def copilot_cost_usd(total_nano_aiu: float) -> float:
    return float(total_nano_aiu) / COPILOT_NANO_AIU_PER_USD


def extract_copilot_cost(chunk: dict[str, Any] | None) -> float | None:
    """USD cost from a Copilot stream chunk's ``copilot_usage.total_nano_aiu`` (if present)."""
    if not isinstance(chunk, dict):
        return None
    cu = chunk.get("copilot_usage")
    if not isinstance(cu, dict):
        u = chunk.get("usage")
        cu = u.get("copilot_usage") if isinstance(u, dict) else None
    if not isinstance(cu, dict):
        return None
    v = cu.get("total_nano_aiu")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
        return copilot_cost_usd(v)
    return None


def empty_usage() -> dict[str, int]:
    return {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0}


# --- debug capture helpers -------------------------------------------------
# Clients accept an optional mutable ``capture`` dict (only created when debug.enabled) and
# fill it with the exact wire request and the raw response, for the Debug tab.

_SECRET_HEADERS = {"authorization", "x-api-key", "api-key", "x-goog-api-key", "cookie", "proxy-authorization"}


def redact_headers(headers: dict[str, str] | None) -> dict[str, str]:
    return {
        str(k): ("***" if str(k).lower() in _SECRET_HEADERS else str(v))
        for k, v in (headers or {}).items()
    }


def capture_request(capture: dict[str, Any] | None, *, url: str, headers: dict[str, str] | None, body: Any, method: str = "POST") -> None:
    if capture is None:
        return
    capture["request"] = {"method": method, "url": url, "headers": redact_headers(headers), "body": body}


def capture_response(capture: dict[str, Any] | None, payload: dict[str, Any]) -> None:
    if capture is None:
        return
    capture["response"] = payload


async def collect_completion(stream: AsyncIterator[dict[str, Any]]) -> dict[str, Any]:
    """Drain a provider event stream into one non-streaming completion result.

    Every provider streams text/reasoning deltas and a final ``done`` event carrying tool
    calls, usage and finish reason; non-streaming callers (titles, summaries, tests) share
    this collector instead of duplicating the loop per provider.
    """
    text, reasoning, tool_calls, usage, finish_reason = "", "", [], empty_usage(), "stop"
    async for ev in stream:
        kind = ev.get("type")
        if kind == "text":
            text += ev.get("text", "")
        elif kind == "reasoning":
            reasoning += ev.get("text", "")
        elif kind == "done":
            tool_calls = ev.get("tool_calls") or []
            usage = ev.get("usage") or empty_usage()
            finish_reason = ev.get("finish_reason") or finish_reason
    return {"text": text, "reasoning": reasoning, "tool_calls": tool_calls, "usage": usage, "finish_reason": finish_reason}


def compute_cost(model: dict[str, Any] | None, usage: dict[str, int]) -> float:
    """USD cost from optional per-million pricing on the model spec."""
    pricing = (model or {}).get("pricing") or {}
    if not pricing:
        return 0.0
    inp = int(usage.get("input_tokens") or 0)
    cached = min(int(usage.get("cached_tokens") or 0), inp)
    out = int(usage.get("output_tokens") or 0)
    miss = max(0, inp - cached)
    return (
        miss * float(pricing.get("input_per_m") or 0.0)
        + cached * float(pricing.get("cached_input_per_m") or pricing.get("input_per_m") or 0.0)
        + out * float(pricing.get("output_per_m") or 0.0)
    ) / 1_000_000.0


def extract_error_message(body: str) -> str:
    """Pull a human message out of an error response body."""
    if not body:
        return ""
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:600]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail") or json.dumps(err, ensure_ascii=False)
            code = err.get("code") or err.get("type")
            return f"{msg}" + (f" ({code})" if code and isinstance(code, str) else "")
        if isinstance(err, str):
            return err
        for key in ("message", "detail", "error_description"):
            if isinstance(data.get(key), str):
                return data[key]
    return str(data)[:600]


_CONTEXT_HINTS = (
    "context length",
    "context_length_exceeded",
    "maximum context",
    "too many tokens",
    "reduce the length of the messages",
    "prompt is too long",
    "input length and `max_tokens` exceed context limit",
)


def classify_http_error(status: int, body: str, provider_name: str) -> ProviderError:
    detail = extract_error_message(body) or f"HTTP {status}"
    low = (detail or "").lower()
    if any(h in low for h in _CONTEXT_HINTS):
        return ProviderError(
            "The conversation is larger than this model's context window. Compact the context and try again.",
            code="context_length", retryable=False, status=status, detail=detail,
        )
    if status in (401, 403):
        return ProviderError(
            f"Authentication failed for {provider_name}. Check the API key in Settings → Providers.",
            code="auth", retryable=False, status=status, detail=detail,
        )
    if status == 402:
        return ProviderError(f"{provider_name} reports insufficient balance/billing for this key.", code="billing", retryable=False, status=status, detail=detail)
    if status == 404:
        return ProviderError(f"Not found on {provider_name}: check the model id and base URL.", code="not_found", retryable=False, status=status, detail=detail)
    if status == 429:
        return ProviderError(f"{provider_name} rate-limited the request. Retrying shortly…", code="rate_limit", retryable=True, status=status, detail=detail)
    if status >= 500:
        return ProviderError(f"{provider_name} had a server error ({status}).", code="server", retryable=True, status=status, detail=detail)
    if status == 400:
        return ProviderError(f"{provider_name} rejected the request: {detail}", code="bad_request", retryable=False, status=status, detail=detail)
    return ProviderError(f"{provider_name} request failed ({status}): {detail}", code="http", retryable=status >= 500, status=status, detail=detail)
