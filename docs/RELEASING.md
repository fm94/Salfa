# Releasing Salfa

This is the maintainer guide for cutting a release.

**Release only when asked.** Ordinary work is committed and pushed to `main`; do not bump the
version or push a `v*` tag until the maintainer explicitly asks for a release.

```mermaid
flowchart LR
    A["bump_version.py 0.9.0<br/>commit + tag v0.9.0"] --> B["git push origin main v0.9.0"]
    B --> C["GitHub Actions: Release workflow"]
    C --> D["check job<br/>tag = __version__ · backend tests · ruff · wheel check"]
    C --> E["binaries (Linux · Windows)<br/>backend binary · smoke tests"]
    E --> K["desktop jobs (Linux · Windows)<br/>AppImage · Setup.exe"]
    D --> F["release job<br/>downloads desktop-* only<br/>SHA256SUMS.txt"]
    E --> F
    K --> F
    F -.-> M["Release macOS workflow (separate, non-blocking)<br/>dmg → attaches to the release"]
    F --> G["GitHub Release v0.9.0<br/>3 installers + SHA256SUMS.txt"]
    G --> H["users: one download per platform<br/>in-app Update closes + reopens"]
```

## What ships

One download per platform — nothing else on the release page:

| Asset | Built by | Notes |
| --- | --- | --- |
| `Salfa-Setup-<version>.exe` | Windows desktop job (`nsis`, x64) | Per-user NSIS installer with Start menu + desktop shortcut; bundles the backend binary; unsigned → SmartScreen *More info → Run anyway* |
| `Salfa-<version>-arm64.dmg` | Separate `release-macos.yml` (`macos-15`, arm64) | Apple Silicon; bundles the backend binary; ad-hoc signed (`mac.identity: "-"`); clear quarantine once: `xattr -dr com.apple.quarantine /Applications/Salfa.app` |
| `Salfa-<version>-x86_64.AppImage` | Linux desktop job (`ubuntu-22.04`, x64) | Portable single file; bundles the backend binary; `chmod +x` and run |
| `SHA256SUMS.txt` | Release job (+ refreshed by macOS workflow) | Required by the in-app updater (fail-closed; GitHub asset digests are also accepted) |

The wheel/sdist are built and checked in the `check` job (tests + UI presence), and the
standalone backend binary is built as an internal workflow artifact for embedding in the
desktop installers — neither is attached to the GitHub Release. PyPI is not used.

## How it works

- **Versioning** — Semantic Versioning (`MAJOR.MINOR.PATCH`, optional `-rc1`). Single source
  of truth: `__version__` in `backend/salfa/__init__.py`. `scripts/bump_version.py` also syncs
  `frontend/`, `desktop/` and `e2e/` `package.json` + lockfiles.
- **Trigger** — pushing a tag `v<version>` runs `.github/workflows/release.yml` and
  `.github/workflows/release-macos.yml`. Workflows run with least privilege; only the
  publishing jobs get `contents: write`.
- **Workflow jobs**
  1. `check` — verifies the tag matches `__version__`, builds the web UI (`web_dist`), runs
     backend pytest + ruff, builds the wheel/sdist and asserts the wheel bundles
     `salfa/web_dist/` + `salfa/builtin_skills/`. No release assets are uploaded from here.
  2. `binaries` (Linux + Windows) — PyInstaller one-file backend binary (`packaging/salfa.spec`,
     collects `winpty` on Windows for ConPTY terminals), smoke tests `--version`, `doctor`,
     `serve --no-open` + `/api/health` + bundled UI. Uploaded as internal artifacts.
  3. `desktop` (needs `check` + `binaries`) — downloads the matching backend artifact into
     `desktop/bin/`, runs electron-builder:
     - Linux: `--linux AppImage` → `Salfa-<v>-x86_64.AppImage`
     - Windows: `--win nsis` → `Salfa-Setup-<v>.exe`
     Uploads `desktop-linux-x86_64` / `desktop-windows-x86_64`.
  4. `release` (needs `check`, `binaries`, `desktop`) — downloads only `pattern: desktop-*`
     (so internal binaries never reach the release), writes `SHA256SUMS.txt`
     (`sha256sum *`), extracts the `CHANGELOG.md` section with
     `scripts/changelog_section.py`, then `gh release create` (or `upload --clobber` +
     `edit --notes-file` on re-run).
  5. `release-macos.yml` (separate, non-blocking) — builds the backend binary + `dmg` only
     (`npm run dist -- --mac dmg`), verifies the ad-hoc signature by mounting the dmg,
     waits for the GitHub Release, uploads `Salfa-<v>-arm64.dmg` and replaces the
     `SHA256SUMS.txt` with a refreshed copy (`--clobber`). A stalled arm64 runner queue can
     never block the Linux/Windows release — re-run or dispatch this workflow with the tag
     from the Actions tab.
  6. **Never delete older GitHub Releases automatically** (or their tags). Releases are only
     removed when the maintainer explicitly asks for that in a request.
- **In-app desktop update** (`desktop/updater.js`, also documented in
  [12-changes-review-update.md](architecture/12-changes-review-update.md)): the shell checks
  `releases/latest` via the backend (`mode: "desktop"`, `desktop_asset_for_platform()` in
  `update.py`), downloads the single installer for its platform over HTTPS from GitHub only,
  verifies `SHA256SUMS.txt` (or the asset digest), stages it and launches the installer,
  which waits for the app to exit, installs and relaunches:
  - Windows: spawns `Salfa-Setup-<v>.exe` directly with `--updated /S --force-run`; the NSIS
    installer waits for the old app, installs silently and launches the new version itself
    (no PowerShell helper).
  - Linux: helper atomically replaces the `$APPIMAGE` file and relaunches it.
  - macOS: helper mounts the `.dmg` with `hdiutil`, stages `Salfa.app` with `ditto`, swaps
    the bundle and `open -n`s it, restoring the old bundle on failure.
  Asset names above must match `desktop_asset_for_platform()` and
  `desktop/updater.js::assetAllowedForPlatform`; keep both in sync when renaming.
- **Other installs** — a git checkout updates through Settings → Update (fast-forward +
  rebuild + restart). Source installs can also `git pull` manually.

## Local build and verification

```sh
./scripts/build-release.sh --binary                   # web UI + wheel/sdist + dist-bin/salfa-linux-x86_64
./scripts/build-desktop.sh --linux AppImage           # desktop/dist/Salfa-<v>-x86_64.AppImage
(cd desktop && node --test updater.test.cjs)          # updater URL/asset/checksum units
cd e2e && xvfb-run -a node ../scripts/smoke-desktop.mjs "$PWD/../desktop/dist/Salfa-<v>-x86_64.AppImage"
```

The smoke test launches the packaged AppImage under Xvfb through Playwright's `_electron`,
checks `/api/health`, the injected local token, the custom window controls, the updater
preload bridge (`installUpdate` / `onUpdateProgress`), then closes the app and asserts the
backend stopped.

`./scripts/build-release.sh` without `--binary` builds only the wheel/sdist into `dist/`.
On Linux PyInstaller needs `objdump` (`binutils`).

## Cut a release — step by step

1. **Sync and pick the version**

   ```bash
   git switch main
   git pull --ff-only
   git status                      # must be clean
   python3 scripts/bump_version.py 0.9.0     # or: patch | minor | major
   ```

2. **Write the changelog entry** — move `## [Unreleased]` notes into
   `## [0.9.0] - YYYY-MM-DD`; the release job extracts that section.

3. **Commit and tag**

   ```bash
   git add -A
   git commit -m "release: v0.9.0"
   git tag -a v0.9.0 -m "Salfa v0.9.0"
   git push origin main
   git push origin v0.9.0
   ```

4. **Watch the workflow** — Actions → *Release*. `check` → `binaries` → `desktop` →
   `release`; the macOS job attaches the dmg shortly after.

5. **Verify the release page** — the assets should be exactly:
   - `Salfa-Setup-<version>.exe`
   - `Salfa-<version>-arm64.dmg`
   - `Salfa-<version>-x86_64.AppImage`
   - `SHA256SUMS.txt`

   Verify a checksum with `sha256sum -c SHA256SUMS.txt` after downloading into one folder.

6. **Smoke test an update** — install the previous desktop release, then use
   Settings → Update in the new build: it must show current version + last check, download
   the single installer with a progress bar, close and reopen on the new version.

## Optional next steps

- **Code signing** — macOS builds are ad-hoc signed (`codesign --force --sign -` and
  `mac.identity: "-"` + `hardenedRuntime: false`), which avoids the “damaged” error but still
  shows the Gatekeeper prompt for browser downloads; notarization needs a paid Apple
  Developer ID. Windows installers/binaries are unsigned (SmartScreen). Add `CSC_LINK` /
  `CSC_KEY_PASSWORD` and remove `identity: "-"`/`notarize` accordingly to sign.
- **PyPI** — the wheel builds in CI; publishing via trusted publishing would enable
  `pip install salfa` for source-independent installs. Not enabled.
- **Linux arm64** — add an arm64 runner matrix entry and `desktop_asset_for_platform` /
  updater asset pattern if desired.

## Troubleshooting the workflow

| Symptom | Cause / fix |
| --- | --- |
| `Tag vX does not match __version__ Y` | Bump with `scripts/bump_version.py`, commit, delete/re-push the tag. |
| Wheel check `missing salfa/web_dist/index.html` | Frontend copy step failed — check `npm run build` log and that `frontend/package-lock.json` is committed. |
| PyInstaller `objdump is required` | Use `ubuntu-22.04` or install `binutils`. |
| Binary smoke test fails at `/api/health` | Usually a missing hidden import (`packaging/salfa.spec`) or frozen-mode bug; reproduce locally with `./scripts/build-release.sh --binary`. On Windows also check `collect_all("winpty")` includes `OpenConsole.exe`/`conpty.dll`/`winpty*.dll` for the terminal. |
| Windows binary fails on first Run with missing DLL/exe | `pywinpty` native payload was not collected — the spec collects `winpty` when `sys.platform == "win32"`. |
| macOS arm64 runner unavailable | Separate workflow, doesn't block the release; re-run it or dispatch with the tag. Labels: `macos-15` / `macos-26` are arm64. |
| Windows checkout fails on `aux.py`-style names | Windows reserved device names are rejected by `test_no_windows_reserved_file_names_in_repo`; rename the file. |
| Windows banner `UnicodeEncodeError` | `cli.reconfigure_stdio()` forces UTF-8 — keep it. |
