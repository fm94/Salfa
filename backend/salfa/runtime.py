"""Runtime: task lifecycle, parallel workers, approvals, questions, title, learning.

One Runtime instance owns all stores and drives every task. Each running task has its
own asyncio worker (``TaskSession``), so many tasks stream and call tools in parallel.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import mimetypes
import os
import random
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import __version__
from . import attachments as attachments_mod
from . import branches as branches_mod
from . import update as update_mod
from . import workflow as workflow_mod
from .agents import Agent, AgentStore
from .agent.compact import compact_task
from .agent.context import build_chat_request, context_snapshot
from .agent.learning import run_reflection
from .agent.prompt import build_epoch_payload, build_subagent_system_prompt
from .agent.subagent import run_subagent
from .agent.refs import extract_symbols, find_symbol_block, parse_refs
from .agent.think import ThinkSplitter
from .approval import add_rule, needs_approval, remember_rule_for
from .auxiliary import aux_complete, aux_complete_vision
from .changes import ChangeTracker
from .client_servers import ClientServerStore
from .config import SettingsManager
from .stt import STTManager
from .db import Database
from .diffutil import parse_unified_diff, public_file, unified_diff_text
from .events import EventBus
from .mcp.manager import MCPManager
from .memory.store import MemoryStore
from .paths import Paths
from .pricing import PricingCatalog, catalog_provider_key
from .processes import ProcessRegistry
from .providers.base import ProviderError, compute_cost, empty_usage
from .providers.registry import get_client
from .review import ReviewService
from .skills.store import SkillStore
from .tools.custom import CustomToolStore, run_custom_tool
from .tools.executor import ToolContext, execute_builtin, resolve_tool_path
from .tools.output import limit_output
from .tools.repair import repair_tool_call
from .tools.vision import VisionImageError, load_image_for_vision
from .tools.schemas import (
    BUILTIN_TOOL_NAMES,
    BUILTIN_TOOLS,
    READ_ONLY_TOOLS,
    WEB_TOOL_NAMES,
    subagent_max_parallel,
    subagents_enabled_for,
)
from .util import atomic_write_text, dumps, ensure_within, is_binary_bytes, new_id, normalize_tool_calls, now, sha256_text

logger = logging.getLogger("salfa.runtime")

# Automatic update checks run at most once a day (and retry an hour after a failed check).
AUTO_UPDATE_INTERVAL_S = 24 * 3600
AUTO_UPDATE_RETRY_S = 3600

# Large server-side columns that the browser never uses (the frozen system prompt, tool hash,
# baseline snapshot metadata). They are stripped from task payloads sent to clients and from
# persisted websocket events so task.updated does not re-send the prompt on every usage tick.
_TASK_PRIVATE_FIELDS = frozenset({
    "system_prompt", "tools_hash", "baseline", "last_reflection_seq", "learned_writes",
    # legacy columns from the removed global-workflow approach (kept harmless in old DB files)
    "workflow_id", "workflow_state",
})


def public_task(task: dict[str, Any] | None) -> dict[str, Any] | None:
    """Client-safe copy of a task row (drops the heavy server-only columns)."""
    if not task:
        return task
    if not any(k in task for k in _TASK_PRIVATE_FIELDS):
        return task
    return {k: v for k, v in task.items() if k not in _TASK_PRIVATE_FIELDS}


MAX_SKILL_SELECTION = 200


def _skills_selection(task: dict[str, Any]) -> list[str] | None:
    """Per-conversation skill selection stored on a task: None = default catalog behavior."""
    raw = task.get("skills_enabled")
    if not isinstance(raw, list):
        return None
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if name and name not in out:
            out.append(name)
    return out


def _clean_skills_enabled(value: Any) -> list[str] | None:
    """Validate the API/task ``skills_enabled`` field (a list of skill names, or null)."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("skills_enabled must be a list of skill names or null")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("skills_enabled entries must be skill names")
        name = item.strip()
        if not name:
            continue
        if len(name) > 120:
            raise ValueError("skill name is too long")
        if name not in out:
            out.append(name)
    if len(out) > MAX_SKILL_SELECTION:
        raise ValueError(f"too many selected skills (max {MAX_SKILL_SELECTION})")
    return out

# Files-tab editor + project search limits (parameters of the product, not secrets).
WORKFILE_MAX_WRITE = 2_000_000
SEARCH_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".nuxt",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".idea", ".vscode", ".cache", ".salfa", "target",
}
SEARCH_MAX_FILE_BYTES = 1_500_000


def _read_git_branch(git_root: str | None) -> str:
    if not git_root:
        return ""
    try:
        head = Path(git_root) / ".git" / "HEAD"
        if head.is_file():
            raw = head.read_text(encoding="utf-8", errors="replace").strip()
            if raw.startswith("ref: refs/heads/"):
                return raw[len("ref: refs/heads/"):]
            return raw[:12]
    except OSError:
        pass
    return ""


# --- agent-loop continuations / nudges (copied in spirit from OpenCode, Hermes Agent and
# mini-swe-agent: recoverable stops get a synthetic user message instead of a failed run).
LENGTH_CONTINUATION_TEXT = (
    "[System: Your previous response was truncated by the output token limit (finish_reason=length). "
    "Do not apologize, recap or repeat yourself — continue exactly where you left off, or break the remaining work into smaller steps.]"
)
EMPTY_CONTINUATION_TEXT = (
    "[System: Your previous response had no visible output. Continue and produce a visible response or call a tool.]"
)
BUDGET_CHECKPOINT_TEXT = (
    "\n\n[SYSTEM NOTICE — iteration budget checkpoint] You have used {used} of {maximum} steps for this turn. "
    "Checkpoint durable progress now (save files, note what is verified), then continue the task; "
    "do not stop solely because of this warning."
)
FINAL_SUMMARY_TEXT = (
    "[System: You reached the step limit for this turn ({maximum} steps). Tools are disabled now — do not call any tools. "
    "Reply with a concise final summary: what you accomplished, what is still left, and the next concrete step.]"
)
VERIFY_NUDGE_TEXT = (
    "[System: You edited code in this turn ({files}), but there is no fresh passing test, lint or build run after your last edit. "
    "Run one focused verification command now (the relevant test, build or linter), read any failure, repair only what it reports, and then summarize what passed. "
    "If verification is genuinely not possible here, say so explicitly instead of claiming the work is verified.]"
)
VERIFY_CMD_RE = re.compile(
    r"(?i)(^|[\s;&|(])(pytest|py\.test|python\d?(\.\d+)?\s+-m\s+(pytest|unittest|compileall|py_compile)|uv\s+run\s+pytest|"
    r"node\s+--check|"
    r"npm\s+(run\s+)?(test|build|lint|typecheck)|pnpm\s+(run\s+)?(test|build|lint|typecheck)|yarn\s+(run\s+)?(test|build|lint)|"
    r"bun\s+(test|run\s+build)|cargo\s+(test|build|check|clippy)|go\s+(test|build|vet)|make\b|mvn\b|gradle\b|"
    r"dotnet\s+(test|build)|jest\b|vitest\b|mocha\b|node\s+--test|tsc\b|eslint\b|ruff\b|flake8\b|mypy\b|pyright\b|"
    r"shellcheck\b|golangci-lint\b|rspec\b|phpunit\b|unittest\b|"
    # Native builds and script runtimes: compiling/running a C/C++/Rust/Zig/R/Java program is a build or
    # test run just as much as pytest or npm; valgrind checks memory-safety of the built artifact.
    r"g\+\+|\bgcc\b|\bclang(\+\+)?\b|\bc\+\+\b|cmake\b|ninja\b|msbuild\b|\brustc\b|\bzig\b|"
    r"\bRscript\b|\bR\s+CMD\s+check\b|\bjulia\b|\bjava\b|\bjavac\b|\bkotlinc\b|\bswift\b|"
    r"\bvalgrind\b)"
)
DOC_SUFFIXES = {".md", ".txt", ".rst", ".csv", ".adoc"}
DOC_NAMES = {"LICENSE", "CHANGELOG", "NOTICE", "AUTHORS"}


def _is_doc_path(rel: str) -> bool:
    name = Path(rel).name
    return Path(name).suffix.lower() in DOC_SUFFIXES or name in DOC_NAMES


def _looks_like_verify_command(cmd: str, edited_paths: set[str] | None = None) -> bool:
    if not cmd or not cmd.strip():
        return False
    if VERIFY_CMD_RE.search(cmd):
        return True
    # Ad-hoc verification: agents often test a single-file deliverable with an inline script
    # (`python3 - <<'EOF' … import tictactoe …` or `python3 app.py`) instead of a named test
    # runner. Count an interpreter invocation that actually mentions an edited file/module as
    # a verification run; plain inspection commands (ls/cat) still do not qualify.
    if not edited_paths:
        return False
    low = cmd.lower()
    names: set[str] = set()
    for rel in edited_paths:
        p = Path(rel)
        name = p.name.lower()
        if len(name) >= 2:
            names.add(name)
        if p.suffix.lower() in {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rb", ".go", ".php", ".sh"} and len(p.stem) >= 2:
            names.add(p.stem.lower())
    if not any(n in low for n in names):
        return False
    return bool(re.search(r"(?i)(^|[\s;&|(])(python[\d.]*|node|deno|bun|ruby|php|go|bash|sh)\b", cmd))


class TaskSession:
    """Runtime state + worker for one task."""

    def __init__(self, rt: "Runtime", task_id: str):
        self.rt = rt
        self.task_id = task_id
        self.worker: asyncio.Task | None = None
        self.stop_requested = False
        self.live: dict[str, Any] | None = None
        self.steps_since_turn = 0
        # --- agent-loop state (all reset per turn unless noted) ---
        self.no_tools = False            # final wrap-up step: request built without tools
        self._summary_started = False
        self._turn_started = False
        self._budget_warned = False
        self._length_streak = 0
        self._empty_streak = 0
        self._tool_stats: dict[str, dict[str, Any]] = {}  # signature → {calls, same, hash}
        self._web_calls = 0
        self._edited_paths: set[str] = set()
        self._last_edit_step = -1
        self._verify_ok_step = -1
        self._verify_nudges = 0

    def is_running(self) -> bool:
        return self.worker is not None and not self.worker.done()

    def start(self) -> None:
        if self.is_running():
            return
        self.stop_requested = False
        self.steps_since_turn = 0
        self.no_tools = False
        self._summary_started = False
        self._turn_started = False
        self._budget_warned = False
        self._length_streak = 0
        self._empty_streak = 0
        self._tool_stats.clear()
        self._web_calls = 0
        self._edited_paths.clear()
        self._last_edit_step = -1
        self._verify_ok_step = -1
        self._verify_nudges = 0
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

    def _begin_turn(self) -> None:
        """Reset per-turn guardrails/ledgers when a fresh (non-nudge) user turn starts."""
        self._turn_started = True
        self._budget_warned = False
        self._length_streak = 0
        self._empty_streak = 0
        self._tool_stats.clear()
        self._web_calls = 0
        self._edited_paths.clear()
        self._last_edit_step = -1
        self._verify_ok_step = -1
        self._verify_nudges = 0
        self._summary_started = False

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
                    # finishes/trailing text: maybe remind to verify an unverified edit, then
                    # take a queued message or end the turn (idle — never a failed run)
                    if self._maybe_verify_nudge(task_id, last):
                        continue
                    if not self._promote_queued():
                        break
                    self._turn_started = False
                    self.steps_since_turn = 0
                    continue
                if not self._turn_started:
                    self._begin_turn()
                await self._step_once()
                self.steps_since_turn += 1
                if self.no_tools:
                    # the tool-free wrap-up step ran; keep the loop going so a queued message
                    # can still start its own turn
                    self.no_tools = False
                max_steps = int(rt.settings.agent.max_steps or 100)
                if self.steps_since_turn >= max_steps:
                    if not self._start_final_summary(task_id, max_steps):
                        break
                    continue
                if max_steps >= 4 and not self._budget_warned and self.steps_since_turn >= int(max_steps * 0.8):
                    self._budget_warned = True
                    self._append_budget_checkpoint(task_id, self.steps_since_turn, max_steps)
            if not self.stop_requested:
                rt.set_status(task_id, "idle")
        except asyncio.CancelledError:
            rt.on_worker_cancelled(task_id)
        except ProviderError as exc:
            rt.fail_run(task_id, exc.message, exc.code, retryable=exc.retryable, detail=exc.detail)
        except Exception as exc:  # noqa: BLE001
            logger.exception("task worker crashed")
            rt.fail_run(task_id, f"Unexpected error: {exc}", "internal")
        finally:
            rt.after_worker(task_id, self)

    # ------------------------------------------------------------------
    # loop recoveries: nudges, step budget, verification gate
    # ------------------------------------------------------------------
    def _add_nudge(self, task_id: str, task: dict[str, Any], kind: str, text: str) -> dict[str, Any]:
        msg = self.rt.db.add_message(task_id, "user", text, meta={"kind": "nudge", "nudge": kind}, epoch=task.get("prompt_epoch"))
        self.rt.emit(task_id, "message.created", {"message": msg})
        return msg

    def _start_final_summary(self, task_id: str, max_steps: int) -> bool:
        """At the step limit: one tool-free call asking for a wrap-up summary (no failed run)."""
        if self._summary_started or self.no_tools:
            return False
        task = self.rt.db.get_task(task_id)
        if task is None:
            return False
        self._summary_started = True
        self.no_tools = True
        self._verify_nudges = 1  # never follow the summary with a verification nudge
        self.steps_since_turn = 0
        self._add_nudge(task_id, task, "step_limit", FINAL_SUMMARY_TEXT.format(maximum=max_steps))
        return True

    def _append_budget_checkpoint(self, task_id: str, used: int, maximum: int) -> None:
        """At ~80% of the step budget, append a checkpoint notice to the latest tool result."""
        db = self.rt.db
        msgs = db.list_messages(task_id, active_only=True)
        if not msgs:
            return
        last = msgs[-1]
        notice = BUDGET_CHECKPOINT_TEXT.format(used=used, maximum=maximum)
        if last.get("role") == "tool":
            db.append_message_content(task_id, last["seq"], notice)
            updated = db.get_message(task_id, last["seq"])
            self.rt.emit(task_id, "message.updated", {"message": updated})

    def _maybe_verify_nudge(self, task_id: str, last: dict[str, Any] | None) -> bool:
        """After the model ends a turn that edited code without a fresh passing verification
        run, append one reminder (Hermes's verify-on-stop, simplified to an in-memory ledger)."""
        rt = self.rt
        if last is None or last.get("role") != "assistant":
            return False
        if self.stop_requested or self.no_tools or not rt.settings.agent.verify_nudge:
            return False
        if self._verify_nudges >= 1 or not self._edited_paths or self._last_edit_step < 0:
            return False
        if self._verify_ok_step > self._last_edit_step:
            return False
        task = rt.db.get_task(task_id)
        if task is None:
            return False
        self._verify_nudges += 1
        files = ", ".join(sorted(self._edited_paths)[:8])
        self._add_nudge(task_id, task, "verify", VERIFY_NUDGE_TEXT.format(files=files))
        return True

    def _verification_ledger(self, name: str, args: dict[str, Any], ok: bool, meta: dict[str, Any]) -> None:
        if meta.get("guardrail"):
            return
        if name in ("write_file", "edit_file") and ok:
            rel = str(meta.get("path") or "")
            if rel and not _is_doc_path(rel):
                self._edited_paths.add(rel)
                self._last_edit_step = self.steps_since_turn
        elif name == "shell" and ok:
            cmd = str(args.get("command") or "")
            if _looks_like_verify_command(cmd, self._edited_paths) and meta.get("exit_code") == 0:
                self._verify_ok_step = self.steps_since_turn
        elif name == "process_manage" and ok and str(args.get("action") or "").lower() == "wait":
            cmd = str(meta.get("command") or "")
            if (
                meta.get("status") == "exited"
                and meta.get("exit_code") == 0
                and _looks_like_verify_command(cmd, self._edited_paths)
            ):
                self._verify_ok_step = self.steps_since_turn

    # ------------------------------------------------------------------
    # repeated-call guardrail (Hermes-style, in tool results)
    # ------------------------------------------------------------------
    @staticmethod
    def _tool_sig(name: str, args: dict[str, Any]) -> str:
        try:
            canon = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            canon = str(args)
        return f"{name}:{canon[:600]}"

    def _guardrail_block(self, name: str, sig: str) -> str | None:
        st = self._tool_stats.get(sig)
        if st and st.get("same", 0) >= 3:
            attempt = st.get("calls", 0) + 1
            return (
                f"Not run again: this is attempt {attempt} of the exact same `{name}` call with identical arguments, "
                f"and it returned the same result {st['same']} times in a row. Repeating it will not change the outcome. "
                "Change your approach (different arguments or a different tool) or continue with what you already have."
            )
        if name in WEB_TOOL_NAMES and self._web_calls >= 50:
            return f"Tool budget reached: at most 50 {name} calls per turn. Work with what you gathered or ask the user."
        return None

    def _count_blocked(self, sig: str) -> None:
        st = self._tool_stats.setdefault(sig, {"same": 0, "calls": 0, "hash": None})
        st["calls"] = st.get("calls", 0) + 1

    def _note_tool_result(self, name: str, sig: str, content: str, ok: bool, meta: dict[str, Any]) -> None:
        if name in WEB_TOOL_NAMES:
            self._web_calls += 1
        st = self._tool_stats.setdefault(sig, {"same": 0, "calls": 0, "hash": None})
        st["calls"] = st.get("calls", 0) + 1
        digest = hashlib.sha256(content[:4000].encode("utf-8", errors="replace")).hexdigest()[:16]
        if st.get("hash") == digest:
            st["same"] = st.get("same", 0) + 1
        else:
            st["hash"] = digest
            st["same"] = 1
        if ok and name in ("write_file", "edit_file", "shell"):
            # a successful mutation/command proves progress: reset the other streaks
            for key, other in self._tool_stats.items():
                if key != sig:
                    other["same"] = 0
                    other["hash"] = None

    def _promote(self, msg: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any] | None:
        """Activate an inactive (queued/steer) message and move it to the end of the transcript."""
        db = self.rt.db
        task_id = self.task_id
        new_msg = db.add_message(task_id, "user", msg["content"], meta=meta, active=True, epoch=msg.get("epoch"))
        db.delete_message(task_id, msg["seq"])
        if isinstance(meta.get("attachments"), list):
            db.bind_attachments([str(a.get("id")) for a in meta["attachments"] if isinstance(a, dict)], int(new_msg["seq"]))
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
        req = build_chat_request(
            task=task, agent=agent, messages=msgs, settings=settings,
            tools=[] if self.no_tools else None,  # wrap-up step: no tools offered
            attachment_lookup=rt.attachment_by_id, attachment_home=rt.paths.home,
        )
        rt.ensure_pricing_catalog(task)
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
            attempt_started = time.time()
            capture = rt.debug_capture(task, "main", provider_id=task["provider_id"], model=task["model"], attempt=attempt)
            try:
                splitter = ThinkSplitter()

                def _route(chan: str, piece: str) -> None:
                    if not piece:
                        return
                    if chan == "reasoning":
                        reasoning_parts.append(piece)
                        self.live["reasoning"] += piece
                        rt.emit(task_id, "message.delta", {"stream_id": stream_id, "channel": "reasoning", "delta": piece}, persist=False)
                    else:
                        text_parts.append(piece)
                        self.live["content"] += piece
                        rt.emit(task_id, "message.delta", {"stream_id": stream_id, "channel": "text", "delta": piece}, persist=False)

                async for ev in client.stream_chat(model, req, capture=capture):
                    etype = ev.get("type")
                    if etype == "text":
                        # gateways that inline <think>…</think> in content → split into the reasoning channel
                        for chan, piece in splitter.feed(ev["text"]):
                            _route(chan, piece)
                    elif etype == "reasoning":
                        _route("reasoning", ev["text"])
                    elif etype == "done":
                        for chan, piece in splitter.flush():
                            _route(chan, piece)
                        done = ev
                rt.finish_debug(capture, status="ok", latency_ms=int((time.time() - attempt_started) * 1000))
                break
            except ProviderError as exc:
                rt.finish_debug(capture, status="error", error=exc.message, latency_ms=int((time.time() - attempt_started) * 1000))
                if exc.code == "context_length" and not compact_retry and settings.agent.compaction.enabled:
                    compact_retry = True
                    try:
                        comp = await compact_task(rt, db.get_task(task_id) or task, manual=True)
                    except Exception:  # noqa: BLE001
                        comp = {"compacted": False}
                    if comp.get("compacted"):
                        task = db.get_task(task_id) or task
                        msgs = db.list_messages(task_id, active_only=True)
                        req = build_chat_request(
                            task=task, agent=agent, messages=msgs, settings=settings,
                            attachment_lookup=rt.attachment_by_id, attachment_home=rt.paths.home,
                        )
                        continue
                if exc.retryable and attempt < 3 and not text_parts and not reasoning_parts and not self.stop_requested:
                    rt.emit(task_id, "run.retrying", {"attempt": attempt, "message": exc.message}, persist=False)
                    # exponential backoff with jitter (mini-swe / Hermes style): 2s, 4s, … capped
                    delay = min(30.0, 2.0 * (2 ** (attempt - 1))) + random.uniform(0.0, 0.5)
                    await asyncio.sleep(delay)
                    continue
                self.live = None
                raise
            except asyncio.CancelledError:
                rt.finish_debug(capture, status="cancelled", error="cancelled", latency_ms=int((time.time() - attempt_started) * 1000))
                # Keep whatever the model had streamed so far as an interrupted message.
                if text_parts or reasoning_parts:
                    msg = db.add_message(
                        task_id, "assistant", "".join(text_parts),
                        reasoning="".join(reasoning_parts) or None,
                        meta={"interrupted": True, "stream_id": stream_id}, epoch=task.get("prompt_epoch"),
                    )
                    rt.emit(task_id, "message.completed", {"message": msg, "stream_id": stream_id})
                self.live = None
                raise

        self.live = None
        if done is None:
            done = {"finish_reason": "stop", "usage": empty_usage(), "tool_calls": []}
        latency_ms = int((time.time() - started) * 1000)
        usage = done.get("usage") or empty_usage()
        tool_calls = normalize_tool_calls(done.get("tool_calls") or [])
        content = "".join(text_parts)
        reasoning = "".join(reasoning_parts) or None
        meta = {
            "finish_reason": done.get("finish_reason") or "stop",
            "latency_ms": latency_ms,
            "provider_id": task["provider_id"],
            "model": task["model"],
            "stream_id": stream_id,
        }
        msg = db.add_message(
            task_id, "assistant", content,
            reasoning=reasoning, tool_calls=tool_calls or None, usage=usage, meta=meta, epoch=task.get("prompt_epoch"),
        )
        msg = rt.attach_message_images(task, msg, source="assistant")
        rt.emit(task_id, "message.completed", {"message": msg, "stream_id": stream_id})
        rt.record_usage(task, usage, purpose="main", latency_ms=latency_ms, model=model)

        # --- recoverable stops: truncated replies get "continue", empty replies get a nudge
        # (OpenCode's output-limit / empty-response continuations, max two each per turn).
        finish = str(done.get("finish_reason") or "stop")
        if not tool_calls and not self.no_tools and not self.stop_requested:
            if finish == "length":
                self._length_streak += 1
                self._empty_streak = 0
                if self._length_streak <= 2:
                    self._add_nudge(task_id, task, "length", LENGTH_CONTINUATION_TEXT)
                    return
                raise ProviderError(
                    "The model response stayed truncated by the output token limit after two continuations. "
                    "Ask for smaller pieces or reduce the scope of the request.",
                    code="output_limit",
                )
            self._length_streak = 0
            if not content.strip() and not reasoning and finish in ("stop", "tool_calls"):
                self._empty_streak += 1
                if self._empty_streak <= 2:
                    # drop the empty assistant row so the replayed history stays valid
                    db.delete_message(task_id, msg["seq"])
                    rt.emit(task_id, "message.deleted", {"seq": msg["seq"]})
                    self._add_nudge(task_id, task, "empty", EMPTY_CONTINUATION_TEXT)
                    return
                raise ProviderError(
                    "The model kept returning empty responses (no text, no tool calls) after two continuations.",
                    code="empty_response",
                )
            self._empty_streak = 0

        if tool_calls:
            if self.no_tools:
                # the wrap-up step must not run tools: answer each call with a refusal so the
                # transcript stays valid, then the loop ends the turn
                for tc in tool_calls:
                    m = db.add_message(
                        task_id, "tool", "Tools are disabled on the last step. Reply with your summary in text.",
                        tool_call_id=tc["id"], tool_name=tc["name"], meta={"ok": False, "tools_disabled": True},
                        epoch=task.get("prompt_epoch"),
                    )
                    rt.emit(task_id, "message.completed", {"message": m})
            else:
                await self._run_tool_batch(task, agent, tool_calls)

    # ------------------------------------------------------------------
    # tool batch: parallel read-only runs + serial barriers (writes, approvals, ask_user…)
    # ------------------------------------------------------------------
    @staticmethod
    def _with_notes(content: str, notes: list[str]) -> str:
        if not notes:
            return content
        return "<tool-repair>\n" + "\n".join(notes) + "\n</tool-repair>\n\n" + content

    def _prepare_call(self, tc: dict[str, str]) -> tuple[str, dict[str, Any], str | None, list[str]]:
        """Parse arguments, apply unambiguous repairs/aliases → (name, args, parse_error, notes)."""
        raw_args = tc.get("arguments") or "{}"
        notes: list[str] = []
        try:
            parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            if not isinstance(parsed, dict):
                raise ValueError("arguments must be a JSON object")
        except Exception as exc:  # noqa: BLE001
            return str(tc["name"]), {}, f"invalid JSON arguments: {exc}", notes
        name, args, notes = repair_tool_call(str(tc["name"]), parsed)
        return name, args, None, notes

    def _is_parallel_call(
        self, tc: dict[str, str], task: dict[str, Any] | None = None, agent: Agent | None = None
    ) -> bool:
        name = str(tc.get("name") or "")
        if name in READ_ONLY_TOOLS or name in ("subagent", "vision_analyze"):
            return True
        # OpenCode-style: independent shell calls in one step run concurrently when the
        # current approval policy does not require asking the user for each of them.
        if name == "shell" and task is not None and agent is not None:
            if str(task.get("kind") or "task") == "quick":
                return False
            if not agent.allows_tool("shell"):
                return False
            try:
                args = json.loads(tc.get("arguments") or "{}")
            except Exception:  # noqa: BLE001
                return False
            if not isinstance(args, dict):
                return False
            return not needs_approval(self.rt.settings, task["approval_mode"], "shell", args, read_only=False)
        return False

    async def _run_tool_batch(self, task: dict[str, Any], agent: Agent, tool_calls: list[dict[str, str]]) -> None:
        """Run one assistant message's tool calls. Consecutive independent tools (read-only
        tools, vision_analyze, subagents and — when no approval is required — shell commands)
        execute concurrently; everything else (writes/edits, approvals, ask_user, workflow,
        process_manage) is a sequential barrier. Results are persisted in the original call
        order so the replayed transcript is deterministic."""
        i = 0
        while i < len(tool_calls):
            if self.stop_requested:
                break
            if self._is_parallel_call(tool_calls[i], task, agent):
                j = i
                run: list[dict[str, str]] = []
                while j < len(tool_calls) and self._is_parallel_call(tool_calls[j], task, agent):
                    run.append(tool_calls[j])
                    j += 1
                if len(run) >= 2:
                    await self._handle_parallel_reads(task, agent, run)
                else:
                    await self._handle_tool_call(task, agent, run[0])
                i = j
                continue
            await self._handle_tool_call(task, agent, tool_calls[i])
            i += 1

    def _subagent_gate(self, task: dict[str, Any], agent: Agent) -> str | None:
        """Return an error message when the subagent tool must not run for this task."""
        settings = self.rt.settings
        if str(task.get("kind") or "task") == "quick":
            return "Subagents are only available in tasks, not quick chats."
        if not settings.subagents.enabled:
            return "Subagents are disabled — enable them in Settings → Subagents."
        if not bool(task.get("subagents_enabled", 1)):
            return "Subagents are disabled for this task (enable the checkbox when creating a task)."
        if not agent.allows_tool("subagent"):
            return f"Tool `subagent` is not enabled for agent '{agent.name}'."
        return None

    async def _run_subagent_tool(
        self, task: dict[str, Any], agent: Agent, args: dict[str, Any], tool_call_id: str
    ) -> dict[str, Any]:
        try:
            res = await run_subagent(self.rt, task, agent, args, parent_call_id=tool_call_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "content": f"Subagent failed unexpectedly: {exc}", "meta": {"subagent": True}}
        # Recompute the Changes summary once per subagent only when it actually touched files.
        if (res.get("meta") or {}).get("files_touched"):
            try:
                await asyncio.to_thread(self.rt.emit_files_changed, task["id"])
            except Exception:  # noqa: BLE001
                pass
        return res

    async def _handle_parallel_reads(self, task: dict[str, Any], agent: Agent, calls: list[dict[str, str]]) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        settings = rt.settings
        ctx = rt.tool_context(task)
        prepared: list[dict[str, Any]] = []
        for tc in calls:
            name, args, parse_err, notes = self._prepare_call(tc)
            rt.emit(task_id, "tool.started", {"tool_call_id": tc["id"], "name": name, "args": {} if parse_err else args}, persist=False)
            prepared.append({"tc": tc, "name": name, "args": args, "parse_err": parse_err, "notes": notes, "pre": None, "res": None, "sig": ""})
        runnable: list[dict[str, Any]] = []
        max_subagents = subagent_max_parallel(settings)
        subagents_used = 0
        for p in prepared:
            name = p["name"]
            args = p["args"]
            if p["parse_err"]:
                p["pre"] = (False, f"Tool call rejected: {p['parse_err']}. Provide a JSON object matching the tool schema.", {})
            elif name == "subagent":
                gate = self._subagent_gate(task, agent)
                if gate:
                    p["pre"] = (False, gate, {})
                    continue
                sig = self._tool_sig(name, args)
                p["sig"] = sig
                if subagents_used >= max_subagents:
                    p["pre"] = (
                        False,
                        f"Subagent limit reached: at most {max_subagents} subagent(s) can run in parallel per task step "
                        "(Settings → Subagents → Max parallel, up to 10). Wait for these results, then delegate more if needed.",
                        {"limit_reached": True},
                    )
                    continue
                blocked = self._guardrail_block(name, sig)
                if blocked:
                    self._count_blocked(sig)
                    p["pre"] = (False, blocked, {"guardrail": True})
                    continue
                subagents_used += 1
                runnable.append(p)
            elif name not in BUILTIN_TOOL_NAMES:
                p["pre"] = (False, f"Unknown tool `{name}`. Only the tools in your tool definitions can be called directly. "
                                   "For MCP servers and custom tools use the `salfa` CLI: `salfa tool list` then `salfa tool call <name> '<json>'`.", {})
            elif name in WEB_TOOL_NAMES and not settings.web.enabled:
                p["pre"] = (False, "Web access is disabled — enable it in Settings → Agent & compaction → Web access (web.enabled).", {})
            elif not agent.allows_tool(name):
                p["pre"] = (False, f"Tool `{name}` is not enabled for agent '{agent.name}'.", {})
            elif str(task.get("kind") or "task") == "quick" and name not in WEB_TOOL_NAMES:
                p["pre"] = (False, f"Tool `{name}` is not available in quick chats.", {})
            else:
                sig = self._tool_sig(name, args)
                p["sig"] = sig
                blocked = self._guardrail_block(name, sig)
                if blocked:
                    self._count_blocked(sig)
                    p["pre"] = (False, blocked, {"guardrail": True})
                else:
                    runnable.append(p)

        async def _exec(p: dict[str, Any]) -> dict[str, Any]:
            try:
                if p["name"] == "subagent":
                    return await self._run_subagent_tool(task, agent, p["args"], p["tc"]["id"])
                if p["name"] == "vision_analyze":
                    held: dict[str, Any] = {}

                    async def finish(ok: bool, content: str, meta: dict[str, Any] | None = None) -> None:
                        held.update({"ok": ok, "content": content, "meta": meta or {}})

                    await self._handle_vision_analyze(task, p["args"], finish)
                    return {
                        "ok": bool(held.get("ok")),
                        "content": str(held.get("content") or ""),
                        "meta": dict(held.get("meta") or {}),
                    }
                return await execute_builtin(ctx, p["name"], p["args"])
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "content": f"Tool `{p['name']}` failed unexpectedly: {exc}", "meta": {}}

        touched = False
        if runnable:
            results = await asyncio.gather(*[_exec(p) for p in runnable], return_exceptions=False)
            for p, res in zip(runnable, results, strict=True):
                p["res"] = res

        for p in prepared:
            tc = p["tc"]
            name = p["name"]
            if p["pre"] is not None:
                ok, content, meta = p["pre"]
            else:
                res = p["res"] or {"ok": False, "content": "Tool did not run.", "meta": {}}
                ok = bool(res.get("ok"))
                content_base = res.get("content") or ""
                content = content_base
                meta = dict(res.get("meta") or {})
                sig = p["sig"]
                st = self._tool_stats.get(sig)
                if st and st.get("same", 0) >= 2:
                    content += (
                        f"\n\n[Note: identical call repeated {st['same'] + 1} times with the same result. "
                        "If you are stuck in a loop, change your approach.]"
                    )
                m = db.add_message(
                    task_id, "tool", self._with_notes(content, p["notes"]), tool_call_id=tc["id"], tool_name=name,
                    meta={"ok": ok, **meta}, epoch=task.get("prompt_epoch"),
                )
                m = rt.attach_message_images(task, m, source="tool", tool_name=name, ok=ok)
                rt.emit(task_id, "message.completed", {"message": m})
                self._note_tool_result(name, sig, content_base, ok, meta)
                self._verification_ledger(name, p["args"], ok, meta)
                if name in ("write_file", "edit_file", "shell"):
                    touched = True
                continue
            m = db.add_message(
                task_id, "tool", self._with_notes(content, p["notes"]), tool_call_id=tc["id"], tool_name=name,
                meta={"ok": ok, **meta}, epoch=task.get("prompt_epoch"),
            )
            m = rt.attach_message_images(task, m, source="tool", tool_name=name, ok=ok)
            rt.emit(task_id, "message.completed", {"message": m})
            self._note_tool_result(name, p["sig"], content, ok, meta)
        if touched:
            await asyncio.to_thread(rt.emit_files_changed, task_id)

    # ------------------------------------------------------------------
    # workflow plan (workflow_plan / workflow_update tools, stored on the task)
    # ------------------------------------------------------------------
    async def _handle_vision_analyze(self, task: dict[str, Any], args: dict[str, Any], finish) -> None:
        """Analyze a local image file with the auxiliary vision model and return text."""
        rt = self.rt
        raw_path = args.get("image_url")
        if raw_path is None:
            raw_path = args.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            await finish(False, "vision_analyze requires `image_url` as a path to an image file inside the workspace.")
            return
        raw_path = raw_path.strip()
        question = str(args.get("question") or "").strip()
        if not question:
            question = (
                "Describe this image concisely and accurately (under ~200 words unless more detail is requested). "
                "Transcribe visible text verbatim when it matters (window titles, dialogs, labels, error messages), "
                "describe the layout and current state, and note anything relevant to the task."
            )
        ctx = rt.tool_context(task)
        resolved = resolve_tool_path(ctx, raw_path, must_exist=True)
        if isinstance(resolved, str):
            await finish(False, resolved)
            return
        started = time.time()
        try:
            payload = await asyncio.to_thread(load_image_for_vision, resolved)
        except VisionImageError as exc:
            await finish(False, str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            await finish(False, f"vision_analyze could not read the image: {exc}")
            return
        capture = rt.debug_capture(task, "vision")
        try:
            out = await aux_complete_vision(
                rt.sm, task, image_data_url=payload.data_url, question=question, capture=capture,
            )
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="ok", latency_ms=latency_ms)
        except asyncio.CancelledError:
            rt.finish_debug(capture, status="cancelled", error="cancelled", latency_ms=int((time.time() - started) * 1000))
            raise
        except ProviderError as exc:
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="error", error=exc.message, latency_ms=latency_ms)
            await finish(False, f"vision_analyze failed: {exc.message}")
            return
        except Exception as exc:  # noqa: BLE001
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="error", error=str(exc), latency_ms=latency_ms)
            await finish(False, f"vision_analyze failed: {exc}")
            return
        usage = out.get("usage") or empty_usage()
        model_spec = None
        try:
            cfg = rt.sm.get_provider_config(str(out.get("provider_id") or ""))
            if cfg is not None:
                model_spec = cfg.model(str(out.get("model_id") or ""))
        except Exception:  # noqa: BLE001
            model_spec = None
        rt.record_usage(task, usage, purpose="vision", latency_ms=latency_ms, model=model_spec)
        text = str(out.get("text") or "").strip()
        if not text:
            await finish(
                False,
                "The vision model returned no description for this image; try a more specific question or a clearer image.",
                {"vision_empty": True},
            )
            return
        dims = f"{payload.width}x{payload.height}" if payload.width and payload.height else "size unknown"
        body = text[:20_000] + ("\n... [analysis truncated]" if len(text) > 20_000 else "")
        await finish(
            True,
            f"Image analysis of {raw_path} ({dims}, {payload.mime}):\n{body}",
            {
                "vision": True,
                "image_url": raw_path,
                "mime": payload.mime,
                "width": payload.width,
                "height": payload.height,
                "sent_bytes": payload.sent_bytes,
            },
        )

    async def _handle_workflow_plan(self, task: dict[str, Any], args: dict[str, Any], finish) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        fresh = db.get_task(task_id) or task
        if str(fresh.get("kind") or "task") == "quick":
            await finish(False, "Quick chats have no workspace or workflow plan.")
            return
        if not bool(fresh.get("workflow_enabled")):
            await finish(False, "Workflow planning is off for this task — enable the Workflow toggle in the task header first.")
            return
        existing = fresh.get("workflow")
        if isinstance(existing, dict) and existing.get("steps"):
            await finish(
                False,
                "A workflow plan already exists for this task. Do not replace it — update it with "
                "workflow_update (step_id/status/note, or add_steps for new work).\n\n"
                + workflow_mod.plan_result_text(existing),
            )
            return
        try:
            plan = workflow_mod.create_plan(args.get("goal"), args.get("steps"))
        except ValueError as exc:
            await finish(False, f"Workflow plan rejected: {exc}")
            return
        updated = db.update_task(task_id, workflow=plan)
        if updated is None:
            await finish(False, "Task no longer exists.")
            return
        rt.emit(task_id, "task.updated", {"task": updated})
        rt.emit(task_id, "workflow.updated", {"task": updated, "workflow": plan})
        await finish(
            True,
            workflow_mod.plan_result_text(plan, "Workflow plan created."),
            {"workflow_created": True, "steps": len(plan.get("steps") or [])},
        )

    async def _handle_workflow_update(self, task: dict[str, Any], args: dict[str, Any], finish) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        fresh = db.get_task(task_id) or task
        if str(fresh.get("kind") or "task") == "quick":
            await finish(False, "Quick chats have no workspace or workflow plan.")
            return
        if not bool(fresh.get("workflow_enabled")):
            await finish(False, "Workflow planning is off for this task — enable the Workflow toggle in the task header first.")
            return
        current = fresh.get("workflow")
        if not isinstance(current, dict) or not current.get("steps"):
            await finish(False, "No workflow plan exists yet for this task — call workflow_plan first, then workflow_update.")
            return
        try:
            plan = workflow_mod.update_plan(current, args)
        except ValueError as exc:
            await finish(False, f"Workflow update rejected: {exc}\n\nCurrent plan:\n" + workflow_mod.plan_result_text(current, "Plan unchanged."))
            return
        warnings = list(plan.pop("_warnings", []) or [])
        stored = workflow_mod.clean_for_storage(plan)
        updated = db.update_task(task_id, workflow=stored)
        if updated is None:
            await finish(False, "Task no longer exists.")
            return
        rt.emit(task_id, "task.updated", {"task": updated})
        rt.emit(task_id, "workflow.updated", {"task": updated, "workflow": stored})
        prefix = "Workflow updated." + (" Note: " + "; ".join(warnings) + "." if warnings else "")
        await finish(
            True,
            workflow_mod.plan_result_text(stored, prefix),
            {"workflow_updated": True, "counts": workflow_mod.summary_counts(stored)},
        )

    # ------------------------------------------------------------------
    # tool handling (approval / ask_user / execution / persistence)
    # ------------------------------------------------------------------
    async def _handle_tool_call(self, task: dict[str, Any], agent: Agent, tc: dict[str, str]) -> None:
        rt = self.rt
        db = rt.db
        task_id = self.task_id
        settings = rt.settings
        name, args, parse_err, notes = self._prepare_call(tc)
        tool_call_id = tc["id"]

        rt.emit(task_id, "tool.started", {"tool_call_id": tool_call_id, "name": name, "args": args if not parse_err else {}}, persist=False)

        async def finish(ok: bool, content: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
            meta_dict = dict(meta or {})
            self._verification_ledger(name, args, ok, meta_dict)
            m = db.add_message(
                task_id, "tool", self._with_notes(content, notes), tool_call_id=tool_call_id, tool_name=name,
                meta={"ok": ok, **meta_dict}, epoch=task.get("prompt_epoch"),
            )
            m = rt.attach_message_images(task, m, source="tool", tool_name=name, ok=ok)
            rt.emit(task_id, "message.completed", {"message": m})
            return m

        if parse_err:
            await finish(False, f"Tool call rejected: {parse_err}. Provide a JSON object matching the tool schema.")
            return
        if name == "workflow_plan":
            await self._handle_workflow_plan(task, args, finish)
            return
        if name == "workflow_update":
            await self._handle_workflow_update(task, args, finish)
            return
        if name == "subagent":
            gate = self._subagent_gate(task, agent)
            if gate:
                await finish(False, gate)
                return
            sig = self._tool_sig(name, args)
            blocked = self._guardrail_block(name, sig)
            if blocked:
                self._count_blocked(sig)
                await finish(False, blocked, {"guardrail": True})
                return
            result = await self._run_subagent_tool(task, agent, args, tool_call_id)
            ok = bool(result.get("ok"))
            meta = dict(result.get("meta") or {})
            content_base = str(result.get("content") or "")
            content_out = content_base
            st = self._tool_stats.get(sig)
            if st and st.get("same", 0) >= 2:
                content_out += (
                    f"\n\n[Note: identical call repeated {st['same'] + 1} times with the same result. "
                    "If you are stuck in a loop, change your approach.]"
                )
            await finish(ok, content_out, meta)
            self._note_tool_result(name, sig, content_base, ok, meta)
            return
        if name not in BUILTIN_TOOL_NAMES:
            await finish(
                False,
                f"Unknown tool `{name}`. Only the tools in your tool definitions can be called directly. "
                "For MCP servers and custom tools use the `salfa` CLI: `salfa tool list` then `salfa tool call <name> '<json>'`.",
            )
            return
        if name in WEB_TOOL_NAMES and not settings.web.enabled:
            await finish(False, "Web access is disabled — enable it in Settings → Agent & compaction → Web access (web.enabled).")
            return
        if not agent.allows_tool(name):
            await finish(False, f"Tool `{name}` is not enabled for agent '{agent.name}'.")
            return
        if str(task.get("kind") or "task") == "quick" and name not in WEB_TOOL_NAMES:
            await finish(False, f"Tool `{name}` is not available in quick chats.")
            return
        if name == "vision_analyze":
            sig = self._tool_sig(name, args)
            blocked = self._guardrail_block(name, sig)
            if blocked:
                self._count_blocked(sig)
                await finish(False, blocked, {"guardrail": True})
                return
            await self._handle_vision_analyze(task, args, finish)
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

        read_only = name in READ_ONLY_TOOLS or (
            name == "process_manage" and str(args.get("action") or "").strip().lower() != "kill"
        )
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

        sig = self._tool_sig(name, args)
        blocked = self._guardrail_block(name, sig)
        if blocked:
            self._count_blocked(sig)
            await finish(False, blocked, {"guardrail": True})
            return

        ctx = rt.tool_context(task)
        result = await execute_builtin(ctx, name, args)
        meta = dict(result.get("meta") or {})
        ok = bool(result.get("ok"))
        content_base = result.get("content") or ""
        content_out = content_base
        st = self._tool_stats.get(sig)
        if st and st.get("same", 0) >= 2:
            content_out += (
                f"\n\n[Note: identical call repeated {st['same'] + 1} times with the same result. "
                "If you are stuck in a loop, change your approach.]"
            )
        await finish(ok, content_out, meta)
        self._note_tool_result(name, sig, content_base, ok, meta)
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
        self.processes = ProcessRegistry(
            self.paths.home, db, self.emit,
            on_finish=self._on_process_finished,
            on_awaited=self._on_process_awaited,
        )
        self.agents = AgentStore(paths.agents_dir)
        self.agents.ensure_default()
        self.memory = MemoryStore(paths.memory_dir, limits=self._memory_limits(), db=db)
        self.skills = SkillStore(paths.skills_dir, db=db)
        self.custom_tools = CustomToolStore(paths.tools_dir)
        self.mcp = MCPManager()
        self.tracker = ChangeTracker(paths, db)
        self.review = ReviewService()
        self.client_servers = ClientServerStore(self.paths.home / "servers.json")
        self.stt = STTManager(self.paths.home)
        self.sessions: dict[str, TaskSession] = {}
        self.pending_approvals: dict[str, asyncio.Future] = {}
        self.pending_questions: dict[str, asyncio.Future] = {}
        self._bg: set[asyncio.Task] = set()
        self._branch_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        # per-model pricing catalog (models.dev) for providers that report no per-request cost
        self.pricing_catalog = PricingCatalog(self.paths.home / "cache" / "models_dev.json")
        # last update-check result + serialization lock (shared by API checks and the daily check)
        self.update_cache_file = self.paths.home / "cache" / "update_status.json"
        self._update_lock = threading.Lock()
        self._auto_update_task: asyncio.Task | None = None
        self._migrate_legacy_chat_tasks()

    def _migrate_legacy_chat_tasks(self) -> None:
        """Turn legacy complex chats (kind="chat") into workspace-less quick chats.

        The complex-chat mode was removed; existing conversations keep their messages and
        attachments but become quick chats (no workspace, web tools only) with a rebuilt
        prompt epoch so their frozen prompt matches the new kind.
        """
        try:
            tasks = self.db.list_tasks()
        except Exception:  # noqa: BLE001
            return
        for summary in tasks:
            if str(summary.get("kind") or "") != "chat":
                continue
            task = self.db.get_task(str(summary["id"]))
            if task is None:
                continue
            try:
                self.db.update_task(task["id"], kind="quick", workdir="", extra_dirs=[], baseline=None)
                self.build_epoch(task["id"], bump=False)
            except Exception:  # noqa: BLE001
                logger.warning("could not migrate legacy complex chat %s", task["id"], exc_info=True)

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
        if not self.sm.settings.stt.enabled:
            self.stt.cancel_install()

    # --- update checks ---------------------------------------------------
    def load_update_cache(self) -> dict[str, Any] | None:
        """Last persisted update check, or None when missing/corrupt/from another build."""
        try:
            data = json.loads(self.update_cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("version") != __version__:
            return None
        cfg = self.sm.settings.update
        if str(data.get("repository") or "") != str(cfg.repository or ""):
            return None
        if data.get("mode") == "git" and str(data.get("remote") or "") != str(cfg.remote or "origin"):
            return None
        return data

    def save_update_cache(self, status: dict[str, Any]) -> None:
        try:
            self.update_cache_file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.update_cache_file, json.dumps(status, ensure_ascii=False))
            if os.name != "nt":
                try:
                    os.chmod(self.update_cache_file, 0o600)
                except OSError:
                    pass
        except OSError:
            logger.warning("could not persist update status cache", exc_info=True)

    def get_update_status(self, fetch: bool = False) -> dict[str, Any]:
        """Return the cached update status, or run a check now when ``fetch`` is true."""
        cfg = self.sm.settings.update
        if not fetch:
            cached = self.load_update_cache()
            if cached is not None:
                return cached
        with self._update_lock:
            repo = update_mod.locate_repo(cfg.repo_dir)
            res = update_mod.check_status(
                repo, remote=cfg.remote, branch=cfg.branch, fetch=fetch, repository=cfg.repository
            )
            if fetch:
                self.save_update_cache(res)
            return res

    def maybe_auto_check_update(self) -> dict[str, Any] | None:
        """Run a check when enabled and due (once a day; hourly retry after failures)."""
        cfg = self.sm.settings.update
        if not getattr(cfg, "enabled", True) or not getattr(cfg, "auto_check", True):
            return None
        cached = self.load_update_cache()
        if cached is not None:
            last = float(cached.get("checked_at") or 0)
            interval = AUTO_UPDATE_RETRY_S if cached.get("reason") == "fetch_failed" else AUTO_UPDATE_INTERVAL_S
            if last and time.time() - last < interval:
                return None
        res = self.get_update_status(fetch=True)
        self.emit(None, "update.status", {"status": res}, persist=False)
        return res

    def start_auto_update(self) -> None:
        """Start the daily background update checker (called from the app lifespan)."""
        if self._auto_update_task is not None and not self._auto_update_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._auto_update_task = loop.create_task(self._auto_update_loop(), name="salfa-update-check")

    async def _auto_update_loop(self) -> None:
        await asyncio.sleep(2.0)  # let the server finish booting first
        while True:
            try:
                await asyncio.to_thread(self.maybe_auto_check_update)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a failed check must never kill the loop
                logger.exception("automatic update check failed")
            await asyncio.sleep(300.0)

    # --- lifecycle -------------------------------------------------------
    def startup(self) -> None:
        """Cancel stale work left by a previous server process."""
        self.db.reset_running_tasks()
        self.db.cancel_all_pending()
        self.processes.recover_stale()
        try:
            self._refresh_pr_titles()
        except Exception:  # noqa: BLE001 - best-effort data repair
            logger.exception("could not refresh PR titles")
        update_mod.start_parent_watchdog()

    async def shutdown(self) -> None:
        if self._auto_update_task is not None:
            self._auto_update_task.cancel()
            try:
                await self._auto_update_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._auto_update_task = None
        for session in list(self.sessions.values()):
            await session.stop()
        for t in list(self._bg):
            t.cancel()
        await self.processes.shutdown()
        await self.stt.shutdown()

    # --- events ----------------------------------------------------------
    def emit(self, task_id: str | None, type_: str, payload: dict[str, Any] | None = None, *, persist: bool = True) -> None:
        if payload and isinstance(payload.get("task"), dict):
            payload = {**payload, "task": public_task(payload["task"])}
        self.events.publish(task_id, type_, payload, persist=persist)

    # --- background process notifications (OpenCode-style synthetic resume) ---
    def _on_process_finished(self, task_id: str, process: dict[str, Any], output: str) -> None:
        task = self.db.get_task(task_id)
        if task is None or str(task.get("kind") or "task") == "quick":
            return
        if str(task.get("status") or "") in ("error", "interrupted", "deleted"):
            return
        if not self.db.list_messages(task_id):
            return  # not an agent task turn (e.g. direct registry use)
        sess = self.sessions.get(task_id)
        if sess is not None and sess.stop_requested:
            return
        proc_id = str(process.get("id") or "")
        command = str(process.get("command") or "")
        status = str(process.get("status") or "exited")
        exit_code = process.get("exit_code")
        limit = int(self.settings.agent.shell.max_output_chars or 30_000)
        capped = limit_output(
            output or "",
            max_lines=400,
            max_bytes=min(12_000, max(2_000, limit // 4)),
            spill_dir=self.paths.home / "cache" / "tool-output" / task_id,
            label="background-result",
        )
        body = capped.text.replace("</background-result", "&lt;/background-result")
        if not body.strip():
            body = "(no output)"
        state = "completed" if status == "exited" else ("cancelled" if status == "killed" else "error")
        attrs = (
            f'kind="shell" id="{html.escape(proc_id, quote=True)}" '
            f'state="{html.escape(state, quote=True)}" command="{html.escape(command, quote=True)}"'
        )
        if exit_code is not None:
            attrs += f' exit_code="{int(exit_code)}"'
        content = f"<background-result {attrs}>\n{body}\n</background-result>"
        meta = {
            "kind": "background_result",
            "background": {
                "id": proc_id,
                "command": command,
                "status": status,
                "exit_code": exit_code,
            },
        }
        running = bool(sess and sess.is_running())
        msg_meta = {**meta, **({"queued": True} if running else {})}
        msg = self.db.add_message(
            task_id, "user", content, meta=msg_meta, active=not running, epoch=task.get("prompt_epoch"),
        )
        self.emit(task_id, "message.created", {"message": msg})
        if not running:
            if sess is None:
                sess = self.session(task_id)
            if not sess.is_running() and not sess.stop_requested:
                self.db.update_task(task_id, status="running", error=None)
                self.emit(task_id, "task.updated", {"task": self.db.get_task(task_id)})
                sess.start()

    def _on_process_awaited(self, task_id: str, process_id: str) -> None:
        """The model already obtained this result via process_manage: drop a pending notice."""
        if not task_id or not process_id:
            return
        try:
            msgs = self.db.list_messages(task_id)
        except Exception:  # noqa: BLE001
            return
        for m in msgs:
            meta = m.get("meta") or {}
            bg = meta.get("background") if isinstance(meta.get("background"), dict) else {}
            if (
                meta.get("kind") == "background_result"
                and not m.get("active")
                and str(bg.get("id") or "") == process_id
            ):
                self.db.delete_message(task_id, int(m["seq"]))
                self.emit(task_id, "message.deleted", {"seq": m["seq"]})

    # --- lookups ---------------------------------------------------------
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

    # --- workspace folders + workflows -----------------------------------
    def workspace(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        """All folders of a task's workspace: primary first, then extra_dirs.

        Quick chats have no workspace.
        """
        if str(task.get("kind") or "task") == "quick":
            return []
        roots: list[dict[str, Any]] = []
        wd = task.get("workdir") or ""
        if wd:
            roots.append({"name": Path(wd).name or "root", "path": wd, "primary": True})
        for e in task.get("extra_dirs") or []:
            if isinstance(e, dict) and e.get("path"):
                item: dict[str, Any] = {"name": e.get("name") or Path(e["path"]).name, "path": e["path"], "primary": False}
                if e.get("description"):
                    item["description"] = str(e["description"])
                roots.append(item)
        return roots

    def _normalize_extra_dirs(self, raw: Any, *, primary: str = "", exclude_path: str = "") -> list[dict[str, str]]:
        items = raw if isinstance(raw, list) else []
        out: list[dict[str, str]] = []
        seen_paths: set[str] = {str(Path(primary).resolve())} if primary else set()
        seen_names: set[str] = {Path(primary).name} if primary else set()
        for item in items:
            if isinstance(item, dict):
                path_raw = str(item.get("path") or "").strip()
                name_raw = str(item.get("name") or "").strip()
                desc = str(item.get("description") or "").strip()[:200]
            else:
                path_raw = str(item or "").strip()
                name_raw, desc = "", ""
            if not path_raw:
                continue
            p = Path(path_raw).expanduser()
            if not p.is_dir():
                raise ValueError(f"workspace folder does not exist: {path_raw}")
            rp = str(p.resolve())
            if rp in seen_paths:
                if rp == (str(Path(exclude_path).resolve()) if exclude_path else None):
                    continue
                if rp == (str(Path(primary).resolve()) if primary else None):
                    raise ValueError(f"'{path_raw}' is already the primary working directory")
                continue
            seen_paths.add(rp)
            base = re.sub(r"[^A-Za-z0-9._-]+", "-", name_raw or Path(rp).name).strip("-") or "folder"
            name = base
            k = 2
            while name in seen_names:
                name = f"{base}-{k}"
                k += 1
            seen_names.add(name)
            entry = {"name": name, "path": rp}
            if desc:
                entry["description"] = desc
            out.append(entry)
        return out

    def _root_for(self, task: dict[str, Any], root: str = "") -> tuple[dict[str, Any], Path]:
        roots = self.workspace(task)
        if not roots:
            raise ValueError("this conversation has no workspace")
        if not root:
            return roots[0], Path(roots[0]["path"]).resolve()
        for r in roots:
            if r["name"] == root:
                return r, Path(r["path"]).resolve()
        if root == "primary":
            return roots[0], Path(roots[0]["path"]).resolve()
        raise ValueError(f"unknown workspace folder: {root}")

    def task_branches(self, task: dict[str, Any], *, refresh: bool = False) -> dict[str, Any]:
        """Git branch info for every workspace folder (status-bar branch dropdown)."""
        roots = self.workspace(task)
        if not roots:
            return {"task_id": task["id"], "roots": []}
        key = str(task["id"]) + "|" + "|".join(str(r.get("path") or "") for r in roots)
        now_m = time.monotonic()
        cached = self._branch_cache.get(key)
        if cached is not None and not refresh and now_m - cached[0] < 4.0:
            return {"task_id": task["id"], "roots": cached[1]}
        info = branches_mod.workspace_branches(roots)
        self._branch_cache[key] = (now_m, info)
        if len(self._branch_cache) > 100:
            for k in sorted(self._branch_cache, key=lambda x: self._branch_cache[x][0])[:20]:
                self._branch_cache.pop(k, None)
        return {"task_id": task["id"], "roots": info}

    @staticmethod
    def _validate_pr_url(raw: Any) -> str:
        url = str(raw or "").strip()
        if not url:
            raise ValueError("PR URL is required")
        if len(url) > 2000 or any(ch.isspace() or ord(ch) < 32 for ch in url):
            raise ValueError("PR URL contains invalid characters")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("PR URL must start with http:// or https://")
        return url

    @staticmethod
    def _pr_default_title(url: str) -> str:
        """Short PR title inferred from the URL: `#123` for pull/merge request links.

        Handles GitHub (`/pull/123`), GitLab (`/-/merge_requests/123`), Gitea/Forgejo
        (`/pulls/123`), Bitbucket (`/pull-requests/123`) and Azure DevOps
        (`/pullrequest/123`), with optional trailing slashes or sub-pages.
        """
        parsed = urlparse(url)
        path = parsed.path or ""
        match = re.search(
            r"/(?:pull|pulls|pull[-_]?requests?|pullrequests?|pullrequest|merge[-_]?requests?|mergerequests?|pr)/(\d+)(?:/|$)",
            path,
            re.IGNORECASE,
        )
        if match:
            return f"#{match.group(1)}"
        # Unknown layout: keep the last numeric path segment as the number if present.
        parts = [p for p in path.split("/") if p]
        for i, part in enumerate(parts):
            if part.isdigit() and i > 0 and any(k in parts[i - 1].lower() for k in ("pull", "merge", "pr")):
                return f"#{part}"
        return (parsed.hostname or "PR") + " PR"

    def _refresh_pr_titles(self) -> None:
        """Fix earlier PR links whose inferred title fell back to the domain name."""
        for task in self.db.list_tasks():
            prs = task.get("prs") or []
            if not isinstance(prs, list) or not prs:
                continue
            changed = False
            fixed: list[Any] = []
            for pr in prs:
                if not isinstance(pr, dict) or not pr.get("url"):
                    fixed.append(pr)
                    continue
                title = self._pr_default_title(str(pr["url"]))
                if title != pr.get("title"):
                    pr = {**pr, "title": title}
                    changed = True
                fixed.append(pr)
            if changed:
                self.db.update_task(str(task["id"]), prs=fixed)

    def add_pr(self, task_id: str, *, root: str = "", url: str = "") -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        if str(task.get("kind") or "task") != "task":
            raise ValueError("only tasks have workspace folders and pull request links")
        roots = self.workspace(task)
        if not roots:
            raise ValueError("this task has no workspace folders")
        root_name = str(root or "").strip()
        if root_name in ("", "primary"):
            root_name = str(roots[0]["name"])
        match = next((r for r in roots if r["name"] == root_name or r["path"] == root_name), None)
        if match is None:
            raise ValueError(f"unknown workspace folder: {root_name}")
        clean_url = self._validate_pr_url(url)
        prs = list(task.get("prs") or [])
        if any(str(p.get("url")) == clean_url and str(p.get("root")) == match["name"] for p in prs if isinstance(p, dict)):
            raise ValueError("this PR link is already saved for that folder")
        if len(prs) >= 50:
            raise ValueError("too many PR links on this task (max 50)")
        pr = {
            "id": new_id("pr"),
            "root": str(match["name"]),
            "repo": str(match["name"]),
            "url": clean_url,
            "title": self._pr_default_title(clean_url),
            "created_at": now(),
        }
        updated = self.db.update_task(task_id, prs=[*prs, pr])
        if updated is None:
            raise ValueError("task not found")
        self.emit(task_id, "task.updated", {"task": updated})
        return updated

    def remove_pr(self, task_id: str, pr_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        prs = [p for p in (task.get("prs") or []) if isinstance(p, dict) and str(p.get("id")) != str(pr_id)]
        if len(prs) == len(task.get("prs") or []):
            raise ValueError("PR link not found")
        updated = self.db.update_task(task_id, prs=prs)
        if updated is None:
            raise ValueError("task not found")
        self.emit(task_id, "task.updated", {"task": updated})
        return updated

    # --- notes (the task Notes tab; never injected into the model prompt) --------

    MAX_NOTES = 500
    MAX_NOTE_CHARS = 20_000

    @staticmethod
    def _cleaned_note_text(raw: Any) -> str:
        text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise ValueError("note text is required")
        if len(text) > Runtime.MAX_NOTE_CHARS:
            raise ValueError(f"note is too long (max {Runtime.MAX_NOTE_CHARS} characters)")
        return text

    def add_note(self, task_id: str, *, text: str = "") -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        clean = self._cleaned_note_text(text)
        notes = [n for n in (task.get("notes") or []) if isinstance(n, dict)]
        if len(notes) >= self.MAX_NOTES:
            raise ValueError(f"too many notes on this task (max {self.MAX_NOTES})")
        ts = now()
        note = {"id": new_id("note"), "text": clean, "created_at": ts, "updated_at": ts}
        updated = self.db.update_task(task_id, notes=[*notes, note])
        if updated is None:
            raise ValueError("task not found")
        self.emit(task_id, "task.updated", {"task": updated})
        return updated

    def update_note(self, task_id: str, note_id: str, *, text: str = "") -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        clean = self._cleaned_note_text(text)
        notes = [n for n in (task.get("notes") or []) if isinstance(n, dict)]
        if not any(str(n.get("id")) == str(note_id) for n in notes):
            raise ValueError("note not found")
        ts = now()
        notes = [
            {**n, "text": clean, "updated_at": ts} if str(n.get("id")) == str(note_id) else n
            for n in notes
        ]
        updated = self.db.update_task(task_id, notes=notes)
        if updated is None:
            raise ValueError("task not found")
        self.emit(task_id, "task.updated", {"task": updated})
        return updated

    def delete_note(self, task_id: str, note_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        notes = [n for n in (task.get("notes") or []) if isinstance(n, dict)]
        kept = [n for n in notes if str(n.get("id")) != str(note_id)]
        if len(kept) == len(notes):
            raise ValueError("note not found")
        updated = self.db.update_task(task_id, notes=kept)
        if updated is None:
            raise ValueError("task not found")
        self.emit(task_id, "task.updated", {"task": updated})
        return updated

    # --- tasks -----------------------------------------------------------
    def create_task(
        self,
        *,
        agent_id: str | None = None,
        workdir: str = "",
        provider_id: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        approval_mode: str | None = None,
        title: str | None = None,
        send_mode: str | None = None,
        kind: str = "task",
        subagents_enabled: bool = True,
        workflow_enabled: bool = False,
        skills_enabled: list[Any] | None = None,
        extra_dirs: list[Any] | None = None,
        defer_baseline: bool = False,
    ) -> dict[str, Any]:
        settings = self.settings
        kind = kind if kind in ("task", "quick") else "task"
        skills_selection = _clean_skills_enabled(skills_enabled)
        agent = self.resolve_agent(agent_id or "default")
        if agent is None:
            raise ValueError("no agent profiles exist")
        wd: Path | None = None
        extras: list[dict[str, str]] = []
        if kind == "task":
            if not str(workdir or "").strip():
                raise ValueError("working directory is required")
            wd = Path(workdir).expanduser()
            if not wd.is_dir():
                raise ValueError(f"working directory does not exist: {workdir}")
            wd = wd.resolve()
            extras = self._normalize_extra_dirs(extra_dirs, primary=str(wd))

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
            kind=kind,
            subagents_enabled=bool(subagents_enabled) if kind == "task" else False,
            workflow_enabled=bool(workflow_enabled) if kind == "task" else False,
            skills_enabled=skills_selection,
            workdir=str(wd) if wd else "",
            extra_dirs=extras,
            provider_id=provider_id,
            model=model,
            reasoning_effort=eff or None,
            approval_mode=appr,
            send_mode=send,
            title=(title or ("Quick chat" if kind == "quick" else "New task")).strip() or "New task",
            title_source="user" if title else "auto",
            context_window=int(mspec.get("context_window") or 128_000),
        )
        if kind == "task" and wd is not None:
            can_defer = False
            if defer_baseline:
                try:
                    asyncio.get_running_loop()
                    can_defer = True
                except RuntimeError:
                    can_defer = False
            if can_defer:
                # Task creation returns instantly; the git/snapshot baseline is built in a
                # background thread and the GUI refreshes when it finishes (large folders with
                # Windows Defender scanning used to block task creation for ~10 seconds).
                self.tracker.begin_baseline(task["id"])
                self.db.update_task(task["id"], baseline={"kind": "pending", "root": str(wd)})
                self._start_baseline_thread(task["id"], str(wd))
            else:
                try:
                    baseline = self.tracker.init_baseline(task["id"], str(wd))
                    self.db.update_task(task["id"], baseline=baseline)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("baseline snapshot failed for %s: %s", task["id"], exc)
        self.build_epoch(task["id"], bump=False)
        task = self.db.get_task(task["id"])  # type: ignore[assignment]
        self.emit(task["id"], "task.created", {"task": task})
        return task

    def _start_baseline_thread(self, task_id: str, workdir: str) -> None:
        """Build the change-tracking baseline off the event loop."""
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        def _work() -> None:
            try:
                baseline = self.tracker.init_baseline(task_id, workdir)
            except Exception as exc:  # noqa: BLE001
                logger.warning("baseline snapshot failed for %s: %s", task_id, exc)
                baseline = {"kind": "none", "root": workdir}
            if self.db.get_task(task_id) is None:
                self.tracker.finish_baseline(task_id)
                return
            # Persist and release waiters from this thread: a request/tool waiting on the
            # baseline must not depend on the event loop running a callback (that would
            # deadlock when the waiter itself is on the event loop).
            self.db.update_task(task_id, baseline=baseline)
            self.tracker.finish_baseline(task_id, prime_empty=True)

            def _done() -> None:
                updated = self.db.get_task(task_id)
                if updated:
                    self.emit(task_id, "task.updated", {"task": updated})
                self.emit_files_changed(task_id)

            if loop is not None and loop.is_running():
                try:
                    loop.call_soon_threadsafe(_done)
                except RuntimeError:
                    pass
            else:
                _done()

        import threading

        threading.Thread(target=_work, name=f"salfa-baseline-{task_id[:8]}", daemon=True).start()

    def build_epoch(self, task_id: str, *, bump: bool = True) -> dict[str, Any] | None:
        task = self.db.get_task(task_id)
        if task is None:
            return None
        settings = self.settings
        agent = self.agent_for(task)
        kind = str(task.get("kind") or "task")
        quick = kind == "quick"
        memory_snap = self.memory.snapshot() if (settings.memory.enabled and not quick) else {"memory": "", "user": ""}
        roots = self.workspace(task)
        wd = Path(task["workdir"]) if (task.get("workdir") and kind == "task") else None
        git_root = self.tracker.git_root(str(wd)) if (wd and not quick) else None
        has_git = git_root is not None
        workflow_on = kind == "task" and bool(task.get("workflow_enabled"))
        workflow_text = workflow_mod.PROMPT_INSTRUCTIONS if workflow_on else ""
        skills_selection = _skills_selection(task)
        subagents_on = kind == "task" and subagents_enabled_for(task, agent, settings)
        payload = build_epoch_payload(
            agent=agent,
            settings=settings,
            paths=self.paths,
            skills=self.skills,
            memory_snapshot=memory_snap,
            workdir=wd,
            approval_mode=task["approval_mode"],
            has_git=has_git,
            workspace=roots,
            git_branch=_read_git_branch(git_root),
            git_root=str(git_root or ""),
            workflow_text=workflow_text,
            kind=kind,
            subagents_enabled=subagents_on,
            workflow_enabled=workflow_on,
            skills_enabled=skills_selection,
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
                "memory_hash": "" if quick else sha256_text(memory_snap.get("memory", "") + "\x00" + memory_snap.get("user", "")),
                "skills_hash": "" if quick else self._skills_hash_for(task),
            },
        )
        if updated:
            self.emit(task_id, "task.updated", {"task": updated})
        return updated

    def subagent_system_prompt(self, task: dict[str, Any], agent: Agent) -> str:
        """Build the fresh system prompt for one delegated subagent conversation."""
        settings = self.settings
        memory_snap = self.memory.snapshot() if settings.memory.enabled else {"memory": "", "user": ""}
        roots = self.workspace(task)
        wd = Path(task["workdir"]) if task.get("workdir") else None
        git_root = self.tracker.git_root(str(wd)) if wd else None
        return build_subagent_system_prompt(
            agent=agent,
            settings=settings,
            skills=self.skills,
            memory_snapshot=memory_snap,
            workdir=wd,
            approval_mode=task["approval_mode"],
            has_git=git_root is not None,
            workspace=roots,
            git_branch=_read_git_branch(git_root),
            git_root=str(git_root or ""),
            skills_enabled=_skills_selection(task),
        )

    def _skills_hash_for(self, task: dict[str, Any]) -> str:
        if not self.settings.skills.enabled:
            return ""
        selection = _skills_selection(task)
        return sha256_text(
            dumps(
                self.skills.index(
                    disabled=self.settings.skills.disabled, max_items=999, desc_limit=50, only=selection,
                )
            )
        )

    def _epoch_drifted(self, task: dict[str, Any]) -> bool:
        if str(task.get("kind") or "task") == "quick":
            return False
        meta = self.db.kv_get(f"epoch_meta:{task['id']}", {}) or {}
        snap = self.memory.snapshot() if self.settings.memory.enabled else {"memory": "", "user": ""}
        mem_hash = sha256_text(snap.get("memory", "") + "\x00" + snap.get("user", ""))
        skills_hash = self._skills_hash_for(task)
        return mem_hash != meta.get("memory_hash") or skills_hash != meta.get("skills_hash")

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        allowed = {
            "title", "approval_mode", "send_mode", "reasoning_effort", "extra_dirs", "lifecycle",
            "workflow_enabled", "skills_enabled",
        }
        clean: dict[str, Any] = {}
        rebuild_epoch = False
        if str(task.get("kind") or "task") == "quick" and "extra_dirs" in fields:
            raise ValueError("this conversation has no workspace folders")
        if "workflow_enabled" in fields:
            if str(task.get("kind") or "task") == "quick":
                if fields["workflow_enabled"]:
                    raise ValueError("quick chats have no workflow plan")
            else:
                clean["workflow_enabled"] = 1 if fields["workflow_enabled"] else 0
                rebuild_epoch = True
        if "skills_enabled" in fields:
            clean["skills_enabled"] = _clean_skills_enabled(fields["skills_enabled"])
            rebuild_epoch = True
        if "lifecycle" in fields:
            life = str(fields["lifecycle"] or "").strip().lower()
            if life not in ("active", "done", "abandoned"):
                raise ValueError("lifecycle must be one of: active, done, abandoned")
            clean["lifecycle"] = life
        if "extra_dirs" in fields:
            if str(task.get("kind") or "task") == "quick":
                raise ValueError("this conversation has no workspace folders")
            clean["extra_dirs"] = self._normalize_extra_dirs(fields["extra_dirs"], primary=task.get("workdir") or "")
            rebuild_epoch = True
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
            if rebuild_epoch:
                self.build_epoch(task_id, bump=True)
                updated = self.db.get_task(task_id) or updated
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
        self._branch_cache.clear()
        self.tracker.forget(task_id)
        import shutil

        shutil.rmtree(self.paths.snapshots_dir / task_id, ignore_errors=True)
        shutil.rmtree(self.paths.attachments_dir / task_id, ignore_errors=True)
        await self.processes.shutdown_task(task_id)
        self.db.delete_task(task_id)
        self.emit(task_id, "task.deleted", {"task_id": task_id})

    # --- attachments -----------------------------------------------------
    def attachment_by_id(self, attachment_id: str) -> dict[str, Any] | None:
        return self.db.get_attachment(str(attachment_id or ""))

    def save_attachment_upload(self, task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate + store one uploaded attachment (base64 JSON) and return its public row."""
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        name, mime, data = attachments_mod.decode_upload_body(body if isinstance(body, dict) else {})
        kind = attachments_mod.classify(name, mime, data)[1]
        att_id = new_id("att")
        rel = attachments_mod.storage_rel(task_id, att_id, name, mime)
        target = self.paths.home / rel
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(target.parent, 0o700)
                except OSError:
                    pass
            target.write_bytes(data)
            if os.name != "nt":
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
            text_content = attachments_mod.extract_text(name, mime, data) if kind == "file" else None
            row = self.db.add_attachment(
                task_id, id=att_id, name=name, mime=mime, size=len(data), kind=kind,
                path=rel, text_content=text_content, source="user",
            )
        except Exception:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return attachments_mod.public_attachment(row)

    def delete_attachment(self, task_id: str, attachment_id: str) -> None:
        row = self.db.get_attachment(attachment_id)
        if row is None or row.get("task_id") != task_id:
            raise ValueError("attachment not found")
        try:
            path = ensure_within(self.paths.attachments_dir, self.paths.home / str(row.get("path") or ""))
        except ValueError as exc:
            raise ValueError("attachment not found") from exc
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        self.db.delete_attachment(attachment_id)

    def attachment_path(self, attachment_id: str) -> tuple[dict[str, Any], Path] | None:
        row = self.db.get_attachment(attachment_id)
        if row is None:
            return None
        try:
            path = ensure_within(self.paths.attachments_dir, self.paths.home / str(row.get("path") or ""))
        except ValueError:
            return None
        if not path.is_file():
            return None
        return row, path

    def attach_message_images(
        self, task: dict[str, Any], msg: dict[str, Any] | None, *, source: str, tool_name: str | None = None, ok: bool = True
    ) -> dict[str, Any] | None:
        """Copy local images referenced by an assistant/tool message into task storage and
        record them in ``meta.images`` (the GUI shows them inline; paths stay real files)."""
        if msg is None or not ok:
            return msg
        task_id = str(task.get("id") or msg.get("task_id") or "")
        if not task_id:
            return msg
        meta = dict(msg.get("meta") or {})
        existing = [im for im in (meta.get("images") or []) if isinstance(im, dict)]
        seen_paths = {str(im.get("source_path") or "") for im in existing if im.get("source_path")}
        content = str(msg.get("content") or "")
        kind = str(task.get("kind") or "task")
        workdir = str(self._task_fs_root(task)) if kind == "task" else None
        paths = attachments_mod.extract_media_refs(content, tool_result=(source == "tool"), workdir=workdir)
        # Quick chats have no filesystem tools: only serve images that already live in task storage.
        if str(task.get("kind") or "task") == "quick":
            allowed_root = str((self.paths.attachments_dir / task_id).resolve())
            paths = [p for p in paths if str(Path(p).resolve()).startswith(allowed_root + os.sep)]
        new_images: list[dict[str, Any]] = []
        for raw_path in paths:
            if len(existing) + len(new_images) >= attachments_mod.MAX_GENERATED_IMAGES_PER_MESSAGE:
                break
            path = Path(raw_path)
            resolved = str(path.resolve()) if path.exists() else raw_path
            if resolved in seen_paths:
                continue
            try:
                if path.stat().st_size > attachments_mod.MAX_GENERATED_IMAGE_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            if not data or len(data) > attachments_mod.MAX_GENERATED_IMAGE_BYTES:
                continue
            mime = attachments_mod.sniff_image_mime(data)
            if not mime:
                continue
            att_id = new_id("att")
            rel = attachments_mod.storage_rel(task_id, att_id, path.name, mime)
            target = self.paths.home / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if os.name != "nt":
                    try:
                        os.chmod(target.parent, 0o700)
                    except OSError:
                        pass
                target.write_bytes(data)
                if os.name != "nt":
                    try:
                        os.chmod(target, 0o600)
                    except OSError:
                        pass
                row = self.db.add_attachment(
                    task_id, id=att_id, name=attachments_mod.sanitize_filename(path.name), mime=mime,
                    size=len(data), kind="image", path=rel, source=("tool" if source == "tool" else "generated"),
                    message_seq=int(msg.get("seq") or 0) or None,
                )
            except Exception:  # noqa: BLE001
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            pub = attachments_mod.public_attachment(row)
            pub["source_path"] = resolved
            if tool_name:
                pub["tool"] = tool_name
            new_images.append(pub)
            seen_paths.add(resolved)
        if new_images:
            meta["images"] = [*existing, *new_images]
            updated = self.db.update_message(task_id, int(msg["seq"]), meta=meta)
            if updated is not None:
                return updated
        return msg

    # --- messaging -------------------------------------------------------
    async def send_message(
        self, task_id: str, text: str, mode: str | None = None, attachment_ids: list[str] | None = None
    ) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("task not found")
        kind = str(task.get("kind") or "task")
        workspace_kind = kind == "task"
        text = (text or "").strip()
        ids: list[str] = []
        if attachment_ids is not None:
            if not isinstance(attachment_ids, list):
                raise ValueError("attachment_ids must be a list")
            for raw in attachment_ids:
                aid = str(raw or "").strip()
                if aid and aid not in ids:
                    ids.append(aid)
            if len(ids) > attachments_mod.MAX_ATTACHMENTS_PER_MESSAGE:
                raise ValueError(f"too many attachments in one message (max {attachments_mod.MAX_ATTACHMENTS_PER_MESSAGE})")
        att_rows: list[dict[str, Any]] = []
        for aid in ids:
            row = self.db.get_attachment(aid)
            if row is None or str(row.get("task_id")) != task_id:
                raise ValueError("attachment not found for this conversation")
            if row.get("message_seq") is not None:
                raise ValueError(f"attachment '{row.get('name')}' was already sent")
            att_rows.append(row)
        if not text and not att_rows:
            raise ValueError("message is empty")
        if sum(int(r.get("size") or 0) for r in att_rows) > attachments_mod.MAX_MESSAGE_ATTACHMENT_BYTES:
            raise ValueError("attachments in one message are too large (max 40 MB total)")
        raw_text = text
        base_meta: dict[str, Any] = {}
        if workspace_kind and text:
            # @file / @file#symbol references expand into a context block appended to the
            # message (tail of the transcript -> keeps the prefix cache intact).
            text, refs = self.expand_references(task, text)
            if refs:
                base_meta["refs"] = refs
        if att_rows:
            block = attachments_mod.attachments_block(att_rows, self.paths.home)
            text = f"{text}\n\n{block}" if text else block
            base_meta["attachments"] = [attachments_mod.public_attachment(r) for r in att_rows]
        if kind == "task" and bool(task.get("workflow_enabled")):
            status = workflow_mod.status_text(task.get("workflow"))
            if status:
                text = text + "\n\n" + status
        session = self.session(task_id)

        def bind(msg: dict[str, Any]) -> dict[str, Any]:
            if ids:
                self.db.bind_attachments(ids, int(msg["seq"]))
            return msg

        if session.is_running():
            effective = mode if mode in ("steer", "queue") else task["send_mode"]
            if effective == "steer":
                msg = self.db.add_message(task_id, "user", text, meta={**base_meta, "steer": True, "pending": True}, active=False, epoch=task.get("prompt_epoch"))
                msg = bind(msg)
                self.emit(task_id, "message.created", {"message": msg})
                return {"seq": msg["seq"], "mode": "steer"}
            msg = self.db.add_message(task_id, "user", text, meta={**base_meta, "queued": True}, active=False, epoch=task.get("prompt_epoch"))
            msg = bind(msg)
            self.emit(task_id, "message.created", {"message": msg})
            return {"seq": msg["seq"], "mode": "queue"}

        # Idle: optionally start a new prompt epoch so memory/skill changes apply immediately.
        if self.settings.memory.refresh == "new_epoch" and self._epoch_drifted(task):
            task = self.build_epoch(task_id) or task
        had_user = any(m["role"] == "user" for m in self.db.list_messages(task_id, active_only=True))
        msg = self.db.add_message(task_id, "user", text, meta=base_meta or None, active=True, epoch=task.get("prompt_epoch"))
        msg = bind(msg)
        self.emit(task_id, "message.created", {"message": msg})
        if not had_user and task.get("title_source") == "auto":
            title_seed = raw_text or (f"Attached {att_rows[0]['name']}" if att_rows else "New task")
            self.schedule_title(task_id, title_seed)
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
        if isinstance(meta.get("attachments"), list):
            self.db.bind_attachments([str(a.get("id")) for a in meta["attachments"] if isinstance(a, dict)], int(new_msg["seq"]))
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
        for att in meta.get("attachments") or []:
            if isinstance(att, dict) and att.get("id"):
                try:
                    self.delete_attachment(task_id, str(att["id"]))
                except ValueError:
                    pass
        self.emit(task_id, "message.deleted", {"seq": seq})
        return {"ok": True}

    # --- approvals & questions -------------------------------------------
    def _task_fs_root(self, task: dict[str, Any]) -> Path:
        """Base directory for file/shell tools: the task workspace, or home for quick chats."""
        if str(task.get("kind") or "task") == "task" and task.get("workdir"):
            return Path(task["workdir"])
        return Path.home()

    def build_preview(self, task: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
        workdir = self._task_fs_root(task)
        try:
            if name == "shell":
                return {"kind": "command", "command": str(args.get("command") or "")}
            if name in ("write_file", "edit_file"):
                rel = str(args.get("path") or "")
                raw_target = Path(rel).expanduser()
                target = ensure_within(workdir, raw_target).resolve()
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
        # Finished tasks don't need their session object anymore — keeping one per task ever
        # run leaked a growing dict on long-lived servers. A new session is created on demand.
        if self.sessions.get(task_id) is session:
            self.sessions.pop(task_id, None)
        if task is None:
            return
        self.emit(task_id, "run.finished", {"task_id": task_id, "status": task["status"]})
        # Learning is manual-only: reflection never runs automatically after a turn.
        session.stop_requested = False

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
        # Cost: prefer what the provider itself reported for this request (Copilot's
        # `copilot_usage.total_nano_aiu`, gateways returning usage.cost / total_cost), then
        # the model's configured per-million pricing, else unknown (0).
        reported = usage.get("cost_usd")
        pricing = (model or {}).get("pricing") or {}
        if isinstance(reported, (int, float)) and not isinstance(reported, bool):
            cost = float(reported)
            cost_source = "provider"
        elif pricing:
            cost = compute_cost(model, usage)
            cost_source = "pricing"
        else:
            pid = task.get("provider_id") or ""
            cat_pricing = self.pricing_catalog.pricing_for(pid, self.sm.get_provider_config(pid), task.get("model") or "")
            if cat_pricing:
                cost = compute_cost({"pricing": cat_pricing}, usage)
                cost_source = "catalog"
            else:
                cost = 0.0
                cost_source = "unknown"
        self.db.log_usage(task["id"], purpose, task["provider_id"], task["model"], usage, latency_ms, cost)
        if purpose not in ("main", "subagent"):
            return
        # Subagent calls run concurrently and must accumulate into the same task totals without
        # racing or overwriting the main conversation's context meter / last_usage snapshot.
        task = self.db.get_task(task["id"]) or task
        ti = int(task.get("tokens_in") or 0) + int(usage.get("input_tokens") or 0)
        tc = int(task.get("tokens_cached") or 0) + int(usage.get("cached_tokens") or 0)
        to = int(task.get("tokens_out") or 0) + int(usage.get("output_tokens") or 0)
        total_cost = float(task.get("cost_usd") or 0) + cost
        if purpose == "main":
            ctx_tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
            last = {
                **usage,
                "latency_ms": latency_ms,
                "cost_usd": round(cost, 6),
                "cost_source": cost_source,
                "cache_rate": (usage.get("cached_tokens", 0) / usage["input_tokens"]) if usage.get("input_tokens") else 0.0,
            }
        else:
            ctx_tokens = int(task.get("context_tokens") or 0)
            last = task.get("last_usage") or {}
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

    # --- pricing catalog (cost estimates for providers without per-request cost) ---
    def ensure_pricing_catalog(self, task: dict[str, Any]) -> None:
        """Kick off a background models.dev refresh (24 h TTL) when a task needs rates.

        Used for providers that don't report a per-request cost: CommandCode (its CLI prices
        calls from the models.dev catalog) and as a Copilot fallback. An explicit ``pricing``
        on the model spec in config.yaml always wins and skips the catalog. Nothing blocks
        the turn — the refresh starts before the model request goes out — so if the cache is
        missing the very first call may be recorded as unknown-cost until the refresh lands.
        """
        pid = task.get("provider_id") or ""
        cfg = self.sm.get_provider_config(pid)
        if cfg is None or catalog_provider_key(pid, cfg) is None:
            return
        model = cfg.model(task.get("model") or "")
        if (model or {}).get("pricing"):
            return
        if self.pricing_catalog.stale():
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return  # sync caller/tests: nothing to refresh against
            self._spawn(self.pricing_catalog.ensure_fresh())

    # --- debug capture (Debug tab) ---------------------------------------
    def debug_capture(self, task: dict[str, Any] | None, purpose: str = "main", *, provider_id: str = "", model: str = "", attempt: int = 1) -> dict[str, Any] | None:
        """Start a request/response capture dict, or None when Debug is disabled."""
        if not self.settings.debug.enabled:
            return None
        return {
            "task_id": (task or {}).get("id") or "",
            "purpose": purpose,
            "provider_id": provider_id or (task or {}).get("provider_id") or "",
            "model": model or (task or {}).get("model") or "",
            "attempt": int(attempt or 1),
            "started": time.time(),
            "request": None,
            "response": None,
        }

    def finish_debug(self, capture: dict[str, Any] | None, *, status: str = "ok", error: str | None = None, latency_ms: int | None = None) -> dict[str, Any] | None:
        """Persist a capture dict (capped at debug.max_chars) and notify the GUI."""
        if not capture:
            return None
        task_id = str(capture.get("task_id") or "")
        if not task_id or self.db.get_task(task_id) is None:
            return None
        if latency_ms is None:
            latency_ms = int((time.time() - float(capture.get("started") or time.time())) * 1000)
        cap = max(2000, int(self.settings.debug.max_chars or 400_000))
        request = capture.get("request")
        response = capture.get("response")
        if response is None:
            response = {"error": error} if error else {}
        if error and isinstance(response, dict) and "error" not in response:
            response = {**response, "error": error}
        # Cap oversized payloads with a visible marker instead of dropping the entry.
        req_text = dumps(request) if request is not None else ""
        res_text = dumps(response)
        if len(req_text) > cap:
            req_text = req_text[:cap] + f"…[truncated at {cap} chars — raise debug.max_chars to see more]"
        if len(res_text) > cap:
            res_text = res_text[:cap] + f"…[truncated at {cap} chars — raise debug.max_chars to see more]"
        entry = self.db.add_debug_entry(
            task_id, purpose=str(capture.get("purpose") or "main"),
            provider_id=str(capture.get("provider_id") or ""), model=str(capture.get("model") or ""),
            attempt=int(capture.get("attempt") or 1), latency_ms=int(latency_ms), status=status,
            request=req_text, response=res_text, max_entries=int(self.settings.debug.max_entries or 0),
        )
        if entry:
            meta = {k: v for k, v in entry.items() if k not in ("request", "response", "task_id")}
            meta["task_id"] = task_id
            self.emit(task_id, "debug.recorded", {"entry": meta}, persist=False)
        return entry

    def emit_files_changed(self, task_id: str) -> None:
        task = self.db.get_task(task_id)
        if task is None:
            return
        self.tracker.invalidate(task_id)
        self.review.invalidate()
        try:
            data = self.tracker.changes(task, include_accepted=False, use_cache=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("changes computation failed: %s", exc)
            return
        light = [{"path": f["path"], "status": f["status"], "adds": f["adds"], "dels": f["dels"]} for f in data["files"]]
        self.emit(task_id, "files.changed", {"task_id": task_id, "summary": data["summary"], "files": light, "rev": now()})

    # --- title -----------------------------------------------------------
    def schedule_title(self, task_id: str, first_text: str) -> None:
        self._spawn(self._generate_title(task_id, first_text))

    TITLE_SYSTEM = (
        "You write short, specific titles for a conversation. Reply with only the title: "
        "at most 6 words, no quotes, no trailing period, no preamble, no explanation. "
        "If the first message is a greeting or small talk, use a short descriptive title "
        '(for example "Greeting" or "Quick hello") — never reply that no task was provided.'
    )
    _BAD_TITLE_RE = re.compile(r"^(no\s+(coding\s+)?task\b|no\s+task\b|n/?a\b|none\b|untitled\b|not\s+applicable\b)", re.I)

    async def _generate_title(self, task_id: str, text: str) -> None:
        try:
            task = self.db.get_task(task_id)
            if task is None or task["title_source"] != "auto":
                return
            title = ""
            capture = self.debug_capture(task, "title")
            capture_done = False
            try:
                # Reasoning gateways (e.g. CommandCode + DeepSeek) may spend tokens thinking even
                # with thinking disabled, so the budget must leave room for the title itself.
                # If a reply still ends as `length` without text, retry once with a larger budget.
                max_tokens = 512
                out: dict[str, Any] = {}
                for _attempt in range(2):
                    out = await aux_complete(
                        self.sm, "title", task,
                        system=self.TITLE_SYSTEM,
                        user_text=text[:1500],
                        max_tokens=max_tokens,
                        capture=capture,
                    )
                    if out.get("usage"):
                        self.db.log_usage(task_id, "title", out.get("provider_id") or "", out.get("model_id") or "", out["usage"], None, 0.0)
                    raw = (out.get("text") or "").strip()
                    if raw:
                        first = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
                        raw = re.sub(r"^(title|name)\s*[:\-–]\s*", "", first, flags=re.I)
                        raw = raw.strip(" \t\"'`#*-.\u201c\u201d\u2018\u2019").strip()
                        candidate = raw[:60]
                        # a refusal like "No coding task provided" is not a title — keep the
                        # first-message fallback instead of surfacing it in the sidebar
                        if candidate and not self._BAD_TITLE_RE.match(candidate):
                            title = candidate
                            break
                    if out.get("finish_reason") != "length":
                        break
                    max_tokens *= 3
                self.finish_debug(capture)
                capture_done = True
            except Exception as exc:  # noqa: BLE001
                if not capture_done:
                    self.finish_debug(capture, status="error", error=str(exc))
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

    # --- learning (manual only: task header button / `salfa learn`) -------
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
        extra_roots: dict[str, Path] = {}
        for w in self.workspace(task):
            if not w.get("primary") and w.get("path"):
                extra_roots[str(w["name"])] = Path(str(w["path"]))
        selection = _skills_selection(task)
        if str(task.get("kind") or "task") == "quick" and selection is None:
            selection = []  # quick chats default to no skills until selected per chat
        return ToolContext(
            workdir=self._task_fs_root(task),
            task_id=task["id"],
            settings=self.settings,
            memory=self.memory,
            skills=self.skills,
            skills_enabled=selection,
            server_url=self.server_url,
            token=self.token,
            bin_dir=self.paths.bin_dir,
            salfa_home=self.paths.home,
            spill_dir=self.paths.home / "cache" / "tool-output" / task["id"],
            extra_roots=extra_roots,
            processes=self.processes,
        )

    async def tool_catalog(self, agent: Agent | None, *, discover: bool = True) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in BUILTIN_TOOLS:
            fn = t["function"]
            if agent is not None and not agent.allows_tool(fn["name"]):
                continue
            out.append({"name": fn["name"], "description": fn["description"], "source": "builtin", "read_only": fn["name"] in READ_ONLY_TOOLS or fn["name"] == "vision_analyze", "input_schema": fn["parameters"]})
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
            # Never trust a server's read_only hint for the approval decision.
            if needs_approval(self.settings, task["approval_mode"], tool, args, read_only=False):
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
        return await run_custom_tool(ct, args, workdir=self._task_fs_root(task))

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
            "processes": self.processes.list_task(task_id),
            "stream": session.live if session else None,
            "running": bool(session and session.is_running()),
        }

    # --- workspace files (Files tab, search, quick open, symbol refs) ----
    def list_dir(self, task: dict[str, Any], rel: str = "", root: str = "") -> dict[str, Any]:
        info, wd = self._root_for(task, root)
        is_primary = bool(info.get("primary"))
        target = ensure_within(wd, Path(rel or "."))
        if not target.is_dir():
            raise ValueError("not a directory")
        changed: set[str] = set()
        pending = (task.get("baseline") or {}).get("kind") == "pending"
        if is_primary and not pending:
            try:
                # Non-blocking: return stale/empty change dots and refresh the git diff in the
                # background, so opening a folder never waits for a full repository diff.
                changed = self.tracker.changed_paths_cached(task)
            except Exception:  # noqa: BLE001
                pass
        repo_root = self.tracker.git_root(wd) if is_primary else None
        repo_root_path = Path(repo_root) if repo_root else None
        entries = []
        dirs: list[tuple[str, dict[str, Any]]] = []
        files: list[tuple[str, dict[str, Any]]] = []
        try:
            with os.scandir(target) as it:
                for de in it:
                    name = de.name
                    if name in (".git", "node_modules", "__pycache__", ".venv", ".pytest_cache"):
                        continue
                    try:
                        if de.is_symlink():
                            continue
                        if de.is_dir(follow_symlinks=False):
                            dirs.append((name.lower(), {"name": name, "path": self._rel(wd, Path(de.path)), "type": "dir"}))
                            continue
                        stat = de.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    child = Path(de.path)
                    rel_path = self._rel(wd, child)
                    changed_flag = is_primary and (
                        rel_path in changed
                        or (repo_root_path is not None and self._rel(repo_root_path, child) in changed)
                    )
                    files.append((name.lower(), {
                        "name": name, "path": rel_path, "type": "file", "size": stat.st_size, "changed": changed_flag,
                    }))
        except OSError as exc:
            raise ValueError(str(exc)) from exc
        entries = [e for _, e in sorted(dirs, key=lambda x: x[0])] + [e for _, e in sorted(files, key=lambda x: x[0])]
        return {"path": self._rel(wd, target) if target != wd else "", "entries": entries, "root": info["name"]}

    @staticmethod
    def _rel(base: Path, p: Path) -> str:
        try:
            return str(p.relative_to(base))
        except ValueError:
            return str(p)

    def workfile_path(self, task: dict[str, Any], rel: str, root: str = "") -> Path:
        """Resolve a Files-tab workspace file to a real path inside the task workspace."""
        _info, wd = self._root_for(task, root)
        target = ensure_within(wd, Path(rel or ""))
        if not target.is_file():
            raise ValueError("file not found")
        return target

    def read_workfile(self, task: dict[str, Any], rel: str, root: str = "") -> dict[str, Any]:
        info, wd = self._root_for(task, root)
        target = ensure_within(wd, Path(rel or ""))
        if not target.is_file():
            raise ValueError("file not found")
        size = target.stat().st_size
        with target.open("rb") as fh:
            raw = fh.read(600_001)  # only the preview window; never slurp huge files
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        binary = is_binary_bytes(raw)
        truncated = size > 600_000
        content = ""
        if not binary:
            content = raw[:600_000].decode("utf-8", errors="replace")
        return {"path": rel, "root": info["name"], "size": size, "mime": mime, "binary": binary, "truncated": truncated, "content": content}

    def _workfile_target(self, task: dict[str, Any], rel: str, root: str = ""):
        info, wd = self._root_for(task, root)
        if not str(rel or "").strip():
            raise ValueError("path is required")
        target = ensure_within(wd, Path(rel))
        return info, wd, target

    def file_rename(self, task: dict[str, Any], rel: str, new_name: str, root: str = "") -> dict[str, Any]:
        """Rename one workspace file in place (same folder), refusing path escapes and clashes."""
        info, wd, target = self._workfile_target(task, rel, root)
        if not target.is_file():
            raise ValueError("file not found")
        name = str(new_name or "").strip()
        if not name or name in (".", "..") or any(ch in name for ch in ("/", "\\", "\x00")):
            raise ValueError("invalid file name")
        dest = target.parent / name
        ensure_within(wd, dest)
        if dest.exists() or dest.is_symlink():
            raise ValueError(f"a file named '{name}' already exists")
        old_rel = self._rel(wd, target)
        target.rename(dest)
        self.emit_files_changed(task["id"])
        return {"path": self._rel(wd, dest), "old_path": old_rel, "root": info["name"], "name": name}

    def file_duplicate(self, task: dict[str, Any], rel: str, root: str = "") -> dict[str, Any]:
        """Copy one workspace file next to itself as `<name> copy.<ext>` (unique name)."""
        info, wd, target = self._workfile_target(task, rel, root)
        if not target.is_file():
            raise ValueError("file not found")
        stem, suffix = target.stem, target.suffix
        for i in range(1, 1000):
            name = f"{stem} copy{suffix}" if i == 1 else f"{stem} copy {i}{suffix}"
            dest = target.parent / name
            if not dest.exists() and not dest.is_symlink():
                break
        else:
            raise ValueError("could not find a free duplicate name")
        ensure_within(wd, dest)
        shutil.copy2(target, dest)
        self.emit_files_changed(task["id"])
        return {"path": self._rel(wd, dest), "root": info["name"], "name": name}

    def delete_workfile(self, task: dict[str, Any], rel: str, root: str = "") -> dict[str, Any]:
        """Delete one workspace file (never a directory)."""
        _info, wd, target = self._workfile_target(task, rel, root)
        if not (target.is_file() or target.is_symlink()):
            raise ValueError("file not found")
        if target.is_dir() and not target.is_symlink():
            raise ValueError("not a file")
        old_rel = self._rel(wd, target)
        target.unlink()
        self.emit_files_changed(task["id"])
        return {"ok": True, "path": old_rel}

    def write_workfile(self, task: dict[str, Any], rel: str, content: str, root: str = "") -> dict[str, Any]:
        """Save an editor buffer into one of the task's workspace folders (Files-tab editing)."""
        info, wd = self._root_for(task, root)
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
        return {"path": self._rel(wd, target), "root": info["name"], "size": len(data)}

    # --- project search (Ctrl+Shift+F) + quick-open index (Ctrl+Shift+P) ---
    def _walk_root(self, base: Path):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SEARCH_SKIP_DIRS)
            yield Path(dirpath), sorted(filenames)

    def list_files(self, task: dict[str, Any], limit: int = 20_000) -> dict[str, Any]:
        roots = self.workspace(task)
        out: list[str] = []
        truncated = False
        for i, r in enumerate(roots):
            base = Path(r["path"])
            prefix = "" if i == 0 else r["name"] + "/"
            for dirpath, filenames in self._walk_root(base):
                for fn in filenames:
                    p = Path(dirpath) / fn
                    try:
                        if p.is_symlink():
                            continue
                    except OSError:
                        continue
                    out.append(prefix + p.relative_to(base).as_posix())
                    if len(out) >= limit:
                        truncated = True
                        break
                if truncated:
                    break
            if truncated:
                break
        return {
            "files": out,
            "truncated": truncated,
            "roots": [{"name": r["name"], "path": r["path"], "primary": r["primary"]} for r in roots],
        }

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
        """Search text across every workspace folder, grouped by file (extra roots prefixed ``name/``)."""
        result: dict[str, Any] = {"query": query, "files": [], "total": 0, "truncated": False}
        q = query or ""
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
        for ri, root in enumerate(self.workspace(task)):
            base = Path(root["path"])
            prefix = "" if ri == 0 else root["name"] + "/"
            for dirpath, filenames in self._walk_root(base):
                for fn in filenames:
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
                    if is_binary_bytes(raw):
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
                        result["files"].append({"path": prefix + p.relative_to(base).as_posix(), "root": root["name"], "matches": matches})
                    if done:
                        break
                if done:
                    break
            if done:
                break
        return result

    # --- @references: symbols + context expansion --------------------------
    def _split_root_path(self, task: dict[str, Any], spec: str) -> tuple[dict[str, Any], Path, Path, str]:
        """Resolve ``path`` or ``rootName/path`` -> (root info, root base, absolute target, rel)."""
        roots = self.workspace(task)
        if not roots:
            raise ValueError("this conversation has no workspace")
        primary = roots[0]
        spec = (spec or "").replace("\\", "/").lstrip("/")
        for r in roots[1:]:
            if spec == r["name"] or spec.startswith(r["name"] + "/"):
                base = Path(r["path"]).resolve()
                rel = spec[len(r["name"]):].lstrip("/")
                target = ensure_within(base, Path(rel or "."))
                return r, base, target, rel
        base = Path(primary["path"]).resolve()
        target = ensure_within(base, Path(spec or "."))
        return primary, base, target, spec

    def symbols(self, task: dict[str, Any], q: str = "", file: str = "", limit: int = 60) -> dict[str, Any]:
        """Function/class/type index across the workspace (filtered by ``q``), optionally one file."""
        roots = self.workspace(task)
        out: list[dict[str, Any]] = []
        query = (q or "").strip().lower()

        def scan(path: Path, display: str, root_name: str) -> None:
            if len(out) >= limit:
                return
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > SEARCH_MAX_FILE_BYTES:
                    return
                raw = path.read_bytes()
            except OSError:
                return
            if is_binary_bytes(raw):
                return
            text = raw.decode("utf-8", errors="replace")
            for sym in extract_symbols(text, display, limit=400):
                if query and query not in sym["name"].lower():
                    continue
                out.append({"path": display, "root": root_name, "name": sym["name"], "kind": sym["kind"], "line": sym["line"]})
                if len(out) >= limit:
                    return

        if file:
            info, _base, target, rel = self._split_root_path(task, file)
            display = ("" if info.get("primary") else info["name"] + "/") + rel
            scan(target, display, info["name"])
            return {"symbols": out}
        scanned = 0
        for ri, r in enumerate(roots):
            base = Path(r["path"])
            prefix = "" if ri == 0 else r["name"] + "/"
            for dirpath, filenames in self._walk_root(base):
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    p = Path(dirpath) / fn
                    scanned += 1
                    if scanned > 1500 or len(out) >= limit:
                        break
                    scan(p, prefix + p.relative_to(base).as_posix(), r["name"])
                if scanned > 1500 or len(out) >= limit:
                    break
            if len(out) >= limit:
                break
        return {"symbols": out}

    def expand_references(self, task: dict[str, Any], text: str, *, max_refs: int = 8, per_ref_chars: int = 12_000, total_chars: int = 48_000) -> tuple[str, list[dict[str, Any]]]:
        """Expand `@path` / `@path#symbol` tokens into a <referenced-context> block appended to the message."""
        refs = parse_refs(text)
        if not refs or not self.workspace(task):
            return text, []
        blocks: list[str] = []
        metas: list[dict[str, Any]] = []
        budget = total_chars
        for ref in refs[:max_refs]:
            if budget <= 0:
                break
            try:
                info, _base, target, rel = self._split_root_path(task, ref["path"])
            except ValueError:
                continue
            if not target.is_file():
                continue
            try:
                raw = target.read_bytes()[:SEARCH_MAX_FILE_BYTES]
            except OSError:
                continue
            if is_binary_bytes(raw):
                continue
            content_text = raw.decode("utf-8", errors="replace")
            display = ("" if info.get("primary") else info["name"] + "/") + rel
            ext = Path(rel).suffix.lstrip(".").lower() or "text"
            sym = ref.get("symbol") or ""
            line_no: int | None = None
            if sym:
                rng = find_symbol_block(content_text, sym, rel)
                if rng is None:
                    metas.append({"path": display, "root": info["name"], "symbol": sym, "line": None, "missing": True})
                    continue
                start, end = rng
                line_no = start
                lines = content_text.splitlines()[start - 1 : end]
                body = "\n".join(lines)
                header = f"@{display}#{sym} (lines {start}-{end})"
            else:
                body = content_text
                header = f"@{display}"
            if len(body) > per_ref_chars:
                body = body[:per_ref_chars] + f"\n... [truncated at {per_ref_chars} chars — read the file with read_file for more]"
            if len(body) > budget:
                body = body[:budget] + "\n... [truncated]"
            budget -= len(body)
            blocks.append(f"{header}\n```{ext}\n{body}\n```")
            metas.append({"path": display, "root": info["name"], "symbol": sym or None, "line": line_no})
        if not blocks:
            return text, metas
        return text + "\n\n<referenced-context>\n" + "\n\n".join(blocks) + "\n</referenced-context>", metas

    # --- review helpers --------------------------------------------------
    def review_status(self, path: str, *, refresh: bool = False) -> dict[str, Any]:
        return self.review.status(path, refresh=refresh)

    def review_diff(self, path: str, mode: str, **kw: Any) -> dict[str, Any]:
        return self.review.diff(path, mode, **kw)
