# 6. Workflows — the live task plan

Every regular task has a **Workflow** tab that shows the agent's own execution plan for that
task as a live diagram. There are no global workflow templates or stage graphs to configure:
the plan belongs to the task, is created by the agent when the task starts, and is updated by
the agent while it works.

## What the Workflow tab shows

The Workflow tab has three sub-tabs — **Execution plan** (the default), **Planned vs
executed** and **Timeline** — with the same progress summary available in the tab badge.

- **Execution plan** — the goal, progress and the step diagram:
  - **Goal** — one line describing what the task will achieve.
  - **Progress** — done/total steps, a progress bar, and chips for the current step, skipped
    or blocked steps, and whether the workflow is complete. The tab badge shows `done/total`.
  - **Diagram** — one card per step in execution order with a status colour:
    - **Pending** — not started yet;
    - **In progress** — the step the agent is working on (pulsing accent outline);
    - **Done** — finished (green), with the agent's short outcome note;
    - **Skipped** — dropped on purpose, with the reason (dimmed);
    - **Blocked** — could not proceed, with a note.
    Each card carries a **Planned** or **Added later** tag. Steps discovered while executing
    (when the agent gets stuck or changes approach) are appended/inserted to the flow and
    marked **Added later** with a dashed outline.
- **Planned vs. executed** — the initial plan and the added steps listed side by side, with
  counts of done / open / skipped / blocked and the completion timestamp.
- **Timeline** — every event in order: plan created, step started, completed, skipped,
  blocked, added later, notes. At the end of a task this is the full record of what was
  planned from the beginning and what changed along the way. Its tab shows the event count.

The tab is read-only: the plan is the agent's record of intent and progress. It updates live
while the task runs and survives reloads and restarts (it is stored on the task). The agent is
instructed to make `workflow_plan` its **very first tool call** on every regular task — even a
small single-file script — so the Workflow tab fills in immediately. If a task was started
before that rule (or the model ignored it), the empty tab explains this and offers **Ask agent
to create plan**, which sends one short turn asking the agent to call `workflow_plan`; the
diagram appears as soon as the tool call lands.

## How the agent plans and updates

When a task starts, the agent receives two built-in tools (they are not offered to quick
chats):

| Tool | Purpose |
| --- | --- |
| `workflow_plan(goal, steps)` | Create the initial plan once at the beginning of the task: an ordered list of clear steps (`title`, optional `description`). The first step starts as *in progress*. |
| `workflow_update(step_id?, status?, note?, add_steps?, insert_after?)` | Keep the plan current: mark the current step `in_progress` or `done` with a short note, `skipped`/`blocked` with a reason, or add steps discovered during execution (`add_steps`, optionally after an existing step id). |

- When a step is marked `done` or `skipped`, the next pending step automatically becomes
  *in progress* so the diagram keeps showing where the agent is.
- If the agent gets stuck or needs a new approach, it calls `workflow_update` with
  `add_steps`; the new steps get ids (`s4`, …), are labelled **Added later** and are inserted
  after the chosen step (or appended at the end).
- The agent is instructed to update the workflow before every final answer and to mention
  planned vs. added work in its summary.
- Each subsequent user message carries a compact `<workflow-status>` block with the current
  plan at its tail (cache-safe — the system prompt is not rebuilt mid-task). The agent's tool
  reply also returns the updated plan and the next step to work on.
- Existing tasks whose system prompt was frozen before this feature was added keep their
  old prompt for their current epoch; create a new task (or use *Reload context*) to get the
  planning instructions.

## Example flow

1. You send: *"Add a settings statistics page and fix the failing tests."*
2. The agent calls `workflow_plan` with steps: *Inspect usage data*, *Build statistics endpoint*,
   *Build settings page*, *Run tests*.
3. The Workflow tab immediately shows four cards; step 1 is pulsing as in progress.
4. After each step, the agent calls `workflow_update` with `done` and a one-line note; the
   card turns green and the next one starts.
5. A test fails unexpectedly; the agent adds *Fix flaky timezone test* after *Run tests* —
   it appears in the flow tagged **Added later**, under *Planned vs. executed*, and in the
   timeline.
6. At the end the progress score is complete, the *Planned vs. executed* tab separates the
   four planned steps from the added one, and the *Timeline* tab lists the whole session in
   order.

## Quick chats

Quick chats have no workspace and no workflow plan; the agent is not offered the workflow
tools and the Workflow tab is not shown. Complex chats also have no workspace and no
workflow plan (no Workflow tab, PR links, Changes or Review tabs — those are task-only);
regular tasks keep the plan flow below.

## Data and legacy files

- The plan is stored in the task row (`tasks.workflow`, JSON) inside `<home>/state.db`. The
  API returns it as `task.workflow` and emits `workflow.updated` / `task.updated` events so
  the tab updates live.
- The old global workflow approach (`workflows.json`, stage palette, node canvas,
  `workflow_complete`) was removed. An existing `workflows.json` file is simply ignored and
  can be deleted; old `workflow_id` / `workflow_state` columns in a pre-existing database are
  ignored as well.
