"""Runtime: task lifecycle, parallel workers, approvals, questions, title, learning.

One Runtime instance owns all stores and drives every task. Each running task has its
own asyncio worker (``TaskSession``), so many tasks stream and call tools in parallel.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from .agents import Agent, AgentStore
from .agent.compact import compact_task
from .agent.context import build_chat_request, context_snapshot
from .agent.learning import run_reflection
from .agent.prompt import build_epoch_payload
from .approval import add_rule, needs_approval, remember_rule_for
from .aux import aux_complete
from .changes import ChangeTracker
from .config import SettingsError, SettingsManager
from .db import Database
from .diffutil import parse_unified_diff, public_file, unified_diff_text
from .events import EventBus
from .mcp.manager import MCPManager
from .memory.store import MemoryStore
from .paths import Paths
from .providers.base import ProviderError, compute_cost, empty_usage
from .providers.registry import get_client
from .review import ReviewService
from .skills.store import SkillStore
from .tools.custom import CustomToolStore, run_custom_tool
from .tools.executor import ToolContext, execute_builtin
from .tools.schemas import BUILTIN_TOOL_NAMES, BUILTIN_TOOLS, READ_ONLY_TOOLS, tools_for_agent
from .util import dumps, ensure_within, new_id, now, sha256_text

logger = logging.getLogger("salfa.runtime")

# Files-tab editor + project search limits (parameters of the product, not secrets).
WORKFILE_MAX_WRITE = 2_000_000
SEARCH_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".nuxt",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".idea", ".vscode", ".cache", ".salfa", "target",
}
SEARCH_MAX_FILE_BYTES = 1_500_000


class StepLimitExceeded(Exception):
    pass


class TaskSession:
    """Runtime state + worker for one task."""

    def __init__(self, rt: "Runtime", task_id: str):
        self.rt = rt
        self.task_id = task_id
        self.worker: asyncio.Task | None = None
        self.stop_requested = False
        self.live: dict[str, Any] | None = None
        self.steps_since_turn = 0

    def is_running(self) -> bool:
        return self.worker is not None and not self.worker.done()

    def start(self) -> None:
        if self.is_running():
            return
        self.stop_requested = False
        self.steps_since_turn = 0
        self.worker = asyncio.create_task(self._main(), name=f"salfa-worker-{self.task_id}")

    async def stop(self) -> None:
        self.stop_requested = True
        worker = self.worker
        if worker and not worker.done():
            worker.cancel()
            try:
                await worker
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # worker main loop
    # ------------------------------------------------------------------
    async def _main(self) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        try:
            rt.set_status(task_id, "running")
            while not self.stop_requested:
                self._promote_steers()
                last = db.last_active_message(task_id)
                if last is None or (last["role"] == "assistant" and not last.get("tool_calls")):
                    if not self._promote_queued():
                        break
                    self.steps_since_turn = 0
                    continue
                await self._step_once()
                self.steps_since_turn += 1
                max_steps = int(rt.settings.agent.max_steps or 100)
                if self.steps_since_turn >= max_steps:
                    raise StepLimitExceeded(f"Reached the step limit ({max_steps}) for this turn. Send a message to continue.")
            if not self.stop_requested:
                rt.set_status(task_id, "idle")
        except asyncio.CancelledError:
            rt.on_worker_cancelled(task_id)
        except StepLimitExceeded as exc:
            rt.fail_run(task_id, str(exc), "step_limit")
        except ProviderError as exc:
            rt.fail_run(task_id, exc.message, exc.code, retryable=exc.retryable, detail=exc.detail)
        except Exception as exc:  # noqa: BLE001
            logger.exception("task worker crashed")
            rt.fail_run(task_id, f"Unexpected error: {exc}", "internal")
        finally:
            rt.after_worker(task_id, self)

    def _promote(self, msg: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any] | None:
        """Activate an inactive (queued/steer) message and move it to the end of the transcript."""
        db = self.rt.db
        task_id = self.task_id
        new_msg = db.add_message(task_id, "user", msg["content"], meta=meta, active=True, epoch=msg.get("epoch"))
        db.delete_message(task_id, msg["seq"])
        self.rt.emit(task_id, "message.deleted", {"seq": msg["seq"]})
        self.rt.emit(task_id, "message.created", {"message": new_msg})
        return new_msg

    def _promote_steers(self) -> int:
        promoted = 0
        for m in self.rt.db.list_messages(self.task_id):
            meta = m.get("meta") or {}
            if not m["active"] and meta.get("steer") and meta.get("pending"):
                self._promote(m, {**meta, "pending": False, "promoted_at": now()})
                promoted += 1
        return promoted

    def _promote_queued(self) -> bool:
        for m in self.rt.db.list_messages(self.task_id):
            meta = m.get("meta") or {}
            if not m["active"] and meta.get("queued"):
                self._promote(m, {**meta, "queued": False, "promoted_at": now()})
                return True
        return False

    # ------------------------------------------------------------------
    # one model step (+ tool batch)
    # ------------------------------------------------------------------
    async def _step_once(self) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        task = db.get_task(task_id)
        if task is None:
            raise ProviderError("Task no longer exists.", code="task_missing")
        settings = rt.settings
        agent = rt.agent_for(task)
        msgs = db.list_messages(task_id, active_only=True)

        if settings.agent.compaction.enabled and msgs:
            snap = context_snapshot(task, settings, agent, msgs)
            if snap["auto_compact"]:
                try:
                    await compact_task(rt, task)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("auto compaction failed: %s", exc)
                task = db.get_task(task_id) or task
                msgs = db.list_messages(task_id, active_only=True)

        provider_cfg = rt.sm.get_provider_config(task["provider_id"])
        model = provider_cfg.model(task["model"]) if provider_cfg else None
        if provider_cfg is None or model is None:
            raise ProviderError(
                f"Provider '{task['provider_id']}' or model '{task['model']}' is not configured. Pick another model in the task header or fix Settings → Providers.",
                code="model_missing",
            )
        req = build_chat_request(task=task, agent=agent, messages=msgs)
        client = get_client(provider_cfg)

        stream_id = new_id("stream")
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        done: dict[str, Any] | None = None
        attempt = 0
        compact_retry = False
        started = time.time()
        self.live = {"stream_id": stream_id, "content": "", "reasoning": ""}
        rt.emit(task_id, "run.started", {"stream_id": stream_id}, persist=False)

        while True:
            attempt += 1
            text_parts.clear()
            reasoning_parts.clear()
            done = None
            self.live = {"stream_id": stream_id, "content": "", "reasoning": ""}
            try:
                async for ev in client.stream_chat(model, req):
                    etype = ev.get("type")
                    if etype == "text":
                        text_parts.append(ev["text"])
                        self.live["content"] += ev["text"]
                        rt.emit(task_id, "message.delta", {"stream_id": stream_id, "channel": "text", "delta": ev["text"]}, persist=False)
                    elif etype == "reasoning":
                        reasoning_parts.append(ev["text"])
                        self.live["reasoning"] += ev["text"]
                        rt.emit(task_id, "message.delta", {"stream_id": stream_id, "channel": "reasoning", "delta": ev["text"]}, persist=False)
                    elif etype == "done":
                        done = ev
                break
            except ProviderError as exc:
                if exc.code == "context_length" and not compact_retry and settings.agent.compaction.enabled:
                    compact_retry = True
                    try:
                        comp = await compact_task(rt, db.get_task(task_id) or task, manual=True)
                    except Exception:  # noqa: BLE001
                        comp = {"compacted": False}
                    if comp.get("compacted"):
                        task = db.get_task(task_id) or task
                        msgs = db.list_messages(task_id, active_only=True)
                        req = build_chat_request(task=task, agent=agent, messages=msgs)
                        continue
                if exc.retryable and attempt < 3 and not text_parts and not reasoning_parts and not self.stop_requested:
                    rt.emit(task_id, "run.retrying", {"attempt": attempt, "message": exc.message}, persist=False)
                    await asyncio.sleep(min(8.0, 1.5 * attempt))
                    continue
                self.live = None
                raise
            except asyncio.CancelledError:
                # Keep whatever the model had streamed so far as an interrupted message.
                if text_parts or reasoning_parts:
                    msg = db.add_message(
                        task_id, "assistant", "".join(text_parts),
                        reasoning="".join(reasoning_parts) or None,
                        meta={"interrupted": True}, epoch=task.get("prompt_epoch"),
                    )
                    rt.emit(task_id, "message.completed", {"message": msg, "stream_id": stream_id})
                self.live = None
                raise

        self.live = None
        if done is None:
            done = {"finish_reason": "stop", "usage": empty_usage(), "tool_calls": []}
        latency_ms = int((time.time() - started) * 1000)
        usage = done.get("usage") or empty_usage()
        tool_calls = self._normalize_tool_calls(done.get("tool_calls") or [])
        content = "".join(text_parts)
        reasoning = "".join(reasoning_parts) or None
        meta = {
            "finish_reason": done.get("finish_reason") or "stop",
            "latency_ms": latency_ms,
            "provider_id": task["provider_id"],
            "model": task["model"],
        }
        msg = db.add_message(
            task_id, "assistant", content,
            reasoning=reasoning, tool_calls=tool_calls or None, usage=usage, meta=meta, epoch=task.get("prompt_epoch"),
        )
        rt.emit(task_id, "message.completed", {"message": msg, "stream_id": stream_id})
        rt.record_usage(task, usage, purpose="main", latency_ms=latency_ms, model=model)

        if tool_calls:
            for tc in tool_calls:
                if self.stop_requested:
                    break
                await self._handle_tool_call(task, agent, tc)

    @staticmethod
    def _normalize_tool_calls(raw: list[dict[str, Any]]) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for i, tc in enumerate(raw):
            if not isinstance(tc, dict) or not tc.get("name"):
                continue
            tid = str(tc.get("id") or "")
            if not tid or tid in seen:
                tid = new_id("call", 4)
            seen.add(tid)
            args = tc.get("arguments")
            if not isinstance(args, str):
                args = dumps(args if args is not None else {})
            out.append({"id": tid, "name": str(tc["name"]), "arguments": args})
        return out

    # ------------------------------------------------------------------
    # tool handling (approval / ask_user / execution / persistence)
    # ------------------------------------------------------------------
    async def _handle_tool_call(self, task: dict[str, Any], agent: Agent, tc: dict[str, str]) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        settings = rt.settings
        name = tc["name"]
        tool_call_id = tc["id"]
        raw_args = tc.get("arguments") or "{}"
        args: dict[str, Any] = {}
        parse_err: str | None = None
        try:
            parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            if not isinstance(parsed, dict):
                raise ValueError("arguments must be a JSON object")
            args = parsed
        except Exception as exc:  # noqa: BLE001
            parse_err = f"invalid JSON arguments: {exc}"

        rt.emit(task_id, "tool.started", {"tool_call_id": tool_call_id, "name": name, "args": args if not parse_err else {}}, persist=False)

        async def finish(ok: bool, content: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
            m = db.add_message(
                task_id, "tool", content, tool_call_id=tool_call_id, tool_name=name,
                meta={"ok": ok, **(meta or {})}, epoch=task.get("prompt_epoch"),
            )
            rt.emit(task_id, "message.completed", {"message": m})
            return m

        if parse_err:
            await finish(False, f"Tool call rejected: {parse_err}. Provide a JSON object matching the tool schema.")
            return
        if name not in BUILTIN_TOOL_NAMES:
            await finish(
                False,
                f"Unknown tool `{name}`. Only the tools in your tool definitions can be called directly. "
                "For MCP servers and custom tools use the `salfa` CLI: `salfa tool list` then `salfa tool call <name> '<json>'`.",
            )
            return
        if not agent.allows_tool(name):
            await finish(False, f"Tool `{name}` is not enabled for agent '{agent.name}'.")
            return

        if name == "ask_user":
            question = str(args.get("question") or "").strip()
            if not question:
                await finish(False, "ask_user requires a non-empty `question`.")
                return
            raw_options = args.get("options")
            options = [str(o).strip() for o in raw_options if str(o).strip()][:8] if isinstance(raw_options, list) else None
            q = db.create_question(task_id, tool_call_id, question, options or None)
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            rt.pending_questions[q["id"]] = fut
            rt.set_status(task_id, "awaiting_input")
            rt.emit(task_id, "question.requested", {"question": q})
            try:
                answer = await fut
            finally:
                rt.pending_questions.pop(q["id"], None)
            rt.set_status(task_id, "running")
            if answer is None:
                await finish(False, "The question was cancelled before the user answered.", {"cancelled": True})
                return
            db.answer_question(q["id"], answer)
            rt.emit(task_id, "question.resolved", {"question": db.get_question(q["id"])})
            await finish(True, f"User answered: {answer}")
            return

        read_only = name in READ_ONLY_TOOLS
        if needs_approval(settings, task["approval_mode"], name, args, read_only=read_only):
            preview = await asyncio.to_thread(rt.build_preview, task, name, args)
            decision = await rt.request_approval(task, tool_call_id, name, args, preview)
            if decision["decision"] != "allow":
                if decision["decision"] == "cancelled":
                    await finish(False, "The approval request was cancelled.", {"cancelled": True})
                else:
                    reason = (decision.get("reason") or "").strip()
                    text = "The user denied this action."
                    if reason:
                        text += f" Reason: {reason}"
                    text += " Adjust your approach or ask the user what they prefer."
                    await finish(False, text, {"denied": True})
                return
            if decision.get("remember"):
                rule = remember_rule_for(name, args)
                if rule:
                    try:
                        add_rule(rt.sm, rule)
                    except Exception:  # noqa: BLE001
                        logger.warning("could not persist approval rule")

        ctx = rt.tool_context(task)
        result = await execute_builtin(ctx, name, args)
        meta = dict(result.get("meta") or {})
        await finish(bool(result.get("ok")), result.get("content") or "", meta)
        if name in ("write_file", "edit_file", "shell"):
            await asyncio.to_thread(rt.emit_files_changed, task_id)
        elif name == "memory":
            rt.emit(task_id, "memory.updated", {"targets": ["memory", "user"]})


class Runtime:
    def __init__(self, paths: Paths, sm: SettingsManager, db: Database, *, server_url: str = "", token: str = ""):
        self.paths = paths.ensure()
        self.sm = sm
        self.db = db
        self.server_url = server_url
        self.token = token
        self.events = EventBus(db)
        self.agents = AgentStore(paths.agents_dir)
        self.agents.ensure_default()
        self.memory = MemoryStore(paths.memory_dir, limits=self._memory_limits(), db=db)
        self.skills = SkillStore(paths.skills_dir, db=db)
        self.custom_tools = CustomToolStore(paths.tools_dir)
        self.mcp = MCPManager()
        self.tracker = ChangeTracker(paths, db)
        self.review = ReviewService()
        self.sessions: dict[str, TaskSession] = {}
        self.pending_approvals: dict[str, asyncio.Future] = {}
        self.pending_questions: dict[str, asyncio.Future] = {}
        self._bg: set[asyncio.Task] = set()
        self._reflections: dict[str, asyncio.Task] = {}

    @property
    def settings(self):
        return self.sm.settings

    def _memory_limits(self) -> dict[str, int]:
        m = self.sm.settings.memory
        return {"memory": m.memory_char_limit, "user": m.user_char_limit}

    # --- settings hooks --------------------------------------------------
    def on_settings_changed(self) -> None:
        self.memory.limits = self._memory_limits()
        self.mcp.invalidate()

    # --- lifecycle -------------------------------------------------------
    def startup(self) -> None:
        """Cancel stale work left by a previous server process."""
        self.db.reset_running_tasks()
        self.db.cancel_all_pending()

    async def shutdown(self) -> None:
        for session in list(self.sessions.values()):
            await session.stop()
        for t in list(self._bg):
            t.cancel()
        for t in list(self._reflections.values()):
            t.cancel()

    # --- events ----------------------------------------------------------
    def emit(self, task_id: str | None, type_: str, payload: dict[str, Any] | None = None, *, persist: bool = True) -> None:
        self.events.publish(task_id, type_, payload, persist=persist)

    # --- lookups ---------------------------------------------------------
    def task(self, task_id: str) -> dict[str, Any] | None:
        return self.db.get_task(task_id)

    def resolve_agent(self, agent_id: str | None) -> Agent | None:
        if agent_id:
            a = self.agents.get(agent_id)
            if a is not None:
                return a
        return self.agents.get("default") or (self.agents.list() or [None])[0]

    def agent_for(self, task: dict[str, Any]) -> Agent:
        agent = self.resolve_agent(task.get("agent_id"))
        if agent is None:
            raise ProviderError("No agent profiles exist — create one in Agents.", code="no_agent")
        return agent

    def session(self, task_id: str) -> TaskSession:
        s = self.sessions.get(task_id)
        if s is None:
            s = TaskSession(self, task_id)
            self.sessions[task_id] = s
        return s

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return t

    # --- tasks -----------------------------------------------------------
    def create_task(
        self,
        *,
        agent_id: str | None = None,
        workdir: str,
        provider_id: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        approval_mode: str | None = None,
        title: str | None = None,
        send_mode: str | None = None,
    ) -> dict[str, Any]:
        settings = self.settings
        agent = self.resolve_agent(agent_id or "default")
        if agent is None:
            raise ValueError("no agent profiles exist")
        wd = Path(workdir or "").expanduser()
        if not wd.is_dir():
            raise ValueError(f"working directory does not exist: {workdir}")
        wd = wd.resolve()

        if not provider_id or not model:
            ap, am = (None, None)
            if agent.model and "/" in agent.model:
                ap, am = agent.model.split("/", 1)
            provider_id = provider_id or ap or settings.model.provider
            model = model or am or settings.model.model
            if not provider_id or not model:
                provider_id, model = self.sm.default_model()
        if not provider_id or not model:
            raise ValueError("no model configured yet — add a provider and model in Settings → Providers")
        cfg = self.sm.get_provider_config(provider_id)
        if cfg is None:
            raise ValueError(f"unknown provider: {provider_id}")
        mspec = cfg.model(model)
        if mspec is None:
            raise ValueError(f"model '{model}' is not configured on provider '{cfg.name}'")

        eff = reasoning_effort if reasoning_effort is not None else (agent.reasoning_effort if agent.reasoning_effort is not None else settings.agent.reasoning_effort)
        appr = approval_mode if approval_mode in ("ask", "auto", "yolo") else (agent.approval if agent.approval in ("ask", "auto", "yolo") else settings.agent.approval_mode)
        send = send_mode if send_mode in ("queue", "steer") else settings.agent.send_mode

        task = self.db.create_task(
            agent_id=agent.id,
            workdir=str(wd),
            provider_id=provider_id,
            model=model,
            reasoning_effort=eff or None,
            approval_mode=appr,
            send_mode=send,
            title=(title or "New task").strip() or "New task",
            title_source="user" if title else "auto",
            context_window=int(mspec.get("context_window") or 128_000),
        )
        try:
            baseline = self.tracker.init_baseline(task["id"], str(wd))
            self.db.update_task(task["id"], baseline=baseline)
        except Exception as exc:  # noqa: BLE001
            logger.warning("baseline snapshot failed for %s: %s", task["id"], exc)
        self.build_epoch(task["id"], bump=False)
        task = self.db.get_task(task["id"])  # type: ignore[assignment]
        self.emit(task["id"], "task.created", {"task": task})
        return task

    def build_epoch(self, task_id: str, *, bump: bool = True) -> dict[str, Any] | None:
        task = self.db.get_task(task_id)
        if task is None:
            return None
        settings = self.settings
        agent = self.agent_for(task)
        memory_snap = self.memory.snapshot() if settings.memory.enabled else {"memory": "", "user": ""}
        has_git = self.tracker.git_root(task["workdir"]) is not None
        payload = build_epoch_payload(
            agent=agent,
            settings=settings,
            paths=self.paths,
            skills=self.skills,
            memory_snapshot=memory_snap,
            workdir=Path(task["workdir"]),
            approval_mode=task["approval_mode"],
            has_git=has_git,
        )
        cfg = self.sm.get_provider_config(task["provider_id"])
        mspec = cfg.model(task["model"]) if cfg else None
        fields: dict[str, Any] = {
            "system_prompt": payload["system_prompt"],
            "tools_hash": payload["tools_hash"],
            "context_window": int((mspec or {}).get("context_window") or task.get("context_window") or 128_000),
        }
        if bump:
            fields["prompt_epoch"] = int(task.get("prompt_epoch") or 1) + 1
        updated = self.db.update_task(task_id, **fields)
        self.db.kv_set(
            f"epoch_meta:{task_id}",
            {
                "memory_hash": sha256_text(memory_snap.get("memory", "") + "\x00" + memory_snap.get("user", "")),
                "skills_hash": sha256_text(dumps(self.skills.index(disabled=settings.skills.disabled, max_items=999, desc_limit=50))) if settings.skills.enabled else "",
            },
        )
        if updated:
            self.emit(task_id, "task.updated", {"task": updated})
        return updated

    def _epoch_drifted(self, task: dict[str, Any]) -> bool:
        meta = self.db.kv_get(f"epoch_meta:{task['id']}", {}) or {}
        snap = self.memory.snapshot() if self.settings.memory.enabled else {"memory": "", "user": ""}
        mem_hash = sha256_text(snap.get("memory", "") + "\x00" + snap.get("user", ""))
        skills_hash = sha256_text(dumps(self.skills.index(disabled=self.settings.skills.disabled, max_items=999, desc_limit=50))) if self.settings.skills.enabled else ""
        return mem_hash != meta.get("memory_hash") or skills_hash != meta.get("skills_hash")

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        allowed = {"title", "approval_mode", "send_mode", "reasoning_effort"}
        clean: dict[str, Any] = {}
        if "title" in fields and fields["title"] is not None:
            clean["title"] = str(fields["title"]).strip()[:120] or task["title"]
            clean["title_source"] = "user"
        if "approval_mode" in fields and fields["approval_mode"] in ("ask", "auto", "yolo"):
            clean["approval_mode"] = fields["approval_mode"]
        if "send_mode" in fields and fields["send_mode"] in ("queue", "steer"):
            clean["send_mode"] = fields["send_mode"]
        if "reasoning_effort" in fields:
            clean["reasoning_effort"] = fields["reasoning_effort"] or None
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"cannot update: {', '.join(sorted(unknown))}")
        updated = self.db.update_task(task_id, **clean)
        if updated:
            self.emit(task_id, "task.updated", {"task": updated})
        return updated  # type: ignore[return-value]

    def switch_model(self, task_id: str, provider_id: str, model_id: str, reasoning_effort: str | None = "__keep__") -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        cfg = self.sm.get_provider_config(provider_id)
        if cfg is None:
            raise ValueError(f"unknown provider: {provider_id}")
        mspec = cfg.model(model_id)
        if mspec is None:
            raise ValueError(f"model '{model_id}' is not configured on provider '{cfg.name}'")
        fields: dict[str, Any] = {
            "provider_id": provider_id,
            "model": model_id,
            "context_window": int(mspec.get("context_window") or 128_000),
        }
        if reasoning_effort != "__keep__":
            fields["reasoning_effort"] = reasoning_effort or None
        updated = self.db.update_task(task_id, **fields)
        if updated:
            self.emit(task_id, "task.updated", {"task": updated})
        return updated  # type: ignore[return-value]

    async def delete_task(self, task_id: str) -> None:
        session = self.sessions.pop(task_id, None)
        if session:
            await session.stop()
        ref = self._reflections.pop(task_id, None)
        if ref and not ref.done():
            ref.cancel()
        import shutil

        shutil.rmtree(self.paths.snapshots_dir / task_id, ignore_errors=True)
        self.db.delete_task(task_id)
        self.emit(task_id, "task.deleted", {"task_id": task_id})

    # --- messaging -------------------------------------------------------
    async def send_message(self, task_id: str, text: str, mode: str | None = None) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        text = (text or "").strip()
        if not text:
            raise ValueError("message is empty")
        session = self.session(task_id)
        if session.is_running():
            effective = mode if mode in ("steer", "queue") else task["send_mode"]
            if effective == "steer":
                msg = self.db.add_message(task_id, "user", text, meta={"steer": True, "pending": True}, active=False, epoch=task.get("prompt_epoch"))
                self.emit(task_id, "message.created", {"message": msg})
                return {"seq": msg["seq"], "mode": "steer"}
            msg = self.db.add_message(task_id, "user", text, meta={"queued": True}, active=False, epoch=task.get("prompt_epoch"))
            self.emit(task_id, "message.created", {"message": msg})
            return {"seq": msg["seq"], "mode": "queue"}

        # Idle: optionally start a new prompt epoch so memory/skill changes apply immediately.
        if self.settings.memory.refresh == "new_epoch" and self._epoch_drifted(task):
            task = self.build_epoch(task_id) or task
        had_user = any(m["role"] == "user" for m in self.db.list_messages(task_id, active_only=True))
        msg = self.db.add_message(task_id, "user", text, active=True, epoch=task.get("prompt_epoch"))
        self.emit(task_id, "message.created", {"message": msg})
        if not had_user and task.get("title_source") == "auto":
            self.schedule_title(task_id, text)
        session.start()
        return {"seq": msg["seq"], "mode": "sent"}

    async def stop_task(self, task_id: str) -> dict[str, Any]:
        session = self.sessions.get(task_id)
        if session and session.is_running():
            await session.stop()
        return {"ok": True, "status": (self.db.get_task(task_id) or {}).get("status", "idle")}

    async def resume_task(self, task_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        self.repair_dangling_tool_calls(task_id)
        session = self.session(task_id)
        if session.is_running():
            return {"ok": False, "error": "task is already running"}
        self.db.update_task(task_id, status="running", error=None)
        self.emit(task_id, "task.updated", {"task": self.db.get_task(task_id)})
        session.start()
        return {"ok": True}

    async def promote_queued(self, task_id: str, seq: int) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        msg = self.db.get_message(task_id, seq)
        if msg is None:
            raise ValueError("message not found")
        meta = msg.get("meta") or {}
        if msg["active"] or not (meta.get("queued") or meta.get("steer")):
            return {"ok": False, "error": "message is not queued"}
        session = self.session(task_id)
        if session.is_running():
            return {"ok": False, "error": "task is running — wait or stop it first"}
        meta = {**meta, "queued": False, "pending": False}
        new_msg = self.db.add_message(task_id, "user", msg["content"], meta=meta, active=True, epoch=msg.get("epoch"))
        self.db.delete_message(task_id, seq)
        self.emit(task_id, "message.deleted", {"seq": seq})
        self.emit(task_id, "message.created", {"message": new_msg})
        self.db.update_task(task_id, status="running", error=None)
        self.emit(task_id, "task.updated", {"task": self.db.get_task(task_id)})
        session.start()
        return {"ok": True}

    def delete_queued(self, task_id: str, seq: int) -> dict[str, Any]:
        msg = self.db.get_message(task_id, seq)
        if msg is None or msg["active"]:
            return {"ok": False, "error": "message cannot be removed"}
        meta = msg.get("meta") or {}
        if not (meta.get("queued") or meta.get("steer")):
            return {"ok": False, "error": "message is not queued"}
        self.db.delete_message(task_id, seq)
        self.emit(task_id, "message.deleted", {"seq": seq})
        return {"ok": True}

    # --- approvals & questions -------------------------------------------
    def build_preview(self, task: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
        workdir = Path(task["workdir"])
        try:
            if name == "shell":
                return {"kind": "command", "command": str(args.get("command") or "")}
            if name in ("write_file", "edit_file"):
                rel = str(args.get("path") or "")
                target = ensure_within(workdir, Path(rel))
                old_text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
                if name == "write_file":
                    new_text = str(args.get("content") or "")
                    status = "A" if not target.exists() else "M"
                else:
                    old_s = str(args.get("old_string") or "")
                    new_s = str(args.get("new_string") or "")
                    if not old_s or old_s not in old_text:
                        return {"kind": "replace", "path": rel, "old_string": old_s[:2000], "new_string": new_s[:2000], "note": "old_string not found in the current file"}
                    new_text = old_text.replace(old_s, new_s) if args.get("replace_all") else old_text.replace(old_s, new_s, 1)
                    status = "M"
                if len(old_text) + len(new_text) > 400_000:
                    return {"kind": "summary", "path": rel, "note": f"Large file ({len(new_text)} chars) — expand to review in Changes.", "old_chars": len(old_text), "new_chars": len(new_text)}
                parsed = parse_unified_diff(unified_diff_text(old_text, new_text, rel))
                files = [public_file(f) for f in parsed] if parsed else []
                if files:
                    files[0]["status"] = status
                return {"kind": "diff", "path": rel, "files": files[:1], "created": status == "A"}
            if name == "memory":
                return {"kind": "memory", "operations": args.get("operations") or [{"action": args.get("action"), "target": args.get("target") or "memory", "content": args.get("content"), "old_text": args.get("old_text")}]}
        except Exception as exc:  # noqa: BLE001
            return {"kind": "args", "args": args, "note": str(exc)}
        return {"kind": "args", "args": args}

    async def request_approval(self, task: dict[str, Any], tool_call_id: str, tool: str, args: dict[str, Any], preview: dict[str, Any] | None = None) -> dict[str, Any]:
        db = self.db
        task_id = task["id"]
        approval = db.create_approval(task_id, tool_call_id, tool, args, preview)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending_approvals[approval["id"]] = fut
        self.set_status(task_id, "awaiting_approval")
        self.emit(task_id, "approval.requested", {"approval": approval})
        try:
            decision = await fut
        finally:
            self.pending_approvals.pop(approval["id"], None)
        status = "allowed" if decision["decision"] == "allow" else ("cancelled" if decision["decision"] == "cancelled" else "denied")
        db.update_approval(approval["id"], status, decision.get("reason"))
        self.emit(task_id, "approval.resolved", {"approval": db.get_approval(approval["id"])})
        fresh = self.db.get_task(task_id)
        if fresh and fresh["status"] == "awaiting_approval":
            self.set_status(task_id, "running")
        return decision

    def resolve_approval(self, approval_id: str, decision: str, reason: str | None = None, remember: bool = False) -> dict[str, Any]:
        fut = self.pending_approvals.get(approval_id)
        if fut is None or fut.done():
            raise ValueError("This approval request is no longer pending.")
        if decision not in ("allow", "deny"):
            raise ValueError("decision must be 'allow' or 'deny'")
        fut.set_result({"decision": decision, "reason": reason, "remember": bool(remember)})
        return {"ok": True}

    def resolve_question(self, question_id: str, answer: str) -> dict[str, Any]:
        fut = self.pending_questions.get(question_id)
        if fut is None or fut.done():
            raise ValueError("This question is no longer pending.")
        fut.set_result((answer or "").strip() or "(no answer)")
        return {"ok": True}

    # --- worker callbacks ------------------------------------------------
    def set_status(self, task_id: str, status: str, error: str | None = None) -> None:
        fields: dict[str, Any] = {"status": status}
        if error is not None:
            fields["error"] = error
        elif status in ("running", "idle"):
            fields["error"] = None
        task = self.db.update_task(task_id, **fields)
        if task:
            self.emit(task_id, "task.updated", {"task": task})

    def fail_run(self, task_id: str, message: str, code: str, *, retryable: bool = False, detail: str = "") -> None:
        self.set_status(task_id, "error", error=message)
        self.emit(task_id, "run.error", {"task_id": task_id, "message": message, "code": code, "retryable": retryable, "detail": detail[:2000]})

    def after_worker(self, task_id: str, session: TaskSession) -> None:
        task = self.db.get_task(task_id)
        session.worker = None
        session.live = None
        if task is None:
            return
        self.emit(task_id, "run.finished", {"task_id": task_id, "status": task["status"]})
        cfg = self.settings.learning
        stopped = session.stop_requested
        session.stop_requested = False
        if task["status"] == "idle" and not stopped and cfg.mode != "off" and cfg.trigger != "manual":
            self.schedule_reflection(task_id)

    def on_worker_cancelled(self, task_id: str) -> None:
        """Clean up DB state after a Stop / cancellation."""
        db = self.db
        for approval in db.pending_approvals(task_id):
            fut = self.pending_approvals.pop(approval["id"], None)
            if fut and not fut.done():
                fut.cancel()
            updated = db.update_approval(approval["id"], "cancelled", "Task stopped by the user")
            self.emit(task_id, "approval.resolved", {"approval": updated})
        for q in db.cancel_pending_questions(task_id):
            fut = self.pending_questions.pop(q["id"], None)
            if fut and not fut.done():
                fut.cancel()
            self.emit(task_id, "question.resolved", {"question": db.get_question(q["id"])})
        # Pending steering messages become queued so nothing is lost.
        for m in db.list_messages(task_id):
            meta = m.get("meta") or {}
            if not m["active"] and meta.get("steer") and meta.get("pending"):
                updated = db.update_message(task_id, m["seq"], meta={**meta, "pending": False, "queued": True})
                if updated:
                    self.emit(task_id, "message.updated", {"message": updated})
        self.repair_dangling_tool_calls(task_id)
        self.set_status(task_id, "idle")

    def repair_dangling_tool_calls(self, task_id: str) -> None:
        msgs = self.db.list_messages(task_id, active_only=True)
        i = 0
        while i < len(msgs):
            m = msgs[i]
            if m["role"] == "assistant" and m.get("tool_calls"):
                seen: set[str] = set()
                j = i + 1
                while j < len(msgs) and msgs[j]["role"] == "tool":
                    seen.add(msgs[j].get("tool_call_id") or "")
                    j += 1
                for tc in m["tool_calls"]:
                    if (tc.get("id") or "") not in seen:
                        newm = self.db.add_message(
                            task_id, "tool", "Tool call was interrupted before it produced a result.",
                            tool_call_id=tc.get("id"), tool_name=tc.get("name"),
                            meta={"interrupted": True, "ok": False}, epoch=m.get("epoch"),
                        )
                        self.emit(task_id, "message.completed", {"message": newm})
                i = j
            else:
                i += 1

    def record_usage(self, task: dict[str, Any], usage: dict[str, int], *, purpose: str = "main", latency_ms: int | None = None, model: dict[str, Any] | None = None) -> None:
        cost = compute_cost(model, usage)
        self.db.log_usage(task["id"], purpose, task["provider_id"], task["model"], usage, latency_ms, cost)
        if purpose != "main":
            return
        ti = int(task.get("tokens_in") or 0) + int(usage.get("input_tokens") or 0)
        tc = int(task.get("tokens_cached") or 0) + int(usage.get("cached_tokens") or 0)
        to = int(task.get("tokens_out") or 0) + int(usage.get("output_tokens") or 0)
        total_cost = float(task.get("cost_usd") or 0) + cost
        ctx_tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
        last = {
            **usage,
            "latency_ms": latency_ms,
            "cost_usd": round(cost, 6),
            "cache_rate": (usage.get("cached_tokens", 0) / usage["input_tokens"]) if usage.get("input_tokens") else 0.0,
        }
        updated = self.db.update_task(
            task["id"], tokens_in=ti, tokens_cached=tc, tokens_out=to, cost_usd=total_cost, context_tokens=ctx_tokens, last_usage=last,
        )
        if updated:
            self.emit(
                task["id"],
                "usage.updated",
                {
                    "task_id": task["id"],
                    "tokens_in": ti,
                    "tokens_cached": tc,
                    "tokens_out": to,
                    "cost_usd": total_cost,
                    "context_tokens": ctx_tokens,
                    "context_window": updated["context_window"],
                    "last_usage": last,
                    "task": updated,
                },
                persist=False,
            )

    def emit_files_changed(self, task_id: str) -> None:
        task = self.db.get_task(task_id)
        if task is None:
            return
        try:
            data = self.tracker.changes(task, include_accepted=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("changes computation failed: %s", exc)
            return
        light = [{"path": f["path"], "status": f["status"], "adds": f["adds"], "dels": f["dels"]} for f in data["files"]]
        self.emit(task_id, "files.changed", {"task_id": task_id, "summary": data["summary"], "files": light, "rev": now()})

    # --- title -----------------------------------------------------------
    def schedule_title(self, task_id: str, first_text: str) -> None:
        self._spawn(self._generate_title(task_id, first_text))

    async def _generate_title(self, task_id: str, text: str) -> None:
        try:
            task = self.db.get_task(task_id)
            if task is None or task["title_source"] != "auto":
                return
            title = ""
            try:
                out = await aux_complete(
                    self.sm, "title", task,
                    system="You write short, specific titles for coding tasks. Reply with a title of at most 6 words — no quotes, no trailing period, no explanation.",
                    user_text=text[:1500],
                    max_tokens=40,
                )
                raw = (out.get("text") or "").strip()
                raw = raw.splitlines()[0] if raw else ""
                raw = raw.strip(" \"'`#*-").rstrip(".").strip()
                title = raw[:60]
                if out.get("usage"):
                    self.db.log_usage(task_id, "title", out.get("provider_id") or "", out.get("model_id") or "", out["usage"], None, 0.0)
            except Exception as exc:  # noqa: BLE001
                logger.info("title generation fell back: %s", exc)
            fresh = self.db.get_task(task_id)
            if fresh is None or fresh["title_source"] != "auto":
                return
            if not title:
                collapsed = re.sub(r"\s+", " ", text).strip()
                title = (collapsed[:44].rstrip() + "…") if len(collapsed) > 44 else (collapsed or "New task")
            updated = self.db.update_task(task_id, title=title)
            if updated:
                self.emit(task_id, "task.updated", {"task": updated})
        except Exception:  # noqa: BLE001
            logger.exception("title generation failed")

    # --- learning --------------------------------------------------------
    def schedule_reflection(self, task_id: str) -> None:
        existing = self._reflections.get(task_id)
        if existing and not existing.done():
            return
        t = self._spawn(self._reflection_bg(task_id))
        self._reflections[task_id] = t

    async def _reflection_bg(self, task_id: str) -> None:
        try:
            task = self.db.get_task(task_id)
            if task is None:
                return
            await run_reflection(self, task, scope="turn")
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            logger.exception("reflection failed")
        finally:
            if self._reflections.get(task_id) is asyncio.current_task():
                self._reflections.pop(task_id, None)

    async def learn_now(self, task_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        session = self.sessions.get(task_id)
        if session and session.is_running():
            return {"ok": False, "error": "wait for the task to finish its current run"}
        return await run_reflection(self, task, scope="task", explicit=True)

    # --- tools (catalog + CLI bridge) ------------------------------------
    def tool_context(self, task: dict[str, Any]) -> ToolContext:
        return ToolContext(
            workdir=Path(task["workdir"]),
            task_id=task["id"],
            settings=self.settings,
            memory=self.memory,
            skills=self.skills,
            server_url=self.server_url,
            token=self.token,
            bin_dir=self.paths.bin_dir,
            salfa_home=self.paths.home,
        )

    async def tool_catalog(self, agent: Agent | None, *, discover: bool = True) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in BUILTIN_TOOLS:
            fn = t["function"]
            if agent is not None and not agent.allows_tool(fn["name"]):
                continue
            out.append({"name": fn["name"], "description": fn["description"], "source": "builtin", "read_only": fn["name"] in READ_ONLY_TOOLS, "input_schema": fn["parameters"]})
        for ct in self.custom_tools.list():
            if agent is not None and not agent.allows_custom_tool(ct["name"]):
                continue
            out.append({"name": ct["name"], "description": ct["description"], "source": "custom", "read_only": ct["read_only"], "input_schema": ct["params"]})
        for sid, cfg in self.settings.mcp_servers.items():
            if not cfg.enabled:
                continue
            if agent is not None and not agent.allows_mcp(sid):
                continue
            entry = await self.mcp.discover(sid, cfg) if discover else self.mcp.cached(sid)
            if not entry or not entry.get("ok"):
                continue
            for t in entry.get("tools", []):
                out.append(
                    {
                        "name": f"mcp.{sid}.{t['name']}",
                        "description": t.get("description") or "",
                        "source": "mcp",
                        "server": sid,
                        "read_only": bool(t.get("read_only")),
                        "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
                    }
                )
        return out

    async def lookup_tool(self, agent: Agent | None, name: str) -> dict[str, Any] | None:
        for t in await self.tool_catalog(agent):
            if t["name"] == name:
                return t
        return None

    async def call_extra_tool(self, task: dict[str, Any], tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a custom or MCP tool on behalf of the task (used by the `salfa` CLI bridge)."""
        agent = self.agent_for(task)
        args = args if isinstance(args, dict) else {}
        if tool.startswith("mcp."):
            rest = tool[4:]
            sid, _, tool_name = rest.partition(".")
            cfg = self.settings.mcp_servers.get(sid)
            if cfg is None or not cfg.enabled:
                return {"ok": False, "content": f"MCP server '{sid}' is not configured or disabled."}
            if not agent.allows_mcp(sid):
                return {"ok": False, "content": f"MCP server '{sid}' is not enabled for agent '{agent.name}'."}
            entry = await self.mcp.discover(sid, cfg)
            spec = next((t for t in entry.get("tools", []) if t["name"] == tool_name), None) if entry.get("ok") else None
            read_only = bool(spec.get("read_only")) if spec else False
            if needs_approval(self.settings, task["approval_mode"], tool, args, read_only=read_only):
                decision = await self.request_approval(task, new_id("cli", 4), tool, args, {"kind": "tool", "name": tool, "args": args})
                if decision["decision"] != "allow":
                    reason = (decision.get("reason") or "").strip()
                    return {"ok": False, "content": "The user denied this tool call." + (f" Reason: {reason}" if reason else ""), "denied": True}
                if decision.get("remember"):
                    add_rule(self.sm, {"tool": tool})
            return await self.mcp.call(sid, cfg, tool_name, args)

        ct = self.custom_tools.get(tool)
        if ct is None:
            return {"ok": False, "content": f"Unknown tool: {tool}. Run `salfa tool list` to see available tools."}
        if not agent.allows_custom_tool(ct["name"]):
            return {"ok": False, "content": f"Custom tool '{tool}' is not enabled for agent '{agent.name}'."}
        if needs_approval(self.settings, task["approval_mode"], tool, args, read_only=bool(ct.get("read_only"))):
            decision = await self.request_approval(task, new_id("cli", 4), tool, args, {"kind": "tool", "name": tool, "args": args})
            if decision["decision"] != "allow":
                reason = (decision.get("reason") or "").strip()
                return {"ok": False, "content": "The user denied this tool call." + (f" Reason: {reason}" if reason else ""), "denied": True}
            if decision.get("remember"):
                add_rule(self.sm, {"tool": tool})
        return await run_custom_tool(ct, args, workdir=Path(task["workdir"]))

    # --- detail snapshot -------------------------------------------------
    def recent_dirs(self) -> list[str]:
        items = self.db.kv_get("recent_dirs", []) or []
        return [p for p in items if isinstance(p, str)]

    def touch_recent_dir(self, path: str) -> None:
        if not path:
            return
        items = [p for p in self.recent_dirs() if p != path]
        items.insert(0, str(path))
        self.db.kv_set("recent_dirs", items[:12])

    def task_detail(self, task_id: str) -> dict[str, Any] | None:
        task = self.db.get_task(task_id)
        if task is None:
            return None
        session = self.sessions.get(task_id)
        return {
            "task": task,
            "messages": self.db.list_messages(task_id),
            "pending_approvals": self.db.pending_approvals(task_id),
            "pending_questions": self.db.pending_questions(task_id),
            "stream": session.live if session else None,
            "running": bool(session and session.is_running()),
        }

    # --- workdir files (Files tab) ---------------------------------------
    def _wd(self, task: dict[str, Any]) -> Path:
        return Path(task["workdir"]).resolve()

    def list_dir(self, task: dict[str, Any], rel: str = "") -> dict[str, Any]:
        wd = self._wd(task)
        target = ensure_within(wd, Path(rel or "."))
        if not target.is_dir():
            raise ValueError("not a directory")
        changed = set()
        try:
            changed = self.tracker.changed_paths(task)
        except Exception:  # noqa: BLE001
            pass
        repo_root = self.tracker.git_root(wd)
        entries = []
        try:
            for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                if child.name in (".git", "node_modules", "__pycache__", ".venv", ".pytest_cache"):
                    continue
                if child.is_symlink():
                    continue
                try:
                    stat = child.stat()
                except OSError:
                    continue
                if child.is_dir():
                    entries.append({"name": child.name, "path": self._rel(wd, child), "type": "dir"})
                else:
                    rel_path = self._rel(wd, child)
                    changed_flag = rel_path in changed or any(c == rel_path or (repo_root and c == str(self._rel(Path(repo_root), child))) for c in changed)
                    entries.append({"name": child.name, "path": rel_path, "type": "file", "size": stat.st_size, "changed": changed_flag})
        except OSError as exc:
            raise ValueError(str(exc)) from exc
        return {"path": self._rel(wd, target) if target != wd else "", "entries": entries}

    @staticmethod
    def _rel(base: Path, p: Path) -> str:
        try:
            return str(p.relative_to(base))
        except ValueError:
            return str(p)

    def read_workfile(self, task: dict[str, Any], rel: str) -> dict[str, Any]:
        wd = self._wd(task)
        target = ensure_within(wd, Path(rel or ""))
        if not target.is_file():
            raise ValueError("file not found")
        raw = target.read_bytes()
        size = len(raw)
        binary = b"\x00" in raw[:8192]
        truncated = size > 600_000
        content = ""
        if not binary:
            content = raw[:600_000].decode("utf-8", errors="replace")
        return {"path": rel, "size": size, "binary": binary, "truncated": truncated, "content": content}

    def write_workfile(self, task: dict[str, Any], rel: str, content: str) -> dict[str, Any]:
        """Save an editor buffer into the task's working directory (Files-tab editing)."""
        wd = self._wd(task)
        if not rel:
            raise ValueError("path is required")
        target = ensure_within(wd, Path(rel))
        if target.exists() and not target.is_file():
            raise ValueError("not a file")
        data = (content or "").encode("utf-8")
        if len(data) > WORKFILE_MAX_WRITE:
            raise ValueError("file is larger than the 2 MB editor limit")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.emit_files_changed(task["id"])
        return {"path": self._rel(wd, target), "size": len(data)}

    # --- project search (Ctrl+Shift+F) + quick-open index (Ctrl+Shift+P) ---
    def list_files(self, task: dict[str, Any], limit: int = 20_000) -> dict[str, Any]:
        wd = self._wd(task)
        out: list[str] = []
        truncated = False
        for dirpath, dirnames, filenames in os.walk(wd):
            dirnames[:] = sorted(d for d in dirnames if d not in SEARCH_SKIP_DIRS)
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                try:
                    if p.is_symlink():
                        continue
                except OSError:
                    continue
                out.append(p.relative_to(wd).as_posix())
                if len(out) >= limit:
                    truncated = True
                    break
            if truncated:
                break
        return {"files": out, "truncated": truncated}

    def search_text(
        self,
        task: dict[str, Any],
        query: str,
        *,
        case_sensitive: bool = False,
        regex: bool = False,
        whole_word: bool = False,
        max_results: int = 200,
        max_files: int = 4000,
    ) -> dict[str, Any]:
        """Search text across the working directory, grouped by file."""
        wd = self._wd(task)
        q = query or ""
        result: dict[str, Any] = {"query": query, "files": [], "total": 0, "truncated": False}
        if not q.strip():
            return result
        if regex:
            try:
                rx = re.compile(q, 0 if case_sensitive else re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"invalid regular expression: {exc}") from exc
        else:
            pattern = re.escape(q)
            if whole_word:
                pattern = rf"\b{pattern}\b"
            rx = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
        needle = q if case_sensitive else q.lower()
        plain_ok = not regex and not whole_word
        scanned = 0
        done = False
        for dirpath, dirnames, filenames in os.walk(wd):
            dirnames[:] = sorted(d for d in dirnames if d not in SEARCH_SKIP_DIRS)
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                try:
                    if p.is_symlink():
                        continue
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size > SEARCH_MAX_FILE_BYTES:
                    continue
                scanned += 1
                if scanned > max_files:
                    result["truncated"] = True
                    done = True
                    break
                try:
                    raw = p.read_bytes()
                except OSError:
                    continue
                if b"\x00" in raw[:8192]:
                    continue
                text = raw.decode("utf-8", errors="replace")
                if plain_ok and needle not in (text if case_sensitive else text.lower()):
                    continue
                matches: list[dict[str, Any]] = []
                for lineno, line in enumerate(text.splitlines(), start=1):
                    mo = rx.search(line)
                    if mo is None:
                        continue
                    snippet = line.strip()
                    if len(snippet) > 260:
                        snippet = snippet[:260] + "…"
                    matches.append({"line": lineno, "col": mo.start() + 1, "text": snippet})
                    result["total"] += 1
                    if result["total"] >= max_results:
                        result["truncated"] = True
                        done = True
                        break
                if matches:
                    result["files"].append({"path": p.relative_to(wd).as_posix(), "matches": matches})
                if done:
                    break
            if done:
                break
        return result

    # --- review helpers --------------------------------------------------
    def review_status(self, path: str) -> dict[str, Any]:
        return self.review.status(path)

    def review_diff(self, path: str, mode: str, **kw: Any) -> dict[str, Any]:
        return self.review.diff(path, mode, **kw)
