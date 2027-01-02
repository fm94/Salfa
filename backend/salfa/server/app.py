"""FastAPI application factory: REST router, WebSocket stream, SPA hosting."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from starlette.middleware.gzip import GZipMiddleware

from .. import __version__
from ..runtime import Runtime
from .api import router
from .terminal import serve_terminal

# Only browser origins served from the local machine (the Vite dev server or another local
# Salfa instance) may make cross-origin requests by default. Remote UIs are served by the
# backend itself and are same-origin; deployments that host the UI elsewhere can opt in with
# a comma-separated SALFA_CORS_ORIGINS list (never "*").
LOCAL_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"


def _is_loopback_hostname(name: str) -> bool:
    name = (name or "").strip().strip("[]").lower()
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _is_loopback_client(host: str) -> bool:
    host = (host or "").strip().strip("[]").lower()
    # "testclient" is Starlette's TestClient transport, which only exists in-process.
    return host in ("testclient", "localhost") or _is_loopback_hostname(host)


def _is_loopback_host_header(host_header: str) -> bool:
    """True when the HTTP Host header is a loopback name/IP (not just an attacker-resolved DNS name)."""
    host = (host_header or "").strip()
    if not host or any(ch in host for ch in "@/\\ \t\r\n"):
        return False
    try:
        parts = urlsplit("//" + host)
        _ = parts.port  # validates the port if present
    except ValueError:
        return False
    return bool(parts.hostname) and _is_loopback_hostname(parts.hostname)


def _can_inject_local_token(request: Request) -> bool:
    """Inject the local token only for a direct loopback peer AND a loopback Host header.

    Checking the peer alone is a DNS-rebinding hole: a malicious site that resolves its own
    hostname to 127.0.0.1 would receive the HTML (including the injected token) on its own
    origin. Requiring a loopback Host blocks that while still supporting reverse proxies
    (where the Host is the public domain and no token is injected). Proxy headers are also
    refused: Tailscale Serve / reverse proxies connect from 127.0.0.1, so a proxied request
    must never receive the local token even if the upstream rewrites the Host header.
    """
    client = request.client.host if request.client else ""
    headers = request.headers
    if any(headers.get(name) for name in ("x-forwarded-host", "x-forwarded-for", "forwarded", "x-real-ip")):
        return False
    return _is_loopback_client(client) and _is_loopback_host_header(headers.get("host") or "")


def _websocket_origin_allowed(websocket: WebSocket) -> bool:
    """Validate browser Origin headers on the WebSocket handshake (CSWSH / rebinding defence).

    No Origin header means a non-browser client (CLI/tests) — allowed. Browsers connecting to
    a loopback Host must come from a loopback page; remote deployments accept the matching
    Host origin, loopback GUI origins (localhost/127.0.0.1 UIs switching to a remote server
    over LAN/VPN, already allowed by CORS) and explicit ``SALFA_CORS_ORIGINS``.
    """
    origin = (websocket.headers.get("origin") or "").strip()
    if not origin:
        return True
    host = (websocket.headers.get("host") or "").strip()
    # Behind Tailscale Serve (or another loopback reverse proxy) the effective public host may
    # be in X-Forwarded-Host while the upstream Host header is rewritten to 127.0.0.1:<port>.
    forwarded_host = (websocket.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
    client = websocket.client.host if websocket.client else ""
    if forwarded_host and _is_loopback_client(client):
        host = forwarded_host
    try:
        ou = urlsplit(origin)
        hu = urlsplit("//" + host)
    except ValueError:
        return False
    if ou.scheme not in ("http", "https") or not ou.hostname:
        return False
    if hu.hostname and _is_loopback_hostname(hu.hostname):
        return _is_loopback_hostname(ou.hostname)
    if host and ou.netloc.lower() == host.lower():
        return True
    if _is_loopback_hostname(ou.hostname):
        return True
    extra = [o.strip().rstrip("/").lower() for o in os.environ.get("SALFA_CORS_ORIGINS", "").split(",") if o.strip() and o.strip() != "*"]
    return origin.rstrip("/").lower() in extra


def _csp(nonce: str = "") -> str:
    # 'wasm-unsafe-eval' lets the local TinyASR WebAssembly dictation engine instantiate;
    # it does not enable JavaScript eval.
    script = "'self' 'wasm-unsafe-eval'" + (f" 'nonce-{nonce}'" if nonce else "")
    return (
        "default-src 'self'; "
        f"script-src {script}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https: http:; "
        "media-src 'self' data: blob: https: http:; "
        "font-src 'self' data:; "
        "connect-src 'self' ws: wss: http: https:; "
        "worker-src 'self' blob:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


def find_frontend_dist() -> Path | None:
    """Locate the built frontend (bundled, repo-relative, or SALFA_FRONTEND_DIST)."""
    candidates: list[Path] = []
    env = os.environ.get("SALFA_FRONTEND_DIST")
    if env:
        candidates.append(Path(env).expanduser())
    here = Path(__file__).resolve()
    # repo layout: <repo>/backend/salfa/server/app.py → <repo>/frontend/dist
    candidates.append(here.parents[3] / "frontend" / "dist")
    # packaged layout: salfa/web_dist next to the package
    candidates.append(here.parents[1] / "web_dist")
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return None


def create_app(rt: Runtime, *, dist_dir: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):  # pragma: no cover - exercised by uvicorn
        rt.startup()
        rt.start_auto_update()
        try:
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="Salfa", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.rt = rt
    app.state.dist_dir = dist_dir if dist_dir is not None else find_frontend_dist()
    extra_origins = [o.strip() for o in os.environ.get("SALFA_CORS_ORIGINS", "").split(",") if o.strip() and o.strip() != "*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=extra_origins,
        allow_origin_regex=LOCAL_ORIGIN_REGEX,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Salfa-Token"],
        allow_credentials=False,
        max_age=600,
    )
    # Compress text/JSON/JS/CSS responses for LAN/VPN/browser clients (>1 KB). Starlette skips
    # SSE and already-compressed media types, and `compresslevel=6` keeps CPU overhead small.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
    app.include_router(router)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
        headers.setdefault("Content-Security-Policy", _csp(getattr(request.state, "csp_nonce", "")))
        return response

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        if not _websocket_origin_allowed(websocket):
            await websocket.close(code=4403)
            return
        protocols = [p.strip() for p in (websocket.headers.get("sec-websocket-protocol") or "").split(",") if p.strip()]
        token = websocket.query_params.get("token") or websocket.headers.get("x-salfa-token") or ""
        subprotocol: str | None = None
        # Browsers cannot set headers on WebSocket, so the frontend sends ["salfa", <token>]
        # as subprotocols — keeping the token out of URLs and access logs. Query/header auth
        # stays supported for existing clients.
        if not token and len(protocols) >= 2 and protocols[0] == "salfa":
            token = protocols[1]
            subprotocol = "salfa"
        if not token or not secrets.compare_digest(token, rt.token):
            await websocket.close(code=4401)
            return
        await websocket.accept(subprotocol=subprotocol)
        queue = rt.events.subscribe()
        try:
            await websocket.send_json({"type": "hello", "ts": time.time(), "version": __version__})
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    await websocket.send_json(ev)
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "heartbeat", "ts": time.time()})
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            rt.events.unsubscribe(queue)

    @app.websocket("/api/tasks/{tid}/terminal/ws")
    async def terminal_endpoint(websocket: WebSocket, tid: str) -> None:
        if not _websocket_origin_allowed(websocket):
            await websocket.close(code=4403)
            return
        protocols = [p.strip() for p in (websocket.headers.get("sec-websocket-protocol") or "").split(",") if p.strip()]
        token = websocket.query_params.get("token") or websocket.headers.get("x-salfa-token") or ""
        subprotocol: str | None = None
        if not token and len(protocols) >= 2 and protocols[0] == "salfa":
            token = protocols[1]
            subprotocol = "salfa"
        if not token or not secrets.compare_digest(token, rt.token):
            await websocket.close(code=4401)
            return
        task = rt.db.get_task(tid)
        if task is None or str(task.get("kind") or "task") != "task":
            await websocket.close(code=4404)
            return
        await websocket.accept(subprotocol=subprotocol)
        await serve_terminal(websocket, task)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path == "api" or full_path.startswith("ws"):
            raise HTTPException(status_code=404, detail="Not found")
        dist = app.state.dist_dir
        if dist is None:
            if full_path in ("", "index.html"):
                return HTMLResponse(
                    "<!doctype html><html><head><title>Salfa</title></head><body style='font-family:system-ui;padding:40px'>"
                    "<h1>Salfa backend is running</h1><p>The web UI has not been built yet. Run "
                    "<code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code> and reload this page.</p></body></html>"
                )
            raise HTTPException(status_code=404, detail="Not found")
        dist = Path(dist).resolve()
        if full_path:
            candidate = (dist / full_path).resolve()
            if candidate.is_file() and dist in candidate.parents:
                cache = "public, max-age=31536000, immutable" if full_path.startswith("assets/") else "no-cache"
                return FileResponse(candidate, headers={"Cache-Control": cache})
        index_path = dist / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="index.html missing")
        html = index_path.read_text(encoding="utf-8")
        # Local requests get the token injected so the browser works without typing it.
        if _can_inject_local_token(request):
            nonce = secrets.token_urlsafe(16)
            request.state.csp_nonce = nonce
            token_json = json.dumps(rt.token).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            snippet = f'<script nonce="{nonce}">window.__SALFA_TOKEN__={token_json};</script>'
            html = html.replace("</head>", snippet + "</head>", 1) if "</head>" in html else snippet + html
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    return app
