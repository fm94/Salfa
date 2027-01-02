# 12. Troubleshooting

First stop: `salfa doctor` (or `backend/.venv/bin/salfa doctor`, Windows
`backend\.venv\Scripts\salfa.exe doctor`) — it checks the home directory, Python version,
database, config, frontend build, token and reports readable answers.

## Installation

- **“Python 3.11 or newer is required”** — install Python 3.11+ (python.org or your package
  manager) and re-run the installer; on Windows tick *Add python.exe to PATH*.
- **“npm was not found — the web UI was not built”** — the backend works but there is no GUI
  until you install Node.js 20+ and run `cd frontend && npm install && npm run build`, then
  restart Salfa. `salfa doctor` reports whether `frontend/dist/index.html` exists.
- **`backend/.venv is missing`** when running `./scripts/run.sh` — run `./scripts/install.sh`
  (or `install.ps1`) first.
- **`salfa: command not found`** — use the full path (`backend/.venv/bin/salfa` /
  `backend\.venv\Scripts\salfa.exe`) or add `~/.local/bin` to PATH (Linux/macOS installer
  symlinks it).
- **Editable install errors on pip** — upgrade pip inside the venv
  (`backend/.venv/bin/python -m pip install -U pip`) and re-run
  `pip install -e backend`.
- **macOS says “Apple could not verify this is free of malware” / “cannot be opened”** — the
  builds are ad-hoc signed but not Apple-notarized (notarization needs a paid Apple Developer
  ID certificate), so Gatekeeper asks for confirmation on files downloaded through a browser.
  For the desktop app: drag `Salfa.app` to Applications, run
  `xattr -dr com.apple.quarantine /Applications/Salfa.app`, then open it (or approve it under
  System Settings → Privacy & Security → *Open Anyway*). On Windows, SmartScreen’s *“Windows
  protected your PC”* → **More info → Run anyway**. On Linux, if you see `GLIBC_2.xx not
  found`, your distro is older than Ubuntu 22.04 / Debian 12 — build from source instead.
- **Desktop app won’t open / shows the wrong app name** — Windows SmartScreen → *More info →
  Run anyway*; macOS: clear quarantine once as above (`xattr -dr com.apple.quarantine
  /Applications/Salfa.app`) or approve under System Settings → Privacy & Security. Logs live in
  `<userData>/logs/server.log` (`%APPDATA%\Salfa\logs`, `~/Library/Application Support/Salfa/logs`,
  `~/.config/Salfa/logs`); File → *Open logs folder* in the app menu opens it. If the window
  stays blank, start `salfa serve` in a terminal to see the backend error. Closing the window
  quits the app (macOS: ⌘Q) and stops its backend; a second launch focuses the existing window.
- **Update says “No such git remote” / “not a git checkout”** — git self-update needs a checkout
  with a configured remote (`git remote add origin <url>`); local-only checkouts have nothing
  to pull. The desktop app updates itself from the single GitHub Release installer for its
  platform.
- **Settings → Update can’t reach GitHub Releases** — check that the machine can reach
  `api.github.com` and `github.com` (proxy/VPN); the page shows the exact HTTP error. The
  repository can be changed in `config.yaml` (`update.repository`) for forks. An AppImage in
  a folder you cannot write to cannot replace itself — move it somewhere writable and retry.
- **Update fails with “checksum verification failed”** — the download was truncated or a
  proxy altered it, or the release is missing `SHA256SUMS.txt`; Salfa refuses to install an
  unverified update. Check `SHA256SUMS.txt` on the Releases page (`sha256sum -c`). Desktop
  update logs go to `<userData>/logs/update.log`.
- **Windows terminal shows a blinking cursor and no prompt** — fixed by using ConPTY
  (`pywinpty`, bundled in the desktop app). If you run from source, make sure the Windows
  dependency is installed (`pip install -e backend` pulls `pywinpty` on Windows); restart the
  backend after updating.

## Starting and connecting

- **Port already in use** — another Salfa (or another program) holds 8788. Stop it or start
  with `salfa serve --port 8790`; update anything that pointed at 8788.
- **“can't reach this page” from another device** — start with `--host 0.0.0.0`, allow the
  port in the firewall, and use the computer's LAN address (not `127.0.0.1`). VPN/tailscale
  addresses work the same way.
- **Sign-in screen rejects the token / 401 everywhere** — the token is in `~/.salfa/token`
  (printed in the server banner). Copy it exactly. If you changed ports/hosts, the browser
  may have cached an old token: clear site data or open `http://host:port/#token=<token>`.
  Delete `~/.salfa/token` and restart Salfa to rotate the token (all clients must sign in
  again).
- **Blank page after an update** — the UI build may be stale or failed; run
  `cd frontend && npm run build`, check `salfa doctor`, hard-refresh the browser
  (`Ctrl+Shift+R`).
- **GUI shows “Reconnecting…”** — the backend stopped or restarted; check the terminal
  running `salfa serve` and the logs in `<home>/logs/`. When it is back the page reconnects
  and resyncs by itself. The status-bar server chip shows **Live** while the WebSocket is open and
  **Connected** when the REST API answers but live updates are still connecting; a stale
  WebSocket close from a previous server no longer overwrites the new connection's state, so
  switching to a remote backend stops leaving the chip on *Reconnecting…*. If it still says
  *Reconnecting…*, the backend is unreachable over REST — check the URL/token and firewall.
  (Loopback GUI origins are accepted by a remote backend's WebSocket handshake.)
- **Update not detected / settings or remote servers missing after an update** — opening
  Settings → Update always performs a fresh check, and the app checks once a day in the
  background. Remote server profiles live in `~/.salfa/servers.json` on the local backend
  (`0600`) so a restart on a new local port no longer loses them; other settings live in
  `~/.salfa/config.yaml` and tasks/memory in `~/.salfa/state.db`. The desktop app update
  downloads one installer, verifies it and then closes and reopens automatically (there is
  no step log or confirmation window). If the desktop window still shows an OS title bar or
  frame, the installed Electron shell is older than this fix: install the current desktop
  package once — later updates replace the whole app.
- **Startup memory looks high (around 200 MB)** — that is the normal Electron footprint
  (main process + renderer + GPU/utility processes) plus the Python backend; the backend
  loads providers, web access and pricing lazily so an idle server stays around 55–65 MB.
  Browser tabs add much more; prefer the desktop window or close unused tasks if memory is
  tight.

## Providers and models

- **`SSL: CERTIFICATE_VERIFY_FAILED … unable to get local issuer certificate`
  (`_ssl.c:1006`) on a work PC / behind a corporate proxy** — Salfa trusts the **operating
  system certificate store** (Windows *Trusted Root Certification Authorities*, macOS
  Keychain, Linux system store) for every outbound HTTPS request — provider calls (Command
  Code, OpenAI-compatible, Anthropic, Copilot), model discovery, update checks/downloads, web
  extraction and pricing refresh. A corporate root CA installed by IT therefore works without
  extra configuration. If it still fails, install the proxy's root CA in the OS store, or
  export it as a `.pem` file and point Salfa at it before starting the app/server:
  `SALFA_CA_BUNDLE=C:\certs\corp-root.pem` (PowerShell:
  `$env:SALFA_CA_BUNDLE = 'C:\certs\corp-root.pem'`; or add it permanently under *System
  Properties → Environment Variables*). `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` work too.
  **Last resort:** `SALFA_INSECURE_TLS=1` disables certificate verification (it also exposes
  your API keys to the proxy — prefer trusting the CA). Restart Salfa after changing these
  variables. TLS failures now show a hint with these options in the error message.
- **“No model configured” / empty model list** — set a default model (or give the agent/task a
  provider+model); first add a provider with at least one model. *Discover models* fills the
  list when the endpoint supports `/models`; the model's context window drives the context
  meter and compaction.
- **Authentication failed (401/403)** — wrong or missing API key; re-enter it under Settings →
  Providers (keys are write-only — paste it again). For `${VAR}` references make sure the
  variable is set in the environment of the `salfa serve` process.
- **402 / insufficient balance** — the provider says the key has no credit.
- **404 / model not found** — check the model id (use *Discover models*) and the base URL
  (most OpenAI-compatible gateways need the `/v1` suffix).
- **400 rejected the request** — read the message shown in the task; typical causes: an
  unsupported parameter for that model (clear *Extra body* / *Max tokens param*), or a model
  that doesn't accept `max_tokens` (`max_completion_tokens` instead).
- **429 rate limit / 5xx** — Salfa retries automatically up to 3 times with backoff; if it
  still fails the task turns `error` and shows the provider's text. Press **Resume** or switch
  model.
- **Copilot: sign-in says no subscription / token exchange failed** — the GitHub account needs
  an active Copilot subscription. Otherwise sign out (Disconnect) and connect again; the
  device code must be entered at `github.com/login/device` before it expires.
- **Copilot: some models are missing** — click **Discover models** in the provider editor
  (after a subscription change or for a provider added with an older Salfa). Discovery now
  fetches the full catalog and includes Responses-only models (newer GPT/Astra) and Claude
  models instead of silently dropping them; each discovered model stores the endpoint family
  Salfa will use.
- **First task / Files or Changes tab feels slow on a large folder (especially Windows)** —
  task creation returns immediately and the baseline snapshot builds in the background; the
  Changes tab shows *Preparing change tracking…* for a moment and refreshes automatically.
  Folder listings reuse the cached changed-path set, change scanning skips unchanged files via
  stat metadata, and the Review tab runs its git probes in parallel and caches the result.
  Use **Refresh** (Files/Changes/Review) to force a fresh scan after edits outside Salfa.
- **Discover models finds nothing** — the endpoint doesn't implement `/models`; add the model
  id manually in the provider editor.
- **Wrong thinking behaviour** — set the model's *reasoning mode* correctly (`deepseek`,
  `openai`, `auto`, `none`) and the *reasoning effort* in the task picker/agent/settings.
- **422 `cmd_zdr_no_providers` from CommandCode** — the provider sends `x-cmd-zdr: 1` (zero
  data retention) and the chosen model has no ZDR-capable upstream yet. Pick another model,
  or remove `x-cmd-zdr` from the provider's *Extra headers* to allow non-ZDR upstreams
  (the automatic migration only adds the header once and won't re-add it).
- **CommandCode requests should not be stored** — nothing to do: the CommandCode preset (and
  existing CommandCode providers, migrated once) sends `x-cmd-zdr: 1`, so prompts and
  completions are never stored or used for training; the header is visible in the provider's
  *Extra headers* and in the Debug tab's captured request headers.

## Tasks

- **A task interrupted or stopped with an error** — the chat shows the error card; fix the
  provider/model first, then press **Resume** (retryable rate-limit/5xx/network failures are
  retried automatically up to 3 times before the error appears).
- **Task stuck at “awaiting approval/input” after a restart** — pending approvals/questions
  are cancelled on shutdown; the task is marked interrupted. Press **Resume** (it repairs
  dangling tool calls and continues), or send a new message.
- **“Context too large” / “maximum context length”** — Salfa compacts automatically and
  retries; if the model still refuses, press **Compact** in the header or start a new task,
  or lower *Keep recent tokens / Threshold* in Settings → Agent & compaction.
- **Step limit reached (max steps)** — a turn hit `agent.max_steps` (default 100). It no
  longer shows an error: the agent gets a final wrap-up step without tools and the task ends
  idle with a summary of what is done and what is left. Send “continue” to keep going, split
  the work into smaller requests, raise the limit, or let the agent plan with the
  [Workflow](06-workflows.md) tab to keep it focused.
- **The Workflow tab says planning is off** — workflow planning is off by default. Turn on the
  **Workflow** toggle in the task header to inject the planning instructions and tools; the
  agent then calls `workflow_plan` on the next prompt. The empty tab's **Ask agent to create
  plan** button is disabled while the toggle is off. With the toggle on but no plan yet, the
  agent may not have called `workflow_plan`; click **Ask agent to create plan** to send one
  short turn requesting it.
- **The agent keeps ending right after editing without running tests** — the verify nudge
  (`agent.verify_nudge`, on by default) usually catches this; if the model still skips tests,
  mention the exact test command in your request. Verification detection covers pytest,
  python -m unittest/compileall/py_compile, node --check, npm/pnpm/yarn test|build|lint, cargo,
  go, make, tsc, eslint, ruff, mypy and similar, plus ad-hoc interpreter checks that run or
  import the edited file (`python3 tictactoe.py`, `python3 - <<'EOF' … import tictactoe …`).
- **A new task keeps its message as title (e.g. “Refactor the billing module to u…”)** — that
  is the fallback used when the title model returned no text (no aux model, provider error,
  or a reasoning reply that ran out of tokens twice). Check the `title` capture in the Debug
  tab; the default title budget is 512 tokens (retried with 1 536) with reasoning effort
  `off` — if the model still only thinks, route *title generation* to a non-reasoning model
  in Settings → Models & auxiliary.
- **The agent ignores new memory / skills / AGENTS.md changes in a running task** — snapshots
  enter at prompt-epoch boundaries: start a new task (or rebuild the task's prompt epoch by
  switching its model or toggling Workflow / Skills), or set Memory refresh to `new_epoch`.
- **Cache rate dropped after an action** — anything that changes the system prompt starts a
  fresh prompt epoch and loses the cache prefix: switching model, changing workspace folders,
  changing the agent, toggling Workflow / Skills, compaction with `new_epoch` refresh. Normal
  chatting does not. (The task workflow plan updates live without a new epoch.) Changing the
  **reasoning effort** does not either (it is only a request parameter). Check the status-bar
  cold/hot flag and the Debug tab (see [Debugging](13-debugging.md)).
- **No microphone button in the composer** — dictation is turned off in Settings →
  Dictation (`stt.enabled: false`); turn it on and the mic returns. If the Dictation section
  says it is unavailable, the backend predates dictation — restart Salfa.
- **“Dictation needs HTTPS” / “Microphone capture needs the local app or a secure page”** —
  browsers only expose the microphone on a secure origin: `https://…`,
  `http://localhost` / `http://127.0.0.1`, or the Salfa desktop app. Opening Salfa from a Mac
  or iPhone at `http://<LAN-IP>:8788` or `http://100.x.y.z:8788` (Tailscale IP) is plain HTTP,
  so the browser blocks `getUserMedia` before Salfa can request permission. Fixes without
  installing any certificate:
  1. **Salfa desktop app (Mac/Windows/Linux)** — its window is served on `127.0.0.1` (secure
     context), so the mic works there even while you drive a plain-HTTP remote backend over
     the tailnet/LAN. (Same approach as Hermes Desktop/Mobile: the recording happens in the
     local app, not a remote browser tab.)
  2. **Trusted Tailscale HTTPS address** — Salfa auto-publishes via Tailscale Serve when
     **MagicDNS + HTTPS Certificates** are enabled for the tailnet. Look for the *Trusted:*
     URL in the Salfa banner (`https://<host>.<tailnet>.ts.net/`); if instead the banner/mic
     error shows a one-time `login.tailscale.com/f/serve?node=…` enable link, open it and
     enable HTTPS Certificates once. Salfa configures Serve within seconds (no restart) and
     issues the trusted URL; renewals are automatic. Nothing needs to be trusted or installed
     on the phone or Mac. Then open that URL and sign in with the Salfa token.
  3. **Keyboard microphone fallback** — on a plain-HTTP phone page the iOS/Android keyboard
     microphone dictates into the text field; Salfa's local TinyASR mic remains grey-blocked
     until the page is a secure origin.
  The mic error and tooltip on an insecure page fetch `/api/health` and show the exact trusted
  URL (or enable link) when the backend has one. Allow microphone access in the OS/browser
  once the page is on HTTPS/localhost.
- **“Microphone permission was denied” / no microphone** — allow microphone access for the
  app (macOS: System Settings → Privacy & Security → Microphone; Windows: Settings → Privacy
  & security → Microphone; Linux: system recorder permission for Electron/Chromium) and check
  the input device. Dictation needs `http://127.0.0.1` / `localhost` or HTTPS; plain-HTTP LAN
  addresses cannot use the browser microphone. The desktop app allows only audio capture.
- **Dictation says the speech model download failed** — check that the machine can reach
  `raw.githubusercontent.com` (the model is fetched once from the pinned TinyASR revision and
  verified by SHA-256), or download it via Settings → Dictation → Retry
  download. The files live in `<Salfa home>/stt/tinyasr/` (`en.tzf`, `silero_vad.onnx`);
  delete them to force a clean re-download. You can also install the English model ahead of
  time with the Download button; no API key or external speech provider is ever needed.
- **Dictation inserts nothing or “No speech detected”** — speak a little longer (very short
  clips are rejected), check the right input device is selected, and wait for the worker’s
  spinner to finish. Turning dictation off/on unloads/reloads the local model (~120 MB RAM);
  English is the only language enabled for now.
- **Cache rate stays at 0%** — usually not a bug: providers only cache prompts above a
  minimum size (a few hundred tokens; tiny quick chats and first greetings legitimately
  report 0), and some providers don't report cached tokens at all. Regular tasks with a frozen
  epoch usually hit 90 %+ from the second turn. Quick chats now carry the web tool schemas
  (~600 tokens), so they start hitting the cache once the conversation grows. Check the raw
  numbers in the **Debug** tab (Response → `usage.cached_tokens`); see
  [Debugging](13-debugging.md#why-does-the-cache-rate-show-0). The status bar's **cache
  cold / cache hot** flag tells you about the *last* call specifically: cold = 0 cached tokens
  on that call (first turn, epoch changed, or cache miss), hot = some of the prompt prefix was
  served from cache. A cold first answer followed by hot follow-ups is the expected pattern;
  cold on every turn means the prefix keeps changing (new `prompt_epoch`) or the provider
  isn't reusing the cache for that model/upstream.
- **Branches dropdown shows no branch / "not a git repository"** — branch info is resolved per
  workspace folder with `git` on PATH. Non-git folders are listed as *not git*; detached HEADs
  show `detached @<sha>`. Click the refresh icon in the dropdown after external checkouts. A
  GitHub branch link appears only when the folder has a `github.com` remote.
- **PR list is empty after reload** — PR links are saved on the task the moment you press
  *Add PR link* (`tasks.prs`); check you are looking at the same task and that the URL starts
  with `http://` or `https://`. Quick chats have no PR button (use a task).
- **Statistics show 0 tokens for the period** — usage is recorded per model call; check the
  selected period (try *All time*) and that the provider reports usage. Old calls outside the
  window are excluded by design.
- **A steered message didn't take effect immediately** — steers are injected at the *next
  step* (after the current model call finishes). If the model is in a long tool call, wait or
  press Stop. Queued messages wait for the run to end.
- **A shell command hangs** — the shell tool times out after `agent.shell.timeout_s`
  (default 120 s) and kills the process group; raise the timeout in Settings → Agent &
  compaction if a build legitimately takes longer (the model can also pass `timeout_ms`).
- **Stop doesn't seem to end the run instantly** — the in-flight HTTP request is cancelled at
  the next await point; large streamed answers stop within a moment. Partial text is saved as
  *(interrupted)*.
- **A task disappeared or data is wrong** — restore `state.db` from a backup (copy it while
  Salfa is stopped). The Changes baseline and accepted hunks are in the same DB.

## Files, search, changes, review

- **Search/quick open misses files** — noisy directories (`.git`, `node_modules`, `dist`,
  `build`, `.venv`, caches…) and files > 1.5 MB are skipped; only text files are searched.
  Extra workspace folders are searched too (results prefixed with the folder name).
- **Can't edit a file in the Files tab** — binary files and files > 2 MB are read-only;
  Markdown opens in preview mode (switch to *Code* to edit); the tab must be for a normal task
  (quick chats have no Files tab). Remember to save with `Ctrl+S` — closing the tab discards
  unsaved edits (the orange *Unsaved* badge warns you).
- **Two people editing the same file** — if the file changed on disk after you opened it, a
  banner warns you; *Reload* re-reads it before you save over the change.
- **`@ref` isn’t expanded** — the path must exist relative to a workspace folder (or start with
  an extra folder’s name) and the file must be UTF-8 text; unknown symbols are skipped and
  flagged with a struck-through chip.
- **Changes tab looks empty although files changed** — the baseline was taken when the task
  was created in the *main* working directory only (the other workspace folders are not
  tracked here); accepted hunks are hidden from the pending list by design.
- **Reject hunk failed / “stale”** — the working file changed since the diff was computed
  (e.g. the agent wrote it again). Refresh the Changes tab and retry.
- **Review tab says “not a git repository”** — pick another folder with *Browse*; the Review
  tab requires git on PATH.
- **A diff is huge or truncated** — very large files/changes are capped by the API; inspect
  them in a terminal.

## Workflows (task plan)

- **The Workflow tab says planning is off** — the per-task **Workflow** toggle (off by
  default) hides the planning instructions and `workflow_plan`/`workflow_update` tools; turn
  it on in the task header. With it on, the agent is instructed to create the plan first; if
  it still skips it, the empty tab offers **Ask agent to create plan**. A plan already exists →
  the agent must use `workflow_update`; quick chats cannot have a plan.
- **A step stays "in progress"** — the agent updates the plan with `workflow_update`. You can
  steer it: “mark the current workflow step done and continue”. Marking a step `done` or
  `skipped` starts the next pending one automatically.
- **The agent got stuck and did something else** — it should add the new work with
  `workflow_update(add_steps=…, insert_after=…)`; the step appears with the **Added later**
  badge and in *Planned vs. executed* / the timeline. Steer it to call `workflow_update` if
  it forgets.
- **Workflow missing after switching from an older version** — `workflows.json` and the old
  binding are no longer used; they can be deleted. Plans live on tasks (`tasks.workflow`) and
  are created fresh by the agent.
- **No planning tools in the request** — check the **Workflow** toggle in the task header:
  the two workflow tools are only sent when it is on (and quick chats never get them).
  Enabling the toggle rebuilds the prompt epoch; the tools appear in the next request.

## Memory, skills, learning

- **Memory save rejected (budget)** — the file is over its character budget (defaults 2 200 /
  1 375). Consolidate or remove an entry (entries are separated by a line `§`), or raise the
  budget in Settings → Context & learning → Memory.
- **Reflection never runs** — by design it only runs when you click ✨ **Learn now** (or run
  `salfa learn`); nothing is learned automatically after a turn or task. If the run fails,
  check *What the Learn button does* is not *Off*, then look for an error toast/learning row.
  Reflection needs a working auxiliary model (or the task's model).
- **A learning was applied that I don't want** — open the Memory & learning page, find it in
  the Learnings list and press **Undo**; or restore the previous memory version from history.
- **Skill not visible to the agent** — it may be disabled on the Skills page, unchecked in
  this chat's **Skills** dropdown (new tasks start with every globally enabled skill checked;
  quick chats start with none), excluded by the agent's skills selection, over the index limit
  (Settings → Skills index), or its folder is missing a valid `SKILL.md` frontmatter (`name`,
  `description`). The Skills page shows a *learned/user/installed/builtin* badge — check the
  origin. The header dropdown toggles the per-chat selection and rebuilds the prompt epoch.
- **Skill install from git fails** — needs `git` on PATH and network access; only remote
  `https://`, `ssh://`, `git://` or `git@host:repo` URLs are accepted (local paths, `file://` and
  option-like values are rejected); private repos need credentials available to git. Zip
  installs expect at least one `SKILL.md` folder and reject symlinks/unsafe paths/oversized
  archives; symlinks in a skill folder are ignored.

## Tools, MCP and the CLI bridge

- **A task doesn't have a tool I expect** — check the agent's tool allowlist, Web access
  (`web.enabled`) and the task's **Workflow** toggle (`workflow_plan`/`workflow_update` are
  offered only when it is on); quick chats normally get only the two web tools (plus
  `skill_view` when you select skills in the header). For MCP servers/custom tools keep
  `shell` enabled and use the CLI bridge (`salfa tool list` / `salfa tool schema` /
  `salfa tool call`).
- **A message with an image fails at the model** — the provider rejected image input for that
  model (not every model accepts `image_url` parts). Switch to a vision-capable model or send
  the content as text/file; text attachments never use vision support. Upload limits are 8
  files per message, 25 MB each and 40 MB total.
- **File attachment content is missing from the model's view** — only text/code files and
  PDF/Office files (PDF needs `pypdf`/`PyPDF2` in the backend venv) are inlined; other binary
  files are noted by their stored path instead. Check the attachment is not larger than the
  120 000-character extraction cap.
- **The model's screenshot does not appear inline** — the answer must reference a real local
  PNG/JPEG/GIF/WebP/BMP file (a line `MEDIA:/absolute/path.png`, a local Markdown image link,
  or a tool result JSON with `image_path` / `screenshot_path`). The rules prompt the agent to
  emit `MEDIA:` for images it creates; for an old task start a new task (or switch its model to
  rebuild the prompt epoch) to pick up the updated rules. Quick chats only serve generated
  images from their own stored attachments.
- **`salfa` not found inside the agent’s shell** — Salfa puts a shim in `~/.salfa/bin` and
  prepends it to PATH for tool calls; check `salfa doctor`.
- **`salfa tool call` fails with 401/connection refused** — the CLI talks to the running
  server; make sure `salfa serve` is up. Inside agent shell calls `SALFA_SERVER_URL` and
  `SALFA_TOKEN` are injected; from your own terminal the CLI uses `~/.salfa` defaults (set
  `SALFA_HOME` if you use a custom home).
- **MCP server shows an error on Test** — check command/args (does the command exist on the
  backend host?), environment variables, URL/headers for http, and the timeout. Stdio servers
  that print banners to stdout can break the protocol — run with quiet flags.
- **MCP/custom tool “not allowed for this agent”** — add the server/tool to the agent's
  selection on the Agents page (or the shell call was denied by you).
- **Custom tool rejected** — the YAML must have a valid `name`, a `description`, and either
  `argv` (list) or `command` (string); `params` must be a JSON Schema object.

## Web search and extraction

- **`web_search` says the ddgs package is not installed** — install it in the backend venv
  (`backend/.venv/bin/python -m pip install ddgs`, or `uv pip install --python
  backend/.venv/bin/python ddgs`), or switch the backend to **SearXNG** with your instance URL.
- **Search returns “timed out” or “no results”** — DuckDuckGo and friends rate-limit busy or
  datacenter IPs. Wait a moment and retry; if it keeps failing, set `web.search_engines` to an
  explicit list (e.g. `brave,startpage,mojeek`) or use a SearXNG instance.
- **SearXNG returns HTTP 403 / “did not return JSON”** — enable the JSON output in the
  instance's `settings.yml` (`search.formats: [html, json]`) and make sure it accepts requests
  from the Salfa host (rate limiter / `limiter.toml`).
- **`web_extract` refuses a URL with “private/internal address”** — that's the SSRF guard:
  localhost, LAN and private IPs are blocked by default (redirects included, and the
  connected peer address is re-checked after DNS resolution to catch DNS rebinding). Turn on
  *Local pages* in Settings → Agent & compaction → Web access if you really need local pages;
  cloud metadata endpoints stay blocked.
- **`web_extract` returns “PDF documents are not supported”** — PDFs are out of scope for the
  free extractor; let the agent download them with `shell` (`curl -L -o file.pdf URL`) and use
  a local tool, or open the page in a browser.
- **The agent never searches** — check Settings → Agent & compaction → Web access is enabled,
  the agent's **Tools** allowlist includes `web_search`/`web_extract`, and for an existing task
  start a new task (or switch its model) so the prompt epoch picks up the settings change.

## Updating

- **Update says “uncommitted local changes”** — commit or stash them in the checkout, or
  point `update.repo_dir` at a clean clone. Updates are fast-forward only.
- **Update failed at install/build** — read the error on the card (pip/npm errors); fix
  the environment (network, node version) and retry. The repository is fast-forwarded before
  install, so a failed build leaves the checkout updated but the UI possibly stale — re-run
  the build manually.
- **Desktop update stuck / closes but stays on the old version?** — desktop updates run in the
  Electron shell, not the backend: download + verify happen in the app, then the shell quits
  and the installer takes over. On Windows the NSIS installer is spawned directly with
  `--updated /S --force-run` (no PowerShell script), installs silently and relaunches Salfa.
  Check `<userData>/logs/update.log` (Windows: `%APPDATA%\Salfa\logs\update.log`); it records
  the download size, checksum, installer launch and any pre-launch error. Updates fixed in a
  newer release only take effect after installing that release once manually — apps from
  0.8.0/0.9.0/0.10.0 carry the old updater.
- **Server didn't come back after restart** — the restarted process logs to the same terminal
  if you started Salfa from one; check `<home>/logs/`. Start manually with `salfa serve`; a
  running task that was interrupted shows **Resume**.

## Logs, reset, backup

- **Logs** — `<home>/logs/` plus the terminal output of `salfa serve` (raise detail with
  `--log-level info` or `debug`). A task's provider error is also stored on the task and shown
  in the chat banner.
- **Backup everything** — copy the home dir (default `~/.salfa`): `config.yaml`, `.env`,
  `state.db`, `memory/`, `skills/`, `agents/`, `tools/`, `snapshots/`, `attachments/`, `token`. Restore while
  Salfa is stopped. (`workflows.json` from versions before 0.6.0 is no longer used and need not
  be backed up.)
- **Clean reset** — stop Salfa and delete `~/.salfa` (this deletes tasks, memory, skills you
  created, agents, keys and the token). New token and fresh config are generated on the next
  start. `frontend/dist` and the database can also be rebuilt: `pip install -e backend`,
  `npm run build`.
- **Developer checks** — `cd backend && env -u PYTHONPATH .venv/bin/python -m pytest tests -q`
  (unit/API tests) and `cd e2e && npx playwright test` (end-to-end browser suite, starts its
  own isolated backend). See the [development guide](../architecture/13-development.md).

## Still stuck?

Check the [architecture docs](../architecture/README.md) to understand the expected flow, and
inspect the server log (`salfa serve --log-level info`); most failures surface as a readable
provider message in the task's red banner or as a toast in the GUI.
