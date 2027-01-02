# 8. Skills, memory & learning

Salfa has three long-term stores that make it better over time:

| Store | File(s) | How the agent uses it |
| --- | --- | --- |
| **Memory** | `memory/MEMORY.md` (agent's own notes) and `memory/USER.md` (who you are) | a snapshot is injected into every task's system prompt; the agent can edit it with the `memory` tool |
| **Skills** | `skills/…/SKILL.md` + bundled builtin skills | the *index* (name + description) of the skills selected for the chat is injected into its system prompt; the agent loads the full body on demand with `skill_view` |
| **Learnings** | `state.db` (inbox) | proposals from a manual reflection (Learn now) that you can accept, dismiss or undo |

## Skills

A **skill** is a reusable instruction package: a folder with `SKILL.md` containing YAML
frontmatter (`name`, `description`, optionally `category`, `tags`, …) plus a Markdown body, and
optionally supporting files (`references/`, `scripts/`, `assets/`).

**Built-in skills** ship with Salfa (read-only):

| Skill | Purpose |
| --- | --- |
| `code-review` | Structured review checklist for diffs and pull requests |
| `debugging` | Systematic debugging loop (reproduce, isolate, hypothesise, verify) |
| `git-workflow` | Branches, commits, rebases and PR hygiene |
| `refactoring` | Safe refactoring steps and verification |
| `writing-docs` | README / API doc / changelog conventions |
| `writing-tests` | Test design, assertions, edge cases |

### Using skills

- The **Skills** page lists every skill (built-in and yours) with its category, description and
  an enable/disable toggle. Disabled skills are hidden from the index and from `skill_view`.
- The agent sees the **skill index** in its system prompt (one line per selected skill: name,
  category, description — bounded by Settings → *Skills index*: max items 40, description
  160 chars) and calls `skill_view(name)` to read the body (or `skill_view(name, file)` for a
  linked file such as `references/api.md`). Only the list (names + descriptions) is injected
  — never the full skill contents; the body loads on demand and does not bloat the cache
  prefix. You can also ask in chat: “load the code-review skill and review my last commit”.
- **Choose skills per chat** — the **Skills** dropdown in the conversation header (tasks and
  quick chats) shows every skill with its checkbox. Checked skills are the ones injected into
  this chat's prompt; unchecking removes a skill from the index and blocks `skill_view` for it
  in this conversation. New tasks default to all globally enabled skills; quick chats default
  to none (opt in from the same dropdown). The choice is stored on the conversation
  (`task.skills_enabled`; `null` = default) and immediately rebuilds the prompt epoch, so it
  applies to the next message you send. Globally disabled skills stay unchecked and show
  “Disabled globally in Skills settings”.
- Quick chats can use selected skills too: with at least one selected, the quick-chat prompt
  gets the `# Skill index` list and the `skill_view` tool (still no shell/files/memory).

### Creating and editing skills

On the Skills page:

- **New skill** — opens an editor: name (slug), category, description, body (Markdown),
  optional extra files. Save creates `skills/<category>/<name>/SKILL.md`.
- **Edit** an existing skill (built-ins open read-only with a *View* button and a note saying
  they are read-only — create a new skill to customise one), and **Delete** your own skills.
- **Install** — install from a git URL (clone), a zip file or a local path; every folder
  containing a `SKILL.md` is imported (source metadata is kept so you know where it came from).
  Installed skills can be edited/deleted like yours.
- **Create with assistant** — a skill-creator chat: describe what the skill should do, the
  assistant asks clarifying questions and returns a complete `SKILL.md` draft in a code block.
  When a fenced block tagged `skill` is in the reply, a draft card appears with **Use in editor** (opens
  the normal editor prefilled) and **Save skill now** (saves directly, name shown as a chip).
  The assistant has no tools (it edits nothing until you save). From a task you can also get
  the assistant to learn from the conversation ("turn what we just did into a skill") — the
  normal task's *Learn now*/reflection path covers that.

Skills also exist on the CLI: `salfa skill list`, `salfa skill view <name> [--file f]`,
`salfa skill create --name …`, `salfa skill patch <name>`, `salfa skill delete <name>`,
`salfa skill install --git <url> | --zip <file>`.

### Skill settings (Settings → Context & learning)

- **Skills enabled** — master switch (off = no index, no `skill_view`, learning won't create
  skills).
- **Skills index limits** — max items and description length.
- **Disabled skills** — toggled from the Skills page (hidden everywhere).
- **Context injection → Skills** — whether the skill index is injected at all (when the
  setting is off no chat gets a skill index; quick chats are opt-in per chat even when it is
  on, and tasks can narrow the selection per chat in the header dropdown).
- **Agent skills restriction** — an agent's *Skills* selector can be restricted to a subset
  of skills (default **All**); restricted skills are hidden from its index and `skill_view`.

## Memory

Two Markdown files under `<home>/memory/`:

- `MEMORY.md` — the agent's working notes (environment facts, project conventions, lessons),
  default budget **2 200 characters**.
- `USER.md` — the user profile (who you are, preferences, preferences about style/tools),
  default budget **1 375 characters**.

Entries are separated by a line containing only `§` (so multi-line entries are one item).
Budgets are strict: an edit that would exceed the budget is refused with an explanation
(rather than silently dropping facts) — the agent is told to consolidate/replace entries
instead, exactly like a careful editor.

### How memory reaches the model

- At **prompt-epoch** time (task creation, *Reload context*, a model switch, a workflow toggle
  / skills selection / workspace change, compaction) Salfa takes a **snapshot** of both files
  and embeds it in the system prompt (section *Memory*, gated by Settings → Context injection
  → Memory and the agent's memory switch).
- When the snapshot is refreshed (Settings → Context & learning → Memory refresh policy):
  - **next task** (default) — new tasks get the current memory; running tasks keep their
    snapshot until they reload/compact;
  - **new epoch** — a running task whose memory/skills changed detects the drift at the next
    message and rebuilds its system prompt before calling the model (this costs one cache
    miss).
- During a run the agent can call the `memory` tool (`add`, `replace`, `remove` on `memory`
  or `user` with budget accounting). Writes are persisted immediately and recorded in
  memory **history**.

### Editing memory yourself

The **Memory** page (sidebar → Memory, titled *Memory & learning*) has a toggle between
`MEMORY.md` and `USER.md`, each in a monospace editor with entry count, character counter and
budget meter; **Save** writes the file with source `manual`. Below the editors the
**history** lists every change (timestamp, source: manual / agent / reflection / restore,
task, preview, undo recipe) with a **Restore** button per entry that brings back that version
(and records the restore itself as a new history entry). Deleting an entry or clearing a file
is fine — the prompt simply says the memory is empty.

The agent's `memory` tool and the GUI both write through the same store, so history is
complete. Memory changes emit a `memory.updated` event; the next epoch picks them up.

### When memory is *not* used

Quick chats (no memory snapshot, no memory tool), agents with memory switched off, and memory
disabled in Settings. If the *Context injection → Memory* switch is off, the snapshot is not
injected even though the files still exist.

## Learning (reflection) — manual only

Salfa learns only when **you** ask it to. Reflection never runs automatically after a turn or
a task, and the model is never asked in the background what it "learned" from a chat. Click
**Learn now** (✨ in the task header) or run `salfa learn` when you want proposals.

Reflection is a separate auxiliary model call (own provider/model under Settings → Models &
auxiliary → *Reflection*) that scans the whole task and returns strict JSON, parsed into
**proposals**:

| Learning kind | What it proposes |
| --- | --- |
| memory add / replace / remove | one memory operation on `MEMORY.md` or `USER.md` (with the budget in mind) |
| `skill_create` | a new skill (name, description, body) from something reusable the task produced |
| `skill_patch` | an update to an existing user skill (old text → new text) |

Each proposal is stored in the **Learnings** inbox (sidebar → Memory & learning → Learnings
tab, or `GET /api/learnings`) with its task, kind, summary and status.

### Settings (Settings → Context & learning → Learning)

| Setting | Values | Behaviour |
| --- | --- | --- |
| What the Learn button does (`learning.mode`) | **Apply** (`auto`, default) | proposals are applied immediately; every applied learning keeps an undo recipe |
| | **Suggest** (`suggest`) | proposals stay *pending* in the inbox; you **Apply** or **Dismiss** them |
| | **Off** (`off`) | reflection is disabled completely (the Learn button does nothing) |
| Max writes per manual run (`learning.max_writes_per_task`) | default 8 | how many proposals one manual reflection may apply; further proposals stay *pending* for you to accept |

- **Learn now** (✨ button in the task header) run a reflection on demand over the whole task
  (`POST /api/tasks/{id}/learn`, CLI: `salfa learn`).
- The old "When to reflect" trigger setting (`turn_end` / `task_end` / `manual`) was removed;
  configs carrying it are migrated and save without it. There is no background scheduler.
- Applied learnings are reverted with **Undo** (inbox button): memory ops restore the previous
  content, skill creations delete the created skill, skill patches restore the previous text.
  Dismissed ones are just closed. Everything stays in the inbox as an audit trail (statuses:
  `pending`, `applied`, `dismissed`, `failed`, `undone`).
- Learning never modifies the system prompt mid-epoch: memory/skills changed by reflection are
  picked up by the *next task* (or on reload, or immediately for `new epoch` refresh mode /
  the next epoch-triggering event).
- Provenance: memory history rows written by reflection carry the learning id and task id, so
  you can trace any change back.

### Learning inbox at a glance

The **Learnings** section sits on the same Memory & learning page, below the editors, with
status filters (All / Pending / Applied / Dismissed / …):

- **Pending** — proposals awaiting your decision (in `suggest` mode, or beyond the auto-write
  cap). Buttons: **Apply**, **Dismiss**.
- **Applied** — what the agent learned; shows the operation and an **Undo** button.
- **Dismissed / Failed / Undone** — history.
- Each row shows the kind badge (memory / user / skill), the summary, the task it came from
  and the time.
