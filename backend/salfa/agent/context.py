"""Build model requests from stored messages, plus token/context estimates."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Callable

from ..agents import Agent
from ..attachments import MAX_NATIVE_IMAGES
from ..config import Settings
from ..providers.base import ChatRequest
from ..tools.schemas import subagents_enabled_for, tools_for_task
from ..util import estimate_messages_tokens, estimate_tokens

AttachmentLookup = Callable[[str], dict[str, Any] | None]


def _data_url(row: dict[str, Any], attachment_home: Path | None) -> str | None:
    if attachment_home is None:
        return None
    rel = str(row.get("path") or "")
    if not rel:
        return None
    path = Path(attachment_home) / rel
    try:
        if not path.is_file():
            return None
        mime = str(row.get("mime") or "image/png")
        if not mime.startswith("image/"):
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if not data or len(data) > 25 * 1024 * 1024:
        return None
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def to_wire_internal(
    rows: list[dict[str, Any]],
    *,
    attachment_lookup: AttachmentLookup | None = None,
    attachment_home: Path | None = None,
) -> list[dict[str, Any]]:
    """DB message rows → the internal dict shape providers expect.

    User messages with image attachments become multimodal content lists (text part plus
    OpenAI-style ``image_url`` data URLs); the newest ``MAX_NATIVE_IMAGES`` images across the
    active history are attached natively, older ones keep their text hint already stored in
    the message content. Text/file attachments are already inlined (or noted) in that text
    at send time, so no lookup is needed for them. Deterministic for the same DB rows/files.
    """
    image_slots: list[tuple[int, int]] = []
    for i, m in enumerate(rows):
        if m.get("role") != "user":
            continue
        meta = m.get("meta") or {}
        for j, att in enumerate(meta.get("attachments") or []):
            if isinstance(att, dict) and att.get("kind") == "image":
                image_slots.append((i, j))
    keep_slots = set(image_slots[-MAX_NATIVE_IMAGES:]) if image_slots else set()

    out: list[dict[str, Any]] = []
    for i, m in enumerate(rows):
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
        if role == "user" and attachment_lookup is not None:
            atts = (m.get("meta") or {}).get("attachments") or []
            parts: list[dict[str, Any]] = []
            text = m.get("content") or ""
            if text:
                parts.append({"type": "text", "text": text})
            for j, att in enumerate(atts):
                if not isinstance(att, dict) or att.get("kind") != "image" or (i, j) not in keep_slots:
                    continue
                row = attachment_lookup(str(att.get("id") or ""))
                url = _data_url(row, attachment_home) if row else None
                if url:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
            if any(p.get("type") == "image_url" for p in parts):
                if not parts or parts[0].get("type") != "text":
                    parts.insert(0, {"type": "text", "text": "(attached image)"})
                item["content"] = parts
        out.append(item)
    return out


def task_tools(task: dict[str, Any], agent: Agent, settings: Settings | None = None) -> list[dict[str, Any]]:
    """Tool schemas for this conversation: web-only (+ opt-in skills) for quick chats;
    agent tools, optional subagent tool and workflow tools only for regular tasks with
    workflow planning enabled.

    The web tools are offered only while ``settings.web.enabled`` is true (default on); without
    settings they are included (tests and callers that don't have the settings object).
    """
    web_enabled = bool(settings.web.enabled) if settings is not None else True
    kind = str(task.get("kind") or "task")
    quick_skills = False
    if kind == "quick":
        skills_on = bool(settings.skills.enabled and settings.context.skills) if settings is not None else True
        quick_skills = skills_on and isinstance(task.get("skills_enabled"), list) and bool(task.get("skills_enabled"))
    return tools_for_task(
        agent,
        kind=kind,
        web_enabled=web_enabled,
        subagents_enabled=subagents_enabled_for(task, agent, settings),
        workflow_enabled=kind == "task" and bool(task.get("workflow_enabled")),
        skills_enabled=quick_skills,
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
    attachment_lookup: AttachmentLookup | None = None,
    attachment_home: Path | None = None,
) -> ChatRequest:
    """Assemble one model call. Deterministic: same inputs → identical request."""
    if tools is None:
        tools = task_tools(task, agent, settings) if purpose == "main" else []
    return ChatRequest(
        system=system if system is not None else (task.get("system_prompt") or ""),
        messages=to_wire_internal(messages, attachment_lookup=attachment_lookup, attachment_home=attachment_home),
        tools=tools,
        effort=task.get("reasoning_effort"),
        max_tokens=None,
        temperature=None,
        purpose=purpose,
    )


def estimate_prompt_tokens(task: dict[str, Any], agent: Agent, messages: list[dict[str, Any]], settings: Settings | None = None) -> int:
    total = estimate_tokens(task.get("system_prompt") or "")
    total += estimate_messages_tokens(messages)
    images = sum(
        1
        for m in messages
        if m.get("role") == "user"
        for att in ((m.get("meta") or {}).get("attachments") or [])
        if isinstance(att, dict) and att.get("kind") == "image"
    )
    total += 800 * min(images, MAX_NATIVE_IMAGES)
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
