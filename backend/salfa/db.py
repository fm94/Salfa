"""SQLite persistence (WAL) — tasks, messages, events, approvals, learnings."""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .util import dumps, loads, new_id, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  title_source TEXT NOT NULL DEFAULT 'auto',
  kind TEXT NOT NULL DEFAULT 'task',
  agent_id TEXT NOT NULL DEFAULT 'default',
  workdir TEXT NOT NULL,
  extra_dirs TEXT,
  workflow_id TEXT,
  workflow_state TEXT,
  provider_id TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  reasoning_effort TEXT,
  approval_mode TEXT NOT NULL DEFAULT 'auto',
  send_mode TEXT NOT NULL DEFAULT 'queue',
  status TEXT NOT NULL DEFAULT 'idle',
  error TEXT,
  prompt_epoch INTEGER NOT NULL DEFAULT 1,
  system_prompt TEXT,
  tools_hash TEXT,
  baseline TEXT,
  tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_cached INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  context_tokens INTEGER NOT NULL DEFAULT 0,
  context_window INTEGER NOT NULL DEFAULT 0,
  last_usage TEXT,
  last_reflection_seq INTEGER NOT NULL DEFAULT 0,
  learned INTEGER NOT NULL DEFAULT 0,
  learned_writes INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  reasoning TEXT,
  tool_calls TEXT,
  tool_call_id TEXT,
  tool_name TEXT,
  meta TEXT,
  usage TEXT,
  epoch INTEGER,
  active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL,
  UNIQUE(task_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_messages_active ON messages(task_id, active, seq);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT,
  type TEXT NOT NULL,
  payload TEXT,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, id);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  tool_call_id TEXT,
  tool TEXT NOT NULL,
  args TEXT,
  preview TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  reason TEXT,
  created_at REAL NOT NULL,
  decided_at REAL
);
CREATE TABLE IF NOT EXISTS questions (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  tool_call_id TEXT,
  question TEXT NOT NULL,
  options TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  answer TEXT,
  created_at REAL NOT NULL,
  answered_at REAL
);
CREATE TABLE IF NOT EXISTS usage_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT,
  purpose TEXT NOT NULL DEFAULT 'main',
  provider_id TEXT,
  model TEXT,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  cached_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  latency_ms INTEGER,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS accepted_hunks (
  task_id TEXT NOT NULL,
  path TEXT NOT NULL,
  hunk_hash TEXT NOT NULL,
  created_at REAL NOT NULL,
  PRIMARY KEY (task_id, path, hunk_hash)
);
CREATE TABLE IF NOT EXISTS learnings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT,
  kind TEXT NOT NULL,
  summary TEXT NOT NULL,
  payload TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  result TEXT,
  source TEXT NOT NULL DEFAULT 'reflection',
  created_at REAL NOT NULL,
  resolved_at REAL
);
CREATE TABLE IF NOT EXISTS memory_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target TEXT NOT NULL,
  content TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'manual',
  task_id TEXT,
  learning_id INTEGER,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS debug_log (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  purpose TEXT NOT NULL DEFAULT 'main',
  provider_id TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  attempt INTEGER NOT NULL DEFAULT 1,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ok',
  request TEXT NOT NULL DEFAULT '',
  response TEXT NOT NULL DEFAULT '',
  request_chars INTEGER NOT NULL DEFAULT 0,
  response_chars INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_debug_log_task ON debug_log(task_id, created_at);
"""

_TASK_JSON_FIELDS = ("baseline", "last_usage", "extra_dirs", "workflow_state")
_MESSAGE_JSON_FIELDS = ("tool_calls", "meta", "usage")
# Everything the UI needs to list/render tasks, minus the large server-only columns
# (system_prompt, tools_hash, baseline): listing N tasks no longer deserialises/transfers
# frozen system prompts. Full rows stay available through get_task() for the runtime.
_TASK_LIST_COLUMNS = (
    "id, title, title_source, kind, agent_id, workdir, extra_dirs, workflow_id, workflow_state, "
    "provider_id, model, reasoning_effort, approval_mode, send_mode, status, error, prompt_epoch, "
    "tokens_in, tokens_cached, tokens_out, cost_usd, context_tokens, context_window, last_usage, "
    "learned, created_at, updated_at"
)


def _row(row: sqlite3.Row | None, json_fields: Iterable[str] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for f in json_fields:
        if f in out:
            out[f] = loads(out[f], None)
    return out


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            # lightweight in-place migration for databases created before a column existed
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(tasks)").fetchall()}
            migrations = {
                "learned": "ALTER TABLE tasks ADD COLUMN learned INTEGER NOT NULL DEFAULT 0",
                "kind": "ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'task'",
                "extra_dirs": "ALTER TABLE tasks ADD COLUMN extra_dirs TEXT",
                "workflow_id": "ALTER TABLE tasks ADD COLUMN workflow_id TEXT",
                "workflow_state": "ALTER TABLE tasks ADD COLUMN workflow_state TEXT",
            }
            for col, ddl in migrations.items():
                if col not in cols:
                    self._conn.execute(ddl)
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)  # chats, snapshots and debug captures are private
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- low-level -------------------------------------------------------
    def _exec(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def _one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchone()

    # --- tasks -----------------------------------------------------------
    def create_task(self, **fields: Any) -> dict[str, Any]:
        ts = now()
        task = {
            "id": fields.pop("id", None) or new_id("task"),
            "title": fields.pop("title", "New task"),
            "title_source": fields.pop("title_source", "auto"),
            "kind": fields.pop("kind", "task"),
            "agent_id": fields.pop("agent_id", "default"),
            "workdir": fields.pop("workdir", ""),
            "extra_dirs": dumps(fields.pop("extra_dirs", None) or []),
            "workflow_id": fields.pop("workflow_id", None),
            "workflow_state": dumps(fields.pop("workflow_state", None) or {}),
            "provider_id": fields.pop("provider_id", ""),
            "model": fields.pop("model", ""),
            "reasoning_effort": fields.pop("reasoning_effort", None),
            "approval_mode": fields.pop("approval_mode", "auto"),
            "send_mode": fields.pop("send_mode", "queue"),
            "status": fields.pop("status", "idle"),
            "error": None,
            "prompt_epoch": fields.pop("prompt_epoch", 1),
            "system_prompt": fields.pop("system_prompt", None),
            "tools_hash": fields.pop("tools_hash", None),
            "baseline": fields.pop("baseline", None),
            "tokens_in": 0,
            "tokens_cached": 0,
            "tokens_out": 0,
            "cost_usd": 0.0,
            "context_tokens": 0,
            "context_window": fields.pop("context_window", 0),
            "last_usage": None,
            "last_reflection_seq": 0,
            "learned": 0,
            "learned_writes": 0,
            "created_at": ts,
            "updated_at": ts,
        }
        cols = ", ".join(task.keys())
        marks = ", ".join("?" for _ in task)
        self._exec(f"INSERT INTO tasks ({cols}) VALUES ({marks})", task.values())
        return self.get_task(task["id"])  # type: ignore[return-value]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return _row(row, _TASK_JSON_FIELDS)

    def list_tasks(self) -> list[dict[str, Any]]:
        rows = self._query(f"SELECT {_TASK_LIST_COLUMNS} FROM tasks ORDER BY updated_at DESC")
        return [_row(r, _TASK_JSON_FIELDS) for r in rows]  # type: ignore[misc]

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_task(task_id)
        for f in _TASK_JSON_FIELDS:
            if f in fields and not isinstance(fields[f], (str, type(None))):
                fields[f] = dumps(fields[f])
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE tasks SET {sets} WHERE id = ?", (*fields.values(), task_id))
        return self.get_task(task_id)

    def touch_task(self, task_id: str) -> None:
        self._exec("UPDATE tasks SET updated_at = ? WHERE id = ?", (now(), task_id))

    def delete_task(self, task_id: str) -> None:
        for table in ("messages", "events", "approvals", "questions", "accepted_hunks", "usage_log", "debug_log"):
            self._exec(f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
        self._exec("UPDATE learnings SET task_id = NULL WHERE task_id = ?", (task_id,))
        self._exec("DELETE FROM tasks WHERE id = ?", (task_id,))

    def reset_running_tasks(self) -> list[str]:
        rows = self._query("SELECT id FROM tasks WHERE status IN ('running', 'awaiting_approval', 'awaiting_input')")
        ids = [r["id"] for r in rows]
        for tid in ids:
            self.update_task(tid, status="interrupted", error="Server restarted while this task was running.")
        return ids

    # --- messages --------------------------------------------------------
    def next_seq(self, task_id: str) -> int:
        row = self._one("SELECT COALESCE(MAX(seq), 0) AS m FROM messages WHERE task_id = ?", (task_id,))
        return int(row["m"]) + 1 if row else 1

    def add_message(
        self,
        task_id: str,
        role: str,
        content: str = "",
        *,
        seq: int | None = None,
        reasoning: str | None = None,
        tool_calls: list[dict] | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        meta: dict | None = None,
        usage: dict | None = None,
        epoch: int | None = None,
        active: bool = True,
    ) -> dict[str, Any]:
        if seq is None:
            seq = self.next_seq(task_id)
        self._exec(
            """INSERT INTO messages (task_id, seq, role, content, reasoning, tool_calls, tool_call_id,
                                     tool_name, meta, usage, epoch, active, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                seq,
                role,
                content or "",
                reasoning,
                dumps(tool_calls) if tool_calls else None,
                tool_call_id,
                tool_name,
                dumps(meta) if meta else None,
                dumps(usage) if usage else None,
                epoch,
                1 if active else 0,
                now(),
            ),
        )
        self.touch_task(task_id)
        return self.get_message(task_id, seq)  # type: ignore[return-value]

    def get_message(self, task_id: str, seq: int) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM messages WHERE task_id = ? AND seq = ?", (task_id, seq))
        return _row(row, _MESSAGE_JSON_FIELDS)

    def list_messages(self, task_id: str, *, after_seq: int = 0, active_only: bool = False, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM messages WHERE task_id = ? AND seq > ?"
        params: list[Any] = [task_id, after_seq]
        if active_only:
            sql += " AND active = 1"
        sql += " ORDER BY seq ASC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [_row(r, _MESSAGE_JSON_FIELDS) for r in self._query(sql, params)]  # type: ignore[misc]

    def update_message(self, task_id: str, seq: int, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_message(task_id, seq)
        for f in _MESSAGE_JSON_FIELDS:
            if f in fields and not isinstance(fields[f], (str, type(None))):
                fields[f] = dumps(fields[f])
        if "active" in fields:
            fields["active"] = 1 if fields["active"] else 0
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE messages SET {sets} WHERE task_id = ? AND seq = ?", (*fields.values(), task_id, seq))
        return self.get_message(task_id, seq)

    def delete_message(self, task_id: str, seq: int) -> None:
        self._exec("DELETE FROM messages WHERE task_id = ? AND seq = ?", (task_id, seq))

    def append_message_content(self, task_id: str, seq: int, suffix: str) -> None:
        """Append text to an existing message (used for the step-budget checkpoint notice)."""
        self._exec(
            "UPDATE messages SET content = COALESCE(content, '') || ? WHERE task_id = ? AND seq = ?",
            (suffix, task_id, seq),
        )

    def last_active_message(self, task_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM messages WHERE task_id = ? AND active = 1 ORDER BY seq DESC LIMIT 1", (task_id,))
        return _row(row, _MESSAGE_JSON_FIELDS)

    def deactivate_messages(self, task_id: str, upto_seq: int) -> int:
        cur = self._exec("UPDATE messages SET active = 0 WHERE task_id = ? AND active = 1 AND seq <= ?", (task_id, upto_seq))
        return cur.rowcount

    # --- events ----------------------------------------------------------
    def add_event(self, task_id: str | None, type_: str, payload: dict | None = None) -> dict[str, Any]:
        cur = self._exec(
            "INSERT INTO events (task_id, type, payload, created_at) VALUES (?, ?, ?, ?)",
            (task_id, type_, dumps(payload) if payload is not None else None, now()),
        )
        return {"id": cur.lastrowid, "task_id": task_id, "type": type_, "payload": payload, "created_at": now()}

    def list_events(self, task_id: str | None, *, after_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        if task_id:
            rows = self._query("SELECT * FROM events WHERE task_id = ? AND id > ? ORDER BY id ASC LIMIT ?", (task_id, after_id, limit))
        else:
            rows = self._query("SELECT * FROM events WHERE id > ? ORDER BY id ASC LIMIT ?", (after_id, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = loads(d.get("payload"), None)
            out.append(d)
        return out

    # --- approvals -------------------------------------------------------
    def create_approval(self, task_id: str, tool_call_id: str, tool: str, args: dict, preview: dict | None) -> dict[str, Any]:
        aid = new_id("apr")
        self._exec(
            "INSERT INTO approvals (id, task_id, tool_call_id, tool, args, preview, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
            (aid, task_id, tool_call_id, tool, dumps(args), dumps(preview) if preview else None, now()),
        )
        return self.get_approval(aid)  # type: ignore[return-value]

    def _approval_row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        d = _row(row)
        if d:
            d["args"] = loads(d.get("args"), {})
            d["preview"] = loads(d.get("preview"), None)
        return d

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        return self._approval_row(self._one("SELECT * FROM approvals WHERE id = ?", (approval_id,)))

    def update_approval(self, approval_id: str, status: str, reason: str | None = None) -> dict[str, Any] | None:
        self._exec("UPDATE approvals SET status = ?, reason = ?, decided_at = ? WHERE id = ?", (status, reason, now(), approval_id))
        return self.get_approval(approval_id)

    def pending_approvals(self, task_id: str) -> list[dict[str, Any]]:
        rows = self._query("SELECT * FROM approvals WHERE task_id = ? AND status = 'pending' ORDER BY created_at", (task_id,))
        return [self._approval_row(r) for r in rows]  # type: ignore[misc]

    # --- questions -------------------------------------------------------
    def create_question(self, task_id: str, tool_call_id: str, question: str, options: list[str] | None) -> dict[str, Any]:
        qid = new_id("q")
        self._exec(
            "INSERT INTO questions (id, task_id, tool_call_id, question, options, status, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (qid, task_id, tool_call_id, question, dumps(options) if options else None, now()),
        )
        return self.get_question(qid)  # type: ignore[return-value]

    def get_question(self, qid: str) -> dict[str, Any] | None:
        d = _row(self._one("SELECT * FROM questions WHERE id = ?", (qid,)))
        if d:
            d["options"] = loads(d.get("options"), None)
        return d

    def answer_question(self, qid: str, answer: str) -> dict[str, Any] | None:
        self._exec("UPDATE questions SET status = 'answered', answer = ?, answered_at = ? WHERE id = ?", (answer, now(), qid))
        return self.get_question(qid)

    def pending_questions(self, task_id: str) -> list[dict[str, Any]]:
        out = []
        for r in self._query("SELECT * FROM questions WHERE task_id = ? AND status = 'pending' ORDER BY created_at", (task_id,)):
            d = dict(r)
            d["options"] = loads(d.get("options"), None)
            out.append(d)
        return out

    def cancel_pending_questions(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.pending_questions(task_id)
        for q in rows:
            self._exec("UPDATE questions SET status = 'cancelled', answered_at = ? WHERE id = ?", (now(), q["id"]))
        return rows

    def cancel_all_pending(self) -> None:
        ts = now()
        self._exec("UPDATE approvals SET status = 'cancelled', decided_at = ? WHERE status = 'pending'", (ts,))
        self._exec("UPDATE questions SET status = 'cancelled', answered_at = ? WHERE status = 'pending'", (ts,))

    # --- usage -----------------------------------------------------------
    def log_usage(self, task_id: str | None, purpose: str, provider_id: str, model: str, usage: dict, latency_ms: int | None, cost_usd: float) -> None:
        self._exec(
            """INSERT INTO usage_log (task_id, purpose, provider_id, model, input_tokens, cached_tokens, output_tokens, cost_usd, latency_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                purpose,
                provider_id,
                model,
                int(usage.get("input_tokens") or 0),
                int(usage.get("cached_tokens") or 0),
                int(usage.get("output_tokens") or 0),
                float(cost_usd or 0),
                latency_ms,
                now(),
            ),
        )

    # --- accepted hunks --------------------------------------------------
    def accept_hunks(self, task_id: str, path: str, hashes: Iterable[str]) -> None:
        ts = now()
        for h in hashes:
            self._exec("INSERT OR IGNORE INTO accepted_hunks (task_id, path, hunk_hash, created_at) VALUES (?, ?, ?, ?)", (task_id, path, h, ts))

    def accepted_hunks(self, task_id: str) -> set[tuple[str, str]]:
        rows = self._query("SELECT path, hunk_hash FROM accepted_hunks WHERE task_id = ?", (task_id,))
        return {(r["path"], r["hunk_hash"]) for r in rows}

    # --- learnings -------------------------------------------------------
    def add_learning(self, task_id: str | None, kind: str, summary: str, payload: dict, status: str, source: str = "reflection") -> dict[str, Any]:
        cur = self._exec(
            "INSERT INTO learnings (task_id, kind, summary, payload, status, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task_id, kind, summary, dumps(payload), status, source, now()),
        )
        return self.get_learning(cur.lastrowid)  # type: ignore[return-value]

    def _learning_row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        d = _row(row)
        if d:
            d["payload"] = loads(d.get("payload"), {})
            d["result"] = loads(d.get("result"), None)
        return d

    def get_learning(self, lid: int) -> dict[str, Any] | None:
        return self._learning_row(self._one("SELECT * FROM learnings WHERE id = ?", (lid,)))

    def list_learnings(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status:
            rows = self._query("SELECT * FROM learnings WHERE status = ? ORDER BY id DESC LIMIT ?", (status, limit))
        else:
            rows = self._query("SELECT * FROM learnings ORDER BY id DESC LIMIT ?", (limit,))
        return [self._learning_row(r) for r in rows]  # type: ignore[misc]

    def update_learning(self, lid: int, **fields: Any) -> dict[str, Any] | None:
        for f in ("payload", "result"):
            if f in fields and fields[f] is not None and not isinstance(fields[f], str):
                fields[f] = dumps(fields[f])
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE learnings SET {sets} WHERE id = ?", (*fields.values(), lid))
        return self.get_learning(lid)

    # --- memory history --------------------------------------------------
    def add_memory_history(self, target: str, content: str, source: str, task_id: str | None = None, learning_id: int | None = None) -> int:
        cur = self._exec(
            "INSERT INTO memory_history (target, content, source, task_id, learning_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (target, content, source, task_id, learning_id, now()),
        )
        return int(cur.lastrowid)

    def list_memory_history(self, target: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if target:
            rows = self._query("SELECT * FROM memory_history WHERE target = ? ORDER BY id DESC LIMIT ?", (target, limit))
        else:
            rows = self._query("SELECT * FROM memory_history ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def get_memory_history(self, hid: int) -> dict[str, Any] | None:
        return _row(self._one("SELECT * FROM memory_history WHERE id = ?", (hid,)))

    # --- kv --------------------------------------------------------------
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self._one("SELECT value FROM kv WHERE key = ?", (key,))
        return loads(row["value"], default) if row else default

    def kv_set(self, key: str, value: Any) -> None:
        self._exec("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, dumps(value)))

    # --- debug capture (request/response log per task) -------------------
    @staticmethod
    def _debug_row(row: sqlite3.Row | None, *, payload: bool = True) -> dict[str, Any] | None:
        if row is None:
            return None
        out = dict(row)
        req = out.pop("request", "")
        res = out.pop("response", "")
        if payload:
            out["request"] = loads(req, None)
            out["response"] = loads(res, None)
            out["request_chars"] = len(req)
            out["response_chars"] = len(res)
        return out

    def add_debug_entry(
        self,
        task_id: str,
        *,
        purpose: str = "main",
        provider_id: str = "",
        model: str = "",
        attempt: int = 1,
        latency_ms: int = 0,
        status: str = "ok",
        request: Any = None,
        response: Any = None,
        max_entries: int = 30,
    ) -> dict[str, Any] | None:
        eid = new_id("dbg", 4)
        req_text = request if isinstance(request, str) else dumps(request if request is not None else {})
        res_text = response if isinstance(response, str) else dumps(response if response is not None else {})
        self._exec(
            "INSERT INTO debug_log (id, task_id, created_at, purpose, provider_id, model, attempt, latency_ms, status, request, response, request_chars, response_chars) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (eid, task_id, now(), str(purpose or "main"), str(provider_id or ""), str(model or ""), int(attempt or 1),
             int(latency_ms or 0), str(status or "ok"), req_text, res_text, len(req_text), len(res_text)),
        )
        if max_entries and int(max_entries) > 0:
            stale = self._query(
                "SELECT id FROM debug_log WHERE task_id = ? ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?",
                (task_id, int(max_entries)),
            )
            for r in stale:
                self._exec("DELETE FROM debug_log WHERE id = ?", (r["id"],))
        return self._debug_row(self._one("SELECT * FROM debug_log WHERE id = ?", (eid,)))

    def list_debug_entries(self, task_id: str, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT id, task_id, created_at, purpose, provider_id, model, attempt, latency_ms, status, request_chars, response_chars "
            "FROM debug_log WHERE task_id = ? ORDER BY created_at ASC, rowid ASC LIMIT ?",
            (task_id, int(limit)),
        )
        return [dict(r) for r in rows]

    def get_debug_entry(self, task_id: str, entry_id: str) -> dict[str, Any] | None:
        return self._debug_row(self._one("SELECT * FROM debug_log WHERE task_id = ? AND id = ?", (task_id, entry_id)))

    def clear_debug_entries(self, task_id: str) -> int:
        cur = self._exec("DELETE FROM debug_log WHERE task_id = ?", (task_id,))
        return int(cur.rowcount or 0)
