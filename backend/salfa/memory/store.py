"""Memory store — two markdown files of ``§``-separated entries.

``MEMORY.md`` holds the agent's durable notes (environment, conventions, pitfalls) and
``USER.md`` the user profile. The store enforces character budgets, supports
add/replace/remove operations and records every change in history so any write can be
inspected or undone. Tasks see a *frozen snapshot* of the store for the lifetime of their
prompt epoch, so mid-task writes never invalidate the prompt prefix cache.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..util import atomic_write_text, now

MEMORY_TARGETS = ("memory", "user")
FILENAMES = {"memory": "MEMORY.md", "user": "USER.md"}
ENTRY_SEP = "\n§\n"


class MemoryError_(Exception):
    """A user-facing memory operation error."""


class MemoryStore:
    def __init__(self, memory_dir: Path, limits: dict[str, int] | None = None, db: Any = None):
        self.dir = Path(memory_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.limits = {"memory": 2200, "user": 1375}
        if limits:
            self.limits.update({k: int(v) for k, v in limits.items() if k in MEMORY_TARGETS})
        self.db = db

    # --- paths / raw io --------------------------------------------------
    def path(self, target: str) -> Path:
        if target not in FILENAMES:
            raise MemoryError_(f"unknown memory target: {target}")
        return self.dir / FILENAMES[target]

    def read(self, target: str) -> str:
        try:
            return self.path(target).read_text(encoding="utf-8")
        except OSError:
            return ""

    def snapshot(self) -> dict[str, str]:
        return {t: self.read(t) for t in MEMORY_TARGETS}

    def limit(self, target: str) -> int:
        return self.limits[target]

    # --- entries ---------------------------------------------------------
    @staticmethod
    def split_entries(content: str) -> list[str]:
        entries = [e.strip() for e in content.split(ENTRY_SEP)]
        return [e for e in entries if e]

    @staticmethod
    def join_entries(entries: list[str]) -> str:
        return ENTRY_SEP.join(e.strip() for e in entries if e.strip())

    def entries(self, target: str) -> list[str]:
        return self.split_entries(self.read(target))

    def _write(self, target: str, new_content: str, *, source: str, task_id: str | None = None, learning_id: int | None = None) -> bool:
        old = self.read(target)
        new_content = new_content.strip()
        if new_content == old.strip():
            return False
        if len(new_content) > self.limit(target):
            raise MemoryError_(
                f"{FILENAMES[target]} is full ({len(new_content)}/{self.limit(target)} chars). "
                "Remove or shorten an existing entry before adding."
            )
        if self.db is not None:
            self.db.add_memory_history(target, old, source, task_id=task_id, learning_id=learning_id)
        atomic_write_text(self.path(target), (new_content + "\n") if new_content else "")
        return True

    def write_raw(self, target: str, content: str, *, source: str = "manual", task_id: str | None = None, learning_id: int | None = None) -> bool:
        return self._write(target, content, source=source, task_id=task_id, learning_id=learning_id)

    # --- operations ------------------------------------------------------
    def op_add(self, target: str, content: str, **kw: Any) -> str:
        content = (content or "").strip()
        if not content:
            raise MemoryError_("nothing to add")
        entries = self.entries(target)
        if content in entries:
            return "unchanged (entry already exists)"
        entries.append(content)
        changed = self._write(target, self.join_entries(entries), **kw)
        return "added" if changed else "unchanged"

    def op_replace(self, target: str, old_text: str, content: str, **kw: Any) -> str:
        old_text = (old_text or "").strip()
        content = (content or "").strip()
        if not old_text:
            raise MemoryError_("old_text is required for replace")
        entries = self.entries(target)
        matches = [i for i, e in enumerate(entries) if old_text in e]
        if not matches:
            raise MemoryError_(f"no entry contains {old_text!r}")
        if len(matches) > 1:
            raise MemoryError_(f"{old_text!r} matches {len(matches)} entries — be more specific")
        i = matches[0]
        if entries[i].strip() == content:
            return "unchanged"
        entries[i] = entries[i].replace(old_text, content, 1)
        changed = self._write(target, self.join_entries(entries), **kw)
        return "replaced" if changed else "unchanged"

    def op_remove(self, target: str, old_text: str, **kw: Any) -> str:
        old_text = (old_text or "").strip()
        if not old_text:
            raise MemoryError_("old_text is required for remove")
        entries = self.entries(target)
        matches = [i for i, e in enumerate(entries) if old_text in e]
        if not matches:
            raise MemoryError_(f"no entry contains {old_text!r}")
        if len(matches) > 1:
            raise MemoryError_(f"{old_text!r} matches {len(matches)} entries — be more specific")
        entries.pop(matches[0])
        changed = self._write(target, self.join_entries(entries), **kw)
        return "removed" if changed else "unchanged"

    def apply_ops(self, ops: list[dict[str, Any]], *, source: str = "agent", task_id: str | None = None, learning_id: int | None = None) -> dict[str, Any]:
        """Apply a batch of operations. Returns {applied: [...], errors: [...]}."""
        applied: list[str] = []
        errors: list[str] = []
        for op in ops or []:
            action = (op.get("action") or "").lower()
            target = (op.get("target") or "memory").lower()
            if target not in MEMORY_TARGETS:
                errors.append(f"unknown target {target!r}")
                continue
            kw = {"source": source, "task_id": task_id, "learning_id": learning_id}
            try:
                if action == "add":
                    msg = self.op_add(target, op.get("content") or "", **kw)
                elif action in ("replace", "patch"):
                    msg = self.op_replace(target, op.get("old_text") or "", op.get("content") or "", **kw)
                elif action == "remove":
                    msg = self.op_remove(target, op.get("old_text") or "", **kw)
                else:
                    errors.append(f"unknown memory action {action!r}")
                    continue
                applied.append(f"{action} {target}: {msg}")
            except MemoryError_ as exc:
                errors.append(str(exc))
        return {"applied": applied, "errors": errors}

    # --- history ---------------------------------------------------------
    def history(self, target: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if self.db is None:
            return []
        return self.db.list_memory_history(target, limit=limit)

    def restore_history(self, history_id: int, *, source: str = "restore") -> dict[str, str]:
        if self.db is None:
            raise MemoryError_("history is not available")
        row = self.db.get_memory_history(history_id)
        if not row:
            raise MemoryError_("history entry not found")
        target = row["target"]
        self._write(target, row["content"], source=source, task_id=row.get("task_id"))
        return {"target": target, "content": self.read(target)}
