"""Event bus: persisted task events + live WebSocket broadcast."""

from __future__ import annotations

import asyncio
from typing import Any

from .util import now


class EventBus:
    def __init__(self, db: Any = None):
        self.db = db
        self.subscribers: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=4000)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    def publish(self, task_id: str | None, type_: str, payload: dict[str, Any] | None = None, *, persist: bool = True) -> dict[str, Any]:
        ev: dict[str, Any] = {"id": None, "task_id": task_id, "type": type_, "payload": payload, "ts": now()}
        if persist and self.db is not None:
            row = self.db.add_event(task_id, type_, payload)
            ev["id"] = row["id"]
            ev["ts"] = row["created_at"]
        for q in list(self.subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                # Slow consumer: drop the oldest queued event to make room.
                try:
                    q.get_nowait()
                    q.put_nowait(ev)
                except Exception:  # noqa: BLE001
                    pass
        return ev
