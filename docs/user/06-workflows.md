# 6. Workflows — the live task plan

Every regular task has a **Workflow** tab that can show the agent's own execution plan for
that task as a live diagram. There are no global workflow templates or stage graphs to
configure: the plan belongs to the task, is created by the agent when workflow planning is
enabled, and is updated by the agent while it works.

**Workflow planning is off by default.** Use the small **Workflow on/off** toggle in the task
header (next to the title, Skills dropdown, state pill and PRs) to choose per task:

- **On** — the workflow planning instructions are injected into the task's system prompt and
  the `workflow_plan` / `workflow_update` tools are offered; the agent is instructed to create
  the plan first (if none exists) and keep it current.
- **Off (default)** — no workflow instructions, tools or `<workflow-status>` blocks are sent,
  a model call to `workflow_plan` / `workflow_update` is rejected, and no workflow is
  generated. The tab explains that planning is off; an older existing plan stays stored.

Toggling rebuilds the prompt epoch immediately (it changes both prompt and tool schemas).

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
while the task runs and survives reloads and restarts (it is stored on the task). With the
Workflow toggle on, the agent is told to create the plan with `workflow_plan` as its first
action before other tools, and to keep it current with `workflow_update`; with the toggle off
the Workflow tab shows “Workflow planning is off for this task” and the **Ask agent to create
plan** button is disabled. When the toggle is on but no plan exists yet, the empty tab offers
**Ask agent to create plan** (sends one short turn asking the agent to call `workflow_plan`);
the diagram appears as soon as the tool call lands.

## How the agent plans and updates

Only while the task's Workflow toggle is on does the agent receive the workflow planning
instructions and two built-in tools (quick chats never get them):

| Tool | Purpose |
| --- | --- |
| `workflow_plan(goal, steps)` | Create the plan once for a multi-step task: an ordered list of clear steps (`title`, optional `description`). The first step starts as *in progress*. |
| `workflow_update(step_id?, status?, note?, add_steps?, insert_after?)` | Keep the plan current at milestones: mark the current step `in_progress` or `done` with a short note, `skipped`/`blocked` with a reason, or add steps discovered during execution (`add_steps`, optionally after an existing step id). |

- When a step is marked `done` or `skipped`, the next pending step automatically becomes
  *in progress* so the diagram keeps showing where the agent is.
- If the agent gets stuck or needs a new approach, it calls `workflow_update` with
  `add_steps`; the new steps get ids (`s4`, …), are labelled **Added later** and are inserted
  after the chosen step (or appended at the end).
- The agent is instructed to close out the plan before its final answer if a plan exists and
  to mention planned vs. added work in its summary.
- Each subsequent user message carries a compact `<workflow-status>` block with the current
  plan at its tail (cache-safe — the system prompt is not rebuilt mid-task) only while the
  Workflow toggle is on. The agent's tool reply also returns the updated plan and the next
  step to work on.
- Existing tasks whose prompt epoch was built with workflow planning off simply turn the
  Workflow toggle on (this rebuilds the epoch); no task recreation is needed.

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
tools (there is no Workflow toggle or tab). Regular tasks keep the plan flow above.

## Data and legacy files

- The plan is stored in the task row (`tasks.workflow`, JSON) inside `<home>/state.db`. The
  API returns it as `task.workflow` and emits `workflow.updated` / `task.updated` events so
  the tab updates live.
- The old global workflow approach (`workflows.json`, stage palette, node canvas,
  `workflow_complete`) was removed. An existing `workflows.json` file is simply ignored and
  can be deleted; old `workflow_id` / `workflow_state` columns in a pre-existing database are
  ignored as well.
