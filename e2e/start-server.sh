#!/usr/bin/env bash
# Starts an isolated Salfa backend for the E2E suite:
#   - fresh SALFA_HOME at e2e/.home with a mock provider configured
#   - fresh git fixture repo at e2e/.repo (branches, stash, history)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$ROOT/e2e/.home"
REPO="$ROOT/e2e/.repo"

rm -rf "$HOME_DIR" "$REPO"
mkdir -p "$HOME_DIR" "$REPO"

# --- git fixture ------------------------------------------------------------
git -C "$REPO" init -q -b main
git -C "$REPO" config user.email e2e@example.com
git -C "$REPO" config user.name "E2E"
git -C "$REPO" remote add origin https://github.com/e2e/salfa-fixture.git
printf '# E2E Repo\n\nHello world.\n' > "$REPO/README.md"
mkdir -p "$REPO/src"
printf 'export function add(a, b) {\n  return a + b;\n}\n' > "$REPO/src/math.js"
for i in $(seq -w 1 20); do printf 'line %s\n' "$i"; done > "$REPO/notes.txt"
git -C "$REPO" add -A
git -C "$REPO" commit -qm "Initial commit"
git -C "$REPO" checkout -qb feature/calc
printf 'export function add(a, b) {\n  // sum two numbers\n  return a + b;\n}\n\nexport function mul(a, b) {\n  return a * b;\n}\n' > "$REPO/src/math.js"
printf 'node_modules\ndist\n' > "$REPO/.gitignore"
git -C "$REPO" add -A
git -C "$REPO" commit -qm "Add multiply helper"
git -C "$REPO" checkout -q main
printf 'export function add(a, b) {\n  return a + b;\n}\n\nexport function sub(a, b) {\n  return a - b;\n}\n' > "$REPO/src/math.js"
git -C "$REPO" commit -qam "Add subtract helper"
printf 'stashed change\n' >> "$REPO/README.md"
git -C "$REPO" stash -q

# --- config with the mock provider -------------------------------------------
cat > "$HOME_DIR/config.yaml" <<'YAML'
model:
  provider: mock
  model: mock
agent:
  # deterministic mock turn shapes: the post-edit verification reminder is covered by backend
  # tests; e2e specs keep every turn to its scripted reply
  verify_nudge: false
update:
  # the daily background check is covered by backend tests; keep the fixture deterministic
  auto_check: false
providers:
  mock:
    name: Mock (E2E)
    type: mock
    base_url: ''
    enabled: true
    models:
      - id: mock
        context_window: 128000
        max_tokens: 8000
        reasoning: none
        pricing:
          input_per_m: 1.0
          cached_input_per_m: 0.1
          output_per_m: 2.0
YAML

# Ignore any inherited PYTHONPATH (e.g. a different tool's venv) — the E2E server must run
# with the project's backend venv dependencies only.
unset PYTHONPATH
export SALFA_HOME="$HOME_DIR"
export SALFA_NO_OPEN=1
cd "$ROOT"
exec "$ROOT/backend/.venv/bin/python" -m salfa serve --port 8792 --no-open --home "$HOME_DIR" --log-level warning
