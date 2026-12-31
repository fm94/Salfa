"""Subagent runtime: one delegated task in a fresh, isolated conversation.

The subagent shares the parent task's workspace, agent profile, provider/model and approval
policy, but starts with an empty message list — it only sees the brief passed by the parent.
It returns a single final text result; its internal conversation is never persisted in the
parent task's transcript (only usage, debug captures and file changes are recorded).
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any

from ..approval import add_rule, needs_approval, remember_rule_for
from ..providers.base import ChatRequest, ProviderError, empty_usage
from ..providers.registry import get_client
from ..tools.executor import execute_builtin
from ..tools.repair import repair_tool_call
from ..tools.schemas import SUBAGENT_EXCLUDED_TOOLS, READ_ONLY_TOOLS, tools_for_subagent
from ..util import new_id
from .think import ThinkSplitter

SUBAGENT_MAX_STEPS = 40
MAX_DESCRIPTION_CHARS = 120
MAX_PROMPT_CHARS = 60_000
MAX_RESULT_CHARS = 16_000


def _err(content: str, **meta: Any) -> dict[str, Any]:
    return {"ok": False, "content": content, "meta": meta}


def _normalize_tool_calls(raw: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for tc in raw:
        if not isinstance(tc, dict) or not tc.get("name"):
            continue
        tid = str(tc.get("id") or "")
        if not tid or tid in seen:
            tid = new_id("call", 4)
        seen.add(tid)
        args = tc.get("arguments")
        if not isinstance(args, str):
            args = json.dumps(args if args is not None else {}, ensure_ascii=False)
        out.append({"id": tid, "name": str(tc["name"]), "arguments": args})
    return out


def _parse_call(tc: dict[str, str]) -> tuple[str, dict[str, Any], str | None]:
    try:
        parsed = json.loads(tc.get("arguments") or "{}")
        if not isinstance(parsed, dict):
            raise ValueError("arguments must be a JSON object")
    except Exception as exc:  # noqa: BLE001
        return str(tc.get("name") or ""), {}, f"invalid JSON arguments: {exc}"
    name, fixed, _notes = repair_tool_call(str(tc.get("name") or ""), parsed)
    return name, fixed, None


async def _call_model(
    rt: Any,
    task: dict[str, Any],
    client: Any,
    model: dict[str, Any],
    req: ChatRequest,
) -> tuple[str, str, list[dict[str, str]], dict[str, Any], str, int]:
    """Stream one subagent model call with retries; returns (text, reasoning, tool_calls, usage, finish, latency_ms)."""
    attempt = 0
    while True:
        attempt += 1
        started = time.time()
        capture = rt.debug_capture(task, "subagent", provider_id=task["provider_id"], model=task["model"], attempt=attempt)
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        done: dict[str, Any] | None = None
        splitter = ThinkSplitter()
        try:
            async for ev in client.stream_chat(model, req, capture=capture):
                etype = ev.get("type")
                if etype == "text":
                    for chan, piece in splitter.feed(ev.get("text") or ""):
                        if chan == "reasoning":
                            reasoning_parts.append(piece)
                        elif piece:
                            text_parts.append(piece)
                elif etype == "reasoning":
                    reasoning_parts.append(ev.get("text") or "")
                elif etype == "done":
                    for chan, piece in splitter.flush():
                        if chan == "reasoning":
                            reasoning_parts.append(piece)
                        elif piece:
                            text_parts.append(piece)
                    done = ev
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="ok", latency_ms=latency_ms)
            if done is None:
                done = {"finish_reason": "stop", "usage": empty_usage(), "tool_calls": []}
            usage = done.get("usage") or empty_usage()
            rt.record_usage(task, usage, purpose="subagent", latency_ms=latency_ms, model=model)
            tool_calls = _normalize_tool_calls(done.get("tool_calls") or [])
            finish = str(done.get("finish_reason") or "stop")
            return "".join(text_parts), "".join(reasoning_parts), tool_calls, usage, finish, latency_ms
        except ProviderError as exc:
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="error", error=exc.message, latency_ms=latency_ms)
            if exc.retryable and attempt < 3:
                await asyncio.sleep(min(15.0, 2.0 * (2 ** (attempt - 1))) + random.uniform(0.0, 0.4))
                continue
            raise
        except asyncio.CancelledError:
            latency_ms = int((time.time() - started) * 1000)
            rt.finish_debug(capture, status="cancelled", error="cancelled", latency_ms=latency_ms)
            raise


async def run_subagent(
    rt: Any,
    task: dict[str, Any],
    agent: Any,
    args: dict[str, Any],
    *,
    parent_call_id: str,
) -> dict[str, Any]:
    """Run one fresh subagent conversation and return an execute_builtin-style result dict."""
    started = time.time()
    description = " ".join(str(args.get("description") or "").split())[:MAX_DESCRIPTION_CHARS] or "Delegated task"
    prompt = str(args.get("prompt") or "").strip()
    context = str(args.get("context") or "").strip()
    if not prompt:
        return _err("subagent requires a non-empty `prompt` describing the delegated task.", subagent=True, description=description)
    if len(prompt) > MAX_PROMPT_CHARS:
        return _err(
            f"subagent prompt is too long ({len(prompt)} chars; max {MAX_PROMPT_CHARS}). Summarize the brief.",
            subagent=True, description=description,
        )
    user_content = prompt + (f"\n\n## Additional context\n{context}" if context else "")

    settings = rt.settings
    provider_cfg = rt.sm.get_provider_config(task["provider_id"])
    model = provider_cfg.model(task["model"]) if provider_cfg else None
    if provider_cfg is None or model is None:
        return _err(
            f"Subagent cannot run: provider '{task.get('provider_id')}' or model '{task.get('model')}' is not configured.",
            subagent=True, description=description,
        )

    try:
        system_prompt = await asyncio.to_thread(rt.subagent_system_prompt, task, agent)
    except Exception as exc:  # noqa: BLE001
        return _err(f"Subagent could not build its system prompt: {exc}", subagent=True, description=description)

    tools = tools_for_subagent(agent, web_enabled=bool(settings.web.enabled))
    allowed_names = {t["function"]["name"] for t in tools}
    client = get_client(provider_cfg)
    ctx = rt.tool_context(task)
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_content}]
    max_steps = max(1, min(int(getattr(settings.agent, "max_steps", 100) or 100), SUBAGENT_MAX_STEPS))
    tokens_in = tokens_out = 0
    steps = 0
    length_streak = 0
    empty_streak = 0
    last_text = ""
    length_prefix = ""
    files_touched = False

    def finish_result(ok: bool, content: str, **extra: Any) -> dict[str, Any]:
        if ok and len(content) > MAX_RESULT_CHARS:
            content = content[:MAX_RESULT_CHARS] + f"\n\n... [subagent result truncated at {MAX_RESULT_CHARS} chars]"
        meta = {
            "subagent": True,
            "description": description,
            "steps": steps,
            "duration_ms": int((time.time() - started) * 1000),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "files_touched": files_touched,
            **extra,
        }
        return {"ok": ok, "content": content, "meta": meta}

    async def execute_child_tool(
        name: str, call_args: dict[str, Any], tc_id: str, step_idx: int, call_idx: int
    ) -> tuple[dict[str, Any], bool]:
        """Execute one tool call in the subagent; returns (result, cancelled)."""
        nonlocal files_touched
        if name not in allowed_names or name in SUBAGENT_EXCLUDED_TOOLS:
            return {"ok": False, "content": f"Tool `{name}` is not available inside a subagent.", "meta": {}}, False
        if name in ("web_search", "web_extract") and not settings.web.enabled:
            return {"ok": False, "content": "Web access is disabled.", "meta": {}}, False
        read_only = name in READ_ONLY_TOOLS
        if needs_approval(settings, task["approval_mode"], name, call_args, read_only=read_only):
            try:
                preview = await asyncio.to_thread(rt.build_preview, task, name, call_args)
                decision = await rt.request_approval(task, f"{parent_call_id}-{step_idx}-{call_idx}-{new_id('sub', 3)}", name, call_args, preview)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "content": f"Approval request failed: {exc}", "meta": {}}, False
            if decision["decision"] != "allow":
                if decision["decision"] == "cancelled":
                    return {"ok": False, "content": "The approval request was cancelled.", "meta": {"cancelled": True}}, True
                reason = (decision.get("reason") or "").strip()
                text = "The user denied this action."
                if reason:
                    text += f" Reason: {reason}"
                text += " Adjust your approach or finish with what you have."
                return {"ok": False, "content": text, "meta": {"denied": True}}, False
            if decision.get("remember"):
                rule = remember_rule_for(name, call_args)
                if rule:
                    try:
                        add_rule(rt.sm, rule)
                    except Exception:  # noqa: BLE001
                        pass
        try:
            result = await execute_builtin(ctx, name, call_args)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "content": f"Tool `{name}` failed unexpectedly: {exc}", "meta": {}}, False
        if name in ("write_file", "edit_file", "shell"):
            files_touched = True
        return result, False

    try:
        for step in range(max_steps):
            steps += 1
            req = ChatRequest(
                system=system_prompt,
                messages=messages,
                tools=tools,
                effort=task.get("reasoning_effort"),
                purpose="subagent",
            )
            text, reasoning, tool_calls, usage, finish, _latency = await _call_model(rt, task, client, model, req)
            tokens_in += int(usage.get("input_tokens") or 0)
            tokens_out += int(usage.get("output_tokens") or 0)
            content = text.strip()
            if content:
                last_text = content
            if tool_calls:
                length_streak = 0
                empty_streak = 0
                messages.append({
                    "role": "assistant",
                    "content": content,
                    "reasoning": reasoning or None,
                    "tool_calls": tool_calls,
                })
                parsed: list[tuple[dict[str, str], str, dict[str, Any], str | None]] = []
                for tc in tool_calls:
                    name, call_args, parse_err = _parse_call(tc)
                    parsed.append((tc, name, call_args, parse_err))
                results: dict[str, tuple[dict[str, Any], bool]] = {}
                cancelled = False
                # Parallelize consecutive read-only calls; everything else is sequential.
                i = 0
                while i < len(parsed):
                    tc, name, call_args, parse_err = parsed[i]
                    if parse_err:
                        results[tc["id"]] = ({"ok": False, "content": f"Tool call rejected: {parse_err}.", "meta": {}}, False)
                        i += 1
                        continue
                    if name in READ_ONLY_TOOLS and name in allowed_names:
                        group = []
                        j = i
                        while j < len(parsed):
                            tc2, name2, args2, err2 = parsed[j]
                            if err2 or name2 not in READ_ONLY_TOOLS or name2 not in allowed_names:
                                break
                            group.append((tc2, name2, args2))
                            j += 1
                        if len(group) >= 2:
                            gathered = await asyncio.gather(*[
                                execute_child_tool(n2, a2, tc2["id"], step, k) for k, (tc2, n2, a2) in enumerate(group)
                            ])
                            for (tc2, _n2, _a2), res in zip(group, gathered, strict=True):
                                results[tc2["id"]] = res
                                cancelled = cancelled or res[1]
                            i = j
                            continue
                    res = await execute_child_tool(name, call_args, tc["id"], step, i)
                    results[tc["id"]] = res
                    cancelled = cancelled or res[1]
                    i += 1
                if cancelled:
                    return finish_result(False, "Subagent cancelled before finishing.", cancelled=True)
                for tc in tool_calls:
                    res, _c = results[tc["id"]]
                    content_str = str(res.get("content") or "")
                    res_meta = dict(res.get("meta") or {})
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "tool_name": tc["name"],
                        "content": content_str,
                    })
                    if res_meta.get("cancelled"):
                        return finish_result(False, "Subagent cancelled before finishing.", cancelled=True)
                continue

            if finish == "length" and length_streak < 1:
                length_streak += 1
                if content:
                    length_prefix += content + "\n"
                messages.append({"role": "assistant", "content": content, "reasoning": reasoning or None})
                messages.append({"role": "user", "content": "Your reply was cut off. Continue and return the complete final result."})
                continue
            if content:
                return finish_result(True, length_prefix + content)

            if not content and empty_streak < 1:
                empty_streak += 1
                messages.append({"role": "user", "content": "Return a concise final result for the main agent."})
                continue
            return finish_result(False, "Subagent returned an empty result.")
        partial = f"\n\nLast text: {last_text[:2000]}" if last_text else ""
        return finish_result(False, f"Subagent stopped after {max_steps} steps without a final result.{partial}")
    except ProviderError as exc:
        return finish_result(False, f"Subagent model call failed: {exc.message}", error=exc.code)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        return finish_result(False, f"Subagent failed: {exc}")
