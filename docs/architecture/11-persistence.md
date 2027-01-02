# 11. Persistence

Everything Salfa knows lives under **`SALFA_HOME`** (default `~/.salfa`, override with the
`SALFA_HOME` env var or `--home`). There is no external database or cloud storage. Backing up
that directory backs up the whole installation (except the code itself).

```mermaid
erDiagram
    tasks ||--o{ messages : "task_id (seq order, active flag)"
    tasks ||--o{ events : "task_id"
    tasks ||--o{ usage_log : "task_id"
    tasks ||--o{ approvals : "task_id"
    tasks ||--o{ questions : "task_id"
    tasks ||--o{ accepted_hunks : "task_id + path + hunk_hash"
    tasks ||--o{ learnings : "task_id (nullable)"
    tasks ||--o{ debug_log : "task_id"
    tasks ||--o{ attachments : "task_id (message_seq nullable)"
    tasks ||--o{ memory_history : "task_id (nullable)"
    tasks {
        text id PK
        text status
        int prompt_epoch
        text system_prompt
        text baseline
        real cost_usd
    }
    messages {
        int id PK
        text task_id
        int seq
        text role
        int active
    }
    learnings {
        int id PK
        text kind
        text status
    }
    debug_log {
        text id PK
        text purpose
        text status
    }
    attachments {
        text id PK
        text task_id
        int message_seq
        text kind
    }
```

Logical links only — the schema has no `FOREIGN KEY` constraints; rows are keyed by `task_id`
text and reads always scope by it.

## 1. Directory layout (`paths.py: Paths`)

```
<SALFA_HOME>/
├── config.yaml           settings (Pydantic Settings tree; never contains raw API keys)
├── .env                  secrets: SALFA_<PROVIDER_ID>_API_KEY=… (mode 600 on POSIX)
├── state.db              SQLite database (WAL) — all transactional state
├── token                 access token (32 hex bytes; printed in the server banner)
├── attachments/          uploaded + generated attachment blobs: <task_id>/<attachment_id>.<ext> (dirs 0700, files 0600 on POSIX)
├── agents/               agent profiles: <id>.md (YAML frontmatter + soul markdown)
├── memory/
│   ├── MEMORY.md         agent notes (entries separated by a line "§")
│   └── USER.md           user profile
├── skills/               user / installed / learned skills: <…>/<name>/SKILL.md (+ linked files)
├── tools/                custom tools: <name>.yaml
├── snapshots/            per-task baselines for non-git working directories
│   └── <task_id>/        manifest.json + copies of the baseline files
├── bin/                  CLI shims put on the agent's PATH: salfa (POSIX) / salfa.cmd (Windows)
├── stt/tinyasr/          local dictation model files downloaded once and verified by SHA-256:
│                         en.tzf (TinyASR English, 33.7 MiB model) + silero_vad.onnx; served
│                         only while Settings.stt.enabled is on; audio never stored here
├── tls/                  local HTTPS (auto for non-loopback binds; mode 0700):
│                         ca.key (0600, private local CA — install only ca.crt on devices),
│                         ca.crt (public CA download at /tls/ca.crt), server.key (0600),
│                         server.crt (RSA-2048 leaf with hostname + all local IP SANs) and
│                         leaf.json (SAN metadata)
└── logs/                 empty by default; restart.log from self-update restarts
```

`Paths.from_env()` resolves the home; `Paths.ensure()` creates the directories. Nothing else
writes outside the home (and the working directories of tasks, through tools).

## 2. Settings and secrets

- **`config.yaml`** mirrors the `Settings` Pydantic model: `server`, `model` (default
  provider/model), `auxiliary` (title/compaction/reflection overrides), `providers` (dict),
  `agent`, `approvals`, `learning`, `memory`, `skills`, `standards`, `context`, `web`, `debug`,
  `stt` (`enabled`, `language: en`), `mcp_servers`, `ui`, `update`, `migrations` (`list[str]`: one-shot migrations already
  applied, e.g. `commandcode-zdr`). `SettingsManager.load()` reads it (creating defaults on
  first run) and runs pending migrations (`_migrate()`), writing the file back when
  something changed; `sm.patch(partial)` deep-merges and writes atomically, emitting
  `settings.updated`. `ui.chat_detail`: `everything` (default) | `thinking` | `answer` — the
  Chat tab's transcript detail, read live from the settings store.
- **Secrets**: a provider's `api_key` given to the GUI/API is never written to `config.yaml`.
  `SettingsManager` stores it in `.env` as `SALFA_<UPPER_ID>_API_KEY` and writes
  `api_key: ${SALFA_<UPPER_ID>_API_KEY}` into `config.yaml`. A value that is already
  `${SOME_VAR}` is kept as a reference (resolved from the environment or `.env` at request
  time). `api_key: "__clear__"` (Copilot disconnect) deletes the stored line and clears the
  field. `GET /api/settings` replaces each key with `api_key_set: true/false`.
- `.env` is a plain `KEY=VALUE` file managed by the SettingsManager (existing entries are
  preserved); other env vars used by `SettingsManager` come from `os.environ`.
- Editing `config.yaml`/`.env` by hand works when the server is stopped; while running the GUI
  writes the whole object and would overwrite hand edits on the next save.

## 3. SQLite schema (`db.py`)

Opened with `sqlite3.connect(path)` (WAL journal, `foreign_keys` off, row factory dict) and a
process-wide lock (`Database` is used from the event loop and from `asyncio.to_thread`
callbacks). `Database.__init__` creates tables if missing and runs idempotent
`ALTER TABLE … ADD COLUMN` migrations for newer columns, so old databases keep working.

| Table | Columns | Notes |
| --- | --- | --- |
| `tasks` | `id, title, title_source, kind, subagents_enabled, workflow_enabled, skills_enabled, agent_id, workdir, extra_dirs, workflow, prs, notes, lifecycle, provider_id, model, reasoning_effort, approval_mode, send_mode, status, error, prompt_epoch, system_prompt, tools_hash, baseline, tokens_in, tokens_cached, tokens_out, cost_usd, context_tokens, context_window, last_usage, last_reflection_seq, learned, learned_writes, created_at, updated_at` | JSON columns: `extra_dirs` `[ {name, path, description?} ]`, `skills_enabled` list of selected skill names or NULL (default: all globally enabled for tasks, none for quick chats), `workflow` task plan (see [08](08-workflows-engine.md)), `prs` `[ {id, root, repo, url, title, created_at} ]` (title inferred from the URL, e.g. `#42`), `notes` `[ {id, text, created_at, updated_at} ]` (Notes tab), `baseline` `{kind:"git", root, tree}` or `{kind:"snapshot", root, files…}`, `last_usage` `{input_tokens, cached_tokens, output_tokens, reasoning_tokens, latency_ms, cost_usd, …}`. `subagents_enabled` is 0/1 (default 1 for tasks, 0 for quick chats; migrated with `ALTER TABLE` for existing DBs). `workflow_enabled` is 0/1 (default 0, tasks only; migrated with `ALTER TABLE`); `skills_enabled` added by `ALTER TABLE` too. `title_source` = `user` | `auto`; `kind` = `task` | `quick`; `lifecycle` = `active|done|abandoned`; `status` = `idle|running|awaiting_approval|awaiting_input|error|interrupted`. `system_prompt` holds the frozen epoch prompt. Legacy `workflow_id`/`workflow_state` columns on upgraded DBs are ignored and stripped from API payloads. Quick chats are workspace-less: `workdir = ""`, `extra_dirs = []`, `baseline = null`, `workflow_enabled = 0`. Databases from builds that still had complex chats (`kind = "chat"`) are migrated on startup by `Runtime._migrate_legacy_chat_tasks`, which rewrites those rows to `kind = "quick"`, clears `workdir`/`extra_dirs`, and rebuilds their prompt epoch without bumping its number. |
| `messages` | `id, task_id, seq, role, content, reasoning, tool_calls, tool_call_id, tool_name, meta, usage, epoch, active, created_at` | `seq` is per-task 1,2,3… (append-only order); `role` user/assistant/tool; `tool_calls` JSON `[{id, name, arguments}]`; `usage` JSON; `active` 0/1 (only active rows are sent to the model); `meta` JSON — `refs[]`, `attachments[]` (public attachment rows on user messages), `images[]` (generated/tool inline images incl. `source_path` and `tool`), `steer`, `pending`, `queued`, `promoted_at`, `finish_reason`, `latency_ms`, `provider_id`, `model`, `stream_id`, `interrupted`, `denied`, `cancelled`, `ok` (tool results), `kind:"summary"`, `removed`, `fallback`, `manual` (compaction), … |
| `attachments` | `id, task_id, message_seq, name, mime, size, kind, path, text_content, source, created_at` | one row per uploaded file/image or generated inline image. `kind` = `image` | `file`; `path` is relative to `<home>` (`attachments/<task_id>/<id>.<ext>`); `text_content` = extracted text (≤ 120 000 chars) for text/PDF/Office files, null for images/binaries; `source` = `user` | `generated` | `tool`; `message_seq` is null until sent/bound to a message (generated images bind immediately). Deleted with the task; queued/steer promotion rebinds `message_seq`. |
| `approvals` | `id, task_id, tool_call_id, tool, args, preview, status, reason, created_at, decided_at` | status `pending|allowed|denied|cancelled`; `preview` JSON (diff/command/summary). |
| `questions` | `id, task_id, tool_call_id, question, options, status, answer, created_at, answered_at` | status `pending|answered|cancelled`; `options` JSON list or null. |
| `events` | `id, task_id, type, payload, created_at` | persistent events (audit trail); never replayed to clients. Ephemeral `process.updated` events carry background process start/exit/stop state to the GUI running strip. |
| `processes` | `id, task_id, command, workdir, status, exit_code, pid, started_at, ended_at, log_path` | background shell jobs started with `shell(background=true)`; `status` = running / exited / killed / failed / lost (stale rows from a previous server are marked `lost` on startup); output log at `<home>/cache/processes/<task_id>/<id>.log`; deleted with the task. |
| `usage_log` | `id, task_id, purpose, provider_id, model, input_tokens, cached_tokens, output_tokens, cost_usd, latency_ms, created_at` | one row per model call (`main`, `subagent`, `title`, `compaction`, `reflection`, `skill_assist`). Both `main` and `subagent` rows accumulate into the task's `tokens_*`/`cost_usd` totals; only `main` updates `context_tokens`/`last_usage` (the context meter). |
| `debug_log` | `id, task_id, created_at, purpose, provider_id, model, attempt, latency_ms, status, request, response, request_chars, response_chars` | debug captures (only while `debug.enabled`): `request`/`response` are capped JSON texts (`debug.max_chars`), list-reads omit the payloads, pruned to `debug.max_entries` per task; deleted with the task. |
| `memory_history` | `id, target, content, source, task_id, learning_id, created_at` | snapshot of the **old** content before each write; `source` = manual/agent/reflection/restore/undo. |
| `learnings` | `id, task_id, kind, summary, payload, status, result, source, created_at, resolved_at` | `kind` memory/user/skill_create/skill_patch; `status` pending/applied/dismissed/failed/undone; `result` holds the undo recipe. |
| `accepted_hunks` | `task_id, path, hunk_hash, created_at` | accepted/rejected hunk hashes per task so they don't reappear in the Changes tab. |
| `kv` | `key, value` | JSON key-value: `epoch_meta:<task_id>` (memory hash + selected-skills hash; empty for quick chats), misc. |

Indexes: `messages(task_id, seq)`, `messages(task_id, active, seq)`, `attachments(task_id, message_seq, created_at)`, `usage_log(task_id)`, `events(task_id, id)`, `debug_log(task_id, created_at)` (see db.py).
`db.list_messages(task_id, active_only=…)` is the single read used by the agent loop;
`deactivate_messages(task_id, up_to_seq)` flips `active=0` for the compacted head;
`reset_running_tasks()` and `cancel_all_pending()` are called on boot.

## 4. Files that double as user-editable stores

- **Agents** — `<home>/agents/<id>.md` (the id is the file name without `.md`), YAML frontmatter
  plus the soul markdown as the body:
  ```markdown
  ---
  name: Default
  description: General-purpose coding agent
  tools: all
  mcp_servers: all
  custom_tools: all
  skills: all
  memory: true
  ---
  You are Salfa, a capable and careful agentic assistant. …
  ```
  Optional frontmatter keys appear only when set: `model` (`"provider/model"`), `approval`
  (`ask|auto|yolo`), `reasoning_effort`, `created_at`. A new agent created in the GUI gets
  `tools: all`, `mcp_servers: all`, `custom_tools: all`, `skills: all`, `memory: true`;
  restricting a permission writes an explicit list. `AgentStore` reads the files on demand;
  a missing or `"all"` value allows everything.
- **Task plans / PRs / lifecycle** — columns on `tasks` (see [08](08-workflows-engine.md));
  there is no `workflows.json` anymore (legacy files are ignored).
- **Memory** — `MEMORY.md`, `USER.md` (§ entries).
- **Skills** — `skills/**/SKILL.md` with frontmatter `name, description, category?, tags?`.
- **Custom tools** — `tools/*.yaml` (see [05 §5](05-tools.md)).
- **Snapshots** — `snapshots/<task_id>/manifest.json` (`{files: {rel: {size, mtime?, sha256}}}`)
  plus copies of the baseline files; git working directories use a git tree object instead
  (see [12](12-changes-review-update.md)).

## 5. What survives a restart

| State | After restart |
| --- | --- |
| Tasks, messages, attachments metadata, approvals (cancelled), questions (cancelled), learnings, memory history, usage | In `state.db` |
| Attachment blobs | `<home>/attachments/<task_id>/<id>.<ext>` |
| Settings, providers, keys | `config.yaml` + `.env` |
| Agents, skills, memory files, tools | Files |
| Task change baselines | `tasks.baseline` + `snapshots/` or git tree |
| Running agent loops (`TaskSession` workers, in-flight streams, pending futures) | **Lost** — tasks that were running/awaiting become `interrupted`; Resume continues from the DB |
| Live SSE streams, WS subscribers | Gone — the SPA reconnects and resyncs via REST |
| UI state (active task) | Restored from `localStorage` |
| Accepted hunk marks | `accepted_hunks` table |

No automatic backups or vacuuming are performed; copy the home directory to back it up. The
database may retain inactive/compacted messages — that is the transcript history, not garbage.

## 6. Concurrency & durability notes

- SQLite in WAL mode: one writer at a time (the single event loop + the db lock); readers
  (GUI requests) don't block on WAL. All writes are small transactions (`commit()` per call).
- Files are written atomically (`util.atomic_write_text`: temp file + `os.replace`) so a crash
  never leaves a half-written YAML/Markdown skill or memory file.
- JSON columns are decoded in the DAO (`_loads` with fallback), so malformed legacy values
  come back as empty dicts/lists instead of raising.
- Deleting a task (`DELETE /api/tasks/{tid}`) removes its rows from `messages`, `approvals`,
  `questions`, `usage_log`, `accepted_hunks`, `attachments`, `debug_log`, `processes` and stops
  its worker; its snapshots, `<home>/attachments/<task_id>/` and
  `<home>/cache/processes/<task_id>/` directories are removed too. Project files on disk are
  never touched.
- Timestamps are `time.time()` floats in DB columns, ISO strings only in rendered text.

Next: [Change tracking, review & self-update →](12-changes-review-update.md)
