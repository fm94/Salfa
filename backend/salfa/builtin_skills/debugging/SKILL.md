---
name: debugging
description: Systematically find and fix a bug — reproduce, isolate, explain, verify.
version: 1.0.0
origin: builtin
---

# Debugging

Use when a test fails, a program crashes, or behaviour doesn't match expectations.

## Workflow

1. **Reproduce reliably.** Find the smallest command that shows the failure (a test name, a curl, a script). If you cannot reproduce it, collect evidence (logs, versions, inputs) before changing code.
2. **Read the error properly.** The top and bottom of a traceback both matter. Note the exact exception type, file and line, and the data involved.
3. **Form a hypothesis and test it.** Inspect the actual values (print, debugger, logging, REPL) rather than reasoning from assumptions. Change one thing at a time.
4. **Bisect the search space.** Narrow to the smallest failing case: minimal input, one function, one branch. `git bisect` helps when a regression is suspected.
5. **Fix the cause, not the symptom.** If you catch an exception, explain why it happened. Then add a regression test that fails before the fix and passes after it.
6. **Verify.** Re-run the failing case and the surrounding test suite. State clearly what was wrong, what you changed, and how you verified it.

## Pitfalls

- Don't shotgun multiple speculative fixes at once.
- Don't swallow errors with broad `except`/`catch` or disable checks to make tests green.
- Don't leave debug prints or temp files behind.
- Check environment differences (versions, cwd, env vars) before blaming logic.
