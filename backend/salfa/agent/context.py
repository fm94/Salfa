"""Build model requests from stored messages, plus token/context estimates."""

from __future__ import annotations

import json
from typing import Any

from ..agents import Agent
from ..config import Settings
from ..providers.base import ChatRequest
from ..tools.schemas import tools_for_task
from ..util import estimate_messages_tokens, estimate_tokens


def to_wire_internal(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DB message rows → the internal dict shape providers expect."""
    out: list[dict[str, Any]] = []
    for m in rows:
        role = m.get("role")
        if role not in ("user", "assistant", "tool"):
            continue
        item: dict[str, Any] = {"role": role, "content": m.get("content") or ""}
        if role == "assistant":
            if m.get("reasoning"):
                item["reasoning"] = m["reasoning"]
            if m.get("tool_calls"):
                item["tool_calls"] = m["tool_calls"]
        if role == "tool":
            item["tool_call_id"] = m.get("tool_call_id") or ""
            item["tool_name"] = m.get("tool_name") or ""
        out.append(item)
    return out


def task_tools(task: dict[str, Any], agent: Agent, settings: Settings | None = None) -> list[dict[str, Any]]:
    """Tool schemas for this task: none for quick chats, + workflow tool when a workflow is bound.

    The web tools are offered only while ``settings.web.enabled`` is true (default on); without
    settings they are included (tests and callers that don't have the settings object).
    """
    web_enabled = bool(settings.web.enabled) if settings is not None else True
    return tools_for_task(
        agent,
        kind=str(task.get("kind") or "task"),
        workflow_active=bool(task.get("workflow_id")),
        web_enabled=web_enabled,
    )


def build_chat_request(
    *,
    task: dict[str, Any],
    agent: Agent,
    messages: list[dict[str, Any]],
    purpose: str = "main",
    system: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    settings: Settings | None = None,
) -> ChatRequest:
    """Assemble one model call. Deterministic: same inputs → identical request."""
    if tools is None:
        tools = task_tools(task, agent, settings) if purpose == "main" else []
    return ChatRequest(
        system=system if system is not None else (task.get("system_prompt") or ""),
        messages=to_wire_internal(messages),
        tools=tools,
        effort=task.get("reasoning_effort"),
        max_tokens=None,
        temperature=None,
        purpose=purpose,
    )


def estimate_prompt_tokens(task: dict[str, Any], agent: Agent, messages: list[dict[str, Any]], settings: Settings | None = None) -> int:
    total = estimate_tokens(task.get("system_prompt") or "")
    total += estimate_messages_tokens(messages)
    try:
        total += estimate_tokens(json.dumps(task_tools(task, agent, settings), ensure_ascii=False))
    except (TypeError, ValueError):
        pass
    return total


def context_snapshot(task: dict[str, Any], settings: Settings, agent: Agent, messages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Context usage info for the status bar + compaction decisions."""
    window = int(task.get("context_window") or 0) or 128_000
    real = int(task.get("context_tokens") or 0)
    est = estimate_prompt_tokens(task, agent, messages or [], settings) if messages is not None else 0
    tokens = max(real, est)
    threshold = float(settings.agent.compaction.auto_threshold or 0.85)
    return {
        "tokens": tokens,
        "window": window,
        "ratio": round(tokens / window, 4) if window else 0.0,
        "threshold": threshold,
        "auto_compact": bool(settings.agent.compaction.enabled and window and tokens >= threshold * window),
    }
