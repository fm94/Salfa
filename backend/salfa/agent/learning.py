"""Learning: background reflection that proposes memory updates and new skills.

After a turn (or on demand) an auxiliary model reads the transcript plus the current
memory and skill index, and returns strict JSON proposals. Proposals are applied to
disk (mode ``auto``) or stored in the inbox (mode ``suggest``). Running tasks never see
their frozen prompt change — the next task's epoch picks the new memory/skills up.
Every applied learning is logged with an undo recipe.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..auxiliary import aux_complete
from ..providers.base import ProviderError
from ..skills.store import SkillError
from ..util import now, truncate_text

REFLECT_SYSTEM = """[reflection] You are Salfa's reflection engine. You review one stretch of an agent conversation and decide what is worth remembering for future tasks.

Return ONLY a JSON object (no prose, no code fences) with this exact shape:
{
  "memory": [ {"action": "add", "content": "..."} | {"action": "replace", "old_text": "...", "content": "..."} | {"action": "remove", "old_text": "..."} ],
  "user":  [ same actions, about the USER (identity, preferences, workflow) ],
  "skills": [ {"action": "create", "name": "kebab-case-name", "description": "one line", "category": "learned", "body": "markdown instructions"} | {"action": "patch", "name": "existing-skill", "old_text": "...", "new_text": "..."} ]
}

Rules:
- Be conservative: return empty lists when nothing durable was learned. Most turns produce nothing.
- "memory" = durable facts for future tasks: project conventions, environment quirks, commands that worked, pitfalls, decisions. Not ephemeral task state.
- "user" = stable facts about the user: role, preferences, tooling they use, how they like to work. Never guesses.
- A new skill is justified only for a reusable multi-step procedure likely to recur; write clear "When to use" + steps + pitfalls in the body. Prefer patching an existing skill over creating a near-duplicate.
- Memory entries are short, declarative, self-contained sentences. Respect the character budgets shown; replace or remove stale entries instead of growing forever.
- old_text must be copied exactly from the existing entries shown to you.
- Never store secrets, API keys or passwords.
"""


def _extract_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _proposals_from(parsed: dict[str, Any], settings: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for key, kind, target in (("memory", "memory", "memory"), ("user", "user", "user")):
        for op in parsed.get(key) or []:
            if not isinstance(op, dict):
                continue
            action = str(op.get("action") or "").lower()
            if action not in ("add", "replace", "remove"):
                continue
            content = str(op.get("content") or "").strip()
            old_text = str(op.get("old_text") or "").strip()
            if action in ("add", "replace") and not content:
                continue
            if action in ("replace", "remove") and not old_text:
                continue
            dedupe_key = (kind, action, content, old_text)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            payload = {"target": target, "action": action, "content": content or None, "old_text": old_text or None}
            summary = f"{'Memory' if kind == 'memory' else 'User profile'}: {action} {truncate_text(content or old_text, 90)[0]}"
            out.append({"kind": kind, "summary": summary, "payload": payload})
    if settings.skills.enabled:
        for op in parsed.get("skills") or []:
            if not isinstance(op, dict):
                continue
            action = str(op.get("action") or "").lower()
            name = str(op.get("name") or "").strip()
            if not name:
                continue
            if action == "create":
                desc = str(op.get("description") or "").strip()
                body = str(op.get("body") or "").strip()
                if not desc or not body:
                    continue
                dedupe_key = ("skill_create", name.lower())
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                payload = {"name": name, "description": desc, "body": body, "category": str(op.get("category") or "learned")}
                out.append({"kind": "skill_create", "summary": f"New skill: {name} — {desc[:80]}", "payload": payload})
            elif action == "patch":
                old = str(op.get("old_text") or "")
                new = str(op.get("new_text") or "")
                if not old or not new:
                    continue
                dedupe_key = ("skill_patch", name.lower(), old)
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                out.append({"kind": "skill_patch", "summary": f"Update skill: {name}", "payload": {"name": name, "old_text": old, "new_text": new}})
    return out


def _render_transcript(messages: list[dict[str, Any]], limit: int = 40_000) -> str:
    parts: list[str] = []
    for m in messages:
        role = m.get("role")
        if role == "user":
            meta = m.get("meta") or {}
            if meta.get("kind") == "summary":
                continue
            tag = "STEERING" if meta.get("steer") else "USER"
            parts.append(f"{tag}: {(m.get('content') or '').strip()[:2000]}")
        elif role == "assistant":
            text = (m.get("content") or "").strip()
            calls = ", ".join(f"{tc.get('name')}({truncate_text(tc.get('arguments') or '', 120)[0]})" for tc in (m.get("tool_calls") or []))
            block = "ASSISTANT: " + (text[:1500] if text else "") + (f"\n  [calls] {calls}" if calls else "")
            parts.append(block.strip())
        elif role == "tool":
            parts.append(f"TOOL[{m.get('tool_name')}]: {truncate_text((m.get('content') or '').replace(chr(10), ' '), 300)[0]}")
    text = "\n\n".join(parts)
    if len(text) > limit:
        text = "(...earlier transcript omitted...)\n\n" + text[-limit:]
    return text


async def run_reflection(rt: Any, task: dict[str, Any], *, scope: str = "turn", explicit: bool = False) -> dict[str, Any]:
    """Review recent messages and produce/apply learning proposals."""
    settings = rt.settings
    cfg = settings.learning
    if not settings.memory.enabled and not settings.skills.enabled:
        return {"skipped": "learning stores are disabled"}
    if not explicit and cfg.mode == "off":
        return {"skipped": "learning is off"}
    if not explicit and cfg.trigger == "manual":
        return {"skipped": "manual trigger only"}

    all_msgs = rt.db.list_messages(task["id"])
    since = 0 if (scope == "task" or explicit) else int(task.get("last_reflection_seq") or 0)
    msgs = [m for m in all_msgs if m["seq"] > since]
    has_substance = any(m.get("role") == "assistant" and (m.get("content") or m.get("tool_calls")) for m in msgs) or explicit
    if not has_substance:
        return {"skipped": "nothing new to learn"}
    max_seq = all_msgs[-1]["seq"] if all_msgs else 0

    mem = settings.memory
    memory_text = rt.memory.read("memory").strip() or "(empty)"
    user_text_mem = rt.memory.read("user").strip() or "(empty)"
    skill_index = rt.skills.index(disabled=settings.skills.disabled, max_items=80, desc_limit=120) if settings.skills.enabled else []
    skills_text = "\n".join(f"- {s['name']}: {s['description']}" for s in skill_index) or "(none)"
    user_text = (
        f"## Existing working memory (MEMORY.md) — budget {mem.memory_char_limit} chars, currently {len(memory_text)}\n{memory_text}\n\n"
        f"## Existing user profile (USER.md) — budget {mem.user_char_limit} chars, currently {len(user_text_mem)}\n{user_text_mem}\n\n"
        f"## Existing skills\n{skills_text}\n\n"
        f"## Conversation transcript\n{_render_transcript(msgs)}\n\n"
        "Return the JSON object now."
    )
    capture = rt.debug_capture(task, "reflection")
    try:
        out = await aux_complete(rt.sm, "reflection", task, system=REFLECT_SYSTEM, user_text=user_text, max_tokens=2500, capture=capture)
        rt.finish_debug(capture, status="ok")
    except ProviderError as exc:
        rt.finish_debug(capture, status="error", error=exc.message)
        rt.emit(task["id"], "learning.error", {"task_id": task["id"], "message": exc.message})
        return {"error": exc.message}
    rt.db.update_task(task["id"], last_reflection_seq=max_seq, learned=1)
    parsed = _extract_json(out.get("text") or "")
    if not parsed:
        return {"proposals": 0, "parsed": False}
    proposals = _proposals_from(parsed, settings)
    if not proposals:
        return {"proposals": 0}
    summary_list: list[dict[str, Any]] = []
    fresh_task = rt.db.get_task(task["id"]) or task
    limit = int(cfg.max_writes_per_task or 8)
    writes = int(fresh_task.get("learned_writes") or 0)
    for p in proposals[:20]:
        learning = rt.db.add_learning(task["id"], p["kind"], p["summary"], p["payload"], "pending")
        if cfg.mode == "suggest" or writes >= limit:
            summary_list.append({"id": learning["id"], "status": "pending", "summary": p["summary"]})
            continue
        result = apply_learning(rt, learning, task)
        if result["status"] == "applied":
            writes += 1
            rt.db.update_task(task["id"], learned_writes=writes)
        summary_list.append({"id": learning["id"], "status": result["status"], "summary": p["summary"]})
    return {"proposals": len(proposals), "results": summary_list, "usage": out.get("usage"), "model": f"{out.get('provider_id')}/{out.get('model_id')}"}


def apply_learning(rt: Any, learning: dict[str, Any], task: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply one pending learning (memory op or skill change) and record the undo recipe."""
    lid = learning["id"]
    kind = learning["kind"]
    payload = learning.get("payload") or {}
    task_id = learning.get("task_id")
    status, result = "applied", {}
    try:
        if kind in ("memory", "user"):
            target = "user" if kind == "user" else "memory"
            ops = [{"action": payload.get("action"), "target": target, "content": payload.get("content"), "old_text": payload.get("old_text")}]
            res = rt.memory.apply_ops(ops, source="reflection", task_id=task_id, learning_id=lid)
            if res["errors"] and not res["applied"]:
                status, result = "failed", {"errors": res["errors"]}
            else:
                msg = res["applied"][0] if res["applied"] else "unchanged"
                hist = rt.db.list_memory_history(target, limit=1)
                undo = None
                if "unchanged" not in msg and hist:
                    undo = {"type": "memory_restore", "history_id": hist[0]["id"]}
                result = {"message": msg, "undo": undo}
        elif kind == "skill_create":
            if not rt.settings.skills.enabled:
                status, result = "failed", {"message": "skills are disabled"}
            else:
                sk = rt.skills.create(payload.get("name") or "", payload.get("description") or "", payload.get("body") or "", category=payload.get("category") or "learned", origin="learned")
                result = {"skill": sk.name, "undo": {"type": "skill_delete", "name": sk.name}}
        elif kind == "skill_patch":
            sk = rt.skills.get(payload.get("name") or "")
            if sk is None:
                status, result = "failed", {"message": f"skill {payload.get('name')!r} not found"}
            elif sk.origin == "builtin":
                status, result = "failed", {"message": "built-in skills are read-only"}
            else:
                old_body = sk.body
                rt.skills.patch(sk.name, payload.get("old_text") or "", payload.get("new_text") or "")
                result = {"skill": sk.name, "undo": {"type": "skill_restore", "name": sk.name, "body": old_body}}
        else:
            status, result = "failed", {"message": f"unknown learning kind {kind}"}
    except (SkillError, Exception) as exc:  # noqa: BLE001
        status, result = "failed", {"message": str(exc)}
    updated = rt.db.update_learning(lid, status=status, result=result, resolved_at=now())
    rt.emit(task_id, "learning.updated", {"learning": updated})
    if status == "applied":
        # Keep open Memory / Skills pages live: the stores changed outside their own endpoints.
        if kind in ("memory", "user"):
            rt.emit(task_id, "memory.updated", {"targets": ["user" if kind == "user" else "memory"], "learning_id": lid}, persist=False)
        elif kind in ("skill_create", "skill_patch"):
            rt.emit(task_id, "skills.updated", {"learning_id": lid}, persist=False)
    return {"status": status, "learning": updated}


def dismiss_learning(rt: Any, learning: dict[str, Any]) -> dict[str, Any]:
    updated = rt.db.update_learning(learning["id"], status="dismissed", resolved_at=now())
    rt.emit(learning.get("task_id"), "learning.updated", {"learning": updated})
    return {"status": "dismissed", "learning": updated}


def undo_learning(rt: Any, learning: dict[str, Any]) -> dict[str, Any]:
    if learning.get("status") != "applied":
        return {"ok": False, "error": "only applied learnings can be undone"}
    result = learning.get("result") or {}
    undo = result.get("undo") or {}
    utype = undo.get("type")
    try:
        if utype == "memory_restore":
            rt.memory.restore_history(int(undo["history_id"]), source="undo")
        elif utype == "skill_delete":
            rt.skills.delete(undo["name"])
        elif utype == "skill_restore":
            rt.skills.update(undo["name"], body=undo.get("body") or "")
        else:
            return {"ok": False, "error": "nothing to undo for this learning"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    updated = rt.db.update_learning(learning["id"], status="undone", result={**result, "undone_at": now()})
    rt.emit(learning.get("task_id"), "learning.updated", {"learning": updated})
    if utype == "memory_restore":
        rt.emit(learning.get("task_id"), "memory.updated", {"targets": ["memory", "user"], "learning_id": learning["id"]}, persist=False)
    elif utype in ("skill_delete", "skill_restore"):
        rt.emit(learning.get("task_id"), "skills.updated", {"learning_id": learning["id"]}, persist=False)
    return {"ok": True, "learning": updated}


__all__ = ["run_reflection", "apply_learning", "dismiss_learning", "undo_learning", "REFLECT_SYSTEM"]
