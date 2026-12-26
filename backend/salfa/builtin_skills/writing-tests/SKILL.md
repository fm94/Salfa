---
name: writing-tests
description: Write tests that catch regressions — behaviour, edge cases, and real runs.
version: 1.0.0
origin: builtin
---

# Writing Tests

Use when adding tests for new behaviour, fixing a bug, or improving a weak suite.

## Workflow

1. **Find the test framework and conventions first.** Look for `pytest.ini`/`pyproject.toml`, `vitest.config`, `jest.config`, existing test files next to the code. Match the style and helpers already there — do not introduce a second framework.
2. **Test behaviour through the public interface.** Arrange the smallest state that produces the behaviour, act, assert the observable result. Avoid asserting private internals unless there is no alternative.
3. **Cover the edges that break in production:** empty input, missing fields, boundary values, unicode, error paths, concurrency if relevant, and the regression that motivated the test.
4. **Name tests by behaviour** (`test_rejects_path_that_escapes_workdir`), not by method name. One behaviour per test makes failures readable.
5. **Run the tests** with the repo's exact command. A test that was never executed is not a test. For flaky or timing-dependent code use explicit waits/fakes, not sleeps.
6. **Keep tests fast and deterministic.** No network, real clock, or real home directory — inject config or use temp dirs.

## Pitfalls

- A test that passes before the fix proves nothing about the fix — run it against the old code when feasible.
- Avoid snapshotting entire pages/files unless the repo already does; they fail for harmless reasons.
- Don't delete or skip a failing test to get green; fix the cause or mark it with a clear reason.
