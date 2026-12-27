"""Skill-creator assistant: a chat that drafts a SKILL.md the user can save.

Uses the task's model when ``task_id`` is given, otherwise the default model.
The ``[skill-creator]`` marker in the system prompt lets the offline mock
provider produce a deterministic draft for tests.
"""

from __future__ import annotations

import re
from typing import Any

from ..providers.base import ChatRequest, ProviderError
from ..providers.registry import get_client
from .store import parse_frontmatter

SKILL_CREATOR_SYSTEM = """[skill-creator]
You are Salfa's skill creator — a focused assistant that helps the user turn a procedure into a reusable Salfa skill.

A skill is a folder with a SKILL.md file:
- frontmatter: `name` (lowercase, digits, dashes; short), `description` (one line, <= 160 chars, starts with "Use when ..."), optional `category`.
- body: imperative markdown instructions an agent can follow: what the skill does, when to use it, concrete steps, pitfalls, verification.

Behaviour:
- If the user's request is vague (missing trigger, steps, or success check), ask up to 2-3 short clarifying questions first.
- When you have enough information — or the user says "write it"/"go ahead" — reply with the complete skill inside a single fenced block labelled ```skill, in the format:

```skill
---
name: my-skill
description: Use when ...
---
# My skill
...
```

- Keep the surrounding reply short (1-3 sentences). Only include one ```skill block per reply, and make it directly saveable.
- Write for another agent that has no memory of this conversation. Be concrete and verifiable."""


def _clean_messages(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in raw or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = str(m.get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        out.append({"role": role, "content": content[:8000]})
    # keep the last 24 messages, starting with a user turn
    out = out[-24:]
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def extract_skill_draft(text: str) -> dict[str, Any] | None:
    """Find a saveable skill draft (name + description + body) in an assistant reply."""
    if not text:
        return None
    candidates: list[str] = []
    # 1) fenced blocks (```skill, ```markdown, ```md, ``` or plain ```)
    blocks = re.findall(r"```([a-zA-Z0-9_.-]*)\n(.*?)```", text, flags=re.S)
    for label, block in blocks:
        block = block.strip()
        if not block:
            continue
        if label.lower() in ("skill", "skill.md", "markdown", "md", "yaml", "yml", "") or block.startswith("---"):
            candidates.append(block)
    # 2) unfenced frontmatter at the top of the message
    if text.lstrip().startswith("---"):
        candidates.append(text.strip())
    for block in candidates:
        try:
            meta, body = parse_frontmatter(block)
        except Exception:  # noqa: BLE001
            continue
        name = str(meta.get("name") or "").strip()
        desc = str(meta.get("description") or "").strip()
        body = (body or "").strip()
        if not name or not desc or not body:
            continue
        return {
            "name": name[:64],
            "description": desc[:300],
            "category": str(meta.get("category") or "").strip() or None,
            "body": body,
        }
    return None


def seed_from_task(rt: Any, task_id: str, *, max_messages: int = 16, max_chars: int = 12_000) -> str:
    """Digest a task transcript into a first user message for the skill assistant."""
    from ..agent.refs import strip_refs

    rows = rt.db.list_messages(task_id, active_only=True)
    chunks: list[str] = []
    for m in rows[-max_messages * 2 :]:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        text = (m.get("content") or "").strip()
        if not text:
            continue
        text = re.split(r"<referenced-context>|<workflow-status>", text)[0].strip()
        if role == "user":
            text = strip_refs(text)
        if not text:
            continue
        limit = 1200 if role == "assistant" else 600
        if len(text) > limit:
            text = text[:limit] + "…"
        chunks.append(f"{role.upper()}: {text}")
    if not chunks:
        return ""
    transcript = "\n\n".join(chunks)[-max_chars:]
    return (
        "Create a reusable skill from the conversation below. Extract the repeatable procedure (not the one-off details), "
        "propose a name and one-line description, and output the complete SKILL.md in a ```skill block.\n\n"
        "--- CONVERSATION ---\n" + transcript
    )


async def skill_assist(rt: Any, messages: list[dict[str, Any]], *, task_id: str | None = None) -> dict[str, Any]:
    """Run one turn of the skill-creator chat and extract a draft when the reply contains one."""
    cleaned = _clean_messages(messages)
    if task_id:
        try:
            seed = seed_from_task(rt, task_id)
        except Exception:  # noqa: BLE001
            seed = ""
        if seed:
            # only prepend when the user hasn't already started the assistant with their own text
            if not cleaned:
                cleaned = [{"role": "user", "content": seed}]
            elif cleaned[0]["content"].strip() != seed.strip():
                cleaned = [{"role": "user", "content": seed}] + cleaned
    if not cleaned:
        raise ValueError("messages is empty — describe the skill you want")
    if cleaned[-1]["role"] != "user":
        raise ValueError("the last message must come from the user")

    task = rt.db.get_task(task_id) if task_id else None
    provider_id = task.get("provider_id") if task else None
    model_id = task.get("model") if task else None
    if not provider_id or not model_id:
        provider_id, model_id = rt.sm.default_model()
    cfg = rt.sm.get_provider_config(provider_id) if provider_id else None
    model = cfg.model(model_id) if (cfg and model_id) else None
    if cfg is None or model is None:
        raise ProviderError("No model is configured — add a provider in Settings → Providers first.", code="no_model")
    client = get_client(cfg)
    req = ChatRequest(
        system=SKILL_CREATOR_SYSTEM,
        messages=cleaned,
        tools=[],
        effort="low",
        max_tokens=min(int(model.get("max_tokens") or 2048), 3000),
        purpose="skill_assist",
    )
    out = await client.complete(model, req)
    reply = (out.get("text") or "").strip()
    return {"reply": reply, "skill": extract_skill_draft(reply), "provider_id": provider_id, "model_id": model_id, "usage": out.get("usage")}
