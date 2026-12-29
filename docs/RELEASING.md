# Releasing Salfa

This is the maintainer guide for cutting a release. It explains how the pieces fit together
and then walks through one release step by step.

**Release only when asked.** Ordinary work is committed and pushed to `main`; do not bump the
version or push a `v*` tag until the maintainer explicitly asks for a release.

```mermaid
flowchart LR
    A["bump_version.py 0.2.0<br/>commit + tag v0.2.0"] --> B["git push origin main v0.2.0"]
    B --> C["GitHub Actions: Release workflow"]
    C --> D["check job<br/>tag = __version__ · backend tests · ruff · wheel + sdist"]
    C --> E["binaries (Linux · Windows)<br/>CLI binaries · binaries smoke tests"]
    E --> K["desktop jobs (Linux · Windows)<br/>NSIS · AppImage + deb"]
    D --> F["release job<br/>SHA256SUMS.txt + install.sh / install.ps1 / install.cmd"]
    E --> F
    K --> F
    F -.-> M["Release macOS workflow (separate, non-blocking)<br/>macOS CLI + dmg/zip → attaches to the release"]
    F --> G["GitHub Release v0.2.0<br/>release notes + 14 assets"]
    G --> H["users: desktop installer · install.sh / install.ps1<br/>or manual download / pip install wheel"]
```

## How it works

- **Versioning** — [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`
  (`0.2.0`), optional prerelease suffix (`0.2.0-rc1`). The version lives in exactly one place,
  `__version__` in `backend/salfa/__init__.py`; `backend/pyproject.toml` reads it dynamically
  and the GUI shows it from `/api/health`, `/api/meta` and the WebSocket `hello` message.
  `scripts/bump_version.py` also syncs `frontend/`, `desktop/` and `e2e/` `package.json` +
  `package-lock.json` files.
- **Trigger** — pushing a tag **`v<version>`** (e.g. `v0.1.0`) runs
  [`.github/workflows/release.yml`](../.github/workflows/release.yml). Nothing is published
  from ordinary `main` pushes. Workflows run with least privilege: top-level
  `permissions: contents: read`, `persist-credentials: false` on every checkout, and only the
  `release` job gets `contents: write` for `gh release`. No repository secrets are needed for
  a public repo.
- **What gets built**
  | Asset | How | Notes |
  | --- | --- | --- |
  | `salfa-linux-x86_64` | PyInstaller one-file binary on `ubuntu-22.04` | glibc ≥ 2.35 (Ubuntu 22.04+ / Debian 12+) |
  | `salfa-macos-arm64` | PyInstaller one-file binary on `macos-15` (arm64) | Apple Silicon; ad-hoc signed (`codesign --force --sign -`) so it runs without “damaged”; Gatekeeper still asks once for browser downloads (`xattr -d com.apple.quarantine`). Intel Macs use the wheel or source install |
  | `salfa-windows-x86_64.exe` | PyInstaller one-file binary on `windows-2022` | unsigned (SmartScreen warning) |
  | `Salfa-Setup-<version>.exe` | Electron desktop app, NSIS installer on `windows-2022` | Start menu + desktop shortcut, per-user; bundles `salfa-windows-x86_64.exe`; unsigned (SmartScreen) |
  | `Salfa-<version>-arm64.dmg`, `Salfa-<version>-arm64.zip` | Electron desktop app on `macos-15` (arm64) | Apple Silicon; bundles `salfa-macos-arm64`; ad-hoc signed (`mac.identity: "-"`) so it launches without “damaged”; Gatekeeper still asks once for browser downloads (`xattr -dr com.apple.quarantine /Applications/Salfa.app`) |
  | `Salfa-<version>-x86_64.AppImage`, `Salfa-<version>-amd64.deb` | Electron desktop app on `ubuntu-22.04` | AppImage is portable; the `.deb` adds an applications-menu entry and bundles `salfa-linux-x86_64` |
  | `salfa-<version>-py3-none-any.whl` | `python -m build backend` | pure-Python wheel, **web UI + builtin skills bundled**; `pip install` works anywhere with Python ≥ 3.11 |
  | `salfa-<version>.tar.gz` | sdist | source distribution |
  | `install.sh`, `install.ps1`, `install.cmd` | copies of `scripts/install-release.{sh,ps1,cmd}` | one-line installers that download the right binary from this release (`install.cmd` runs `install.ps1` with `-ExecutionPolicy Bypass`, so downloaded scripts are not blocked) |
  | `SHA256SUMS.txt` | `sha256sum` of every asset | required by the installers and self-update (fail-closed; GitHub API asset digests also accepted by self-update) |
- **Asset names are versionless on purpose** — `releases/latest/download/salfa-linux-x86_64`
  always points at the newest stable release, which is what `install.sh`, `install.ps1` and
  the README one-liners use. Prereleases (`-rc`, `-beta`) are marked *pre-release* and are not
  picked up by `releases/latest`.
- **Workflow jobs**
  1. `check` — verifies the tag matches `__version__` (fails fast with a clear message
     otherwise), builds the web UI, copies `frontend/dist` → `backend/salfa/web_dist`, runs the
     backend test suite + `ruff check backend`, builds the wheel/sdist and asserts the wheel
     contains `salfa/web_dist/index.html` + `salfa/builtin_skills/`. Uploads `python-dist`.
  2. `binaries` (matrix: Linux + Windows) — builds the web UI, copies it into the package,
     installs `backend` + `pyinstaller`, runs `python -m PyInstaller packaging/salfa.spec`,
     renames the executable to its asset name and **smoke tests it**: `--version`, `doctor`,
     boots `serve --no-open`, polls `/api/health`, checks the bundled UI answers `GET /`.
     Uploads one artifact per platform.
  3. macOS is built by the **separate** `release-macos.yml` workflow (triggered by the same
     tag push, or manually with `workflow_dispatch` + a tag). It builds the CLI binary
     (ad-hoc `codesign --force --sign -`, smoke tested), the Electron dmg/zip
     (`mac.identity: "-"`, signature verified), waits for the published GitHub Release and
     uploads `salfa-macos-arm64`, `Salfa-<version>-arm64.dmg`, `Salfa-<version>-arm64.zip` and
     a refreshed `SHA256SUMS.txt` (`gh release upload --clobber`). Keeping it out of the main
     workflow means GitHub's arm64 macOS runner queue (which can cancel after ~15 min with
     `The job was not acquired by Runner of type hosted`) can never block the Linux/Windows
     release; re-run the Release macOS workflow later to attach the macOS assets.
  4. `desktop` (matrix: Linux + Windows, needs `check` + `binaries`) — downloads each
     platform's backend binary artifact into `desktop/bin/`, runs `npm ci` +
     `node_modules/electron-builder` in `desktop/` (`CSC_IDENTITY_AUTO_DISCOVERY=false`) and
     uploads the installers: NSIS `.exe` (Windows), `.AppImage` + `.deb` (Linux). The Linux job
     installs `xz-utils` for the deb target. The desktop shell (`desktop/main.js`) starts the
     bundled binary on a free local port and opens the web UI in its own window;
     `scripts/smoke-desktop.mjs` validates a packaged AppImage under Xvfb through Playwright's
     `_electron` (that smoke also runs in CI's `desktop-linux` job on `main`).
  5. `release` — needs `check`, `binaries` and `desktop`; downloads all artifacts, adds
     `install.sh` / `install.ps1` / `install.cmd`, writes `SHA256SUMS.txt`, extracts the
     `## [<version>]` section from `CHANGELOG.md` via `scripts/changelog_section.py` into
     `release-notes.md`, and runs `gh release create v<version> … --notes-file release-notes.md`
     (or, if the release already exists, `gh release upload --clobber` followed by
     `gh release edit --notes-file release-notes.md`, so re-runs are safe and keep the notes
     in sync with the changelog).
- **Frozen binary adaptations** (already in the code, keep them in mind when adding features):
  - `cli.ensure_cli_shim` writes `<home>/bin/salfa` pointing at the executable itself when
    `sys.frozen` (no `python -m salfa` inside a binary).
  - The web-search worker is a subprocess. A frozen binary cannot run `python -m
    salfa.web_worker`, so it re-enters itself through the hidden `salfa web-worker` command
    (`cli.main` intercepts it before argparse; it stays out of `--help`). `web.py` picks the
    argv based on `sys.frozen`.
  - `update.py`: Settings → Update stays connected to the repository for every install kind —
    git checkouts pull + rebuild; a standalone binary (`sys.frozen`) checks
    `api.github.com/repos/<repository>/releases/latest`, verifies the asset against
    `SHA256SUMS.txt`, replaces itself (staging file beside the exe, rename-swap fallback on
    Windows) and restarts via `SALFA_RESTART_DELAY`; a non-git wheel install pip-upgrades the
    release wheel. `SALFA_DESKTOP=1` (set by the Electron shell) skips the backend restart and
    asks for an app restart. Asset names above must match `release_asset_for_platform()` in
    `update.py` if you ever rename them — the updater looks assets up by name.
  - The web UI is discovered inside the bundle through
    `salfa/server/app.py: find_frontend_dist()` → `salfa/web_dist` (both PyInstaller and the
    wheel place it there).
- **Local build** — `./scripts/build-release.sh` builds the web UI, copies it to
  `backend/salfa/web_dist`, and writes `dist/salfa-<version>-py3-none-any.whl` + `.tar.gz`.
  Add `--binary` to also build the PyInstaller executable for the current OS into `dist-bin/`
  (needs `python -m pip install build pyinstaller`; on Linux PyInstaller also needs `objdump`
  from `binutils`). `--skip-frontend` reuses an existing `frontend/dist`.
- **CI** — [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on pushes to `main`,
  pull requests and manual dispatch: backend tests + ruff, frontend typecheck + build, and the
  Playwright e2e suite.

## Cut a release — step by step

Prerequisites: a clean checkout on `main`, push access to `fm94/Salfa` (SSH remote `origin`),
and Python 3 locally for the bump script. No local Node or PyInstaller needed — GitHub builds
everything.

1. **Sync and pick the version**

   ```bash
   git switch main
   git pull --ff-only
   git status                      # must be clean
   python3 scripts/bump_version.py 0.2.0     # or: patch | minor | major
   ```

   The script updates `backend/salfa/__init__.py` and `frontend/package.json` and prints the
   remaining steps. Use `--dry-run` to preview, and a suffix like `0.2.0-rc1` for a prerelease.

2. **Write the changelog entry** — in `CHANGELOG.md`, rename/move the top `## [Unreleased]`
   notes into `## [0.2.0] - YYYY-MM-DD`, keep the compare links at the bottom up to date.
   The release job extracts that section with `python3 scripts/changelog_section.py v0.2.0`
   and publishes it as the GitHub release notes (preview it locally with the same command).

3. **Commit and tag**

   ```bash
   git add -A
   git commit -m "release: v0.2.0"
   git tag -a v0.2.0 -m "Salfa v0.2.0"
   git push origin main
   git push origin v0.2.0
   ```

   The second push triggers the `Release` workflow. (Use `git push origin v0.2.0` explicitly —
   tags are not pushed by a plain `git push`.)

4. **Watch the workflow** — GitHub → the repo → **Actions** → *Release* (or
   `gh run watch` if the GitHub CLI is authenticated). It takes roughly 4–8 minutes:
   `check` (~2 min) → `binaries` matrix (~3–5 min) → `release` (~10 s). If a job fails, open
   its log: the tag/version mismatch message, test failure, or PyInstaller line names the
   problem. Fix on `main`, then either **re-run failed jobs** (the release step is idempotent)
   or re-tag (step 7 below).

5. **Verify the release page** — <https://github.com/fm94/Salfa/releases>: title
   `Salfa v0.2.0`, release notes copied from `CHANGELOG.md` (curated section, not auto-generated
   commit list), and the assets:
   `salfa-linux-x86_64`, `salfa-macos-arm64`, `salfa-windows-x86_64.exe`,
   `Salfa-Setup-0.2.0.exe`, `Salfa-0.2.0-arm64.dmg`, `Salfa-0.2.0-arm64.zip`,
   `Salfa-0.2.0-x86_64.AppImage`, `Salfa-0.2.0-amd64.deb`,
   `salfa-<version>-py3-none-any.whl`, `salfa-<version>.tar.gz`, `install.sh`, `install.ps1`,
   `install.cmd`, `SHA256SUMS.txt` (14 assets). Linux/Windows assets appear first; the three
   macOS artifacts and the updated `SHA256SUMS.txt` are attached by the Release macOS workflow
   shortly after (check the Actions tab if a slow arm64 runner delayed it).

6. **Smoke test the install paths**

   ```bash
   # Linux / macOS (one-liner from the release page; check it says the new version)
   curl -fsSL https://github.com/fm94/Salfa/releases/latest/download/install.sh | sh
   ~/.local/bin/salfa --version
   ~/.local/bin/salfa doctor

   # the wheel (bundles the web UI) in a throwaway venv
   python3 -m venv /tmp/salfa-venv && /tmp/salfa-venv/bin/pip install \
     https://github.com/fm94/Salfa/releases/download/v0.2.0/salfa-0.2.0-py3-none-any.whl
   /tmp/salfa-venv/bin/salfa serve --no-open --port 8799 --home /tmp/salfa-home &
   curl -fsS http://127.0.0.1:8799/api/health
   ```

   On Linux/macOS the one-liners install the CLI binary; the **desktop app** is the installer
   from the same release (`Salfa-Setup-<version>.exe`, `Salfa-<version>-arm64.dmg`,
   `Salfa-<version>-amd64.deb` / `.AppImage`). Locally verify a packaged AppImage with
   `(cd e2e && xvfb-run -a node ../scripts/smoke-desktop.mjs "$PWD/../desktop/dist/Salfa-<v>-x86_64.AppImage")`
   after `./scripts/build-desktop.sh --linux AppImage deb`.

   On Windows: `irm https://github.com/fm94/Salfa/releases/latest/download/install.ps1 | iex`
   (or download `install.cmd` and double-click it — it bypasses the execution policy for
   `install.ps1`; a downloaded `install.ps1` run directly needs
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`).

7. **If you need to redo a tag** (only before anyone uses the release — asset URLs stay the
   same for the same tag, and prereleases are ignored by `latest`):

   ```bash
   git tag -d v0.2.0
   git push origin :refs/tags/v0.2.0
   # fix main, bump if the version changes, then tag + push again
   ```

## Optional next steps

- **PyPI** — the wheel is pure Python and bundles the UI, so publishing it is one step. Create
  a PyPI project, add a workflow step using PyPI **trusted publishing** (OIDC, no token
  secret): after `python -m build`, `pip install pypa/gh-action-pypi-publish@release/v1` with
  `id-token: write` permission. Then users can `pip install salfa` and `salfa serve`. Not
  enabled yet on purpose — GitHub Releases already cover binaries + wheel.
- **Code signing** (removes operating-system warnings; builds are ad-hoc signed today):
  - macOS: CI has no Apple Developer ID certificate, so `salfa-macos-arm64` is ad-hoc signed
    (`codesign --force --sign -` in the `binaries` job) and the desktop app uses
    `mac.identity: "-"` + `hardenedRuntime: false` (`desktop/package.json`; the `desktop` job
    verifies the zipped `Salfa.app` with `codesign --verify --deep --strict`). Ad-hoc signing
    prevents the “app is damaged” error on Apple Silicon, but browser-downloaded files are
    still quarantined and macOS shows the “could not be verified … free of malware” prompt on
    first launch — `install.sh` clears the flag for the CLI binary; users clear it for manual
    downloads / the desktop app with `xattr -d com.apple.quarantine <file>` /
    `xattr -dr com.apple.quarantine /Applications/Salfa.app` or System Settings → Privacy &
    Security → *Open Anyway*. **To remove the prompt entirely** you need a paid Apple Developer
    Program membership: a *Developer ID Application* certificate + `codesign` +
    `xcrun notarytool submit --wait` + `xcrun stapler staple` (with an App Store Connect API
    key or `APPLE_ID` / `APPLE_TEAM_ID` / `APPLE_APP_SPECIFIC_PASSWORD` in repo secrets);
    PyInstaller supports `codesign_identity` + `entitlements_file` in `packaging/salfa.spec`.
    For the desktop app, import the certificate (`CSC_LINK` + `CSC_KEY_PASSWORD`), replace
    `"identity": "-"` in `desktop/package.json` with the certificate name (or remove it) and set
    `"notarize": true` under `mac`.
  - Windows: SmartScreen shows “Windows protected your PC” → *More info → Run anyway*. Signing
    the binaries with an Authenticode certificate (or Azure Trusted Signing) removes it; add
    `signtool sign` after PyInstaller in `release.yml`. Separately, PowerShell blocks unsigned
    downloaded scripts — `install.cmd` (ExecutionPolicy Bypass wrapper) stays in the assets so
    users never need `Unblock-File` or manual policy changes.
- **Linux arm64** — add a matrix entry (e.g. `ubuntu-24.04-arm`) with asset
  `salfa-linux-arm64` once runners are available; update `scripts/install-release.sh`'s platform
  guard (it currently rejects Linux arm64 with a clear message).

## Troubleshooting the workflow

| Symptom | Cause / fix |
| --- | --- |
| `Tag vX does not match __version__ Y` | Bumped the version without re-tagging, or tagged the wrong commit. Fix with `scripts/bump_version.py`, commit, delete/re-push the tag. |
| Wheel check `missing salfa/web_dist/index.html` | The frontend copy step failed — check the `npm run build` log in the `check` job; make sure `frontend/package-lock.json` is committed (`npm ci` requires it). |
| PyInstaller `objdump is required` | Linux runner missing binutils — the workflow uses `ubuntu-22.04` which has it; if you switch images, add `apt-get install -y binutils`. |
| Binary job smoke test fails at `/api/health` | Look at the printed `serve.log`; usually a missing hidden import (add it to `packaging/salfa.spec`) or a frozen-mode bug — reproduce locally with `./scripts/build-release.sh --binary` and run `dist-bin/salfa-* serve --no-open`. |
| `gh release create` fails with 403/404 | `permissions: contents: write` must stay in `release.yml`; for private forks check Actions → General → Workflow permissions. |
| macOS arm64 runner unavailable | macOS is built by the **separate** `release-macos.yml` workflow, so a stalled arm64 queue never blocks the Linux/Windows release. GitHub's arm64 macOS pools are capacity-constrained: a job can queue ~15–25 min and then be cancelled with `The job was not acquired by Runner of type hosted even after multiple attempts`; manual re-runs usually get a runner in ~1–3 min. If the automatic run failed/stalled, open Actions → **Release macOS** → *Run workflow* with the release tag (or *Re-run failed jobs*) — it waits for the release, rebuilds and uploads `salfa-macos-arm64` + dmg/zip and rewrites `SHA256SUMS.txt` (idempotent, `--clobber`). Labels: `macos-15`/`macos-26` are arm64; `macos-15-intel`/`macos-26-intel` are x64. `macos-14` arm64 was rejected (`configuration 'macos-14-arm64-us-default' is not supported`). If you move macOS back into `release.yml`, add `macos` to `release.needs`. |
| Windows checkout fails / binary missing `salfa.aux`-style module | A tracked file used a Windows-reserved device name (`aux.py`); Windows can't check it out. Renamed to `auxiliary.py`; `test_no_windows_reserved_file_names_in_repo` guards against regressions. |
| macOS arm64 job: `The job was not acquired by Runner of type hosted even after multiple attempts` | GitHub hosted-runner capacity hiccup (not a repo problem). It no longer blocks the release: the Linux/Windows release is already published; open Actions → **Release macOS** → *Run workflow* with the release tag (or re-run the failed Release macOS job) to attach the macOS artifacts. Do not re-push/rewrite a tag just for this. |
| Windows binary crashes printing the banner (`UnicodeEncodeError: 'charmap'`) | Redirected Windows stdout defaults to cp1252; `cli.reconfigure_stdio()` forces UTF-8 with `errors="replace"` at startup. |
