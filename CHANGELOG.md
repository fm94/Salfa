# Changelog

All notable changes to Salfa are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and releases use
[Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`, with `-rc1`/`-beta.1` suffixes
for prereleases. The version has a single source of truth — `__version__` in
`backend/salfa/__init__.py` — bumped with `python3 scripts/bump_version.py` (see
[RELEASING.md](docs/RELEASING.md)).

## [Unreleased]

## [0.1.0] - 2026-12-28

First public release.

### Added

- **Cache-first agent framework** with a from-scratch agent loop: frozen prompt epoch
  (system prompt + tool schemas reused byte-for-byte), append-only history, structured
  checkpoint compaction, parallel read-only tool batches, repeated-call guardrail, verify
  nudge, graceful step-budget wrap-up, structured-output repair, head+tail output spill.
- **Tools**: `shell`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `ask_user`,
  `memory`, `skill_view`, `web_search`, `web_extract`; custom YAML tools and MCP servers via
  the `salfa tool` CLI bridge; multi-root workspace folders reachable from every file tool.
- **Web GUI** (React 19 + Vite): chat with one collapsible thinking section per turn, live
  streaming, approvals, steering/queueing, quick chats; Files tab (CodeMirror editor, search,
  quick open), Changes tab (per-hunk accept/reject), Review tab (branches/stashes/history),
  Workflow editor, Debug capture, Agents/Tools/MCP/Skills/Memory/Settings pages, phone-ready
  layout.
- **Providers**: OpenAI-compatible endpoints, Anthropic, GitHub Copilot (device-flow sign-in),
  mock; reasoning-effort switching mid-chat; zero-data-retention header for CommandCode;
  per-purpose models for title/compaction/reflection; session cost tracking (provider-reported
  → model pricing → models.dev catalog).
- **Agents, workflows, memory, skills & learning**: agent profiles, stage-graph workflows,
  Hermes-compatible `MEMORY.md`/`USER.md`, `SKILL.md` skills (built-in pack + install from
  git/zip/folder), background reflection with auto/suggest/off modes and undo.
- **Persistence & self-update**: SQLite + YAML/Markdown under `~/.salfa`, token auth, remote
  GUI access, git-checkout self-update.
- **Distribution**: standalone binaries for Linux x86_64, macOS arm64 (Apple Silicon) and
  Windows x86_64; Python wheel + sdist bundling the web UI (works on Intel macOS, Linux arm64
  and any Python ≥ 3.11 platform); one-line installers
  (`install.sh` / `install.ps1`); GitHub Actions CI and release workflows.

[Unreleased]: https://github.com/fm94/Salfa/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/fm94/Salfa/releases/tag/v0.1.0
