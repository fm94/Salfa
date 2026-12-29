# Salfa — agent notes

Cache-first agent framework at `/root/projects/salfa`: FastAPI backend (`backend/salfa`,
editable venv `backend/.venv`) + React 19 / Vite GUI (`frontend/`) + Electron desktop shell
(`desktop/`, bundles the standalone binary) + GitHub Actions (`.github/workflows/`). Remote
`origin` is `git@github.com:fm94/Salfa.git`; primary branch `main`.

## Commands

```sh
# backend tests + lint (from the repo root)
env -u PYTHONPATH backend/.venv/bin/python -m pytest backend/tests -q
ruff check backend --output-format concise
# frontend
cd frontend && npx tsc --noEmit --noUnusedLocals --noUnusedParameters && npm run build
# end-to-end (isolated home + git fixture; rebuild backend/salfa/web_dist first)
cd e2e && npx playwright test
# distributions / desktop
./scripts/build-release.sh --skip-frontend --binary     # -> dist-bin/salfa-linux-x86_64
./scripts/build-desktop.sh --linux AppImage deb         # -> desktop/dist/
(cd e2e && xvfb-run -a node ../scripts/smoke-desktop.mjs "$(ls "$PWD"/desktop/dist/*.AppImage | head -1)")
```

Copy `frontend/dist` to `backend/salfa/web_dist` (after `npm run build`) before backend/e2e
runs that serve the UI; `backend/salfa/web_dist` is generated and git-ignored. `pip` is not
in the host venvs — install with `uv pip install --python backend/.venv/bin/python <pkg>`.

## Hard rules

- **Never create or push a tag, bump the version, or publish a GitHub Release unless the user
  explicitly asks for a release.** Commit and push `main` normally; releases only on
  instruction. `scripts/bump_version.py` and `docs/RELEASING.md` are for when that happens.
- **Windows-safe file names:** no tracked path may use a Windows reserved device name
  (`con`, `prn`, `aux`, `nul`, `com1..9`, `lpt1..9`) even with an extension — `aux.py` broke
  Windows checkout and the frozen binary. Guard test in `backend/tests/test_distribution.py`.
- **Frozen binary (PyInstaller) constraints:** uvicorn uses `loop="asyncio"` when frozen;
  `cli.reconfigure_stdio()` forces UTF-8 on stdout/stderr (Windows cp1252 crashes on the
  Unicode banner); `packaging/salfa.spec` collects `salfa` modules by scanning the package
  tree. Keep new modules Windows-safe and import-safe — hidden-import failures only show up
  in the release workflow's binary smoke test.
- Desktop shell conventions: `desktop/main.js` starts the bundled binary on a free
  `127.0.0.1` port with `SALFA_DESKTOP=1` / `SALFA_NO_OPEN=1` / `SALFA_ELECTRON_PID=<pid>`,
  waits for `/api/health`, and loads the UI in a `BrowserWindow`; quitting must kill the whole
  backend process tree (`taskkill /T /F` on Windows, process-group SIGTERM on POSIX).
  `SALFA_DESKTOP=1` self-update restarts in place on the same port: the old backend spawns the
  replacement (`spawn_restart`, `SALFA_WATCH_PARENT_PID`) and exits with code 0 after the
  response flushes; the window stays open, the page polls `/api/health` and reloads, and the
  replacement watchdog exits when Electron is gone (works with older shells too — the backend
  walks the process ancestry when `SALFA_ELECTRON_PID` is absent). macOS builds are
  **ad-hoc signed** (`desktop/package.json` `mac.identity: "-"` + `hardenedRuntime: false`;
  electron-builder 26.15+ no longer falls back to ad-hoc on its own → unsigned apps fail with
  “damaged” on Apple Silicon; the CLI binary gets `codesign --force --sign -` in
  `release-macos.yml`). Gatekeeper still asks once for browser-downloaded files until notarized
  with an Apple Developer ID — keep the `xattr -dr com.apple.quarantine …` instructions in
  README/troubleshooting. macOS binaries/dmg/zip are built by the separate non-blocking
  `.github/workflows/release-macos.yml` (same tag trigger; waits for and attaches to the
  published release, updates `SHA256SUMS.txt`); `release.yml` stays Linux/Windows so a stalled
  arm64 runner queue never blocks a release. Re-run/dispatch Release macOS with the tag if the
  queue drops the job.
- **README.md is intentionally short** — a presentation with screenshots, quickest install per
  platform (desktop installer, CLI one-liner, wheel), source/dev commands and doc links. Put
  feature, setting, self-update and troubleshooting details in `docs/user/` / `docs/architecture/`.
- Secrets never land in the repo or `config.yaml`; `.env` stays git-ignored.
- Docs live in `docs/user/`, `docs/architecture/` (mermaid diagrams) and `docs/RELEASING.md`;
  keep them in sync with code changes and keep relative links valid.
- Commit per logical change with Conventional Commits and a body explaining *why*; leave the
  tree clean.
