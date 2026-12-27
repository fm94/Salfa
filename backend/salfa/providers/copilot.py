"""GitHub Copilot provider: device-flow sign-in, token exchange and OpenAI-compatible client.

Flow (same public OAuth app the VS Code Copilot extension uses):
1. ``start_device_flow()`` → user code + verification URL (user opens it in a browser).
2. ``poll_device_flow(device_code)`` until GitHub returns an OAuth access token (``ghu_…``).
3. That token is stored as the provider's api key (``${SALFA_<ID>_API_KEY}`` in .env).
4. At request time ``fetch_copilot_token`` exchanges it for a short-lived Copilot API
   token (cached until ~60 s before expiry) and requests go to the Copilot endpoint
   with the Copilot editor headers.
"""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

import httpx

from .base import ChatRequest, ProviderConfig, ProviderError, classify_http_error

GITHUB_CLIENT_ID = "Iv1.b507a08c87ecfe98"
DEVICE_CODE_URL = "https://github.com/login/device/code"
ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
GITHUB_USER_URL = "https://api.github.com/user"
DEFAULT_BASE = "https://api.githubcopilot.com"

COPILOT_HEADERS: dict[str, str] = {
    "Editor-Version": "vscode/1.99.0",
    "Editor-Plugin-Version": "copilot-chat/0.26.7",
    "Copilot-Integration-Id": "vscode-chat",
    "User-Agent": "Salfa/0.1",
}

# gh_token -> (copilot_token, expires_at_epoch, base_url)
_token_cache: dict[str, tuple[str, float, str]] = {}
# Test hook: when set, every GitHub/Copilot request goes through this httpx transport.
_transport_override: httpx.AsyncBaseTransport | None = None


def clear_token_cache() -> None:
    _token_cache.clear()


def _client(transport: httpx.AsyncBaseTransport | None = None, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=transport or _transport_override)


async def start_device_flow(*, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """Begin GitHub device authorization: returns the code the user types on github.com/login/device."""
    try:
        async with _client(transport) as client:
            resp = await client.post(
                DEVICE_CODE_URL,
                data={"client_id": GITHUB_CLIENT_ID, "scope": "read:user"},
                headers={"Accept": "application/json", "User-Agent": "Salfa/0.1"},
            )
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach GitHub: {exc}", code="connection", retryable=True) from exc
    if resp.status_code >= 400:
        raise ProviderError(f"GitHub device flow failed: {resp.text[:300]}", code="auth", status=resp.status_code)
    data = resp.json()
    if "device_code" not in data:
        raise ProviderError(f"GitHub device flow failed: {data.get('error_description') or data.get('error') or resp.text[:300]}", code="auth")
    return {
        "device_code": str(data["device_code"]),
        "user_code": str(data.get("user_code") or ""),
        "verification_uri": str(data.get("verification_uri") or data.get("verification_uri_complete") or "https://github.com/login/device"),
        "verification_uri_complete": str(data.get("verification_uri_complete") or ""),
        "expires_in": int(data.get("expires_in") or 900),
        "interval": int(data.get("interval") or 5),
    }


async def poll_device_flow(device_code: str, *, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """One poll of the device-token endpoint.

    Returns ``{"status": "ok", "access_token": ...}`` or a pending/terminal status
    (``pending`` | ``slow_down`` | ``expired`` | ``denied`` | ``error``).
    """
    try:
        async with _client(transport) as client:
            resp = await client.post(
                ACCESS_TOKEN_URL,
                data={"client_id": GITHUB_CLIENT_ID, "device_code": device_code, "grant_type": "urn:ietf:params:oauth:grant-type:device_code"},
                headers={"Accept": "application/json", "User-Agent": "Salfa/0.1"},
            )
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach GitHub: {exc}", code="connection", retryable=True) from exc
    if resp.status_code >= 400:
        return {"status": "error", "error": resp.text[:300]}
    data = resp.json()
    if data.get("access_token"):
        return {"status": "ok", "access_token": str(data["access_token"]), "token_type": data.get("token_type") or "bearer", "scope": data.get("scope") or ""}
    err = str(data.get("error") or "")
    if err == "authorization_pending":
        return {"status": "pending"}
    if err == "slow_down":
        return {"status": "slow_down", "interval": int(data.get("interval") or 0)}
    if err == "expired_token":
        return {"status": "expired"}
    if err == "access_denied":
        return {"status": "denied"}
    return {"status": "error", "error": str(data.get("error_description") or err or "unknown error")}


async def fetch_copilot_token(gh_token: str, *, transport: httpx.AsyncBaseTransport | None = None, force: bool = False) -> dict[str, Any]:
    """Exchange the GitHub OAuth token for a short-lived Copilot API token (cached)."""
    if not gh_token:
        raise ProviderError("GitHub Copilot is not signed in — connect your GitHub account in Settings → Providers.", code="auth")
    now = time.time()
    cached = _token_cache.get(gh_token)
    if cached and not force and now < cached[1] - 60:
        return {"token": cached[0], "expires_at": cached[1], "base_url": cached[2]}
    headers = {"Authorization": f"Bearer {gh_token}", "Accept": "application/json", **COPILOT_HEADERS}
    try:
        async with _client(transport) as client:
            resp = await client.get(COPILOT_TOKEN_URL, headers=headers)
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach GitHub Copilot: {exc}", code="connection", retryable=True) from exc
    if resp.status_code in (401, 403):
        raise ProviderError(
            "GitHub rejected the Copilot token request. Your GitHub account may not have an active Copilot subscription, or the sign-in expired — reconnect in Settings → Providers.",
            code="auth", status=resp.status_code, detail=resp.text[:500],
        )
    if resp.status_code >= 400:
        raise classify_http_error(resp.status_code, resp.text, "GitHub Copilot")
    data = resp.json()
    token = str(data.get("token") or "")
    if not token:
        raise ProviderError("GitHub Copilot returned no API token.", code="auth", detail=resp.text[:500])
    try:
        expires_at = float(data.get("expires_at") or (now + 1500))
    except (TypeError, ValueError):
        expires_at = now + 1500
    endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
    base_url = str(endpoints.get("api") or DEFAULT_BASE).rstrip("/") or DEFAULT_BASE
    _token_cache[gh_token] = (token, expires_at, base_url)
    return {"token": token, "expires_at": expires_at, "base_url": base_url}


async def copilot_user(gh_token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """GitHub account behind an OAuth token (for showing 'Connected as …')."""
    try:
        async with _client(transport) as client:
            resp = await client.get(GITHUB_USER_URL, headers={"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json", "User-Agent": "Salfa/0.1"})
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach GitHub: {exc}", code="connection", retryable=True) from exc
    if resp.status_code in (401, 403):
        raise ProviderError("GitHub rejected the stored token — sign in again.", code="auth", status=resp.status_code)
    if resp.status_code >= 400:
        raise ProviderError(f"GitHub user lookup failed ({resp.status_code}).", code="provider_error", status=resp.status_code, detail=resp.text[:300])
    data = resp.json()
    return {"login": str(data.get("login") or ""), "name": str(data.get("name") or ""), "avatar_url": str(data.get("avatar_url") or "")}


def copilot_config(cfg: ProviderConfig, token: str, base_url: str | None = None) -> ProviderConfig:
    """A copy of the provider config routed to the Copilot API with the exchanged token."""
    headers = dict(COPILOT_HEADERS)
    headers.update(cfg.extra_headers or {})
    return ProviderConfig(
        id=cfg.id,
        name=cfg.name or "GitHub Copilot",
        type="openai_chat",
        base_url=base_url or cfg.base_url or DEFAULT_BASE,
        api_key=token,
        models=list(cfg.models),
        extra_headers=headers,
        extra_body=dict(cfg.extra_body or {}),
        timeout_s=cfg.timeout_s,
        max_tokens_param=cfg.max_tokens_param,
        enabled=cfg.enabled,
    )


async def copilot_models(gh_token: str, *, transport: httpx.AsyncBaseTransport | None = None, force: bool = False) -> list[dict[str, Any]]:
    """List Copilot chat models with limits when the API reports them ({id, context_window?, max_tokens?})."""
    tok = await fetch_copilot_token(gh_token, transport=transport, force=force)
    dcfg = copilot_config(ProviderConfig(id="copilot", name="GitHub Copilot", type="copilot", api_key=gh_token), tok["token"], tok["base_url"])
    headers = {"Authorization": f"Bearer {tok['token']}", "Accept": "application/json", **dcfg.extra_headers}
    try:
        async with _client(transport) as client:
            resp = await client.get(f"{tok['base_url'].rstrip('/')}/models", headers=headers)
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach GitHub Copilot: {exc}", code="connection", retryable=True) from exc
    if resp.status_code in (401, 403):
        raise ProviderError("GitHub Copilot rejected the request — reconnect your GitHub account.", code="auth", status=resp.status_code, detail=resp.text[:300])
    if resp.status_code >= 400:
        raise classify_http_error(resp.status_code, resp.text, "GitHub Copilot")
    data = resp.json()
    items = data.get("data") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    for it in items or []:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        entry: dict[str, Any] = {"id": str(it["id"])}
        caps = it.get("capabilities") if isinstance(it.get("capabilities"), dict) else {}
        limits = caps.get("limits") if isinstance(caps.get("limits"), dict) else {}
        if limits.get("max_context_window_tokens"):
            entry["context_window"] = int(limits["max_context_window_tokens"])
        if limits.get("max_output_tokens"):
            entry["max_tokens"] = int(limits["max_output_tokens"])
        if "supported_endpoints" in it and isinstance(it["supported_endpoints"], list):
            if it["supported_endpoints"] and "/chat/completions" not in it["supported_endpoints"]:
                continue
        out.append(entry)
    return out


class CopilotClient:
    """OpenAI-compatible client that swaps the GitHub token for a Copilot token per request."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        from .openai_compat import OpenAICompatClient

        self.cfg = cfg
        self._transport = transport
        self._openai = OpenAICompatClient

    async def _derive(self, force: bool = False) -> "Any":
        tok = await fetch_copilot_token(self.cfg.api_key, transport=self._transport, force=force)
        dcfg = copilot_config(self.cfg, tok["token"], tok["base_url"])
        return self._openai(dcfg, transport=self._transport)

    async def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        client = await self._derive(force=False)
        emitted = False
        try:
            async for ev in client.stream_chat(model, req, capture=capture):
                emitted = True
                yield ev
        except ProviderError as exc:
            # A cached token can expire mid-flight: refresh once and retry if nothing streamed yet.
            if exc.code != "auth" or emitted:
                raise
            client = await self._derive(force=True)
            async for ev in client.stream_chat(model, req, capture=capture):
                yield ev

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        text, reasoning, tool_calls, usage, finish_reason = "", "", [], {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0}, "stop"
        async for ev in self.stream_chat(model, req, capture=capture):
            if ev["type"] == "text":
                text += ev["text"]
            elif ev["type"] == "reasoning":
                reasoning += ev["text"]
            elif ev["type"] == "done":
                tool_calls = ev.get("tool_calls") or []
                usage = ev.get("usage") or usage
                finish_reason = ev.get("finish_reason") or finish_reason
        return {"text": text, "reasoning": reasoning, "tool_calls": tool_calls, "usage": usage, "finish_reason": finish_reason}
