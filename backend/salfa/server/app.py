"""FastAPI application factory: REST router, WebSocket stream, SPA hosting."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse

from .. import __version__
from ..runtime import Runtime
from .api import router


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
        try:
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="Salfa", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.rt = rt
    app.state.dist_dir = dist_dir if dist_dir is not None else find_frontend_dist()
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token") or websocket.headers.get("x-salfa-token") or ""
        if not token or not secrets.compare_digest(token, rt.token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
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
        host = request.client.host if request.client else ""
        if host in ("127.0.0.1", "::1", "localhost", "testclient"):
            snippet = f"<script>window.__SALFA_TOKEN__={json.dumps(rt.token)};</script>"
            html = html.replace("</head>", snippet + "</head>", 1) if "</head>" in html else snippet + html
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    return app
