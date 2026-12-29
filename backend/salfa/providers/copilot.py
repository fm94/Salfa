"""GitHub Copilot provider: device-flow sign-in, token exchange and model routing.

Flow (same public OAuth app the VS Code Copilot extension uses):
1. ``start_device_flow()`` → user code + verification URL (user opens it in a browser).
2. ``poll_device_flow(device_code)`` until GitHub returns an OAuth access token (``ghu_…``).
3. That token is stored as the provider's api key (``${SALFA_<ID>_API_KEY}`` in .env).
4. At request time ``fetch_copilot_token`` exchanges it for a short-lived Copilot API
   token (cached until ~60 s before expiry).

Copilot exposes several model endpoint families. ``/models`` returns
``supported_endpoints`` per model: newer GPT/Grok/MAI models are ``/responses``-only,
Claude models advertise ``/v1/messages`` and legacy models use ``/chat/completions``.
Discovery stores the route on each model (``api``) and ``CopilotClient`` dispatches to
the matching client (Chat Completions, Responses, Anthropic Messages).

Requests use the Copilot developer CLI identity (full model catalog) with the VS Code
identity as a fallback for older accounts; the ``X-GitHub-Api-Version: 2026-08-01``
header is required for a complete catalog and accurate long-context limits.
"""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

import httpx

from ..tls import httpx_verify, with_ssl_hint
from .base import ChatRequest, ProviderConfig, ProviderError, classify_http_error, collect_completion

GITHUB_CLIENT_ID = "Iv1.b507a08c87ecfe98"
DEVICE_CODE_URL = "https://github.com/login/device/code"
ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
GITHUB_USER_URL = "https://api.github.com/user"
DEFAULT_BASE = "https://api.githubcopilot.com"

# Token exchange uses the VS Code editor identity that has always worked against
# api.github.com/copilot_internal/v2/token.
COPILOT_AUTH_HEADERS: dict[str, str] = {
    "Editor-Version": "vscode/1.99.0",
    "Editor-Plugin-Version": "copilot-chat/0.26.7",
    "Copilot-Integration-Id": "vscode-chat",
    "User-Agent": "Salfa/0.1",
}

# Copilot API (inference + /models) identities. The CLI identity is primary: it receives
# the full subscription catalog (including GPT-5.x/Astra/Claude), while vscode-chat is a
# fallback for accounts where the CLI identity is not accepted.
COPILOT_PROFILES: dict[str, dict[str, str]] = {
    "cli": {
        "Editor-Version": "copilot/1.0.70",
        "Editor-Plugin-Version": "copilot/1.0.70",
        "Copilot-Integration-Id": "copilot-developer-cli",
        "User-Agent": "copilot/1.0.70",
        "Openai-Intent": "conversation-agent",
        "X-GitHub-Api-Version": "2026-08-01",
    },
    "vscode": {
        "Editor-Version": "vscode/1.106.0",
        "Editor-Plugin-Version": "copilot-chat/0.35.0",
        "Copilot-Integration-Id": "vscode-chat",
        "User-Agent": "GitHubCopilotChat/0.35.0",
        "Openai-Intent": "conversation-edits",
        "X-GitHub-Api-Version": "2026-08-01",
    },
}
COPILOT_HEADERS: dict[str, str] = COPILOT_PROFILES["cli"]

# gh_token -> (copilot_token, expires_at_epoch, base_url)
_token_cache: dict[str, tuple[str, float, str]] = {}
# gh_token -> user dict (login/name/avatar_url), to avoid hitting api.github.com on every status check
_user_cache: dict[str, dict[str, Any]] = {}
# Test hook: when set, every GitHub/Copilot request goes through this httpx transport.
_transport_override: httpx.AsyncBaseTransport | None = None


def clear_token_cache() -> None:
    _token_cache.clear()
    _user_cache.clear()


def api_headers(profile: str = "cli", extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(COPILOT_PROFILES.get(profile) or COPILOT_PROFILES["cli"])
    if extra:
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers


def _client(transport: httpx.AsyncBaseTransport | None = None, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=transport or _transport_override, verify=httpx_verify())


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
        raise ProviderError(with_ssl_hint(f"Could not reach GitHub: {exc}", exc), code="connection", retryable=True) from exc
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
        raise ProviderError(with_ssl_hint(f"Could not reach GitHub: {exc}", exc), code="connection", retryable=True) from exc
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
    headers = {"Authorization": f"Bearer {gh_token}", "Accept": "application/json", **COPILOT_AUTH_HEADERS}
    try:
        async with _client(transport) as client:
            resp = await client.get(COPILOT_TOKEN_URL, headers=headers)
    except httpx.HTTPError as exc:
        raise ProviderError(with_ssl_hint(f"Could not reach GitHub Copilot: {exc}", exc), code="connection", retryable=True) from exc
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


async def copilot_user(gh_token: str, *, transport: httpx.AsyncBaseTransport | None = None, force: bool = False) -> dict[str, Any]:
    """GitHub account behind an OAuth token (for showing 'Connected as …'). Cached per token."""
    if not force and gh_token in _user_cache:
        return dict(_user_cache[gh_token])
    try:
        async with _client(transport) as client:
            resp = await client.get(GITHUB_USER_URL, headers={"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json", "User-Agent": "Salfa/0.1"})
    except httpx.HTTPError as exc:
        raise ProviderError(with_ssl_hint(f"Could not reach GitHub: {exc}", exc), code="connection", retryable=True) from exc
    if resp.status_code in (401, 403):
        raise ProviderError("GitHub rejected the stored token — sign in again.", code="auth", status=resp.status_code)
    if resp.status_code >= 400:
        raise ProviderError(f"GitHub user lookup failed ({resp.status_code}).", code="provider_error", status=resp.status_code, detail=resp.text[:300])
    data = resp.json()
    user = {"login": str(data.get("login") or ""), "name": str(data.get("name") or ""), "avatar_url": str(data.get("avatar_url") or "")}
    _user_cache[gh_token] = user
    return dict(user)


def _api_provider_config(
    cfg: ProviderConfig, token: str, base_url: str | None, *, profile: str = "cli", route_base: str = "",
) -> ProviderConfig:
    headers = api_headers(profile, cfg.extra_headers)
    base = (base_url or cfg.base_url or DEFAULT_BASE).rstrip("/")
    return ProviderConfig(
        id=cfg.id,
        name=cfg.name or "GitHub Copilot",
        type="openai_chat",
        base_url=route_base or base,
        api_key=token,
        models=list(cfg.models),
        extra_headers=headers,
        extra_body=dict(cfg.extra_body or {}),
        timeout_s=cfg.timeout_s,
        max_tokens_param=cfg.max_tokens_param,
        enabled=cfg.enabled,
    )


def copilot_config(cfg: ProviderConfig, token: str, base_url: str | None = None, *, profile: str = "cli") -> ProviderConfig:
    """A copy of the provider config routed to Copilot's Chat Completions API."""
    return _api_provider_config(cfg, token, base_url, profile=profile)


def route_for_endpoints(endpoints: Any, model_id: str = "") -> str | None:
    """Pick the Copilot endpoint family ("chat" | "responses" | "messages") from supported_endpoints.

    Returns None when the model advertises only unsupported endpoints (e.g. embeddings).
    """
    if not isinstance(endpoints, list) or not endpoints:
        return "chat"
    eps = [str(e).strip() for e in endpoints if e]
    if not eps:
        return "chat"
    # Prefer Anthropic messages for Claude models, then Responses, then Chat Completions
    # (same order the official clients use).
    if any(e == "/v1/messages" or e.endswith("/v1/messages") for e in eps):
        return "messages"
    if any(e == "/responses" or e.endswith("/responses") for e in eps):
        return "responses"
    if any(e == "/chat/completions" or e.endswith("/chat/completions") for e in eps):
        return "chat"
    return None


def route_for_model(model: dict[str, Any]) -> str:
    """Request route for a configured model spec.

    Models discovered since multi-endpoint support carry ``api`` ("chat"/"responses"/
    "messages"). Older saved specs predate it and were always chat-completions capable.
    """
    api = str(model.get("api") or "").strip().lower()
    if api in ("responses", "messages"):
        return api
    if api in ("chat", "openai_chat", "chat_completions"):
        return "chat"
    return "chat"


def _looks_responses_only(model_id: str) -> bool:
    low = (model_id or "").lower()
    if low.startswith("claude"):
        return False
    if low.startswith("gpt-5") and "mini" in low:
        return False
    return low.startswith(("gpt-5", "gpt-6", "gpt-7", "grok-", "mai-code", "astra"))


def _parse_models(items: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for it in items or []:
        if not isinstance(it, dict) or not it.get("id"):
            continue
        policy = it.get("policy") if isinstance(it.get("policy"), dict) else {}
        if str(policy.get("state") or "").lower() == "disabled":
            continue
        caps = it.get("capabilities") if isinstance(it.get("capabilities"), dict) else {}
        ctype = str(caps.get("type") or "")
        if ctype and ctype.lower() != "chat":
            continue
        route = route_for_endpoints(it.get("supported_endpoints"), str(it.get("id")))
        if route is None:
            continue
        entry: dict[str, Any] = {"id": str(it["id"]), "api": route}
        limits = caps.get("limits") if isinstance(caps.get("limits"), dict) else {}
        ctx = limits.get("max_context_window_tokens") or limits.get("max_prompt_tokens")
        if ctx:
            entry["context_window"] = int(ctx)
        if limits.get("max_output_tokens"):
            entry["max_tokens"] = int(limits["max_output_tokens"])
        supports = caps.get("supports") if isinstance(caps.get("supports"), dict) else {}
        if route in ("chat", "responses") and supports.get("reasoning_effort"):
            entry["reasoning"] = "openai"
        out.append(entry)
    return out


async def copilot_models(gh_token: str, *, transport: httpx.AsyncBaseTransport | None = None, force: bool = False) -> list[dict[str, Any]]:
    """List all Copilot chat models in the subscription with limits + route.

    Tries the Copilot CLI identity first (full model catalog), then falls back to the
    VS Code identity when the first request is rejected.
    """
    tok = await fetch_copilot_token(gh_token, transport=transport, force=force)
    url = f"{tok['base_url'].rstrip('/')}/models"
    errors: list[ProviderError] = []
    for profile in ("cli", "vscode"):
        headers = {"Authorization": f"Bearer {tok['token']}", "Accept": "application/json", **api_headers(profile)}
        try:
            async with _client(transport) as client:
                resp = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            errors.append(ProviderError(with_ssl_hint(f"Could not reach GitHub Copilot: {exc}", exc), code="connection", retryable=True))
            continue
        if resp.status_code in (401, 403):
            errors.append(ProviderError("GitHub Copilot rejected the request — reconnect your GitHub account.", code="auth", status=resp.status_code, detail=resp.text[:300]))
            continue
        if resp.status_code >= 400:
            errors.append(classify_http_error(resp.status_code, resp.text, "GitHub Copilot"))
            continue
        try:
            data = resp.json()
        except ValueError:
            continue
        items = data.get("data") if isinstance(data, dict) else None
        parsed = _parse_models(items or [])
        if parsed:
            return parsed
    if errors:
        raise errors[-1]
    return []


class _CopilotAnthropicClient:
    """Anthropic Messages client authenticated with the Copilot API token + Copilot headers."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        from .anthropic import AnthropicClient

        class _Client(AnthropicClient):
            def _headers(self) -> dict[str, str]:  # type: ignore[override]
                headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
                if self.cfg.api_key:
                    headers["Authorization"] = f"Bearer {self.cfg.api_key}"
                headers.update(self.cfg.extra_headers or {})
                return headers

        self._client = _Client(cfg, transport=transport)

    def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        return self._client.stream_chat(model, req, capture=capture)

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._client.complete(model, req, capture=capture)


class CopilotClient:
    """Routes each request through the exchanged Copilot token to the model's endpoint family."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport

    async def _client_for(self, route: str, *, profile: str = "cli", force: bool = False) -> Any:
        tok = await fetch_copilot_token(self.cfg.api_key, transport=self._transport, force=force)
        base = tok["base_url"].rstrip("/")
        if route == "responses":
            from .responses import ResponsesClient

            dcfg = _api_provider_config(self.cfg, tok["token"], base, profile=profile)
            return ResponsesClient(dcfg, transport=self._transport)
        if route == "messages":
            dcfg = _api_provider_config(self.cfg, tok["token"], base, profile=profile, route_base=f"{base}/v1")
            return _CopilotAnthropicClient(dcfg, transport=self._transport)
        from .openai_compat import OpenAICompatClient

        dcfg = copilot_config(self.cfg, tok["token"], base, profile=profile)
        return OpenAICompatClient(dcfg, transport=self._transport)

    async def stream_chat(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        route = route_for_model(model)
        attempts: list[tuple[str, str]] = [("cli", route)]
        has_api = bool(str(model.get("api") or "").strip())
        model_id = str(model.get("id") or "")
        if not has_api and route == "chat":
            # Legacy/manual specs without `api` may now only be served on a newer endpoint.
            low = model_id.lower()
            if low.startswith("claude"):
                attempts.append(("cli", "messages"))
            elif _looks_responses_only(model_id):
                attempts.append(("cli", "responses"))
        elif route == "messages":
            # Some Claude models also accept Chat Completions if Messages is unavailable.
            attempts.append(("cli", "chat"))
        # An account that rejects the CLI identity can still use the VS Code one.
        attempts.append(("vscode", route))
        retryable_codes = {"auth", "not_found", "bad_request", "http", "provider_error", "model_not_supported"}
        last_exc: ProviderError | None = None
        for profile, attempt_route in attempts:
            for force in (False, True):
                client = await self._client_for(attempt_route, profile=profile, force=force)
                emitted = False
                try:
                    async for ev in client.stream_chat(model, req, capture=capture):
                        emitted = True
                        yield ev
                    return
                except ProviderError as exc:
                    last_exc = exc
                    if emitted:
                        raise
                    if exc.code == "auth" and not force:
                        # A cached token can expire mid-flight: refresh once and retry.
                        continue
                    if exc.code not in retryable_codes:
                        raise
                    break
        if last_exc is not None:
            raise last_exc

    async def complete(self, model: dict[str, Any], req: ChatRequest, *, capture: dict[str, Any] | None = None) -> dict[str, Any]:
        return await collect_completion(self.stream_chat(model, req, capture=capture))
