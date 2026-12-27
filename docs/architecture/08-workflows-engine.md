# 8. Workflows engine

A workflow is a small DAG of **stages** bound to a task. The engine lives in `workflows.py`
(store + text generation), with runtime glue in `runtime.py`
(`active_workflow`, `workflow_state`, `_handle_workflow_complete`, `update_task`) and REST
handlers in `server/api.py`. The GUI editor is `frontend/src/tabs/WorkflowTab.tsx`.

```mermaid
flowchart LR
    A["Workflow bound to task<br/>stages DAG + nodes"] --> B["topological_order()"]
    B --> C["system prompt: Workflow plan<br/>[ ] / [x] node list"]
    C --> D["agent finishes a node<br/>calls workflow_complete(node_id, summary)"]
    D --> E["_handle_workflow_complete<br/>workflow_state.completed += node"]
    E --> F["workflow.updated → WorkflowTab<br/>node turns green, badge updates"]
    E --> G{"all nodes done?"}
    G -- no --> H["status text marks next node"]
    G -- yes --> I["workflow finished"]
    H --> C
```

## 1. Data model and storage

`<home>/workflows.json`:

```json
{
  "hidden_stages": ["fix"],
  "removed_workflows": [],
  "stages": {
    "lint": {"id": "lint", "name": "Lint", "kind": "instructions", "color": "#22d3ee",
              "description": "…", "instructions": "Run the linter and fix every warning.",
              "builtin": false, "updated_at": 1700000000.0}
  },
  "workflows": {
    "wf_abc": {"id": "wf_abc", "name": "Two apps", "description": "",
               "nodes": [{"id": "n1", "stage_id": "implement", "x": 40, "y": 70, "label": "Implement frontend"}],
               "edges": [{"from": "n1", "to": "n2"}], "builtin": false, "updated_at": …}
  }
}
```

- **Stage**: `id` (slug), `name`, `kind` (`"instructions"` | `"skill"`), `skill` (name for
  skill stages), `color`, `description`, `instructions`, `builtin: bool`.
- **Node**: `id` (`n1`, `n2`, … unique within the workflow), `stage_id`, `x`/`y` canvas
  coordinates, optional `label` (display override — the key to reusing a stage twice, e.g.
  “Implement project 1” / “Implement project 2”).
- **Edge**: `{from, to}` node ids.
- `WorkflowStore` (thread-safe via a lock; the file is read at construction and rewritten
  atomically on every mutation).

### Builtin stages (`BUILTIN_STAGES` → `BUILTIN_STAGE_IDS`)

| id | name | kind | summary |
| --- | --- | --- | --- |
| `plan` | Plan | instructions | break the request into an ordered plan; no edits yet |
| `research` | Research | instructions | investigate the codebase/requirements, report findings |
| `implement` | Implement | instructions | make the changes for the current goal and summarise them |
| `build` | Build | instructions | run the build and fix build errors until it succeeds |
| `test` | Test | instructions | run the relevant tests, report results, fix or report failures |
| `fix` | Fix issues | instructions | address the issues reported in the previous stage |
| `review` | Review | instructions | critical review of the changes; apply improvements |
| `document` | Document | instructions | update docs/README/comments |
| `refactor` | Refactor | instructions | restructure without changing behaviour |
| `deploy` | Deploy | instructions | run the deployment/release procedure |
| `skill-review` | Review (skill) | skill → `code-review` | load and follow the `code-review` skill |

Stage merge: `stages()` = every builtin stage not in `hidden_stages` (with any stored override
applied, `builtin: True`), followed by custom stored stages that aren't hidden.
`stage_map()` is `{id: stage}` over that list. `save_stage(stage_id, raw)` validates the id
(`^[a-z0-9][a-z0-9_-]*$`, slugified, ≤ 48), keeps previous fields for partial updates, and for
a builtin id stores an override in `stages` (flag stays `builtin: True`); `delete_stage(sid)`
removes a custom stage or, for a builtin id, removes any override and adds the id to
`hidden_stages` — a hidden builtin disappears from the palette and from `stage_map()`, so
nodes still referencing it render as “missing stage”.

### Builtin workflows (merged into every store on load)

| id | name | nodes |
| --- | --- | --- |
| `default` | Default | Implement (the single node a fresh task needs — just does what the user asked) |
| `standard-delivery` | Standard delivery | Plan → Implement → Build → Test → Review → Deploy |
| `multi-project` | Multi-project delivery | Implement project 1 → Build project 1 → Implement project 2 → Build project 2 → Test → Review |
| `quick-fix` | Quick fix | Implement → Test |
| `research-and-ship` | Research & ship | Research → Plan → Implement → Test → Document |

Each is stored in `workflows.json` as a normal editable workflow (`builtin: true`).
`WorkflowStore._load()` merges every premade workflow that is missing from the file — so new
builtins (like `default`) reach existing installs — while a stored copy wins over the premade
one (user edits are kept). Deleting a builtin workflow records its id in `removed_workflows`,
which keeps it from being re-added on the next load. `WorkflowStore.workflows()` orders
workflows with `default` first, then the other three builtins, then custom workflows by name —
the Workflow tab selects `workflows[0]` for unbound tasks, i.e. **Default**.

### Store API (`WorkflowStore`)

| Method | Notes |
| --- | --- |
| `list_workflows()`, `get(wid)` | plain dicts from the file |
| `stage_map()`, `palette()` | merged stages / palette entries (non-hidden) |
| `save_stage(stage)`, `delete_stage(sid)` | custom stage CRUD / hide builtin |
| `save_workflow(wid, data)` | validates: name (≤ 120, default “Workflow”), nodes (unique ids, `stage_id` must exist in the stage map — unknown ones dropped, coordinates coerced to float), edges (only between existing distinct nodes, deduped, no self-loops; dangling dropped). Returns the saved workflow. `wid=""` creates `wf_<rand>`. |
| `delete_workflow(wid)` | removes it; returns whether it existed |
| `new_workflow()` | creates “New workflow” with no nodes |
| `node_label(wf, node, stages)` | `node.label` or the stage's `name` or the stage id |
| `stage_instructions(stage)` | the instruction text, or for skill stages: “Load the `<skill>` skill with `skill_view` and follow it…” |
| `topological_order(wf)` | **Kahn's algorithm** with ties broken by the stored node order; cycles (which the editor prevents) fall back to appending the remaining nodes in stored order — the result is always a total order. |

## 2. How a workflow reaches the model

### Binding (`Runtime.update_task(workflow_id=…)`)

- Setting a workflow: validates it exists, stores `workflow_id`, resets `workflow_state` to
  `{workflow_id: wid, completed: [], notes: {}}`; **`build_epoch(bump=True)`** for a normal task
  (quick chats refuse workflows), emits `task.updated` and `workflows.updated` (payload
  `{task_id, workflow_id, state, task}` — the GUI updates the tab immediately).
- Clearing (`workflow_id=None/""`): sets it to null, clears state, rebuilds the epoch.
- Editing a workflow that is bound to tasks (`WorkflowStore.save_workflow` called from the
  API): the API handler saves it, then for each non-quick task with that `workflow_id` calls
  `rt.build_epoch(tid, bump=True)` (immediately if the task is idle; a running task's next
  step picks the new epoch up) and emits `workflows.updated`.
- Deleting a workflow: tasks bound to it are unbound (`workflow_id=None`, cleared state,
  epoch rebuild).
- `extra_dirs` changes also rebuild the epoch (the Location section lists them).

### `Runtime.workflow_state(task)` / `active_workflow(task)`

`workflow_state` returns `{workflow_id, completed: [node ids], notes: {node id: summary}}`
sanitised from JSON. `active_workflow(task)` returns the workflow dict only when
`task.workflow_id` is set and exists in the store (otherwise None).

### The prompt section — `plan_text(wf, completed)`

Produced at epoch build and frozen until the next epoch:

```
## Workflow plan: <name>
<description, if any>

You are executing a user-defined workflow. Work through the stages below in dependency order,
doing the real work of each stage. When you finish a stage, immediately call the
`workflow_complete` tool with the stage id shown in brackets and a one-line summary, then
continue with the next stage in the same turn — do not stop to ask for permission between
stages. The user sees the workflow graph turn green as stages complete. If a stage truly does
not apply, mark it complete with a summary that says why. If the user's message is unrelated to
this workflow or tells you to ignore it, skip the workflow and answer normally.

1. [ ] [n1] Implement frontend — <instruction, newlines collapsed>
2. [x] [n3] Implement backend — <instruction>
…
```

- `[x]` for nodes in `completed`, `[ ]` otherwise; the bracket id is the **node id**.
- `plan_text` returns `""` for a workflow with no nodes → no section, no `workflow_complete`
  tool (`tools_for_task(..., workflow_active=bool(workflow_text) and not quick)`).
- If all nodes are completed the plan text is still present (the model is told to start a
  fresh execution when the user asks for new work; the state stays until changed).
- The system prompt header is `# Workflow\n` + plan_text in `build_system_prompt` (section 8
  of the ordering in [03 §3](03-prompt-and-context.md)).

### The per-message status block — `status_text(wf, completed)`

`send_message` appends to every user message while a workflow is bound (inside the message,
at the tail — cache-safe):

```
<workflow-status>
Workflow: Standard delivery — ✓ Plan · ○ Implement · ○ Build · ○ Test · ○ Review · ○ Deploy
</workflow-status>
```

(one line: `Workflow: <name> — ` + marks joined by ` · `; marks `✓` for completed nodes).

### The tool: `workflow_complete`

Defined in `tools/schemas.py` (`WORKFLOW_COMPLETE_TOOL`) and appended to the tool list **only**
when a workflow is bound at epoch build (it is part of the fixed schema set for that epoch —
never toggled mid-epoch). Parameters: `stage_id` (required; the bracketed node id, or a stage
id when unambiguous), `summary` (one line, ≤ 400 chars).

`TaskSession._handle_workflow_complete(task, args, finish)`:

1. Resolves the workflow via `active_workflow`; if none: `finish(False, "No workflow is
   bound…")`.
2. Resolves the node: a `completed` match on node id, or the first node in topological order
   whose `stage_id` equals the argument; unknown → `finish(False, "Unknown workflow stage
   '<x>'. Use one of the stage ids from the plan: n1=Implement, …")`.
3. Appends the node id to `workflow_state.completed` (idempotent), stores the summary under
   `notes[node.id]`, saves `tasks.workflow_state`, emits `workflow.updated` with `{workflow_id,
   state, task}` (the GUI updates node colours live).
4. Builds the tool result: `Stage '<label>' marked complete.` (or “was already marked
   complete.”) + `Progress:` list (`✓`/`○` + labels in topological order) + `Summary recorded:
   …` + `Next stage: <label> [<node id>]. Continue with it now.` or `All workflow stages are
   complete — give the user a concise final summary.`; `meta {workflow, stage, completed}`.

Notes for the model when it gets the status/plan: node ids like `[n2]` are stable across edits
to other nodes; a node label overrides the stage name everywhere (plan, progress, GUI).

### Editing a bound workflow mid-task

- `completed` node ids that disappeared are ignored by `completed`-based marking; the next
  stage is the first topological node not in `completed`.
- Saving the workflow rebuilds the epoch of bound tasks (new plan text, same node ids when
  unchanged); progress (`workflow_state`) is kept unless the binding changes.
- The `workflow_complete` tool remains available as long as a workflow with ≥ 1 node is bound
  at the time the epoch was built. Unbinding rebuilds the epoch without the tool.

## 3. REST API

| Method & path | Purpose |
| --- | --- |
| `GET /api/workflows` | `{stages, workflows}` — the stages list (premade + custom, hidden ones excluded) and all workflows |
| `POST /api/workflows` | create a workflow (`{name?, description?}` or defaults via `new_workflow`), returns `{workflow, stages, workflows}` |
| `PUT /api/workflows/{wid}` | save a workflow (validates; rebuilds epochs of bound tasks; emits `workflows.updated`) |
| `DELETE /api/workflows/{wid}` | delete; unbinds + rebuilds epochs of tasks using it |
| `PUT /api/workflows/stages/{sid}` | create/update a stage |
| `DELETE /api/workflows/stages/{sid}` | delete custom stage / hide builtin |
| `PATCH /api/tasks/{tid}` with `workflow_id` | bind/unbind (see `update_task`) |

All emit `workflows.updated` (list/stage changes) or `workflow.updated` (progress) so other
open tabs stay in sync.

## 4. GUI rendering (`WorkflowTab.tsx`)

State: `data {stages, workflows}`, `wf` draft (`nodes`, `edges`, `name`,
`description`, `dirty`), `selectedNode`, `linkFrom`, `stageEditor`.

- **Palette**: palette groups (premade + custom) with stage color dot, name, kind badge,
  description, `+` (add to workflow), ✎ / 🗑 for custom stages; *New stage* opens
  `StageEditorModal` (name, slug id, colour, kind instructions|skill, instructions or skill
  name, description).
- **Canvas**: fixed-size grid background; SVG layer draws edges as cubic curves from the right
  side of `from` to the left side of `to` with arrow markers, clickable to delete; nodes are
  absolutely positioned cards (`left: x, top: y`, width 200) showing the label, a stage
  subtitle when a custom label differs, the completion state (completed → green `is-done`
  with ✓, next → accent `is-next`), the summary note if any, and a hover `+` connector
  (`wf-link`) for linking mode; drag moves `x`/`y` (pointer events on the header).
- **Next node** = first node in the same topological order (recomputed client-side) whose id
  is not in `completed`; **completed** comes from `task.workflow_state.completed` for the
  bound workflow; a node whose stage is missing shows “missing stage · <id>”.
- **Automatic layout on add**: `x = 40 + (index % 5) * 260`, `y = 70 + floor(index / 5) * 140`;
  the new node is auto-chained from the tail node if that node has no outgoing edge yet.
- **Save/Duplicate/Delete/New** call the API and refresh `data`; Server events
  `workflows.updated`/`workflow.updated` bump `workflowsVersion` in the store → the tab reloads
  while keeping an unsaved local draft (`wfRef` + dirty check).
- **Task workflow** selector calls `api.patchTask(tid, {workflow_id})`.

## 5. Extending workflows (checklist)

- New builtin stage: append to `BUILTIN_STAGES` with a unique id/color/instructions; existing
  files merge it automatically via `stage_map()`.
- New tool parameter: update `WORKFLOW_COMPLETE_TOOL`, `_handle_workflow_complete` and the
  GUI inspector.
- Keep plan/status text deterministic (sorted topo order, no timestamps) — it lives in the
  cached prefix.
- Any change to how the plan is built is a prompt change: bump nothing else, existing tasks
  pick it up on their next epoch.

Next: [Server, API & realtime →](09-server-api-realtime.md)
