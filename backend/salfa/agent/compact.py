"""Context compaction: summarize the old head of the conversation into a handoff note.

Compaction intentionally starts a new cache epoch (the message prefix changes). It runs
late — by default at 85% of the model's context window — so on big-window models like
DeepSeek V4.1 Flash (1M) a task almost never pays for it.
"""

from __future__ import annotations

from typing import Any

from ..aux import aux_complete
from ..providers.base import ProviderError
from ..util import estimate_messages_tokens, estimate_tokens, truncate_text

COMPACT_SYSTEM = """You are Salfa's context compactor. You receive the earlier part of an agent conversation that is about to be removed from the context window, and you write the handoff note the agent will rely on to continue the work.

Write a dense, factual summary in markdown with these sections (omit a section only if it is truly empty):
## Goal
## Constraints & preferences
## What was done (decisions + changes, with file paths)
## Current state (what works, what fails, test/build status)
## Key facts & values (paths, commands, names, error messages)
## Next steps / open questions

Rules:
- Preserve exact file paths, commands, symbol names, error text and numbers.
- Record decisions and why, not the back-and-forth that led to them.
- No greetings, no fluff, no speculation. Only facts from the transcript.
- If the transcript includes the previous handoff note, merge it in rather than repeating it.
"""

TRANSCRIPT_CLIP = 160_000  # chars sent to the summary model


def _render_for_summary(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for m in messages:
        role = m.get("role")
        if role == "user":
            meta = m.get("meta") or {}
            label = "SUMMARY" if meta.get("kind") == "summary" else ("STEERING" if meta.get("steer") else "USER")
            parts.append(f"### {label}\n{(m.get('content') or '').strip()}")
        elif role == "assistant":
            text = (m.get("content") or "").strip()
            calls = m.get("tool_calls") or []
            block = ["### ASSISTANT"]
            if text:
                block.append(text[:6000])
            for tc in calls:
                args = tc.get("arguments") or ""
                block.append(f"[tool call] {tc.get('name')}({truncate_text(args, 600)[0]})")
            parts.append("\n".join(block))
        elif role == "tool":
            out = truncate_text(m.get("content") or "", 1500)[0]
            parts.append(f"### TOOL RESULT ({m.get('tool_name') or 'tool'})\n{out}")
    return "\n\n".join(parts)


def plan_compaction(messages: list[dict[str, Any]], keep_recent_tokens: int) -> int:
    """Index where the kept tail starts; 0 means nothing should be compacted.

    The kept tail never starts on a tool result and the summarized head never ends on an
    assistant tool-call message, so the API message sequence stays valid after compaction.
    """
    if len(messages) < 4:
        return 0
    keep = max(1000, int(keep_recent_tokens or 100_000))
    idx = len(messages)
    total = 0
    while idx > 1:
        est = estimate_messages_tokens([messages[idx - 1]])
        if total + est > keep and idx < len(messages):
            break
        total += est
        idx -= 1
    # valid boundary: head must not end with a tool-calling assistant, tail must not start with tool
    while idx > 1:
        head_last = messages[idx - 1]
        tail_first = messages[idx] if idx < len(messages) else None
        head_ok = head_last.get("role") == "user" or (head_last.get("role") == "assistant" and not head_last.get("tool_calls"))
        tail_ok = tail_first is None or tail_first.get("role") != "tool"
        if head_ok and tail_ok:
            break
        idx -= 1
    if idx <= 1:
        return 0
    return idx


def fallback_summary(head: list[dict[str, Any]], error: str) -> str:
    lines = [f"(Summarization failed: {error})", "", "Earlier conversation outline:"]
    user_texts = [m.get("content") or "" for m in head if m.get("role") == "user" and not (m.get("meta") or {}).get("kind")]
    for text in user_texts[:3]:
        lines.append(f"- user asked: {truncate_text(text.strip().replace(chr(10), ' '), 200)[0]}")
    if len(user_texts) > 3:
        lines.append(f"- … and {len(user_texts) - 3} more user messages")
    tools_used = sorted({tc.get("name") for m in head if m.get("role") == "assistant" for tc in (m.get("tool_calls") or []) if tc.get("name")})
    if tools_used:
        lines.append("- tools used: " + ", ".join(tools_used))
    return "\n".join(lines)


async def compact_task(rt: Any, task: dict[str, Any], *, manual: bool = False) -> dict[str, Any]:
    """Summarize the head of the active conversation. Returns a result dict."""
    settings = rt.settings
    cfg = settings.agent.compaction
    messages = rt.db.list_messages(task["id"], active_only=True)
    keep_tokens = cfg.keep_recent_tokens
    if manual:
        # Manual /compact: keep proportionally less so something always happens.
        keep_tokens = min(keep_tokens, 40_000)
    idx = plan_compaction(messages, keep_tokens)
    if idx <= 0:
        return {"compacted": False, "reason": "nothing to compact yet", "removed": 0}
    head, tail = messages[:idx], messages[idx:]
    transcript = _render_for_summary(head)
    clipped = False
    if len(transcript) > TRANSCRIPT_CLIP:
        clipped = True
        cutoff = len(transcript) - int(TRANSCRIPT_CLIP * 0.75)
        transcript = "(earlier part omitted)\n" + transcript[len(transcript) - int(TRANSCRIPT_CLIP * 0.75) :] if cutoff > 0 else transcript[-TRANSCRIPT_CLIP:]
    user_text = (
        "## Earlier conversation to compact\n"
        + transcript
        + "\n\n## User request hint\n"
        + (f"The user manually requested compaction for task: {task.get('title')}" if manual else "Automatic compaction triggered by the context threshold.")
    )
    summary = ""
    used_model = None
    fallback = False
    usage = None
    try:
        capture = rt.debug_capture(task, "compaction")
        try:
            out = await aux_complete(rt.sm, "compaction", task, system=COMPACT_SYSTEM, user_text=user_text, max_tokens=int(cfg.summary_max_tokens or 4000), capture=capture)
            rt.finish_debug(capture, status="ok" if (out.get("text") or "").strip() else "error")
        except Exception:
            rt.finish_debug(capture, status="error")
        summary = (out.get("text") or "").strip()
        used_model = f"{out.get('provider_id')}/{out.get('model_id')}"
        usage = out.get("usage")
        if not summary:
            raise ProviderError("the summary model returned an empty response", code="empty_summary")
    except Exception as exc:  # noqa: BLE001 - fallback keeps the task running
        fallback = True
        summary = fallback_summary(head, str(exc)[:200])

    removed = rt.db.deactivate_messages(task["id"], head[-1]["seq"])
    summary_content = "## Context summary (earlier conversation compacted)\n\n" + summary
    if clipped:
        summary_content += "\n\n_(Note: the transcript was clipped before summarization.)_"
    summary_msg = rt.db.add_message(
        task["id"],
        "user",
        summary_content,
        meta={"kind": "summary", "removed": removed, "fallback": fallback, "model": used_model, "manual": manual},
        active=True,
        epoch=task.get("prompt_epoch"),
    )
    # Reset the real-token counter; the next request reports the true prompt size again.
    est = estimate_tokens(task.get("system_prompt") or "") + estimate_messages_tokens(rt.db.list_messages(task["id"], active_only=True))
    rt.db.update_task(task["id"], context_tokens=est)
    payload = {
        "task_id": task["id"],
        "removed": removed,
        "kept": len(tail),
        "summary_tokens": estimate_tokens(summary),
        "fallback": fallback,
        "model": used_model,
        "manual": manual,
        "summary_seq": summary_msg["seq"],
        "usage": usage,
    }
    rt.emit(task["id"], "context.compacted", payload)
    return {"compacted": True, **payload}
