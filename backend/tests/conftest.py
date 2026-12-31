"""Shared pytest fixtures: isolated SALFA_HOME, mock provider runtime, temp git repos."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from salfa.config import SettingsManager, deep_merge
from salfa.db import Database
from salfa.paths import Paths
from salfa.runtime import Runtime

MOCK_MODELS = [
    {"id": "mock-1", "context_window": 200_000, "max_tokens": 8_192, "reasoning": "none"},
    {"id": "mock-small", "context_window": 4_000, "max_tokens": 1_024, "reasoning": "none"},
]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "salfa-home"
    monkeypatch.setenv("SALFA_HOME", str(h))
    return h


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=r, check=True)
    subprocess.run(["git", "config", "user.name", "Salfa Test"], cwd=r, check=True)
    (r / "README.md").write_text("# Demo\n\nhello\n")
    (r / "app.py").write_text("def add(a, b):\n    return a + b\n")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=r, check=True)
    return r


def build_runtime(home: Path, *, extra: dict[str, Any] | None = None, with_mock: bool = True) -> Runtime:
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    patch: dict[str, Any] = {
        # verify_nudge is off in the mock fixtures so existing turn-shape tests stay exact; the
        # dedicated nudge tests enable it explicitly.
        "agent": {"approval_mode": "yolo", "shell": {"timeout_s": 20}, "verify_nudge": False},
        "learning": {"mode": "off"},
    }
    if with_mock:
        patch["providers"] = {"mock": {"name": "Mock", "type": "mock", "base_url": "", "models": MOCK_MODELS}}
        patch["model"] = {"provider": "mock", "model": "mock-1"}
    if extra:
        patch = deep_merge(patch, extra)
    sm.patch(patch)
    db = Database(paths.db)
    rt = Runtime(paths, sm, db, token="test-token", server_url="http://127.0.0.1:9")
    rt.startup()
    return rt


def mock_runtime(home: Path, **extra: Any) -> Runtime:
    return build_runtime(home, extra=extra or None)


async def wait_until(predicate, timeout: float = 6.0, interval: float = 0.02, message: str = "condition not met"):
    start = time.time()
    while time.time() - start < timeout:
        result = predicate()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError(message)


async def wait_idle(rt: Runtime, task_id: str, timeout: float = 15.0) -> dict[str, Any]:
    async def _idle():
        task = rt.db.get_task(task_id)
        session = rt.sessions.get(task_id)
        if task is None:
            return None
        if task["status"] in ("running", "awaiting_approval", "awaiting_input"):
            return None
        if session and session.worker and not session.worker.done():
            return None
        return task

    return await wait_until(_idle, timeout=timeout, message=f"task {task_id} did not settle")


def sse_bytes(events: list[dict | str]) -> bytes:
    """Build an SSE response body from JSON event dicts / raw string lines (with [DONE])."""
    lines = []
    for ev in events:
        lines.append("data: " + (ev if isinstance(ev, str) else json.dumps(ev)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def active_contents(rt: Runtime, task_id: str, role: str | None = None) -> list[str]:
    msgs = rt.db.list_messages(task_id, active_only=True)
    return [m["content"] for m in msgs if role is None or m["role"] == role]
