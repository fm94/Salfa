---
name: refactoring
description: Restructure code safely in small, verified steps without changing behaviour.
version: 1.0.0
origin: builtin
---

# Refactoring

Use when code is hard to change, duplicated, or needs a clearer shape before a feature.

## Rules

1. **Start from green.** Run the relevant tests (and build/typecheck) before touching anything so you know what "unchanged behaviour" means.
2. **Small steps, each verified.** Rename → run tests; extract function → run tests; move code → run tests. If a step breaks something, you know exactly what caused it.
3. **Separate refactoring from behaviour changes.** Don't mix a refactor with a feature or bug fix in the same change unless the repo has no tests to protect you.
4. **Refactor toward a concrete goal**: remove duplication that already caused a bug, split a function that is hard to test, make a dependency injectable. Avoid speculative abstraction with a single caller.
5. **Preserve public contracts** unless the task explicitly allows breaking them. When you must change an API, update every caller and its tests.
6. **Delete dead code** you replaced instead of leaving it commented out.

## Checklist

- [ ] Tests pass before and after each step
- [ ] No behaviour change snuck in (diff review confirms)
- [ ] Public API and file layout still make sense
- [ ] New names describe intent, not implementation
