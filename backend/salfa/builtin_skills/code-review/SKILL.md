---
name: code-review
description: Review code changes for bugs, risks and maintainability, with concrete fixes.
version: 1.0.0
origin: builtin
---

# Code Review

Use when asked to review a diff, a branch, a pull request or a file before merging.

## Workflow

1. **See the whole change first.** Run `git diff --stat` and `git log --oneline -n 5` against the base branch. Read the commit messages — intent matters when judging the code.
2. **Read the changed files in context**, not only the hunks. A hunk that looks fine can break a caller three files away. Search for usages of changed functions before commenting.
3. **Check behaviour, then style.** In order: correctness (off-by-one, null/empty, error paths, concurrency, resource leaks), security (injection, path traversal, secrets, authz), performance (N+1, quadratic loops), API compatibility (breaking changes for callers), tests (do they cover the new behaviour and the failure path?), naming and structure.
4. **Verify suspicions before reporting.** Reproduce with a quick command/test when the repo allows it. A confirmed finding beats five speculative ones.

## Reporting

Group findings by severity:

- **Blocking** — a bug, data loss, security hole, broken build.
- **Should fix** — likely wrong in some real cases, missing test for a tricky path.
- **Nit** — naming, style, small readability wins. Keep these short.

Each finding: `file:line` → what happens → why it matters → a concrete suggested fix (code snippet when useful). Do not pad the review: if the change is good, say so and list what you verified.

## Pitfalls

- Don't report style as blocking.
- Don't demand abstractions for one use site.
- Do check that new code paths actually have error handling, and that config/defaults don't silently break existing users.
