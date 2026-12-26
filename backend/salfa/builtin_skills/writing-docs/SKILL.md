---
name: writing-docs
description: Write READMEs, guides and comments that a new developer can actually follow.
version: 1.0.0
origin: builtin
---

# Writing Docs

Use when asked to write or update a README, setup guide, API doc or code comments.

## README skeleton

1. **One line** describing what the project is and who it is for.
2. **Requirements** — exact runtimes and versions (Python, Node, system tools).
3. **Quick start** — copy-paste commands from clone to running, in order. Include the URL/port to open and how to stop it.
4. **Configuration** — a compact table of the important settings, their defaults and where they live.
5. **Development / tests** — how to run the test suite and the dev server; any lint/typecheck commands.
6. **Troubleshooting** — the two or three failures a newcomer actually hits.

Keep it start-focused. Architecture essays go in `docs/` when the reader needs them, not in the first screen.

## Rules

- **Verify every command** on a clean checkout (or a fresh directory) before publishing it. A README command that fails is worse than no README.
- Write in the present tense, address the reader as "you", keep sentences short.
- Show real output where it helps ("You should see `Listening on http://127.0.0.1:8788`").
- Document windows-specific steps when the project is cross-platform (PowerShell syntax, path differences).
- Comments explain *why*, not *what*. Delete stale comments rather than letting them lie.
- No secrets, internal hostnames or personal paths in docs or examples — use placeholders.
