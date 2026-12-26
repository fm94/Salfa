"""Shared boot helper: build the Runtime + settings + db from a home directory."""

from __future__ import annotations

import os
from pathlib import Path

from .db import Database
from .paths import Paths, get_salfa_home
from .runtime import Runtime


def build_runtime(*, home: str | None = None, server_url: str | None = None, port_override: tuple[str | None, int | None] = (None, None)):
    if home:
        os.environ["SALFA_HOME"] = str(Path(home).expanduser().resolve())
    os.environ.setdefault("SALFA_HOME", str(get_salfa_home()))
    paths = Paths.from_env().ensure()

    from .config import SettingsManager

    sm = SettingsManager(paths)
    sm.load()
    token = sm.token()
    db = Database(paths.db)
    host, port = port_override
    host = host or sm.settings.server.host
    port = port or sm.settings.server.port
    url = server_url or f"http://127.0.0.1:{port}"
    rt = Runtime(paths, sm, db, server_url=url, token=token)
    return rt, token
