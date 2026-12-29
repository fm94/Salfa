# 7. Memory, skills & learning

Three stores make Salfa improve over time. All of them are files or tables under `SALFA_HOME`
that the user can inspect, edit, back up and version.

| Store | Code | Persistence | Enters the model via |
| --- | --- | --- | --- |
| Memory | `memory/store.py` | `memory/MEMORY.md`, `memory/USER.md` (+ `memory_history` table) | system prompt *Memory snapshot* section (frozen per epoch) |
| Skills | `skills/store.py` | `skills/**/SKILL.md` (+ bundled `salfa/builtin_skills/`) | system prompt *Skill index*; bodies via `skill_view` / `salfa skill view` |
| Learnings | `agent/learning.py` | `learnings` table | inbox only — applied changes go to memory/skills |

```mermaid
flowchart TD
    A["turn ends → after_worker"] --> B{"learning mode + trigger allow?"}
    B -- no --> Z["idle"]
    B -- yes --> C["run_reflection(rt, task, scope)"]
    C --> D["aux model [reflection]<br/>memory_ops · user_ops · skill proposals"]
    C --> E["aux model [skill-creator]<br/>new skill drafts"]
    D --> F["learnings rows (status=proposed)"]
    E --> F
    F --> G{"mode"}
    G -- auto --> H["apply_learning<br/>writes MEMORY.md / USER.md / SKILL.md"]
    G -- suggest --> I["inbox on Memory page"]
    I -->|accept| H
    H --> J["learning.applied + memory.updated / skills.updated"]
    H -.->|undo| K["learning.undo<br/>previous content restored"]
```

## 1. Memory store

```python
MEMORY_TARGETS = ("memory", "user")
FILENAMES = {"memory": "MEMORY.md", "user": "USER.md"}
ENTRY_SEP = "\n§\n"                      # entries are separated by a line containing only "§"
```

- `MemoryStore(memory_dir, limits, db)`; `limits` = `{"memory": memory.memory_char_limit
  (2200), "user": user.memory_char_limit (1375)}` from settings (updated when settings change —
  the Runtime constructs it with current limits).
- `read(target)` returns the file text (`""` if missing); `snapshot()` → `{"memory": …,
  "user": …}`; `entries(target)` / `split_entries` / `join_entries` treat the content as
  `§`-separated items.
- **Every write goes through `_write(target, new_content, source=…, task_id=…,
  learning_id=…)`**:
  1. strip; no-op (returns False) when unchanged;
  2. **budget check**: `len(new) > limit` raises `MemoryError_` with the message
     *“MEMORY.md is full (2410/2200 chars). Remove or shorten an existing entry before adding.”*
     — the budget is never silently exceeded and content is never truncated;
  3. append a **history row** (`memory_history(target, content=old, source, task_id,
     learning_id)`) *before* writing, so every version is restorable;
  4. atomic write (`util.atomic_write_text`), single trailing newline.
- Operations:
  - `op_add(target, content)` → append entry (refuses duplicate/empty);
  - `op_replace(target, old_text, content)` → replaces the entry containing `old_text` (exact
    substring match; must match exactly one entry);
  - `op_remove(target, old_text)` → removes the matching entry;
  - `apply_ops(ops, source="agent"|"reflection"|…, task_id, learning_id)` → runs a list of
    `{target, action, content?, old_text?}` against an in-memory working copy, collects
    per-op errors, writes once if anything changed → `{applied: [...], errors: [...]}`;
  - `write_raw(target, content, source="manual")` → the GUI editor's full-file save (history
    is still recorded);
  - `history(target=None, limit=30)` → rows from `memory_history` (newest first) with source,
    task, learning, timestamps and a preview;
  - `restore_history(history_id, source="restore")` → writes the old content back (as a new
    write with its own history row).
- Who calls it:
  - the **agent** via the `memory` tool → `executor.memory_sync` → `apply_ops(source="agent",
    task_id)`;
  - **reflection** → `apply_learning` → `apply_ops(source="reflection", task_id,
    learning_id)`;
  - **Undo** of a learning → `restore_history(history_id, source="undo")`;
  - **the GUI** Memory page → `PUT /api/memory/{target}` → `write_raw(source="manual")`;
  - **history restore button** → `POST /api/memory/history/{hid}/restore`.
- Events: `Runtime.memory_updated()` emits `memory.updated {targets}` (persisted) so pages
  refresh; the epoch snapshot only changes at the next `build_epoch` (see
  [03 §1](03-prompt-and-context.md) for the `next_task` / `new_epoch` refresh).

## 2. Skill store

Layout:

```
<package>/builtin_skills/<name>/SKILL.md      origin "builtin" — read-only
<home>/skills/<…>/<name>/SKILL.md             user / installed / learned skills (any depth)
<home>/skills/<name>/references/…             linked files (portable inside the skill folder)
```

A skill is a directory containing `SKILL.md` with YAML frontmatter (`---` … `---`):

```markdown
---
name: code-review
description: Structured review checklist for diffs and pull requests
category: quality            # optional
tags: [review]               # optional
---
Body: instructions, checklists, examples…
```

`Skill` dataclass: `name, description, category, tags, body, path, origin, enabled, extra
metadata`; `files()` lists linked files relative to the skill folder. `parse_frontmatter` /
`render_skill_md` handle the format.

`SkillStore(skills_dir, db=None)`:

- `list(disabled)` — scans package builtins + the user directory (recursive, skipping hidden
  dirs), loads each `SKILL.md`, drops names in `disabled`; builtins are loaded read-only and
  a user skill with the same name shadows the builtin.
- `get(name, disabled)`, `view(name, file=None, disabled=None)` → the skill dict with body and
  `files`; with `file` reads a linked file after validating it stays inside the skill folder.
- `index(agent=None, disabled=None, max_items=40, desc_limit=160)` → the compact index lines
  used in the prompt: `{name, description (trimmed to desc_limit + …), category}` for enabled
  skills, filtered by `agent.allows_skill(name)` when an agent is given.
- `create(name, description, body, category=None, origin="user")` → validates the slug
  (`slugify`, lowercase, `[a-z0-9][a-z0-9_-]{0,63}`), writes `skills/<category or name>/<name>/
  SKILL.md`; refuses a name colliding with a builtin.
- `update(name, description=None, body=None)`, `patch(name, old_text, new_text)` (exact text
  replacement in the body, fails on missing/ambiguous text), `delete(name)` — **only non-builtin**
  skills (`_require_user_skill` raises `SkillError("built-in skills are read-only")`).
- `install(source_type, value, origin="installed")`:
  - `path` — a folder: `_install_from_tree` walks it, every directory containing a regular
    (non-symlink) `SKILL.md` is copied into `<home>/skills/…`; symlinks anywhere in the source
    tree are skipped/refused, the copied tree is re-checked for symlinks, and a skill folder is
    capped at 50 MB;
  - `zip` — validated member-by-member before bounded extraction (path traversal/backslash/
    drive/absolute paths rejected, symlink and encrypted entries rejected, max 1000 entries and
    50 MB expanded), then the same walk;
  - `git` — only remote URLs (`https?://`, `ssh://`, `git://`, `git@host:repo`); option-like
    values, `ext::`/`file::` transport helpers and local paths are rejected; runs
    `git clone --depth 1 --no-tags -- <url>` with `protocol.ext.allow=never`,
    `protocol.file.allow=never` and `GIT_TERMINAL_PROMPT=0`, then the same walk.
  Conflicts are refused or overwritten by policy in `_install_from_tree`; returns the
  installed skill names. Skill discovery/view also refuses symlinked `SKILL.md` or support
  files that resolve outside the skill/home directory.
- The store reads the filesystem on demand — hand-editing a `SKILL.md` is visible immediately
  (and in the next prompt epoch).

Who calls it:

| Caller | Path |
| --- | --- |
| `skill_view` tool | `executor.skill_view_sync` → `skills.view(name, file, disabled)` after `agent.allows_skill` + `skills.enabled` checks |
| REST | `GET /api/skills` (with `disabled`, counts, builtin dir), `POST /api/skills` (create), `GET/PUT/DELETE /api/skills/{name}`, `POST /api/skills/install {source_type, value}` |
| CLI | `salfa skill list|view|create|patch|delete|install` (direct file access, no server needed) |
| learning | `apply_learning` kinds `skill_create` (create with origin `learned`) and `skill_patch` (patch) |
| workflow stage (kind `skill`) | plan text tells the model to `skill_view(<skill>)` |
| prompt | index at epoch build; standards-style gating by `skills.enabled`, `context.skills`, `skills.disabled`, `agent.skills` |

### Skill-creator assistant (`skills/assist.py`)

`skill_assist(rt, messages, task_id=None)` — a stateless chat helper (no tools, no memory):

- Prepends a seed (a digest of a task's transcript, `seed_from_task(rt, task_id, max_messages=16,
  max_chars=12_000)`) when a `task_id` is passed and the client hasn't already seeded the
  conversation;
- calls the model with `SKILL_CREATOR_SYSTEM` (system prompt containing the marker
  `[skill-creator]` that the mock provider recognises), `effort="low"`, `max_tokens ≤ 3000`,
  `purpose="skill_assist"`; model = the given task's model or the default model;
- `extract_skill_draft(reply)` pulls the first fenced block tagged `skill` (or `markdown`)
  that looks like a skill (frontmatter or `# Title`) and returns
  `{name, description, category, body}` — the GUI shows it as a draft card with *Use in editor*
  / *Save skill now*;
- REST `POST /api/skills/assist {messages, task_id?}` → `{reply, skill?, provider_id,
  model_id, usage}`. No writes happen in the assistant — saving is the user's explicit action
  through the normal create endpoint.

## 3. Learning (reflection)

`agent/learning.py` implements **propose → apply → undo** over memory and skills.

### Reflection run: `run_reflection(rt, task, *, scope="turn", explicit=False)`

1. **Gating**: skip silently if neither memory nor skills is enabled; if `mode == "off"` and
   not explicit; if `trigger == "manual"` and not explicit (automatic calls are skipped — the
   `Learn now`/`salfa learn` path passes `explicit=True`).
2. **Message window**: `scope == "task"` or explicit → all messages; otherwise messages with
   `seq > task.last_reflection_seq` (only what happened since the last reflection). If there is
   no substantive assistant message in the window → `{skipped: "nothing new to learn"}`.
   `last_reflection_seq` is advanced to the newest seq before parsing the reply (so a failed
   parse doesn't retry the same window forever).
3. **Prompt** (`REFLECT_SYSTEM` + assembled user text): existing `MEMORY.md` and `USER.md`
   with their budgets and current sizes, the existing skill index, and a rendered transcript
   (users/steering messages ≤ 2 000 chars, assistant text ≤ 1 500 + `[calls] name(args≤120)`,
   tool results ≤ 300 chars, summary rows skipped, total clipped at 40 000 chars). The model is
   asked for **strict JSON**:
   ```json
   {
     "memory": [{"action": "add|replace|remove", "content": "...", "old_text": "..."}],
     "user":   [{"action": "add|replace|remove", "content": "...", "old_text": "..."}],
     "skills": [{"action": "create", "name": "...", "description": "...", "body": "...", "category": "..."},
                {"action": "patch", "name": "existing", "old_text": "...", "new_text": "..."}]
   }
   ```
   Rules in the prompt: be conservative (empty lists when nothing durable was learned), memory
   = durable facts/lessons, user = stable user facts (never guesses), skills only for reusable
   multi-step procedures (prefer patching an existing skill), entries short and declarative,
   `old_text` copied exactly, never store secrets.
4. **Model call**: `aux_complete(sm, "reflection", task, system=REFLECT_SYSTEM, user_text,
   max_tokens=2500)` → auxiliary routing (`auxiliary.reflection` or the task's model with
   `aux.reasoning_effort`, default `low`). A `ProviderError` is emitted as `learning.error` and
   returned (no crash).
5. **Parsing** (`_extract_json`, strips code fences, takes the outer `{…}`) →
   `_proposals_from(parsed, settings)` normalises and dedupes into proposals with
   `kind` ∈ `memory` | `user` | `skill_create` | `skill_patch` (skills proposals are ignored
   when skills are disabled), each with a human `summary` and a `payload`.
6. **Persisting & applying**: at most 20 proposals per run become rows in `learnings`
   (`status="pending"`, `source="reflection"`). For each:
   - `mode == "suggest"` or the task already applied `max_writes_per_task` (default 8) →
     stays **pending**;
   - `mode == "auto"` and under the cap → `apply_learning(rt, learning, task)` immediately;
     on `applied`, `learned_writes` is incremented.
7. Returns `{proposals, results: [{id, status, summary}], usage, model}`.

**Automatic trigger**: `Runtime.after_worker` schedules `_reflection_bg` (deduplicated per
task in `_reflections`) when the task ended `idle`, was not stopped, `mode != "off"` and
`trigger != "manual"` — i.e. at the end of every completed run/turn (the `task_end` option
behaves the same; `manual` disables automatic runs). **Explicit trigger**:
`POST /api/tasks/{tid}/learn` → `rt.learn_now(task_id)` → `run_reflection(..., scope="task",
explicit=True)`; also `salfa learn` inside the task's shell.

### `apply_learning(rt, learning, task=None)`

| kind | Action | Undo recipe stored in `result.undo` |
| --- | --- | --- |
| `memory` / `user` | one op via `memory.apply_ops([payload], source="reflection", task_id, learning_id)` (budget errors → `status="failed"`) | `{type: "memory_restore", history_id}` — the history row created by this write points back to the previous content |
| `skill_create` | `skills.create(name, description, body, category, origin="learned")` (name collisions → failed) | `{type: "skill_delete", name}` |
| `skill_patch` | `skills.patch(name, old_text, new_text)` (built-in/missing → failed) | `{type: "skill_restore", name, body}` (the previous body, captured before patching) |
| unknown | failed | – |

Result: `db.update_learning(lid, status="applied"|"failed", result={…}, resolved_at=now())`;
on success the runtime emits `memory.updated` (for memory kinds) or `skills.updated` (for
skill kinds) plus `learning.updated`. Records fields: `learnings(id, task_id, kind, summary,
payload, status, result, source, created_at, resolved_at)`; statuses are `pending`,
`applied`, `dismissed`, `failed`, `undone`.

### `dismiss_learning` / `undo_learning`

- Dismiss → `status="dismissed"`, `learning.updated`.
- Undo (only for `applied`) → executes the undo recipe: `memory_restore` →
  `memory.restore_history(history_id, source="undo")`; `skill_delete` → `skills.delete(name)`;
  `skill_restore` → `skills.update(name, body=…)`; then `status="undone"` with `undone_at`,
  emits `learning.updated` + the relevant store event.

### REST & GUI

`GET /api/learnings` (all rows, filterable client-side by status), `POST
/api/learnings/{lid}/accept` (apply a pending one — runs `apply_learning`, which enforces the
cap? no: manual accept always applies), `/dismiss`, `/undo`. The Memory & learning page lists
them with status badges, Apply/Dismiss/Undo buttons, a per-status filter and the pending
count; `learning.updated`, `memory.updated` and `skills.updated` events keep it fresh.

### Why learning never changes a running prompt

Reflection writes memory files and skills files. A running task's system prompt is frozen in
its epoch; nothing touches `system_prompt` on learning (with `memory.refresh = "new_epoch"` the
next `send_message` notices the drift and rebuilds the epoch before calling the model; with the
default `next_task` only new tasks get it). This keeps the cache intact and makes learning
auditable (every change is a learning row + a memory history row).

Next: [Workflows engine →](08-workflows-engine.md)
