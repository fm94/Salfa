"""Client factory + provider connectivity helpers."""

from __future__ import annotations

import time
from typing import Any

from .base import ChatRequest, ProviderConfig, ProviderError, classify_http_error, resolve_reasoning_mode


def get_client(cfg: ProviderConfig):
    # Provider clients import httpx at module load; keep them lazy so an idle server stays light.
    if cfg.type == "mock":
        from .mock import MockClient
        return MockClient(cfg)
    if cfg.type == "anthropic":
        from .anthropic import AnthropicClient
        return AnthropicClient(cfg)
    if cfg.type == "copilot":
        from .copilot import CopilotClient
        return CopilotClient(cfg)
    from .openai_compat import OpenAICompatClient
    return OpenAICompatClient(cfg)


async def _copilot_model_list(cfg: ProviderConfig) -> list[dict[str, Any]]:
    """Copilot's /models list (needs a GitHub OAuth token as api_key)."""
    from .copilot import copilot_models
    return await copilot_models(cfg.api_key)


def resolve_model(cfg: ProviderConfig, model_id: str) -> dict[str, Any]:
    m = cfg.model(model_id)
    if m is None:
        # Unknown model id: still allow the request (gateways add models all the time).
        m = {"id": model_id, "context_window": 128_000, "max_tokens": 32_000, "reasoning": "auto", "reasoning_mode": "none"}
    return m


async def fetch_models(cfg: ProviderConfig) -> list[str]:
    """List model ids from the provider when it supports /models."""
    import httpx

    from ..tls import httpx_verify, with_ssl_hint
    if cfg.type == "mock":
        return [m["id"] for m in cfg.models]
    if cfg.type == "copilot":
        return sorted({m["id"] for m in await _copilot_model_list(cfg)})
    base = (cfg.base_url or "").rstrip("/")
    headers: dict[str, str] = {"Accept": "application/json"}
    if cfg.type == "anthropic":
        url = f"{base}/v1/models" if not base.endswith("/v1") else f"{base}/models"
        headers["anthropic-version"] = "2023-06-01"
        if cfg.api_key:
            headers["x-api-key"] = cfg.api_key
    else:
        url = f"{base}/models"
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
    headers.update(cfg.extra_headers or {})
    try:
        async with httpx.AsyncClient(timeout=30.0, verify=httpx_verify()) as client:
            resp = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError(f"{cfg.name} model list timed out: {exc}", code="timeout", retryable=True, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(with_ssl_hint(f"Could not reach {cfg.name}: {exc}", exc), code="connection", retryable=True, detail=str(exc)) from exc
    if resp.status_code >= 400:
        raise classify_http_error(resp.status_code, resp.text, cfg.name)
    data = resp.json()
    items = data.get("data") if isinstance(data, dict) else None
    ids: list[str] = []
    for it in items or []:
        if isinstance(it, dict) and it.get("id"):
            ids.append(str(it["id"]))
    return sorted(set(ids))


def infer_reasoning(provider_type: str, model_id: str) -> str:
    """Suggested reasoning dialect ("auto" resolved) for a model id."""
    return resolve_reasoning_mode(provider_type, model_id, "auto")


def default_model_limits(model_id: str) -> tuple[int, int]:
    """Heuristic (context_window, max_tokens) for a discovered model id."""
    low = (model_id or "").lower()
    if "deepseek" in low:
        if "v4" in low or "flash" in low:
            return 1_000_000, 65_536
        return 131_072, 32_768
    if "claude" in low:
        return 200_000, 32_000
    if "gemini" in low:
        return 1_000_000, 65_536
    if any(t in low for t in ("gpt-5", "gpt-6")):
        return 400_000, 64_000
    if low.startswith(("o1", "o3", "o4")):
        return 200_000, 100_000
    return 128_000, 32_000


async def discover_models(cfg: ProviderConfig, *, existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Fetch the provider's model list and enrich each id with a suggested reasoning dialect."""
    reported: dict[str, dict[str, Any]] = {}
    if cfg.type == "copilot":
        raw = await _copilot_model_list(cfg)
        reported = {m["id"]: m for m in raw}
        ids = sorted(reported)
    else:
        ids = await fetch_models(cfg)
    by_id = {str(m.get("id")): m for m in (existing or []) if isinstance(m, dict) and m.get("id")}
    out: list[dict[str, Any]] = []
    for mid in ids:
        known = by_id.get(mid) or {}
        info = reported.get(mid) or {}
        cw, mt = default_model_limits(mid)
        entry: dict[str, Any] = {
            "id": mid,
            "reasoning": info.get("reasoning") or infer_reasoning("openai_chat" if cfg.type == "copilot" else cfg.type, mid),
            "context_window": int(known.get("context_window") or info.get("context_window") or cw),
            "max_tokens": int(known.get("max_tokens") or info.get("max_tokens") or mt),
            "known": bool(known),
        }
        api_route = info.get("api") or known.get("api")
        if api_route:
            entry["api"] = str(api_route)
        out.append(entry)
    return out


async def test_provider(cfg: ProviderConfig, model_id: str | None = None) -> dict[str, Any]:
    """Test a provider: /models probe when possible, then a tiny real completion."""
    started = time.time()
    result: dict[str, Any] = {"ok": False, "message": "", "latency_ms": 0, "fetched_models": []}
    model = cfg.model(model_id) if model_id else cfg.default_model()
    if model is None and model_id:
        model = resolve_model(cfg, model_id)

    # 1. Model list (cheap signal for auth/base URL issues).
    if cfg.type != "mock":
        try:
            ids = await fetch_models(cfg)
            result["fetched_models"] = ids[:200]
        except ProviderError as exc:
            if exc.code in ("auth", "not_found", "connection", "timeout"):
                result["message"] = exc.message
                result["latency_ms"] = int((time.time() - started) * 1000)
                return result
        except Exception as exc:  # noqa: BLE001 - /models is optional on many gateways
            result.setdefault("warnings", []).append(f"model list unavailable: {exc}")

    if model is None:
        result["ok"] = True
        result["message"] = "Connected. No model configured yet — add a model id to chat."
        result["latency_ms"] = int((time.time() - started) * 1000)
        return result

    # 2. Tiny completion through the real streaming path.
    client = get_client(cfg)
    req = ChatRequest(
        system="You are a connectivity test.",
        messages=[{"role": "user", "content": "Reply with the single word OK."}],
        tools=[],
        effort="off",
        max_tokens=16,
        purpose="title",
    )
    try:
        out = await client.complete(model, req)
        reply = (out.get("text") or "").strip().replace("\n", " ")[:80]
        result["ok"] = True
        result["message"] = f"Connected — {model['id']} replied: {reply or '(empty)'}"
        result["usage"] = out.get("usage")
    except ProviderError as exc:
        result["message"] = exc.message
    except Exception as exc:  # noqa: BLE001
        result["message"] = f"Unexpected error: {exc}"
    result["latency_ms"] = int((time.time() - started) * 1000)
    return result
