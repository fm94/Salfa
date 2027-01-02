# 8. Task workflow plans

Every regular task carries its own execution plan in `tasks.workflow` (JSON). Planning is
**off by default** and controlled per task by the `workflow_enabled` toggle in the task header
(stored on `tasks`, default 0; quick chats never have it). While the toggle is **on**, the
static planning instructions are in the task's system prompt, the two workflow tools are
offered and the agent creates the plan with `workflow_plan` (first action if no plan exists)
and keeps it current with `workflow_update`. While it is **off**, none of those are sent
(prompt text, tool schemas, `<workflow-status>` tails), runtime handlers reject calls, and the
Workflow tab explains that planning is off; an existing plan stays stored but inactive. There
is no global workflow store, no `workflows.json`, no stage palette and no `workflow_complete`
tool anymore — those were removed in 0.6.0.

- Pure plan logic: `backend/salfa/workflow.py` (creation, updates, validation, rendering).
- Runtime glue: `TaskSession._handle_workflow_plan` / `_handle_workflow_update`,
  `build_epoch` (static instructions), `send_message` (tail status block).
- GUI: `frontend/src/tabs/WorkflowTab.tsx` (read-only live diagram + timeline).

```mermaid
flowchart LR
    A["User sends task"] --> B["Agent calls workflow_plan(goal, steps)"]
    B --> C["_handle_workflow_plan<br/>tasks.workflow = plan (origin=planned)"]
    C --> D["task.updated + workflow.updated<br/>WorkflowTab shows diagram"]
    D --> E["Agent works; calls workflow_update<br/>step done/in_progress/skipped/blocked + note"]
    E --> F["_handle_workflow_update<br/>auto-start next pending step, record history"]
    F --> G{"Stuck or new work?"}
    G -- yes --> H["add_steps (insert_after?)<br/>origin=added, history 'added'"]
    H --> F
    G -- no --> I{"All steps done/skipped?"}
    I -- no --> E
    I -- yes --> J["completed_at set; final plan<br/>Planned vs. added + full timeline"]
```

## 1. Plan document

`tasks.workflow` (JSON; `None` until the agent plans):

```json
{
  "version": 1,
  "goal": "Ship the feature",
  "steps": [
    {
      "id": "s1", "order": 0, "title": "Inspect code", "description": "",
      "status": "done", "origin": "planned", "note": "read the module",
      "created_at": 1700000000.0, "updated_at": 1700000010.0,
      "started_at": 1700000000.0, "completed_at": 1700000010.0
    }
  ],
  "history": [
    {"id": "whe_…", "at": 1700000000.0, "action": "planned", "step_id": null,
     "title": "Plan created", "note": "2 planned steps: …"}
  ],
  "created_at": 1700000000.0,
  "updated_at": 1700000010.0,
  "completed_at": null
}
```

- **Step status** (`status`): `pending` · `in_progress` · `done` · `skipped` · `blocked`.
- **Origin** (`origin`): `planned` (created by `workflow_plan`) or `added` (discovered later by
  `workflow_update(add_steps=…)`).
- **History actions**: `planned`, `started`, `done`, `skipped`, `blocked`, `pending`,
  `updated`, `added`.
- Limits: ≤ 50 steps, titles ≤ 160, descriptions ≤ 600, notes/goal ≤ 500/400 chars, history
  trimmed to the newest 300 events. Status aliases (`complete`, `completed`, `start`, `skip`,
  `todo`, …) are normalized; invalid input raises `ValueError` with a useful message.
- **Auto-advance**: creating a plan makes `s1` in progress. Marking the active step `done`,
  `skipped` or `blocked` starts the next pending step (in order) if none is in progress.
  Adding steps never steals the cursor from a step already in progress. When every step is
  `done` or `skipped`, `completed_at` is stamped; adding a new pending step clears it again.

## 2. Agent integration

### Static instructions (system prompt, frozen per epoch)

`Runtime.build_epoch` passes `workflow.PROMPT_INSTRUCTIONS` as `workflow_text` only when
`kind == "task"` and `task["workflow_enabled"]` is truthy (quick chats and toggle-off tasks
get no workflow instructions and never get the workflow tool schemas). `agent/prompt.py`
renders it under `# Execution plan (Workflow tab)` as the final system-prompt section.
Toggling `workflow_enabled` through `update_task` / `PATCH /api/tasks/{tid}` rebuilds the
prompt epoch immediately (presence of the section changes the prefix). The prompt epoch is
**not** rebuilt when the plan itself changes — the instructions are static so the cached
prefix stays valid.

### Tools (`tools/schemas.py`)

`WORKFLOW_TOOLS` (two schemas) is appended to `tools_for_task` for regular tasks **only when
`workflow_enabled=True`** (default False), independent of the agent's tool filter:

| Tool | Arguments |
| --- | --- |
| `workflow_plan` | `goal` (string), `steps` (`[{title, description?}]`, required non-empty) |
| `workflow_update` | `step_id?`, `status?`, `note?`, `add_steps?` (`[{title, description?}]`), `insert_after?` |

Both names are in `SAFE_TOOLS` (no approval) and `BUILTIN_TOOL_NAMES`; they are also returned
by `GET /api/meta` and `GET /api/tools` and always appear in `tool_catalog` (the per-task
request omits them while `workflow_enabled` is off). `tool_schema(name)` resolves them. The
runtime handlers (`_handle_workflow_plan` / `_handle_workflow_update`) and the `<workflow-status>`
tail-block builder reject workflow use when the task is not a workflow-enabled regular task.

### Handlers (`runtime.py`)

- `_handle_workflow_plan(task, args, finish)`: rejects quick chats and rejects a second plan
  (use `workflow_update`); builds the plan via `workflow.create_plan`; saves
  `db.update_task(workflow=plan)`; emits `task.updated` + `workflow.updated` (payload
  `{task, workflow}`); replies with `plan_result_text` (goal, progress, plan lines, current
  step) and `meta {workflow_created, steps}`.
- `_handle_workflow_update(task, args, finish)`: requires an existing plan; applies
  `workflow.update_plan`; on `ValueError` replies `ok=False` with the error and the current
  plan unchanged; otherwise stores the cleaned plan, emits the same two events, and replies
  with the updated plan and next-step guidance (`meta {workflow_updated, counts}`).
- `workflow.update_plan` never mutates the stored dict: it deep-copies, validates everything
  before returning, and the caller only persists on success.

### Per-message status block (cache-safe tail)

`Runtime.send_message` appends `workflow.status_text(task.workflow)` to every regular user
message when a plan exists:

```
<workflow-status>
Goal: Ship the feature
Progress: 2/4 done, 1 in progress, 1 added later
[s1] ✓ Inspect code — read the module
[s2] ✓ Implement
[s3] ○ Run tests
[s4] ○ Fix flaky test [added]
Update the plan at milestones: mark the active step done with a short note via workflow_update, and use add_steps for work outside the plan.
</workflow-status>
```

It is part of the new message text (never inserted into history), so the cached prompt prefix
is unaffected. The chat UI renders the expanded `<workflow-status>` only where intended;
`agent/prompt` / refs strip it from user-visible bubbles.

## 3. Persistence and API

- Task columns (new in 0.6.0): `workflow TEXT` (JSON plan), `prs TEXT` (JSON PR links),
  `lifecycle TEXT` (`active` | `done` | `abandoned`, default `active`).
- Old columns `workflow_id` / `workflow_state` may still exist in pre-0.6 databases; the code
  no longer reads or writes them and `public_task` strips them from API payloads. Old
  `workflows.json` files are ignored.
- `GET /api/tasks` → every task includes `workflow`, `prs`, `lifecycle`.
- `GET /api/tasks/{id}` → same plus messages/stream.
- `PATCH /api/tasks/{id}` accepts `lifecycle`; there is no `workflow_id` field anymore.
- WebSocket: `workflow.updated` carries `{task, workflow}`; `task.updated` also carries the
  full public task. Both update the store; the tab reads `task.workflow` from the store, so no
  reload is needed.
- Legacy `/api/workflows` endpoints were removed (404).

## 4. GUI rendering (`WorkflowTab.tsx`)

- **No plan**: friendly waiting state (`data-has-plan="0"`) explaining the agent will plan
  when the task starts, plus a short help note and **Ask agent to create plan**
  (`wf-ask-plan`) button that sends a message asking the agent to call `workflow_plan` (for a
  task that finished without a plan); disabled while the task is busy.
- **Plan present** (`data-has-plan="1"`, `data-completed` when `completed_at`): three
  sub-tabs under the task's Workflow tab (`wf-tabs`, `role="tablist"`):
  - **Execution plan** (`wf-tab-plan`, default): header (goal, created/updated timestamps,
    "N steps added later", done/total score, Refresh button → `refreshDetail`), progress bar
    + chips (done, currently working on `id: title`, skipped, blocked, complete, no step
    active), and the flow diagram (`wf-diagram`): horizontally scrollable cards, each
    `wf-step` with `data-step-id`, `data-status`, `data-origin`; classes `is-<status>` and
    `is-added` drive colours (done = green border/tint, in progress = accent ring + spinner,
    blocked = red, skipped = dimmed, added = dashed border, origin badge "Planned" / "Added
    later"); arrows connect consecutive cards (green when the preceding step is done). Notes,
    start/finish times and duration appear on the card.
  - **Planned vs executed** (`wf-tab-compare`): initial plan list (`wf-planned-step`), added
    list (`wf-added-step`), summary chips and completion time (`wf-breakdown`), inside
    `wf-breakdown-panel`.
  - **Timeline** (`wf-tab-timeline`, with event-count badge): chronological
    `workflow.history` events (`wf-timeline` / `wf-event` with `data-action`), action labels,
    step id, title, note, relative time, inside `wf-timeline-panel`.
  - Only the selected sub-tab's content is mounted (`wf-tab-panel` carries `data-tab`), so
    the diagram, breakdown and timeline never crowd one screen; switching away from the
    Workflow tab and back resets to **Execution plan**.
- The TaskView tab badge shows `done/total` (`workflow-badge`); no badge when no plan exists.

## 5. Mock provider directives (tests)

| Directive | Tool call |
| --- | --- |
| `mock:wfplan <goal> :: <step> \| <step>` | `workflow_plan` |
| `mock:wfupdate <step_id> <status> [note]` | `workflow_update` (`step_id`, `status`, `note`) |
| `mock:wfupdate {json}` | `workflow_update` with raw JSON args |
| `mock:wfadd <after\|-> :: <step> \| <step>` | `workflow_update` with `add_steps` (+ `insert_after` unless `-`) |

The appended `<workflow-status>` tail is stripped before parsing the directive.

## 6. Extending the workflow feature

- Pure helpers live in `workflow.py`; keep `update_plan` side-effect free and validate before
  returning.
- Any change to `PROMPT_INSTRUCTIONS` or the tool schemas is a prompt/tool change: it changes
  `tools_hash` / new epochs, never live tasks (the plan itself is kept out of the epoch).
- Keep `status_text` compact: it is appended to every user message of a task with a plan.
- Add a matching mock directive in `providers/mock.py` and test in `backend/tests/test_workflow.py`
  plus the Playwright workflow spec.

Next: [Server, API & realtime →](09-server-api-realtime.md)
