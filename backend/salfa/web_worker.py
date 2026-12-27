"""Subprocess worker for free web search via the optional ``ddgs`` package.

``salfa.web._run_ddgs_subprocess`` runs this module in a disposable child process with a hard
wall-clock cap: ddgs' native HTTP layer (primp) can block while holding the GIL, so a thread
timeout would never fire. Protocol: one JSON request on stdin, one JSON envelope on stdout:
``{"ok": true, "results": [{title, url, description}], "engine": "..."}`` or
``{"ok": false, "error": "..."}``.
"""

from __future__ import annotations

import json
import logging
import sys


def _search(req: dict) -> dict:
    try:
        from ddgs import DDGS
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"the ddgs package is not installed ({exc}) — run: pip install ddgs"}
    query = str(req.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "empty query"}
    try:
        limit = max(1, min(int(req.get("limit") or 8), 20))
    except (TypeError, ValueError):
        limit = 8
    try:
        budget = max(3, min(int(req.get("timeout") or 12), 60))
    except (TypeError, ValueError):
        budget = 12
    region = str(req.get("region") or "us-en")
    safesearch = str(req.get("safesearch") or "moderate")
    # ddgs' "auto" mode aggregates its engines; when that yields nothing usable (rate limits,
    # relative redirect stubs) fall back to an explicit engine list once.
    strategies = [str(req.get("backend") or "auto"), "duckduckgo,brave,startpage,yahoo,mojeek"]
    errors: list[str] = []
    for backend in strategies:
        try:
            with DDGS(timeout=budget) as client:
                raw = list(client.text(query, max_results=limit, backend=backend, region=region, safesearch=safesearch))
        except Exception as exc:  # noqa: BLE001 - ddgs raises DDGSException("No results found.") etc.
            errors.append(str(exc).strip() or type(exc).__name__)
            continue
        results = []
        for hit in raw:
            if not isinstance(hit, dict):
                continue
            url = str(hit.get("href") or hit.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            results.append({
                "title": str(hit.get("title") or "").strip(),
                "url": url,
                "description": str(hit.get("body") or hit.get("description") or "").strip(),
            })
        if results:
            return {"ok": True, "results": results[:limit], "engine": backend}
    return {"ok": False, "error": "; ".join(e for e in errors if e)[:400] or "no results found"}


def main() -> int:
    logging.basicConfig(level=logging.ERROR, stream=sys.stderr)
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        req = {}
    if not isinstance(req, dict):
        req = {}
    try:
        envelope = _search(req)
    except Exception as exc:  # noqa: BLE001
        envelope = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]}
    sys.stdout.write(json.dumps(envelope, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
