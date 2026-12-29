"""Persisted list of remote Salfa backends configured by this client.

The desktop shell starts its backend on a free local port every launch, so browser
localStorage (scoped by scheme + host + port) cannot be the source of truth for remote
server profiles — an update or restart would appear to lose them. This store keeps the
small list (including each remote access token) in ``<SALFA_HOME>/servers.json`` with
``0600`` permissions next to the API token and state database.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .util import atomic_write_text

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_PROFILES = 100
MAX_NAME = 80
MAX_URL = 500
MAX_TOKEN = 4096


class ClientServerError(ValueError):
    """Invalid ``servers.json`` payload."""


def _default_name(base_url: str) -> str:
    try:
        host = urlparse(base_url).netloc
    except ValueError:
        host = ""
    return (host or base_url)[:MAX_NAME]


class ClientServerStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"active_id": "local", "profiles": []}
        return self._normalize(raw, strict=False)

    def save(self, raw: Any) -> dict[str, Any]:
        data = self._normalize(raw, strict=True)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(self.path, text)
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        return data

    def _normalize(self, raw: Any, *, strict: bool) -> dict[str, Any]:
        if not isinstance(raw, dict):
            if strict:
                raise ClientServerError("expected an object with profiles and active_id")
            raw = {}
        items = raw.get("profiles") or []
        if not isinstance(items, list):
            if strict:
                raise ClientServerError("profiles must be a list")
            items = []
        profiles: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()
        for item in items[:MAX_PROFILES]:
            if not isinstance(item, dict):
                if strict:
                    raise ClientServerError("each profile must be an object")
                continue
            if item.get("isLocal"):
                continue  # the local backend is implicit (this server), never stored
            pid = str(item.get("id") or "").strip()
            if not _ID_RE.match(pid):
                if strict:
                    raise ClientServerError("invalid server id")
                continue
            base = str(item.get("baseUrl") or "").strip().rstrip("/")
            if not base or len(base) > MAX_URL or any(ch in base for ch in " \t\r\n"):
                if strict:
                    raise ClientServerError("backend URL must be a valid http(s) URL")
                continue
            try:
                parsed = urlparse(base)
            except ValueError:
                parsed = None
            if not parsed or parsed.scheme not in ("http", "https") or not parsed.hostname:
                if strict:
                    raise ClientServerError("backend URL must be a valid http(s) URL")
                continue
            token = str(item.get("token") or "")
            if len(token) > MAX_TOKEN or any(ch in token for ch in "\r\n\0"):
                if strict:
                    raise ClientServerError("invalid access token")
                continue
            name = str(item.get("name") or "").strip()[:MAX_NAME] or _default_name(base)
            if pid in seen_ids or base in seen_urls:
                continue
            seen_ids.add(pid)
            seen_urls.add(base)
            profiles.append({"id": pid, "name": name, "baseUrl": base, "token": token, "isLocal": False})
        active_id = str(raw.get("active_id") or "local")
        if active_id != "local" and active_id not in seen_ids:
            active_id = "local"
        return {"active_id": active_id, "profiles": profiles}
