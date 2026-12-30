"""Task-scoped execution plan (the Workflow tab).

The agent plans a task with ``workflow_plan`` at the start and keeps the plan current with
``workflow_update`` while it works. Unlike the old global workflow templates, everything lives
on the task itself (``tasks.workflow``) so the diagram is a faithful record of what was planned,
what actually happened, and what was added later when the agent changed course.

Plan document shape (JSON):

    {
      "version": 1,
      "goal": "short goal",
      "steps": [
        {"id": "s1", "order": 0, "title": "...", "description": "...",
         "status": "pending|in_progress|done|skipped|blocked",
         "origin": "planned|added", "note": "", "created_at": 0.0,
         "updated_at": 0.0, "started_at": null, "completed_at": null}
      ],
      "history": [
        {"id": "...", "at": 0.0, "action": "planned|added|started|done|skipped|blocked|pending|updated",
         "step_id": "s1", "title": "...", "note": "..."}
      ],
      "created_at": 0.0, "updated_at": 0.0, "completed_at": null
    }
"""

from __future__ import annotations

import copy
from typing import Any

from .util import new_id, now

MAX_STEPS = 50
MAX_TITLE = 160
MAX_DESCRIPTION = 600
MAX_NOTE = 500
MAX_GOAL = 400
MAX_HISTORY = 300

STEP_STATUSES = ("pending", "in_progress", "done", "skipped", "blocked")
ORIGINS = ("planned", "added")
_STATUS_ALIASES = {
    "active": "in_progress",
    "in-progress": "in_progress",
    "inprogress": "in_progress",
    "started": "in_progress",
    "complete": "done",
    "completed": "done",
    "finish": "done",
    "finished": "done",
    "skip": "skipped",
    "block": "blocked",
    "blocked": "blocked",
    "todo": "pending",
    "open": "pending",
}

STATUS_MARK = {
    "pending": "○",
    "in_progress": "●",
    "done": "✓",
    "skipped": "↷",
    "blocked": "!",
}


def _text(value: Any, limit: int) -> str:
    """Single-line cleaned text, truncated to ``limit`` characters."""
    if value is None:
        return ""
    raw = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
    return raw[:limit].strip()


def _multi_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    raw = str(value).replace("\r\n", "\n").strip()
    return raw[:limit]


def normalize_status(value: Any) -> str | None:
    key = str(value or "").strip().lower().replace(" ", "_")
    key = _STATUS_ALIASES.get(key, key)
    return key if key in STEP_STATUSES else None


def empty() -> None:
    return None


def create_plan(goal: Any, steps_raw: Any) -> dict[str, Any]:
    """Build the initial plan from the LLM's ``workflow_plan`` arguments."""
    goal_text = _text(goal, MAX_GOAL)
    if not goal_text:
        goal_text = "Task execution plan"
    if not isinstance(steps_raw, list) or not steps_raw:
        raise ValueError("steps must be a non-empty list of {title, description?} objects")
    if len(steps_raw) > MAX_STEPS:
        raise ValueError(f"too many steps ({len(steps_raw)}); keep the plan to at most {MAX_STEPS}")
    ts = now()
    steps: list[dict[str, Any]] = []
    for i, raw in enumerate(steps_raw):
        if isinstance(raw, str):
            title, desc = _text(raw, MAX_TITLE), ""
        elif isinstance(raw, dict):
            title = _text(raw.get("title"), MAX_TITLE)
            desc = _multi_text(raw.get("description"), MAX_DESCRIPTION)
        else:
            raise ValueError("each step must be an object with a title")
        if not title:
            raise ValueError(f"step {i + 1} has no title")
        steps.append(
            {
                "id": f"s{len(steps) + 1}",
                "order": len(steps),
                "title": title,
                "description": desc,
                "status": "pending",
                "origin": "planned",
                "note": "",
                "created_at": ts,
                "updated_at": ts,
                "started_at": None,
                "completed_at": None,
            }
        )
    first = steps[0]
    first["status"] = "in_progress"
    first["started_at"] = ts
    history = [
        {
            "id": new_id("whe"),
            "at": ts,
            "action": "planned",
            "step_id": None,
            "title": "Plan created",
            "note": f"{len(steps)} planned step{'s' if len(steps) != 1 else ''}: " + "; ".join(s["title"] for s in steps)[:MAX_NOTE],
        },
        {
            "id": new_id("whe"),
            "at": ts,
            "action": "started",
            "step_id": first["id"],
            "title": first["title"],
            "note": "",
        },
    ]
    return {
        "version": 1,
        "goal": goal_text,
        "steps": steps,
        "history": history,
        "created_at": ts,
        "updated_at": ts,
        "completed_at": None,
    }


def _step_by_id(steps: list[dict[str, Any]], step_id: str) -> dict[str, Any] | None:
    return next((s for s in steps if s.get("id") == step_id), None)


def _record(plan: dict[str, Any], action: str, step_id: str | None, title: str, note: str = "") -> None:
    events = plan.setdefault("history", [])
    events.append(
        {
            "id": new_id("whe"),
            "at": now(),
            "action": action,
            "step_id": step_id,
            "title": title,
            "note": note[:MAX_NOTE],
        }
    )
    if len(events) > MAX_HISTORY:
        del events[: len(events) - MAX_HISTORY]


def _start_step(plan: dict[str, Any], step: dict[str, Any], note: str = "") -> None:
    ts = now()
    step["status"] = "in_progress"
    step["started_at"] = step.get("started_at") or ts
    step["completed_at"] = None
    step["updated_at"] = ts
    _record(plan, "started", step["id"], step["title"], note)


def _fresh_active(plan: dict[str, Any], *, exclude: str = "") -> None:
    """Make sure one open step is in progress; auto-start the next pending step."""
    steps = plan.get("steps") or []
    if any(s.get("status") == "in_progress" for s in steps):
        return
    nxt = next((s for s in steps if s.get("status") == "pending" and s.get("id") != exclude), None)
    if nxt is not None:
        _start_step(plan, nxt, "Next step")


def _sync_completion(plan: dict[str, Any]) -> None:
    steps = plan.get("steps") or []
    if steps and all(s.get("status") in ("done", "skipped") for s in steps):
        if not plan.get("completed_at"):
            plan["completed_at"] = now()
    else:
        plan["completed_at"] = None


def update_plan(current: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Apply a ``workflow_update`` call to a copy of the current plan."""
    if not isinstance(current, dict) or not (current.get("steps") or []):
        raise ValueError("no workflow plan exists yet — call workflow_plan first")
    plan = copy.deepcopy(current)
    steps: list[dict[str, Any]] = plan.setdefault("steps", [])
    ts = now()
    changed = False
    warnings: list[str] = []

    step_id = str(args.get("step_id") or args.get("id") or "").strip().lower()
    has_status = "status" in args and args.get("status") not in (None, "")
    has_note = "note" in args
    if step_id and not (has_status or has_note):
        raise ValueError("pass a status and/or note when step_id is given")
    if step_id:
        target = _step_by_id(steps, step_id)
        if target is None:
            valid = ", ".join(f"{s['id']}={s['title']}" for s in steps)
            raise ValueError(f"unknown step '{step_id}'. Existing steps: {valid}")
        old_status = target.get("status")
        note_text = None
        if has_note:
            note_text = _text(args.get("note"), MAX_NOTE)
            target["note"] = note_text
        if has_status:
            status = normalize_status(args.get("status"))
            if status is None:
                raise ValueError(f"invalid status '{args.get('status')}'; use one of: {', '.join(STEP_STATUSES)}")
            target["status"] = status
            target["updated_at"] = ts
            if status == "in_progress":
                target["completed_at"] = None
                target["started_at"] = target.get("started_at") or ts
            elif status in ("done", "skipped"):
                target["started_at"] = target.get("started_at") or ts
                target["completed_at"] = ts
            else:
                target["completed_at"] = None
            if status != old_status or note_text is None:
                _record(plan, status if status != "pending" else "updated", target["id"], target["title"], target.get("note") or "")
        elif note_text is not None:
            _record(plan, "updated", target["id"], target["title"], note_text)
        changed = True
        # Finishing the active step moves the cursor to the next open step, so the diagram
        # reflects progress even if the next update comes a little later.
        if has_status and target.get("status") in ("done", "skipped", "blocked"):
            _fresh_active(plan, exclude=target["id"])

    add_raw = args.get("add_steps")
    if add_raw is not None:
        if not isinstance(add_raw, list) or not add_raw:
            raise ValueError("add_steps must be a non-empty list of {title, description?} objects")
        if len(steps) + len(add_raw) > MAX_STEPS:
            raise ValueError(f"the plan would exceed the {MAX_STEPS}-step limit; merge related steps")
        insert_after = str(args.get("insert_after") or args.get("after") or "").strip().lower()
        insert_idx: int | None = None
        if insert_after:
            anchor = _step_by_id(steps, insert_after)
            if anchor is None:
                valid = ", ".join(f"{s['id']}={s['title']}" for s in steps)
                raise ValueError(f"insert_after refers to unknown step '{insert_after}'. Existing steps: {valid}")
            insert_idx = steps.index(anchor) + 1
        existing_nums = []
        for s in steps:
            sid = str(s.get("id") or "")
            if sid.startswith("s") and sid[1:].isdigit():
                existing_nums.append(int(sid[1:]))
        next_num = max(existing_nums or [0]) + 1
        added: list[dict[str, Any]] = []
        for raw in add_raw:
            if isinstance(raw, str):
                title, desc = _text(raw, MAX_TITLE), ""
            elif isinstance(raw, dict):
                title = _text(raw.get("title"), MAX_TITLE)
                desc = _multi_text(raw.get("description"), MAX_DESCRIPTION)
            else:
                raise ValueError("each added step must be an object with a title")
            if not title:
                warnings.append("ignored an added step without a title")
                continue
            step = {
                "id": f"s{next_num}",
                "order": 0,
                "title": title,
                "description": desc,
                "status": "pending",
                "origin": "added",
                "note": "",
                "created_at": ts,
                "updated_at": ts,
                "started_at": None,
                "completed_at": None,
            }
            next_num += 1
            added.append(step)
            _record(plan, "added", step["id"], title, desc or "Added while executing the task")
        if added:
            if insert_idx is None:
                steps.extend(added)
            else:
                steps[insert_idx:insert_idx] = added
            changed = True
            _fresh_active(plan)

    if not changed:
        raise ValueError("nothing to update: pass step_id with status/note, or add_steps")
    for i, s in enumerate(steps):
        s["order"] = i
    _fresh_active(plan)
    _sync_completion(plan)
    plan["updated_at"] = ts
    if warnings:
        plan["_warnings"] = warnings
    return plan


def clean_for_storage(plan: dict[str, Any]) -> dict[str, Any]:
    plan = copy.deepcopy(plan)
    plan.pop("_warnings", None)
    return plan


def summary_counts(plan: dict[str, Any] | None) -> dict[str, int]:
    steps = (plan or {}).get("steps") or [] if isinstance(plan, dict) else []
    return {
        "total": len(steps),
        "done": sum(1 for s in steps if s.get("status") == "done"),
        "in_progress": sum(1 for s in steps if s.get("status") == "in_progress"),
        "pending": sum(1 for s in steps if s.get("status") == "pending"),
        "skipped": sum(1 for s in steps if s.get("status") == "skipped"),
        "blocked": sum(1 for s in steps if s.get("status") == "blocked"),
        "planned": sum(1 for s in steps if s.get("origin") == "planned"),
        "added": sum(1 for s in steps if s.get("origin") == "added"),
    }


def status_lines(plan: dict[str, Any] | None, *, note_limit: int = 140, include_added_tag: bool = True) -> list[str]:
    if not isinstance(plan, dict) or not (plan.get("steps") or []):
        return []
    lines: list[str] = []
    for s in sorted(plan.get("steps") or [], key=lambda x: x.get("order", 0)):
        mark = STATUS_MARK.get(str(s.get("status")), "○")
        origin = " [added]" if include_added_tag and s.get("origin") == "added" else ""
        line = f"[{s.get('id')}] {mark} {s.get('title')}{origin}"
        note = _text(s.get("note"), note_limit)
        if note:
            line += f" — {note}"
        lines.append(line)
    return lines


def status_text(plan: dict[str, Any] | None) -> str:
    """Compact plan state injected into the tail of user messages (cache-safe)."""
    if not isinstance(plan, dict) or not (plan.get("steps") or []):
        return ""
    counts = summary_counts(plan)
    lines = [
        "<workflow-status>",
        f"Goal: {plan.get('goal') or ''}",
        f"Progress: {counts['done']}/{counts['total']} done"
        + (f", {counts['in_progress']} in progress" if counts["in_progress"] else "")
        + (f", {counts['added']} added later" if counts["added"] else ""),
        *status_lines(plan, note_limit=120),
        "Keep the Workflow tab current: mark the active step done with a short note via workflow_update, and use add_steps for work outside the plan.",
        "</workflow-status>",
    ]
    return "\n".join(lines)


def plan_result_text(plan: dict[str, Any], prefix: str = "") -> str:
    counts = summary_counts(plan)
    head = prefix.strip() or "Workflow plan updated."
    lines = [head, "", f"Goal: {plan.get('goal') or ''}", f"Progress: {counts['done']}/{counts['total']} done", ""]
    lines.extend(status_lines(plan, note_limit=200))
    active = next((s for s in plan.get("steps") or [] if s.get("status") == "in_progress"), None)
    blocked = [s for s in plan.get("steps") or [] if s.get("status") == "blocked"]
    if active is not None:
        lines += ["", f"Current step: [{active['id']}] {active['title']}. Continue with it now."]
    elif blocked:
        lines += ["", "No step is in progress; blocked: " + ", ".join(f"[{s['id']}] {s['title']}" for s in blocked)]
    elif plan.get("completed_at"):
        lines += ["", "All workflow steps are done or skipped. Give the user a concise final summary of what happened, including any added steps."]
    else:
        lines += ["", "No step is in progress yet. Update the plan with workflow_update (status='in_progress') for the work you are doing now."]
    return "\n".join(lines)


# Static instructions stamped into the task's system prompt epoch (never rebuilt mid-task).
PROMPT_INSTRUCTIONS = """You maintain the task's live execution plan, shown to the user as a diagram in the Workflow tab.
- REQUIRED FIRST ACTION: for every regular task — including small single-file scripts like games, utilities or one-file web pages — call `workflow_plan` as your very first tool call, BEFORE any shell, read_file, write_file or edit_file call, with a short goal and 2-8 clear, verifiable ordered steps. The Workflow tab stays empty until you do, and there is no exception for tasks that look simple. (Pure conversation, quick chats and complex chats never use this tool.)
- As you work, keep the plan current with `workflow_update`: mark the step you are doing `in_progress` (planned steps start in order automatically) and mark a step `done` with a one-line `note` as soon as it is finished. Use `skipped` with the reason if you drop a step and `blocked` if something prevents it.
- If you get stuck, change approach, or discover work that was not in your original plan, call `workflow_update` with `add_steps` (optionally `insert_after` an existing step id); added steps are recorded as "added" so the user can tell them apart from the initial plan.
- The plan is the user's progress view: update it before every final answer, never leave a finished step in progress, and in your final summary mention what was planned vs added later."""
