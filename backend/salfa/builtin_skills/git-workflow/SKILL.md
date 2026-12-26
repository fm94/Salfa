---
name: git-workflow
description: Safe, clean Git: inspect before committing, small commits, no surprises.
version: 1.0.0
origin: builtin
---

# Git Workflow

Use when committing, branching, merging, resolving conflicts or inspecting history.

## Rules

1. **Inspect before you write history.** `git status --short` and `git diff` (plus `--staged`) tell you exactly what will be committed. Never commit files you have not looked at.
2. **Commit logical units.** One change per commit, message explains the *why*. Conventional Commits style (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`) when the repo already uses it.
3. **Never rewrite shared history.** No `push --force`, `reset --hard` or `rebase` on branches others may have pulled unless explicitly asked. Leave the working tree clean when you finish.
4. **Protect user work.** Do not run destructive commands (`checkout --`, `clean -fd`, `stash`, `reset --hard`) on a dirty tree without understanding what would be lost. Prefer non-destructive inspection (`git show`, `git diff <ref>`, `git stash list`).
5. **Branching.** Create a branch before starting work on a new feature when the repo's convention asks for it (`git switch -c feat/...`). Keep branches short-lived.
6. **Merge conflicts.** Read both sides, understand intent from the commits involved, keep both behaviours when possible, then run tests.

## Useful inspection commands

- `git log --oneline --graph --decorate -n 20` — recent history.
- `git diff --stat main...HEAD` — what a branch changes.
- `git blame -L 10,40 file` — why a line exists.
- `git show <sha>` — one commit in full.
- `git stash list` / `git stash show -p stash@{0}` — stash contents.

## Pitfalls

- Backticks in a double-quoted `git commit -m "…"` are shell-substituted — use single quotes or a message file.
- Check `.gitignore` before adding new generated files or secrets.
