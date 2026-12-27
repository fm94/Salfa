# 6. Workflows

A **workflow** is a small graph of **stages** — instructions for the model — that you bind to a
task. The agent receives the stage plan in its system prompt (in dependency order), works
through the stages one by one, and reports each completed stage with the `workflow_complete`
tool. You watch progress live in the **Workflow** tab and the stage nodes turn green as they
are completed.

Typical examples:

- Just `Implement` — the premade **Default** workflow (first in the list): one node that
  simply does what the user asked. A good starting point for most tasks — bind it, duplicate
  it and add stages as needed.
- `Plan → Implement → Build → Test → Review → Deploy` (premade **Standard delivery**)
- `Implement project A → Build → Implement project B → Build → Test` (premade
  **Multi-project delivery**, for tasks with several workspace folders)
- `Implement → Test` (premade **Quick fix**)
- `Research → Plan → Implement → Test → Document` (premade **Research & ship**)

Premade workflows that are missing from your `workflows.json` are added automatically when
Salfa starts (a stored copy wins, so your edits are kept; a builtin workflow you delete stays
deleted).

## The Workflow tab

The tab has three parts: a toolbar, a left **stage palette**, and the **canvas**.

### Toolbar

- **Workflow selector** — pick the workflow you are viewing/editing.
- **Name field** — rename the workflow (saved with *Save*).
- **Task workflow** selector — choose which workflow is **bound to this task**
  (`None` = no workflow; the agent then gets nothing about workflows at all).
- Buttons: **New** (create an empty workflow), **Duplicate**, **Save** (enabled when there
  are unsaved edits), **Delete** (removes the selected workflow; you can always start again
  with *New*).

### Stage palette

The list on the left contains every stage, grouped by origin:

| Premade stage | What the instruction tells the model |
| --- | --- |
| **Plan** | Break the request into a short ordered plan before touching files; no edits during planning. |
| **Research** | Investigate the codebase/requirements first (read files, search) and report findings. |
| **Implement** | Make the code changes for the current goal, then summarise what changed. |
| **Build** | Run the project's build/compile step and fix build errors until it succeeds. |
| **Test** | Run the relevant tests and report results; fix failures or report them clearly. |
| **Fix issues** | Address the problems reported in the previous stage. |
| **Review** | Review the changes critically for bugs, edge cases, style; apply improvements. |
| **Document** | Update documentation/README/comments for the changes. |
| **Refactor** | Improve structure without changing behaviour. |
| **Deploy** | Run the deployment/release procedure. |
| **Review (skill)** | A stage backed by a *skill*: the model loads that skill with `skill_view` and follows it (premade example uses the `code-review` skill). |

Each palette row has a **+** button to place that stage on the canvas. Your own stages appear
below (marked custom) with edit ✎ and delete 🗑 buttons; **New stage** opens the stage editor
(name, id, colour, kind *instructions* or *skill*, the instruction text or skill name, an
optional skill fallback). Stages are reusable across workflows; deleting a built-in stage hides
it from the palette without breaking existing workflows that still use it.

### Canvas

- Click a palette **+** to add a stage node. The first node lands at the left; each further
  node is placed in the next column and is **automatically chained** from the tail node if
  that node has no outgoing connection yet — so a linear pipeline (e.g. the multi-project
  example) can be built with three clicks.
- **Drag** nodes to arrange them.
- **Connect** two nodes: click the small connector button (appears on hover, right edge of a
  node), then click the target node. A hint shows you are in linking mode; Esc or clicking
  empty canvas cancels it.
- **Disconnect**: click an edge line to remove it.
- **Edit** a node with the **pencil** on the node (on hover), the **Edit node** button that
  appears in the bar under the canvas once a node is selected, or by **double-clicking** the
  node. A modal opens where you can:
  - change its **label** (for example *“Implement project 1”* — shown on the canvas and used
    in the plan; leave it empty to show the stage name; this also allows one stage to appear
    twice with different labels and instructions context),
  - pick a different **stage** for the node (its colour, instructions and skill follow the
    stage; a missing stage can be fixed here too),
  - read the stage's definition and jump to **Edit stage definition…** to change what the
    agent is told to do at this step (the stage editor opens; saving updates every node that
    uses the stage),
  - **Remove node** from the workflow.
  Changes apply to the workflow draft immediately — press **Save** to persist them.
- Edges are drawn as dependencies; the execution order is a topological order of the graph
  (ties broken by node order), so the plan text is deterministic.

Click **Save** to persist. Workflow graphs are saved in `<home>/workflows.json`.

## Binding a workflow to a task

Pick a workflow under **Task workflow** in the Workflow tab. Binding:

1. stores `workflow_id` on the task and resets its progress (`workflow_state`),
2. **rebuilds the prompt epoch** for a normal task immediately (or at the next message if the
   task is idle), so the plan is injected on the next request,
3. emits an event so the tab shows the bound graph with the first node highlighted as *next*.

Setting it back to **None** clears the binding; the next epoch no longer contains any workflow
text or the tool.

## What the agent experiences

**In the system prompt** (a `## Workflow plan: <name>` section, added at the end of the
system prompt):

```
## Workflow plan: Two apps
<workflow description, if any>
You are executing a user-defined workflow. Work through the stages below in dependency order,
doing the real work of each stage. When you finish a stage, immediately call the
`workflow_complete` tool with the stage id shown in brackets and a one-line summary, then
continue with the next stage in the same turn — do not stop to ask for permission between
stages. The user sees the workflow graph turn green as stages complete. …

1. [ ] [n1] Implement frontend — <stage instruction>
2. [ ] [n2] Build frontend — <stage instruction>
3. [x] [n3] Implement backend — <stage instruction>
...
```

`[x]` marks completed stages; the bracket ids (`n1`, `n2`, …) are node ids. A node's *label*
overrides the stage name in the plan. For a skill stage the plan tells the model to load that
skill with `skill_view`.

**A tool:** `workflow_complete(stage_id, summary)` is offered only while a workflow is bound.
It accepts a node id (or, if unambiguous, a stage id), marks the node completed, stores the
one-line summary as a note, and returns a progress report listing every stage as `✓`/`○`, the
next stage to do **with its node id**, or “all stages are complete — give the user a concise
final summary”.

**Status on every message:** each user message the model receives while a workflow is bound
gets a short `<workflow-status>` block appended at the very end:

```
<workflow-status>
Workflow: Standard delivery — ✓ Plan · ○ Implement · ○ Build · ○ Test · ○ Review · ○ Deploy
</workflow-status>
```

It's appended at the tail of the message so the prompt prefix (and its cache) stays intact, and
the chat bubble hides it. If you message a running task while it is mid-workflow, the block
tells it where it left off.

## Progress in the GUI

- Completed nodes are **green** (`is-done`), the next pending node (first in topological order
  not completed) is highlighted as *next*, the others are neutral.
- Each completed node with a summary shows the note in the node subtitle; the inspector shows
  it too.
- The **Workflow** tab shows a small badge with the number of completed stages; the chat shows
  the tool card for each `workflow_complete` call (with the progress text as its result).
- Progress is stored on the task (`workflow_state.completed` = node ids,
  `workflow_state.notes` = node id → summary per node), so it survives restarts and is shown
  again when you reopen the task.

## Editing a bound workflow

Saving, renaming, adding/removing stages or nodes of a workflow that is **bound** to a task
rebuilds that task's prompt epoch (for non-quick tasks, immediately if idle, on next message
if running) so the new plan is used from the next step. If you delete a workflow, tasks bound
to it are unbound (`workflow_id = null`, progress cleared). Completed node ids that no longer
exist in the workflow are ignored when computing the next stage.

## Multiple projects example

With workspace folders `frontend` and `backend` added, build a workflow:

1. **New** → name it “Two apps”.
2. Add **Implement** → select the node → label it **Implement frontend**.
3. Add **Build** → label **Build frontend**.
4. Add **Implement** → label **Implement backend** (same stage, different label — labels are
   what the model sees).
5. Add **Build** → **Build backend**. Add **Test**.
6. The auto-chain gives you a linear plan: frontend implement → frontend build → backend
   implement → backend build → test. Save, bind it to a task with both folders, and prompt:
   “Add feature X to both apps.”

The agent calls `workflow_complete` after each node; watch the nodes go green. If it tries to
skip ahead, the `<workflow-status>` block (and the tool's reply) keeps pointing it at the next
unfinished node.
