# 10. Frontend

The GUI is a single-page React 19 + TypeScript app built with Vite into `frontend/dist` and
served by FastAPI. No router library: `App.tsx` switches between the task view and pages
based on the store's `active` view. No UI kit: components in `components/ui.tsx` + plain CSS
with design tokens.

```mermaid
flowchart LR
    WS["ws.ts<br/>auto-reconnect"] -->|WsEvent| ST["store.ts (zustand)<br/>tasks · details · live buffers · toasts"]
    API["api.ts<br/>typed fetch"] --> ST
    ST --> APP["App.tsx shell"]
    APP --> CHAT["ChatTab + Markdown<br/>(entry chunk)"]
    APP -.->|React.lazy| FILES["FilesTab + CodeMirror<br/>~936 kB on demand"]
    APP -.->|React.lazy| PAGES["Pages: Settings · Tools · Agents …<br/>~118 kB on demand"]
    APP -.->|React.lazy| OTHER["ReviewTab · WorkflowTab<br/>ChangesTab · DebugTab"]
```

```
frontend/src/
├── main.tsx              imports styles, then createRoot(#root).render(<ErrorBoundary><App /></ErrorBoundary>) — top-level render error boundary (`components/ErrorBoundary.tsx`: crash screen with Reload + technical details instead of a blank window)
├── App.tsx               boot gate → ConnectScreen | shellwrap with DesktopTitleBar (Electron only) + app (Sidebar, mobilebar, HomeScreen on phones / Landing on desktop, StatusBar, Toasts, NewTaskDialog); tracks `matchMedia('(max-width: 860px)')` → `store.setMobile`
├── lib/
│   ├── types.ts          shared TS types mirroring the API (Task, Message, Approval, Question, ChangesData, SettingsData, Workflow…)
│   ├── api.ts            typed fetch client (`api.*`), token header, ApiError (incl. `requestBuffer` for STT model bytes)
│   ├── ws.ts             WebSocket client with auto-reconnect (+ synthetic __reconnected event); detaches old socket handlers so late close events cannot drop a new connection
│   ├── store.ts          zustand store: all client state + event reducer + actions
│   ├── attachments.ts    authenticated blob fetch → bounded LRU of object URLs (`useAttachmentUrl`, 32 entries / 24 MB budget, ref-counted leases while displayed, evicted URLs revoked; `openAttachment` uses an ephemeral 60 s URL), `downloadAttachment`/`formatBytes` (shared `lib/format.ts`)
│   ├── settings.ts       theme/accent/density application (CSS variables, document classes) + unloads the STT worker when `stt.enabled` turns off
│   ├── stt.ts            local dictation client: `startMicCapture()` (getUserMedia + `/stt/pcm-worklet.js` AudioWorklet resampling to 16 kHz mono Float32 chunks), `prewarmStt()`, `transcribeStt(pcm)` / `unloadStt()` around the single `/stt/tinyasr-worker.js` worker; worker/model loaded on first mic use, unloaded when dictation is disabled
│   ├── format.ts         fmtTokens, fmtCost, fmtPercent, formatBytes, relativeTime, cls…
│   └── langs.ts          CodeMirror language map by extension
├── assets/fonts/        great-vibes-salfa.woff2 (Great Vibes subset for the "Salfa" wordmark, SIL OFL) + OFL-GreatVibes.txt
├── public/stt/          TinyASR runtime + notices copied verbatim by Vite to `/stt/`:
│                        tinyasr-worker.js (init/load/transcribe protocol, `tinyasr_file_*` full-context pass),
│                        pcm-worklet.js (16 kHz mono PCM resampler), tinyasr.wasm + tinyasr-relaxed.wasm (1 MB each),
│                        LICENSE-TinyASR.txt + NOTICE.txt (Apache-2.0; pinned revision 8fe38eb)
├── components/
│   ├── ui.tsx            Button, Input, Textarea, Select, Switch, Segmented, Badge, Card/SectionCard, Field,
│   │                     Modal (portal), EmptyState, PageHeader, Toasts, InlineError, useDismissable
│   ├── Sidebar.tsx       brand (Salfa mark + wordmark in the bundled Salfa Script/Great Vibes font, update badge, single **New** dropdown at the right of the brand row: `new-menu` → `new-task` / `new-quick-chat`; no version), search, grouped task lists (Quick chats / Tasks) with lifecycle/status icons + relative time + **agent name** (`task-agent`, tasks only) + PR badge (no model/status text), pages nav; ends at the status bar (desktop only; hidden ≤ 860 px) — no connection/server chip
│   ├── HomeScreen.tsx    phone default view: clean Quick chats / Tasks list, New task / Quick chat buttons, search, page-menu icon → Pages sheet (Tools, MCP, Agents, Skills, Memory, Settings)
│   ├── DesktopTitleBar.tsx custom frameless window chrome for Electron: drag region, centered title and our own minimize / maximize / close buttons on every platform (`window-minimize`, `window-maximize`, `window-close`) via `window.salfaDesktop` preload bridge; renders nothing in a browser
│   ├── ServerSwitcher.tsx server chip + popover menu in the left generic status-bar cell (`.statusbar__side`, first element before the task status pill); each server row has a pick button (`server-option`) and a restart icon (`server-restart`, shared `restartServer` store action with Settings → Backend); chip label Live (ws open) / Connected (REST up, socket connecting) / Reconnecting… (REST down)
│   ├── AttachmentView.tsx inline `AttachmentImage`, `UserAttachments` (image thumbnails + file download chips), `GeneratedImages` (assistant/tool inline screenshots)
│   ├── StatusBar.tsx     full-width footer (`.app` grid area `status`) split at the sidebar divider: `.statusbar__side` (width `--sidebar-w`, border-right aligned with the sidebar) holds ServerSwitcher (`server-switcher-statusbar`) + the task status pill (`statusbar-side`, Idle/…); `.statusbar__main` (`statusbar-main`) holds the remaining configurable segments per settings.ui.status_bar (default branches, model, context, tokens, cache, cache_state, cost, latency) and the app version (`app-version`, `vX.Y.Z`) at the far right; `sb-cache-state` = cold/hot/unknown from last_usage; BranchSwitcher dropdown for workspace folders
│   ├── BranchSwitcher.tsx workspace-branch popover per task (`branch-switcher`, `branch-menu`, `branch-row`, GitHub links, refresh)
│   ├── Landing.tsx       empty state when no task is selected
│   ├── NewTaskDialog.tsx agent, workspace folders builder (add/browse/remove chips, first = main; +DirBrowser), provider/model, reasoning effort, approval, **Enable subagents** checkbox (`new-task-subagents`, checked by default; disabled/off when `settings.subagents.enabled` is false), title (tasks only — quick chats never open a dialog)
│   ├── DirBrowser.tsx    server-side folder picker backed by /api/fs/browse + /api/fs/recent; **New folder** button creates inline via /api/fs/mkdir (focus/select name, Enter create, Esc cancel, inline duplicate error) and enters the fresh folder; stale-response guard + dirty path input so an in-flight initial browse never clobbers a typed path
│   ├── TerminalPane.tsx  collapsible bottom task terminal backed by xterm.js (`@xterm/xterm` + `FitAddon`; the library and its CSS are dynamically imported on first open, keeping xterm out of the initial task bundle): multi-tab bar (`terminal-tab` with `terminal-tab-name` — double-click to rename inline via `terminal-tab-rename-input` (Enter/Esc/blur); right-click opens `terminal-tab-menu` with Rename/Close; `terminal-tab-close`, `terminal-new-tab`, `terminal-rail`/`terminal-open` with tab count), drag-resize handle (`terminal-resize`, height persisted in `localStorage 'salfa.terminal.height'`), hidden-but-alive pane (`terminal-pane`, one `terminal-session` per tab with `terminal-host`, xterm `.xterm-rows`; inactive tabs are `display:none` but keep their WebSocket/xterm alive), header (`terminal-clear`/`terminal-restart` for the active tab, `terminal-collapse`), raw keystrokes → `{type:"input", data}` over /api/tasks/{id}/terminal/ws (Tab completion, Ctrl+C, arrows and colours handled by the shell/readline), resize frames from FitAddon + ResizeObserver, panel/tabs kept alive while collapsed (`localStorage` `salfa.terminal.open`); closing a tab unmounts it and closes its shell, closing the last tab collapses the panel
│   ├── ModelPicker.tsx   flat composer text control (`composer-textpick`, model icon + name, no border/pill/chevron) opening an upward provider-model accordion (providers start collapsed, one open at a time; `model-provider-toggle` / `model-provider-models`; `POST /tasks/{tid}/model`)
│   ├── EffortPicker.tsx  flat composer text control (`composer-textpick--effort`, light bulb + lowercase effort label `default|off|low|high|max`, no "effort:" prefix) → PATCH /tasks/{tid} reasoning_effort (no epoch bump)
│   ├── CodeView.tsx      CodeMirror 6: read-only or editable, VS Code-like highlight, Ctrl+F search panel, goto-line, Mod-s save
│   ├── DiffView.tsx      unified diff renderer (line classes add/del/ctx/hunk) used by Changes, Files diff, Review, approvals
│   ├── QuickOpen.tsx     Ctrl+Shift+P fuzzy file palette (portal modal)
│   ├── ChipSelect.tsx    multi-select chips with "All" (agent permissions)
│   ├── ConnectScreen.tsx remote sign-in (base URL + token) screen
│   └── SalfaMark.tsx     logo
├── tabs/
│   ├── TaskView.tsx      compact single-row header (editable title on the left; right: Skills dropdown `skills-pill` with `skills-menu` checkboxes, Workflow toggle `workflow-toggle` (tasks only; off by default), state pill, PR dialog button (tasks only), approval pill (non-quick; fully rounded like the other pills), compact/learn (tasks only); no agent chip — the agent name is only in the sidebar — and no reload-context button), `.tv__workspace` column with `.tv__content` (tab bar — regular tasks: Chat/Notes/Files/Changes/Review/Workflow + Debug while debug.enabled; quick chats: no tab bar, or Chat + Debug while capture is on — plus the **ProcessStrip** of running background jobs (`process-strip` / `process-bar` / `process-kill`, from `detail.processes`) and the tab body) and `TerminalPane` at the bottom for regular tasks only, shortcuts (task-only), children. Model/effort pickers and the attach/Queue/Steer/send controls live in the composer; the workdir path and composer hint line were removed
│   ├── NotesTab.tsx      lazy-loaded per-task note list (`notes-tab`): composer (`notes-input`, Ctrl/Cmd+Enter, `notes-add`), cards (`note-item`, `note-text`, `note-edit` → inline `note-edit-input`/`note-save`/`note-cancel`, `note-delete`), empty state (`notes-empty`); notes live on `task.notes` and are never sent to the model
│   ├── Pull-request dialog in TaskView: repository selector + PR URL only (`pr-url`) — the title is inferred from `/pull/<number>` (`#123`), no label field; `api.addPr({root, url})`
│   ├── ChatTab.tsx       message list grouped into user turns (`data-testid="turn"`): each turn renders one collapsed TurnThinking section (all rounds: reasoning, intermediate text, tool cards — `ui.chat_detail`: everything / thinking / answer), pending ApprovalCard/QuestionCard (never collapsed) and the clean answer (AnswerMessage). ActiveTurnThinking subscribes to the live stream only for the active turn and renders its in-progress round inside the same section (single "Thinking" header; round count grows on completion); LiveSlot renders the streaming answer text (LiveText, `live-message`/`live-text`) plus `LiveRevealStart` for the smooth reveal handoff, and in Answers-only mode a `thinking-line`. User bubbles strip `<attachments>`/refs/workflow blocks, render `UserAttachments` and carry a copy button (`copy-user-message`, clipboard helper with fallback) that copies the cleaned prompt; assistant/tool messages render `meta.images` via `GeneratedImages` and strip `MEDIA:`/local-markdown tokens (`stripEmbeddedImages`); internal nudges hidden, error banner, empty state (quick / task)
│   ├── chat/Composer.tsx    textarea + Queue|Steer + send/stop + pending chips + @mention popup (#symbol chaining; tasks only) + paperclip menu (`composer-attach` → `composer-attach-menu` with **Insert image** / **Insert file**; hidden `composer-file-input` whose accept is set per choice) with paste/drop, upload progress/errors, draft chips (`composer-attachment*`), attachment-only sends; **dictation mic** (`composer-mic`, rendered only when `settings.stt.enabled`): click starts MediaRecorder-free WebAudio capture (`data-recording="1"`, red pulse), second click stops + inserts/appends the local TinyASR transcript into the draft without sending, busy spinner while loading/transcribing; task switch/unmount/settings-off cancel the mic
│   ├── chat/ApprovalCard.tsx  preview (DiffView/command), Allow / Always allow / Deny…, expand/collapse
│   ├── chat/QuestionCard.tsx  question + option buttons / free text / dismiss
│   ├── chat/ToolCard.tsx      collapsible tool call card (name, args, status, output); `subagent` cards use the Bot icon and show the delegated description; `process_manage` uses the list icon; renders `meta.images` (`tool-generated-image`) inline for screenshot results
│   ├── chat/ProcessStrip.tsx  running background process strip above the task body: spinner + `running` + command + live elapsed seconds + stop button (`process-kill` POSTs `/api/tasks/{tid}/processes/{pid}/kill`); hidden when no process is `running`
│   ├── chat/Markdown.tsx      rich markdown; streaming mode = block-split + memoised StreamBlocks
│   ├── chat/useSmoothText.ts  adaptive smooth reveal hook (16 ms timer)
│   ├── FilesTab.tsx      root switcher + tree that follows/highlights the active file, file context menu (`file-context-menu`: Rename / Duplicate / Copy path / Copy contents / Delete, portals + modals, updates tabs/drafts/active file on rename/delete), multi-tab strip (`file-tabs` / `file-tab` / `file-tab-close`, per-tab mode & draft), viewer (CodeView editable / diff / markdown preview), inline binary-image preview (`files__image` / `file-image-preview` / `file-image` via authenticated blob fetch `api.fileBlob` → object URL, click opens a new tab; PNG/JPEG/GIF/WebP/BMP/AVIF/SVG/ICO), unsaved badge, search panel
│   ├── ChangesTab.tsx    file list, hunk diffs, accept/reject hunk/file, added/deleted/renamed badges
│   ├── ReviewTab.tsx     task-folder selector (only primary + extra workspace folders, no recent locations/browser), Run, status, working copy, compare branches, stashes, commits, diff pane
│   ├── WorkflowTab.tsx   read-only live task plan with three sub-tabs (`wf-tabs` / `wf-tab-plan` **Execution plan** — goal, progress bar, step cards; `wf-tab-compare` **Planned vs executed** — planned/added breakdown; `wf-tab-timeline` **Timeline** — event history with count badge; only the selected tab's content is mounted); empty state has help copy + **Ask agent to create plan** (`wf-ask-plan`, sends a message asking for `workflow_plan` when the agent skipped it) (`wf-*` test ids)
│   └── DebugTab.tsx      captured model calls: list (purpose/status/attempt/sizes) + detail views Request / Response / Stream events, JSON syntax highlighting (`dbg-tok-key|string|number|bool|null|punct`), Copy view, Clear, disabled banner
├── pages/
│   ├── Pages.tsx         page switch
│   ├── ToolsPage.tsx     builtin tools + custom YAML tool list + YAML editor modal (template, save) + MCP summary
│   ├── McpPage.tsx       MCP server cards + add/edit modal + Test
│   ├── AgentsPage.tsx    agent cards + edit modal (profile, soul, model/effort/approval, tool/MCP/custom/skill ChipSelects, memory)
│   ├── SkillsPage.tsx    skill cards (origin badges, toggle, view/edit/delete, install) + edit modal + "Create with assistant" modal
│   ├── MemoryPage.tsx    MEMORY.md/USER.md segmented editor + budget meter + history + Learnings inbox (filters, apply/dismiss/undo)
│   ├── SettingsPage.tsx  sections: general, stats (StatsSection), providers (ProvidersSettings), models/auxiliary, agent&compaction (AgentSection + WebSection + DebugSection), dictation (DictationSection), subagents (enabled switch + max parallel 1–10 + Save), approvals,
│   │                     context&learning, appearance, backend, update, about
│   └── settings/ProvidersSettings.tsx  provider cards, add/edit modal, presets grid, test, discover-models picker, Copilot auth panel
│       settings/StatsSection.tsx · settings/UpdateSection.tsx  statistics and self-update sections
└── styles/
    ├── tokens.css        CSS variables: colours (dark/light), accents, radii, shadows, fonts, code highlight colours
    ├── base.css          reset, typography, utility classes, buttons/inputs primitives
    ├── shell.css         app layout, sidebar, status bar, mobilebar
    ├── chat.css          messages, markdown, code blocks, reasoning, composer, approval/question/tool cards
    ├── tabs.css          task view header/tabs, files, changes, review, workflow
    ├── pages.css         page layouts, cards, tables, modals-in-pages
    ├── dialogs.css       modals, popovers, toasts, quick open, dir browser
    └── features.css      quick chats + New dropdown, attachments (composer drafts, inline images/files), prompt copy + file context menu, mentions, context settings, copilot, skill assistant, workflows (sub-tabs), node editor, debug tab, task terminal rail/pane (xterm), phone/tablet media queries (≤ 860 px; terminal hidden on phones)
```

## 1. Boot and connection

```
main.tsx → <App/> → store.boot()
  boot(): token resolution order: window.__SALFA_TOKEN__ (injected on loopback) → URL hash
          #token=… → localStorage 'salfa.token'; base URL: localStorage 'salfa.baseUrl' (or origin).
          No token → conn = 'need_connection' → <ConnectScreen>: user enters server URL + token
          (POST /api/auth/verify) → connectTo() stores them → loadEverything().
  loadEverything(): Promise.all([GET /api/meta, /api/settings, /api/agents, /api/tasks]) in parallel;
          restores the active task from localStorage 'salfa.activeTask' if it still exists.
  ws.connect(url): offers subprotocols ['salfa', token] (falls back to ?token= if the browser
          rejects the token grammar): onopen → wsOpen=true; onmessage → store.handleEvent(ev);
          onclose → reconnect timer (exponential backoff up to ~10 s); first message after a
          reconnect is the synthetic {type:'__reconnected'} → store refreshes tasks/details.
  connectWs.close() detaches onopen/onmessage/onclose/onerror and nulls its socket reference
          before closing, so switching/reloading servers cannot let the old socket's close
          event set wsOpen=false for the new connection (the “stuck on Reconnecting…” bug).
          wsUrl keeps a reverse-proxy path prefix from the base URL; ServerSwitcher shows
          Live when wsOpen, Connected when conn==='connected' but the socket is connecting,
          and Reconnecting… only when REST is unreachable.
```

`localStorage` keys: `salfa.token`, `salfa.baseUrl`, `salfa.activeTask` (plus the multi-server
profile list `salfa.servers.v1`, see the multi-server section below). Everything else
(tab selection, open file, unsaved drafts except the file buffer, filters) lives in memory
for the session.

**Code splitting:** `App.tsx` lazy-loads `TaskView` (chat transcript, markdown +
`rehype-highlight`, composer, quick open, model picker) and `Pages` (Tools, MCP, Agents,
Skills, Memory, Settings); non-chat tabs are lazy inside `TaskView`; CodeMirror grammars are
dynamic imports per language. The landing/home view therefore loads only the shell
(~300 KB raw / ~95 KB gzip) instead of the full app, and opening Files fetches only the
grammar chunk for the active file. Tab chunks are warmed ahead of time: hovering/focusing a
tab button preloads its chunk (`preloadTab`), and once a task is open `TaskView` idle-preloads
Notes/Changes/Review/Workflow (700 ms) and Files (2.2 s), so switching tabs pays no
dynamic-import latency on Windows.

### Server payload shape

Task rows in the DB still carry the frozen `system_prompt`, `tools_hash` and `baseline`
snapshot metadata, but those server-only columns are stripped from everything sent to the
browser or persisted in task events (`runtime.public_task`, `Runtime.emit`). `/api/tasks`
uses a slim SQL projection (`db._TASK_LIST_COLUMNS`). The frontend `Task` type marks these
fields optional; `system_prompt` can be tens of KB and used to be re-sent on every
`task.updated` event.

## 2. The store (`lib/store.ts`, zustand)

State (see `interface Store`):

| Field | Contents |
| --- | --- |
| `booted`, `conn` (`booting|need_connection|connected`), `connError`, `wsOpen` | connection state |
| `token`, `baseUrl` | connection credentials |
| `meta`, `settings`, `agents` | server metadata, settings tree, agent list |
| `tasks: Record<id, Task>`, `taskOrder: string[]` | task list (order: newest first) |
| `active` | `{kind:'task', id}` \| `{kind:'page', page, param?}` \| `{kind:'home'}` \| null |
| `details: Record<taskId, DetailState>` | per-task view state: `{loaded, messages, pendingApprovals, pendingQuestions, changes, tab, filePath, fileRoot, fileMode, openFiles: [{root, path, mode}], focusChange, fileRefresh, unread}` — `openFiles` is the Files-tab tab strip (session-only, survives switching Chat ↔ Files). `openTask` keeps at most 6 details (active + 5 most recently opened) and drops the rest, bounding client memory on long sessions. |
| (separate) `useLiveStore.streams: Record<taskId, LiveState>` | live streaming text/reasoning per task (`{streamId, text, reasoning}`) in its own tiny zustand store. Deliberately **not** inside `details`: 20 ms delta flushes then only re-render `LiveSlot`/`LiveText` and the active turn's `ActiveTurnThinking`, instead of TaskView + ChatTab + the whole transcript. Cleared on completion/stop/switch/disconnect. |
| `toasts[]` | transient notifications (`toast(kind, title, desc?)`) |
| `learningsVersion`, `memoryVersion`, `skillsVersion`, `mcpVersion` | counters bumped by events so pages reload |
| `sidebarOpen` | desktop drawer state (unused on phones since the sidebar is hidden there) |
| `mobile` | `matchMedia('(max-width: 860px)')` — phones boot into `{kind:'home'}` (never auto-open the last task) and render `HomeScreen` for home |

Actions: `boot`, `connectTo`, `disconnect`, `loadEverything`, `refreshTasks/Settings/Agents`,
`openTask` (sets active, persists, fetches detail if not loaded, clears unread),
`openPage(page, param?)`, `refreshDetail(id)`, `refreshDetailQuiet`, `patchDetail` (merge and
persist via localStorage for the active id), `sendMessage(id, text, mode?)`, `stopTask`,
`resumeTask`, compaction/learn/reload actions, `createTask`, `deleteTask`, `renameTask`,
`patchTask`, `openApproval`, `resolveApproval`, `answerQuestion`, `removeQueued`,
`promoteQueued`, `handleEvent(ev)`, `setSidebarOpen`, `setMobile`, `openHome` (→ `{kind:'home'}`, used by the phone top-bar back button), `toast`, versions bumping.

### Event reducer (`handleEvent`)

| Event | Effect |
| --- | --- |
| `task.created` / `task.updated` | upsert `tasks[task.id]`, keep `taskOrder` sorted by `updated_at`/creation; if the detail isn't loaded and the task exists, leave; running state drives the sidebar spinner |
| `task.deleted` | remove task + detail + active fallback |
| `message.created` | append to `details[tid].messages` (dedupe by `seq`) |
| `message.updated` | replace by `seq` (steer → queued etc.) |
| `message.deleted` | remove by `seq` (promotion) |
| `message.delta` | `queueLiveDelta(tid, stream_id, channel, delta)` — buffered, flushed to `details[tid].live` every 20 ms |
| `message.completed` | `clearPendingLive(tid)`; replace/append message; if the completed message is the assistant one from `live.stream_id`, clear `live` |
| `run.started` | seed `live = {streamId, text:'', reasoning:''}` (unless already matching) |
| `run.finished` | clear `live`, clear pending buffer; update task status from payload; if `idle`, optionally schedule unread handling |
| `run.error` | store error on task, toast, clear live |
| `tool.started` | (optional transient tool activity indicator) |
| `approval.requested` / `approval.resolved` | add/remove from `details[tid].pendingApprovals`; `task.updated`-driven status pill comes from the task row |
| `question.requested` / `question.resolved` | add/remove from `pendingQuestions` |
| `files.changed` | bump `details[tid].fileRefresh` and refresh `changes` (debounced/quiet) |
| `context.compacted` | refresh detail (summary message appears; toast) |
| `workflow.updated` | replace the task from `payload.task` (incl. `workflow` plan) so WorkflowTab and the badge update live |
| `memory.updated` / `skills.updated` / `learning.updated` / `learning.error` | bump the respective version counters / toast errors |
| `tools.updated` / `mcp.updated` / `agents.updated` / `settings.updated` | bump versions / refresh the relevant entities (`settings` refetched for settings events) |
| `debug.recorded` / `debug.cleared` | bump `debugVersion` (DebugTab reloads its list and the selected capture) |
| `__reconnected` | `refreshTasks` + refresh loaded details quietly + (if WS was down) re-open stream state |

Details of the live-delta coalescing: `queueLiveDelta` accumulates text/reasoning per task in
`pendingLive`, a single `setTimeout(flushPendingLive, 20)` applies a `useStore.setState`
merge per batch; `refreshDetail` drops the pending buffer when the server snapshot already
contains the stream; `clearPendingLive` runs on `message.completed`/`run.finished` (the final
message supersedes).

## 3. The chat rendering pipeline (`ChatTab.tsx`)

`items` is a `useMemo` over `(messages, pendingApprovals, pendingQuestions)` (plus the
boolean `liveActive` — never the live text itself):

- `messages` rows are grouped into `turn` items (see below): each turn renders one
  `TurnThinking` (reasoning, intermediate narration, tool cards per `ui.chat_detail`), pending
  approvals/questions outside it, and the clean `AnswerMessage` (Markdown body — or
  `FinishMessage` when the smooth reveal was still running at completion). User rows are
  bubbles (`cleanUserContent` strips `<referenced-context>`/`<workflow-status>` blocks; ref
  chips from `meta.refs`; pending/queued badges; interrupted/denied/cancelled styling);
  compaction summary messages render as a distinct “Context summary” card.
- `pendingApprovals` / `pendingQuestions` not yet answered are appended as interactive cards
  at the end (an approval is tied to its `tool_call_id` so it appears in place).
- The live stream (if present) is rendered by `<LiveSlot taskId>` after the transcript items;
  it subscribes to `useLiveStore.streams[taskId]`, renders only the answer bubble (`LiveText`)
  plus a `LiveRevealStart` hand-off anchor, and leaves reasoning to the active turn's
  `ActiveTurnThinking` (which subscribes separately). ChatTab only subscribes to the boolean
  `liveActive` (`!!streams[taskId]`, two transitions per run), so 20 ms token flushes never
  re-render TaskView/ChatTab or re-run the transcript `items` memo.

### Transcript detail (`ui.chat_detail`) and turn grouping

The items memo groups consecutive `assistant` rows of one user turn into one `turn` item
(`{kind:'turn', key, rounds: TurnStep[], answer}`): a `TurnStep` carries the message, the
content/reasoning split by `splitInlineThink`, the tool calls with their results, pending
approvals/questions for those calls and the `interrupted` flag. The last round is the
`answer` when it has no tool calls and is not interrupted; everything before it is work.
Internal loop nudges (`meta.kind === 'nudge'`: length/empty continuations, budget reminder,
verify nudge) are skipped entirely, so they never appear as user bubbles or split a turn.

Rendering per `level`:

- `level !== 'answer'` renders **one** `TurnThinking` per turn (`data-testid="turn-thinking"`,
  `data-open`, `data-rounds` = visible rounds, `data-steps` = all rounds, `data-live` while the
  turn is active, collapsed by default). Its header is the old reasoning header style
  (`Brain`, `Thinking`/`Thought`, `· N rounds` when N > 1 or while active with 1 round,
  duration, total tokens (input+output), tool count, chevron; no reasoning preview); the body lists rounds
  with `Round N` + time + ↑/↓ tokens, the reasoning (`data-testid="turnstep-reasoning"`,
  11.5 px muted pre-wrap) and the round's narration. In `everything` mode each work round
  also renders its `ToolCard`s with results and waiting-approval state; in `thinking` mode
  tool cards are replaced by a `tools: read_file, shell` line
  (`data-testid="turnstep-used"`).
- **Live thinking is one section, not several.** While a turn is active, `ActiveTurnThinking`
  (subscribes to `useLiveStore.streams[taskId]` only for that turn) renders the in-progress
  round inside the same `TurnThinking` body as `turnstep--live` (`data-testid="turn-step-live"`,
  `data-round="visible+1"`): live reasoning (`turnstep-live-reasoning`) or
  *Waiting for the model…* (`turnstep-live-waiting`). The header tag is `Thinking` (one
  occurrence) with a pulsing icon while waiting/reasoning; when answer text streams without
  live reasoning it becomes `Thought`. `data-rounds` counts completed visible rounds; once the
  round persists it is appended to the history and `data-rounds` increments. A fresh turn with
  no persisted assistant step yet renders the same `ActiveTurnThinking` with `rounds=[]`
  after the user bubble; when the first step lands it is the same turn's section.
- Pending `ApprovalCard`/`QuestionCard` for a turn's rounds render **outside** the collapsed
  section, right after it — approvals and questions can never be hidden by collapsing.
- `AnswerMessage` renders the final answer like the old assistant message (orb, Markdown,
  `AssistantMeta`, `(empty response)`/`interrupted`) but without a per-step reasoning block —
  `data-testid="msg-assistant"` now always identifies a final answer.
- `answer`: no `TurnThinking` at all; only user messages, answers, pending
  approvals/questions, summaries, the changes card, error cards and the live answer text.
  `LiveSlot` shows the single `thinking-line` while the stream has no text yet (Answers-only
  mode has no thinking section to carry it); there is no separate `ReasoningBlock` anywhere in
  the transcript or live view.
- `LiveMessage` hand-off via `revealRef`/`FinishMessage` is unchanged; `LiveRevealStart`
  records `revealed=0` as soon as a live frame exists (even during reasoning-only streaming)
  so a very fast finish still hand off to `FinishMessage` instead of snapping the answer in.
  The scroll effect tracks `detail.messages.length`/`liveActive` (not `items.length`, which no
  longer changes when a new round is appended to an existing turn).

`Settings → Appearance → Chat transcript` exposes the three choices as a `Segmented`
(`chat-detail-everything|thinking|answer`, `data-value`; `Segmented` options accept a `testId`)
and shows the current value in `chat-detail-current`; the change is a normal
`PATCH /api/settings {ui: {chat_detail}}` and applies immediately.

### Streaming reveal

```
useLiveStore.streams[tid] ──▶ <LiveSlot taskId> ──▶ <LiveText> ──▶ useSmoothText(target, active=true)
                                        setInterval(16ms): shown += max(1, round(max(0.32, backlog/450) * dt))
                                        → {text: target.slice(0, shown), revealed, total}
                        <div data-testid="live-text" data-revealed data-total>
                          <Markdown text={shown} streaming />
                          <span class="caret" />
                        </div>
```

- `LiveSlot` only renders the answer bubble; reasoning streams into the single
  `ActiveTurnThinking` section (`turnstep--live`) — the header word "Thinking" appears once
  and there is no separate `ReasoningBlock`/`thinking-line` during a normal (Everything /
  Answers+thinking) run.
- The hook chases the received text: slow streams appear immediately; bursts (or a single
  chunk) are revealed over ~0.45 s; timer-based (not rAF) so it also runs in background tabs
  and headless browsers.
- `Markdown` in `streaming` mode calls `splitStreamBlocks(text)` (paragraphs and fenced-code
  blocks),
  renders each block as a memoised `StreamBlock` (plain markdown while growing; a closed fence
  gets `rehype-highlight`; the open fence is a plain `<pre>`); at completion the finished
  message renders with the full rich renderer.
- Hand-off: `LiveText`/`LiveRevealStart` report `(streamId, revealed)` to `ChatTab.revealRef`;
  when the `assistant` message arrives with `meta.stream_id === revealRef.streamId` and
  `revealed < content.length`, it renders through `FinishMessage(text, startAt)` which starts
  `useSmoothText` at `startAt` and switches to the normal `<Markdown>` when caught up
  (`onDone` clears `revealRef`). If the reveal had already completed, the message renders
  statically.
- `TurnThinking` accepts `startedAt`/`durationMs` (task-level turn timing) and sums real
  per-message `usage` (input + output; cached in the tooltip) and tool-call count. Its
  collapsed header shows `Thinking`/`Thought`, `· N rounds`, then `turn-duration`,
  `turn-tokens` (`6.8k tok`) and `turn-tools` (`2 tools`) separated by the same `·`
  (`.reasoning__dot`) between each; there is no first-line reasoning preview anymore. While
  active a 250 ms ticker updates `nowMs` so elapsed time ticks live.
- `useLayoutEffect` on `detail.messages.length`/`liveActive`/pending counts keeps the scroll
  pinned to the bottom when `atBottom`; the LiveText `onGrow` callback scrolls during the
  reveal (only when `atBottomRef.current`).
- `Markdown` hoists its `remarkPlugins`/`rehypePlugins`/`components` constants so memoised
  blocks keep stable identities; `rich`/`plain` variants are `React.memo` on `text`.
- Task header: `.tv__titleblock` is `flex: 1 1 auto; min-width: 0` so the title takes the
  leftover header width while `.tv__controls` stays a single right-hand row (Skills dropdown
  `skills-pill`/`skills-menu`, Workflow toggle `workflow-toggle` + `workflow-toggle-state`
  (tasks only, off by default), state pill, PRs, approval pill, divider + Compact/Learn)
  — the model/effort pickers now sit in the composer footer, so the header is one compact
  line (about 48 px tall) with no workdir path, agent name or reload-context button. Quick
  chats keep only the title + Skills dropdown + state pill in the header. The status-bar cost segment has **no** hover tooltip — the cost
  derivation is help text under the status-bar toggles in `SettingsPage.tsx`
  (`data-testid="status-cost-help"`).

### Composer (`chat/Composer.tsx`)

- Controlled `<textarea data-testid="composer-input">`; Enter sends (Shift+Enter newline);
  IME composition guarded. No hint line under the input (the old “Enter to send · @
  references · Shift+Enter…” text was removed).
- Footer bar: paperclip attachment + **Queue | Steer** segmented control on the left;
  `ModelPicker` + `EffortPicker` on the right, just before Stop / Send (their popovers open
  upward above the composer).
- While the task is running shows a **Queue | Steer** segmented control bound to the task's
  `send_mode` (PATCH on change? — it passes the chosen `mode` when sending);
  Send button label/icon changes, plus a stop button.
- Pending messages (`!m.active && (queued || (steer && pending))`) are listed above the input
  with ↑ promote / ✕ remove.
- **Attachments:** `composer-attach` opens a hidden file input (`composer-file-input`); files
  can also be pasted or dropped. Each file uploads immediately via
  `POST /tasks/{tid}/attachments` (client-side 25 MB / 8-file caps) and shows a draft chip
  (`composer-attachment`, thumbnail `composer-attachment-image`, uploading spinner, remove →
  `DELETE /api/tasks/{tid}/attachments/{aid}`). Send is disabled while uploading or when a
  draft has an error; sending passes `attachment_ids` to `sendMessage` and clears the drafts
  on success. Draft object URLs are revoked on send/remove/task switch/unmount.
- `@` mentions: regex-based detection of the token before the caret
  (`(?:^|\s)@([^\s@#]*(?:#[\w$]*)?)`); file mode loads the file index once
  (`GET /tasks/{tid}/file-index`), filters fuzzily client-side; symbol mode (`@path#query`)
  loads `GET /tasks/{tid}/symbols?file=&q=` (debounced) and lists symbols; ↑/↓/Enter/Tab
  accept, Esc closes; accepting inserts `@path` (or `@path#symbol`) without a trailing space
  when the caret is at the end so the user can type `#` directly; rows use `onMouseDown` +
  `preventDefault` so the textarea keeps focus.

## 4. TaskView and the tabs

`TaskView.tsx` (itself lazy-loaded by `App.tsx` with a `Suspense` boundary):

- Header: a single compact row — editable title (`data-testid="task-title"`) on the left;
  right-hand controls: **Skills** dropdown (`skills-pill` → portal `skills-menu` of
  `skill-option` rows with checkboxes + enable-all/none; saves `skills_enabled` via
  `patchTask`), **Workflow** on/off toggle (`workflow-toggle`, `data-enabled` 0/1,
  `workflow-toggle-state`; tasks only, off by default; saves `workflow_enabled` via
  `patchTask`), task state pill (`task-state-pill` → Active/Done/Abandoned), PR dialog
  button (`pr-button`, `pr-count`, tasks only), approval pill (`approval-pill`, non-quick;
  rounded 999 px like the state/PR pills), and for tasks the icon buttons *Compact*
  (`compact-context`) and *Learn now* (`learn-now`). The workdir path / `+N` folders chip,
  agent name chip (`task-agent-chip`) and *Reload context* icon (`reload-context`) were
  removed from the header (the agent name stays on sidebar task rows; prompt epochs rebuild
  via model switch / workflow / skills toggles or API). Model picker
  (`ModelPicker` → `POST /tasks/{tid}/model`) and
  **effort picker** (`EffortPicker`, `effort-picker` → `PATCH /tasks/{tid}`
  `reasoning_effort`; shows `effort: default|Off|Low|High|Max`) live in the composer footer.
  The PR dialog (`pr-dialog`) lists saved links (`pr-item`), adds one with
  `pr-root` / `pr-url` / `pr-submit` (title inferred from the URL, e.g. `#42`; no label field)
  and removes with `pr-remove`.
- Tab bar (`tab-chat`, `tab-notes`, `tab-files`, `tab-changes`, `tab-review`, `tab-workflow`,
  and `tab-debug` while `settings.debug.enabled`): regular tasks get Chat + Notes/Files/Changes/
  Review/Workflow (+ Debug while capture is on); **quick chats have no tab bar** normally
  and show **Chat + Debug** while capture is enabled. The Notes tab (`notes-badge` when notes
  exist) renders the lazy `NotesTab` list. Tab buttons call
  `preloadTab` on pointer-enter/focus. `effTab` (derived): quick chats force `chat`
  unless the debug tab is selected and capture is on; regular tasks fall back to `chat` when
  the debug tab is open while capture is off. Runtime status badges: number of changed files
  on Changes, `done/total` steps on Workflow (`workflow-badge`), pending approvals indicator.
- Quick chats therefore use the simple chat layout: title + Skills dropdown + state pill in
  the header (no Workflow toggle), chat
  transcript and composer (with model/effort pickers), with the quick-chat empty-state copy
  and no Files/Changes/Review/Workflow tabs, no `@` mentions, no PR/reload/compact/learn
  buttons, and no terminal panel.
- Layout: `.tv__workspace` is a flex column below the header holding `.tv__content` (tab bar
  + `.tv__body`, flex:1) and, for regular tasks only, `<TerminalPane task={task} />` at the
  bottom full width. Collapsed, the terminal is a thin bottom `.terminal-rail` bar
  (`terminal-rail` / `terminal-open`, with tab count); expanded, it is a full-width bottom
  pane (`terminal-pane`, default 260 px, min 140 px, max 75vh, drag `terminal-resize` to
  change height) with a tab strip (`terminal-tab`, `terminal-tab-close`, `terminal-new-tab`),
  active cwd/shell meta, Clear / Restart / Collapse actions (`terminal-clear`,
  `terminal-restart`, `terminal-collapse`), and one mounted `terminal-session` per tab
  (inactive sessions are `display:none`, keeping their xterm + WebSocket alive; the active
  host is `terminal-host`, `.xterm-rows`). Keystrokes are sent raw as `{type:"input", data}`
  (Tab completion, Ctrl+C, arrows and colours are handled by the shell/readline), and
  FitAddon/ResizeObserver send `{type:"resize", cols, rows}` when active. Sessions are created
  per tab on first open; closing a tab closes its shell, closing the last tab collapses the
  panel; `localStorage 'salfa.terminal.open'` and `'salfa.terminal.height'` remember the
  expanded preference and height. Hidden ≤ 860px (phones).
- Global keydown handler (regular tasks only): Ctrl/Cmd+Shift+F → `setFilesIntent({kind:'search'})` + switch to
  Files; Ctrl/Cmd+Shift+P → QuickOpen; Ctrl/Cmd+F (when not inside `.cm-editor`) →
  `filesIntent.find` if a file is open. `QuickOpen` rendered at top level of the view;
  `NewTaskDialog` etc. live in `App`.
- Renders the active tab component: `ChatTab`, `FilesTab` (props: task, `intent`),
  `ChangesTab`, `ReviewTab`, `WorkflowTab`, `DebugTab` — all read from the store
  (`useStore`) and call `api.*` directly for actions.

### FilesTab / CodeView

- **Active file vs tree root.** `detail.filePath` + `detail.fileRoot` identify the active
  tab; local `root` state is the folder the tree currently shows. `pointTreeAt(r)` resets and
  reloads the tree for a root; activating a tab from another root points the tree there.
  `switchRoot` only changes the tree (tabs stay open). `GET /files` uses the backend's cached
  changed-path set so switching roots/folders does not re-diff the workspace; the manual
  refresh button forces `fetchChanges(id, true)`. An effect watches `detail.fileRoot` so
  opening a file from another root (quick open, Changes tab) switches the tree with it.
- **Tabs.** `detail.openFiles: [{root, path, mode}]` is the tab strip (`files__tabs`,
  `file-tab[data-path][data-root][data-active]`, `file-tab-close`, middle-click closes,
  `file-tab-dirty` dot). `openTab(r, p, mode, extra?)` appends (existing tabs keep their mode)
  or re-activates; `activateTab`; `closeTab` removes the tab + its draft and activates the
  right/left neighbour (or clears `filePath`); `setActiveMode` updates `detail.fileMode` and
  the tab's `mode`. A reconcile effect adds any externally-set active file (quick open,
  Changes tab, `pickQuickOpenFile`) to `openFiles`. Search results (`openFileAt`) keep the
  search panel open; tree clicks switch the panel back to the tree.
- **File context menu.** Right-clicking a `tree-file` row opens `file-context-menu` (portal
  positioned at the cursor, clamped to the viewport, dismissed on outside mousedown, Escape,
  scroll or resize): **Rename…** (`file-menu-rename` → modal with `rename-file-input` /
  `rename-file-confirm`, updates open tab paths, draft/diskChanged keys and the active
  `filePath`, reloads the parent folder), **Duplicate** (`file-menu-duplicate` → unique
  sibling copy, reloads parent), **Copy path** (`file-menu-copy-path` absolute path via
  `lib/clipboard.ts` with fallback), **Copy contents** (`file-menu-copy-contents` text from
  `GET /file`; binary files show an info toast), **Delete** (`file-menu-delete` → confirmation
  modal with `confirm-delete-file` → `DELETE /file`, closes its tab, reloads the parent).
  Every action refreshes changes via `fetchChanges(id, true)` and toasts the outcome.
- **Image preview.** Binary files whose `file.mime` starts with `image/` (or whose extension
  is PNG/JPEG/GIF/WebP/BMP/AVIF/SVG/ICO) render in `files__image` (`file-image-preview`)
  instead of the *Binary file* placeholder: an effect fetches `GET /tasks/{tid}/file-raw`
  via `api.fileBlob` (authenticated fetch, same root), creates an object URL and shows
  `<img data-testid="file-image">`; the URL is revoked when the file/root/task changes or the
  tab unmounts, and clicking the image opens it in a new tab.
- **Drafts per tab.** `drafts: Record<"root\0path", string>` (local state) holds unsaved
  buffers; `CodeView` `onChange` stores/clears them, the active tab's draft is what Save
  sends (`PUT /file`, then the draft/dirty flags clear), `reloadFromDisk` drops the active
  draft, `refreshAll` drops all. `diskChanged` is a per-key map set when a reload finds a
  draft that differs from the new disk content (`disk-changed` banner). Drafts are lost on
  unmount (page reload) — tabs in `detail.openFiles` survive Chat ↔ Files switches.
- **Reveal in tree.** On active-file changes an effect expands every ancestor folder (and
  loads missing directories), then scrolls the matching `tree-file[data-path]` row into view
  (`scrollIntoView({block:'center'})`, once per active key). `TreeRow` receives `activePath`
  (recursively) and marks the row `is-active` / `data-active`; no row is active while the
  tree is pointed at another root.
- Root selector (`root-select`) when `task.extra_dirs.length > 0`: value = root name or
  `'primary'`; `openFileAt(path)` understands `other-root/rel` paths and splits them.
- Lazy tree: `GET /files?path=&root=` per expanded directory; changed files carry a dot
  (`changed_paths_cached` — stale flags returned immediately, refreshing in a background
  thread so opening a folder never waits for a full git diff); the tree stays mounted beside
  the editor at every width. A module-level session cache (`TREE_CACHE` per task+root with
  root entries / loaded children / expanded map, `FILE_CACHE` per task+root+path, bounded and
  invalidated on Refresh / reload-from-disk) seeds `useState` on remount so switching
  Chat ↔ Files paints immediately while `loadDir` / `api.file` revalidate in the background;
  `fetchChanges` deduplicates concurrent in-flight requests per task in the store.
- Editor: `CodeView` (CodeMirror 6) controlled `value` + `onChange`; Save (`Ctrl+S` via
  CodeMirror keymap or button or the Save button) → `PUT /file`. Markdown files start in
  `preview` mode when not changed, toggle to `code` to edit.
- Language grammars are **loaded on demand**: `lib/langs.ts` maps extension/file name to a
  loader key and `loadLanguageFor(path)` dynamically imports only the matching
  `@codemirror/lang-*` / `@codemirror/legacy-modes` chunk (cached per key).
  `CodeView` starts with an empty `Compartment` language slot and reconfigures it via
  `language.reconfigure(ext)` when the chunk resolves (cancelled if the editor unmounts or
  the path changes). This keeps the FilesTab chunk at CodeMirror core (~363 KB vs ~937 KB
  when all languages were bundled).
- Search panel (`Ctrl+Shift+F`): input + toggles (Aa, ab, .*), debounced
  `GET /tasks/{tid}/search`, results grouped by file (`search-file[data-path]`) with clickable
  matches (`search-match[data-line]`) → `openFileAt(path, line)` sets `gotoLine` on
  `CodeView` (handled through a ref + effect after the file loads).
- `FileIndex` for quick open (`QuickOpen.tsx`): `GET /tasks/{tid}/file-index`, fuzzy scoring
  in `rankFiles`; opening calls `openFileAt`.
- `FilesIntent` (`{kind:'search'|'find'|'open', nonce}`) drives cross-tab focus (from
  TaskView shortcuts): the effect waits for the editor mount (`fileLoading` false) before
  focusing the search input or jumping to a line.

### ChangesTab

Reads `detail.changes` (fetched with detail, refreshed on `files.changed`):
file rows (status badge, ± counts, `Accept all` / `Reject all`), expandable `DiffView` per
file, per-hunk Accept/Reject buttons calling `POST /changes/hunk`
(`{path, hash, action}`) then refreshing changes. While the task baseline is still building
(`changes.baseline_pending`) it shows a *Preparing change tracking…* empty state instead of
“No pending changes”; the `files.changed` event triggered when the background baseline
finishes fills it in automatically. The Refresh button calls `fetchChanges(id, true)`
(`?refresh=1`, bypassing the backend cache).

### ReviewTab

Local state only: `path` (default task workdir), `data` (`GET /review/status?path=`), sections
(working copy files + diff, branch compare `base`/`compare` selects → `/review/diff?mode=branch&base=&head=`,
stashes → diff, commits → files + diff), a "Run" button and auto-run on mount. The folder
dropdown (`repo-picker` → `repo-menu`) lists **only the folders loaded into the task**
(`[task.workdir, ...task.extra_dirs]`, labelled “Task folders”; `repo-option` carries
`data-path`), never recent locations and no arbitrary folder browser. Status and diff
results are served from the backend's short-lived ReviewService cache on repeated tab opens;
the explicit **Refresh** button requests both with `refresh=1` (fresh git probes, parallelized
on the backend).

### WorkflowTab

See [08 §4](08-workflows-engine.md#4-gui-rendering-workflowtabtsx). Reads-only from
`task.workflow` (no API calls); the live plan comes from `task.updated` / `workflow.updated`.
Empty state when `task.workflow` is null: if the task's Workflow toggle is off it shows the
“Workflow planning is off for this task” copy with `wf-ask-plan` disabled; when on it shows
the waiting copy + enabled `wf-ask-plan` button; otherwise three sub-tabs (`wf-tabs`:
`wf-tab-plan` default **Execution plan** with goal/progress/diagram, `wf-tab-compare`
**Planned vs executed** with `PlanBreakdown`, `wf-tab-timeline` **Timeline** with history and
count badge). Only the selected sub-tab's content is in the DOM (`data-testid="wf-tab-panel"`
with `data-tab`); switching task tabs remounts WorkflowTab and returns to the plan tab. The
old canvas/stage editor, its CSS and the `workflowsVersion` store counter were removed.

### BranchSwitcher, task state pill, PR dialog, StatsSection

- **BranchSwitcher** (`components/BranchSwitcher.tsx`): status-bar `branches` segment for
  regular tasks; portal popover listing `details[task.id].branches` roots (`branch-row`,
  `data-root`, `data-branch`, dirty count, repo/branch GitHub links, refresh button); store
  `refreshBranches(taskId, force)` fetches `GET /api/tasks/{id}/branches` on open and after
  `task.updated`/file events.
- **Task state pill** (`TaskView.tsx` `task-state-pill`, options `task-state-option-*`) calls
  `patchTask(id, {lifecycle})`; **Sidebar.tsx** renders `TaskGlyph` (icon only — no text tag)
  and `data-lifecycle` / `task-life-*` classes (done = green check, abandoned = red X/strike,
  running/waiting/error status dots), the relative time and a PR count badge
  (`task-pr-count`); the meta line no longer shows the agent, model or status text.
- **PR dialog** (`TaskView.tsx` `pr-dialog`): lists `task.prs` (`pr-item`, `pr-link`,
  `pr-remove`), form `pr-root` / `pr-url` / `pr-submit` / `pr-error` calling
  `addPr({root, url})` / `removePr` — no label field, the title is inferred from the URL
  (`/pull/42` → `#42`); header button `pr-button` with `pr-count`.
- **StatsSection** (`pages/settings/StatsSection.tsx`): Settings → Statistics page
  (`settings-nav-stats`), fetches `GET /api/stats?days=…`; KPI cards (`stat-total-tokens`,
  `stat-cache-hit`, `stat-cost`, …), stacked daily bar chart (`stats-chart`), period buttons
  (`stats-period-7|30|90|365|0`), model/purpose tables, task/learning summary (`stats-tasks`),
  clickable top tasks (`stats-top-task`).

## 5. Pages

- **ToolsPage / McpPage / AgentsPage / SkillsPage / MemoryPage** follow the same pattern:
  fetch list on mount + when their version counter changes; modals for editing; save →
  `api.*` → toast → refresh; `data-testid` hooks for e2e.
- **SettingsPage**: sidebar nav + sections (all write via `PATCH /api/settings` with a partial
  object and then `refreshSettings()`); large sections are components inside the same file
  (`General`, `Models & auxiliary`, `Agent & compaction` — with the **Web access** (`WebSection`)
  and **Debug** (`DebugSection`: `debug-enabled`, `debug-max-entries`, `debug-max-chars`,
  `save-debug-settings`) cards — `Approvals`, `Context & learning`,
  `Appearance` (now opening with the **Chat transcript** card: `chat-detail-*` segmented +
  `chat-detail-current`), `Backend`, `Update`, `About`); there is no Chats section;
  **Backend** shows only the Servers card (Add backend button → modal `server-add-*` with
  Escape/backdrop close and no draft retention; Modify button `server-edit` reuses the same
  modal prefilled and `store.updateServer` reconnects when it is the default); the bind-address
  and "This connection" cards were removed. **Models & auxiliary** has only the routing card.
  **About** shows the version title plus the four `kv` facts (no description, no
  "What makes it fast" card). **Update** applies directly (no confirmation modal) and shows
  current version + last check, `update-check` / `update-apply`, and `update-progress`
  (`data-phase`: downloading/verifying/installing/applying/restarting/done/error) with `update-state`;
  `settings/StatsSection.tsx` renders the Statistics section; providers live in
  `settings/ProvidersSettings.tsx` (cards, modal editor, preset grid → prefill including
  preset `extra_headers` / `extra_body`, **Test**, **Discover models** with a filterable
  picker, **Select all** (`discover-select-all`) / **Deselect all** (`discover-deselect-all`)
  buttons for the discovered list, and merge into the draft's `models` including each model's
  `api` route (shown as a `responses` / `messages` badge when non-chat), Copilot connect
  panel with device-code display, copy button, polling, status and disconnect). **Connect GitHub account** works on a
  new unsaved Copilot draft: `CopilotAuth` auto-saves the provider (`onEnsureSaved`), keeps
  polling across the draft becoming saved, updates its panel directly from a successful poll,
  then the parent auto-discovers the full model catalog and imports all models in one step
  (closing the editor); the device flow survives transient poll errors and no remount/key
  cycle interrupts it.
- **MemoryPage**: segmented `MEMORY.md`/`USER.md`, textarea editor with live `used / limit`
  meter (draft state; Save → `PUT /memory/{target}`), entries count, history list with
  Restore, and the Learnings inbox (filter all/pending/applied/dismissed/failed/undone,
  accept/dismiss/undo, kind badges).

## 6. Styling & theming

- `tokens.css` defines the palette on `:root` (dark) and `[data-theme="light"]` (plus accent
  variants via `data-accent`), radii, shadows, font stacks (system UI + monospace), the
  `--hl-*` syntax colours used by both highlight.js output and CodeMirror theme overrides.
- `lib/settings.ts` applies `settings.ui.{theme, accent, density}` to `<html>` attributes and
  a `density` class; components use CSS variables only (no inline colours except stage
  colours, accents and diff line tints).
- Phone/tablet layout lives at the end of `features.css`: `@media (max-width: 860px)` — single
  column shell, `.sidebar` / `.sidebar-backdrop` hidden (`display: none`), `.mobilebar` shown
  as a top bar with a ← back button (`mobile-home` → `openHome()`) and the view title (hidden on
  home, which has its own header), tab bar horizontal scroll, grids collapse to rows, 16 px
  inputs, modals `width: calc(100vw - 20px)`. `.home*` styles build the phone home screen
  (`home-list`, `home-new-task`, `home-quick-chat`, `home-search`, `home-row[data-kind]`,
  `home-quick-section`, `home-task-section`, `home-pages`, `pages-sheet`, `home-page-<page>`); at ≥ 861 px `.home` is `display: none`.
- Sidebar / prompt / file / terminal test ids: `new-menu`, `new-menu-popover`, `new-task`,
  `new-quick-chat`, `copy-user-message`, `skills-pill`, `skills-menu`, `skill-option`,
  `workflow-toggle`, `workflow-toggle-state`, `turn-duration`, `turn-tokens`, `turn-tools`,
  `server-switcher-statusbar`, `app-version`, `repo-picker`, `repo-menu`, `repo-option`,
  `debug-json`, `dbg-tok-key`, `statusbar-side`, `statusbar-main`, `file-context-menu`, `file-menu-rename`,
  `file-menu-duplicate`, `file-menu-copy-path`, `file-menu-copy-contents`, `file-menu-delete`,
  `rename-file-input`, `rename-file-confirm`, `confirm-delete-file`, `terminal-rail`,
  `terminal-open`, `terminal-pane`, `terminal-resize`, `terminal-tab`, `terminal-tab-name`,
  `terminal-tab-rename-input`, `terminal-tab-menu`, `terminal-tab-menu-rename`,
  `terminal-tab-menu-close`, `terminal-tab-close`,
  `terminal-new-tab`, `terminal-session`, `terminal-host`, `terminal-clear`,
  `terminal-restart`, `terminal-collapse`, `model-provider-toggle`,
  `model-provider-models`, `discover-select-all`, `discover-deselect-all`, `desktop-titlebar`,
  `composer-mic`, `stt-enabled`, `stt-status`, `stt-install`,
  `window-minimize`, `window-maximize`, `window-close`.
- Attachment test ids: `composer-attach`,
  `composer-attach-menu`, `composer-insert-image`, `composer-insert-file`,
  `composer-file-input`, `composer-attachments`, `composer-attachment`, `composer-attachment-image`,
  `composer-attachment-remove`, `composer-uploading`, `msg-attachment-image`, `msg-attachment-file`,
  `generated-image`, `tool-generated-image`, `step-generated-image`.
- All interactive elements used by tests carry `data-testid` (see
  [13 §2](13-development.md#2-testing)).

## 7. Conventions for frontend changes

- New API call → add a typed function in `lib/api.ts` and types in `lib/types.ts`; never call
  `fetch` from components.
- New state that other views need → the zustand store; local-only UI state (filters, drafts,
  modal flags) stays in the component.
- New server event → add a `case` to `handleEvent` and (if lists change) bump a version
  counter so pages reload; keep the reducer pure.
- Anything rendered in chat must be robust against partial content (streaming markdown blocks
  are the model to follow).
- Use `components/ui.tsx` primitives and existing CSS classes; add new styles to the matching
  stylesheet, variables to `tokens.css` — no ad-hoc hex colours.
- Component file names PascalCase, hooks `useX.ts`, helpers in `lib/`.

- **Documentation pages** — simple `PageHeader` + cards, no routing library (App state selects pages). Settings is split into sectioned sub-navigation; the Update section lives in `pages/settings/UpdateSection.tsx`, is intentionally minimal (current version, last check, Check for updates, Update + one progress bar) and uses the Electron updater IPC in desktop mode / `/api/update/apply` in git mode.
- **Desktop shell (`desktop/`)** — the same SPA loads inside an Electron `BrowserWindow`: `desktop/main.js` spawns the bundled `salfa` binary on a free `127.0.0.1` port, waits for `/api/health`, and opens `http://127.0.0.1:<port>/`. **Frameless chrome on every platform:** `frame: false` (macOS included — no `hiddenInset` traffic lights), and the web UI's `DesktopTitleBar` draws the title strip plus its own minimize / maximize / close buttons. `desktop/preload.js` (sandboxed, contextIsolation) exposes `window.salfaDesktop` (`isDesktop`, `platform`, `minimize`, `toggleMaximize`, `close`, `isMaximized`, `onMaximizedChange`, `installUpdate`, `onUpdateProgress`) over IPC channels `window:minimize`, `window:toggle-maximize`, `window:close`, `window:is-maximized`, `window:maximized-changed`, `update:install`, `update:progress`; `desktop/package.json` `build.files` ships `main.js`, `preload.js`, `updater.js` and `package.json`. Windows/Linux get `Menu.setApplicationMenu(null)` so no native menu bar can appear; macOS hides the traffic lights with `setWindowButtonVisibility(false)`. `App` wraps the shell in `.shellwrap` with `<DesktopTitleBar />` (renders nothing in a browser — zero impact on the web UI). The server injects the local token into `index.html` (`window.__SALFA_TOKEN__`), so no login screen appears. Navigation and `window.open` are guarded by exact URL-origin comparison (`will-navigate`, `will-redirect`, `setWindowOpenHandler`); only `http:`/`https:`/`mailto:` targets reach `shell.openExternal`, `webviewTag`/insecure content are off, non-clipboard permissions are denied, every window IPC handler rejects senders whose URL is not the bundled app origin (`senderWindow`), the macOS `toggleDevTools` menu item exists only in dev builds (`!app.isPackaged`), and `server.log` stream errors are swallowed so a full disk cannot crash the shell. Logs (`<userData>/logs/server.log`) are `0600` in a `0700` folder and the backend hides the token banner when `SALFA_DESKTOP=1`. Quitting kills the backend process tree. **Whole-app updates:** Settings → Update uses `installUpdate` / `onUpdateProgress` and `desktop/updater.js` to download the single installer for the platform, verify `SHA256SUMS.txt`, close Salfa, install and relaunch — the shell and backend update together.

### Changes tab (`tabs/ChangesTab.tsx`)

The Changes tab mirrors the Files tab's split layout: a scrollable list of changed files on the
left (`changes-file` rows: status letter, path, `+/-` counts, pending-hunk badge) and a review
pane on the right for the selected file (`changes-file-view`).

- The backend's change payload carries the **full current file text** for every non-binary
  file (`content`, `content_truncated`, `content_error`; deleted files have `content: ""` and
  their removed lines live in the hunks). `ChangeTracker.changes(..., include_content=True)` is
  opt-in — the GET `/changes` route and hunk/file action responses request it; lightweight
  callers (`emit_files_changed`, `changed_paths`, runtime turn summaries) skip reading files.
- `components/DiffView.tsx::FileWithHunks` renders the whole file: plain `ContextRow`s outside
  the hunks and a `HunkBlock` (sticky header with Accept/Reject hunk) embedded at each hunk's
  `new_start`, so already-accepted hunks naturally appear as ordinary lines and rejected hunks
  disappear while the file text refreshes from the server response.
- When a server omits `content` (older remote backends), `ChangesTab` fetches the current file
  text through `GET /api/tasks/{tid}/file` on selection (and again when the hunk list changes
  after an action) and merges it into the rendered file; deleted files use `content: ""`.
- Per-file *Accept file* / *Reject file* buttons sit in the selected file's header; *Accept all
  files* and Refresh stay in the top bar. Clicking a file in a chat changes card
  (`detail.focusChange`) selects it and scrolls/flashes its first hunk. The selection stays
  valid when files drop out of the list (moves to the first remaining file, or the empty state).

### Server profiles & multi-server (`lib/servers.ts`, `lib/api.ts`, `lib/store.ts`)

- `lib/api.ts` builds clients with `buildApi(getTarget)`: `api` is bound to the module's
  `activeTarget` (set by `configureApi(token, baseUrl)`), while `apiFor({baseUrl, token})`
  returns a client for any server — used for connection pings, dialog data, remote task
  creation and quick-chat fallback. `ws.ts` keeps reading `getApiBase()` / `getToken()` of the
  active target.
- Profiles (`ServerProfile { id, name, baseUrl, token, isLocal, status, version, error }`) are
  persisted twice: in localStorage (`salfa.servers.v1`, `{activeId, profiles}`) and on the
  local backend via `GET/PUT /api/client-servers` → `<home>/servers.json` (`0600`, remote
  profiles only; schema/URL/id validation in `client_servers.py`). The server copy is
  authoritative across origins: the desktop shell picks a new local port on every launch (and
  after updates), which changes the browser origin and wipes localStorage, so `boot()` fetches
  the registry from the local backend first, merges any localStorage-only profiles (migration)
  and restores `active_id`. Every server mutation calls `persistServers` → localStorage +
  best-effort PUT. The local profile has `id: "local"`, `baseUrl: ""` (this page's origin) and
  is always present. Pre-multi-server installs migrate their single remote (`salfa.baseUrl` +
  `salfa.token`) into a profile on first boot; the local token is refreshed from
  `window.__SALFA_TOKEN__` when the page is served by the local backend. The legacy
  `salfa.token` / `salfa.baseUrl` keys mirror the active profile.
- Store actions: `addServer` (verifies with `apiFor(...).verify()` then stores it online
  without changing the default), `removeServer` (remote only; falls back to local when it was
  active), `switchServer` (verifies, closes the WS, resets tasks/details/meta/settings/agents,
  clears the saved active task, `configureApi`, `loadEverything`), `refreshServerStatuses`
  (parallel `verify()` for non-active profiles; the active one is online by definition),
  `createTaskOnServer` (creates through `apiFor(profile)` when the target isn't active, then
  switches and opens the task) and `createQuickChat` (always the local profile: creates the
  quick chat through `apiFor(local)` while a remote server is active, then switches back and
  opens it).
- UI: `components/ServerSwitcher.tsx` renders the `Live · <name>` chip inside the status-bar
  left generic cell (`.statusbar__side`, aligned under the sidebar, `server-switcher-statusbar`;
  the status bar spans the full width along the bottom and the sidebar ends at it; the right
  cell `.statusbar__main` holds the task-specific segments and the version `vX.Y.Z` last); the
  old sidebar chip and the removable `backend` status-bar segment are gone
  (`drop-statusbar-backend` migrates old configs);
  its portal-rendered popover opens upward and lists every server with status dot, URL/version, active check,
  click-to-switch and *Manage servers…*. Settings → Backend lists the servers (status,
  *local*/*default* badges, *Use as default*, *Remove*), *Check connections* and the
  *Add & connect* form. `NewTaskDialog` has a Server `<select>`: for the active server it
  reuses store settings/agents, otherwise it fetches `getSettings()`, `agents()` and
  `recentDirs()` through `apiFor(profile)` (clearing folders when the server changes), passes
  the target to `DirBrowser` (new `target` prop) so *Browse…* lists that machine's filesystem,
  and creates through `createTaskOnServer`. The store also holds `updateStatus`: `loadEverything`
  reads the cached status (`GET /api/update/status?fetch=false`), the sidebar brand shows an
  update badge when `can_update`, a WebSocket `update.status` event (from the daily background
  check) updates it and shows a one-time toast, and `UpdateSection` always requests a fresh
  `fetch=true` check when opened (after painting the cached result) so a stale "up to date"
  can never hide a new release.

Next: [Persistence →](11-persistence.md)
