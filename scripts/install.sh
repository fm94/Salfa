#!/usr/bin/env sh
# Salfa installer for Linux and macOS.
# Creates backend/.venv, installs the Python package and builds the web UI.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

say() { printf '\033[1;35m▸\033[0m %s\n' "$1"; }
fail() { printf '\033[1;31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

# --- Python ---------------------------------------------------------------
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || fail "python3 was not found. Install Python 3.11+ and re-run."
"$PY" - <<'EOF' || fail "Python 3.11 or newer is required (found $($PY --version 2>&1))."
import sys
raise SystemExit(0 if sys.version_info >= (3, 11) else 1)
EOF
say "Using $($PY --version)"

say "Creating virtual environment at backend/.venv"
if [ ! -x backend/.venv/bin/python ] && command -v uv >/dev/null 2>&1; then
  uv venv --quiet backend/.venv
else
  "$PY" -m venv backend/.venv
fi
VENV_PY="$ROOT/backend/.venv/bin/python"
[ -x "$VENV_PY" ] || fail "Could not create backend/.venv — install Python 3.11+ with the venv module."
say "Installing the salfa package (editable)"
if "$VENV_PY" -m pip --version >/dev/null 2>&1; then
  "$VENV_PY" -m pip install --quiet --upgrade pip
  "$VENV_PY" -m pip install --quiet -e "$ROOT/backend"
elif command -v uv >/dev/null 2>&1; then
  uv pip install --quiet --python "$VENV_PY" -e "$ROOT/backend"
else
  fail "No pip inside backend/.venv and uv is not installed. Install pip or uv (https://docs.astral.sh/uv/) and re-run."
fi
say "Installed: $("$VENV_PY" -m salfa --version 2>/dev/null || echo salfa)"

# --- Frontend -------------------------------------------------------------
if command -v npm >/dev/null 2>&1; then
  say "Installing frontend dependencies (npm install)"
  (cd frontend && npm install --no-fund --no-audit --silent)
  say "Building the web UI (npm run build)"
  (cd frontend && npm run build --silent)
else
  printf '\033[1;33m! npm was not found — the web UI was not built.\033[0m\n'
  printf '  Install Node.js 20+ and run:  cd frontend && npm install && npm run build\n'
fi

# --- CLI shim -------------------------------------------------------------
mkdir -p "$HOME/.local/bin"
ln -sf "$ROOT/backend/.venv/bin/salfa" "$HOME/.local/bin/salfa" 2>/dev/null || true

cat <<EOF

  Salfa is ready.

  Start it:        ./scripts/run.sh        (or: backend/.venv/bin/salfa serve)
  CLI on PATH:     ~/.local/bin/salfa      (add it to PATH if needed)
  Health check:    backend/.venv/bin/salfa doctor

  Then open http://127.0.0.1:8788 and add a provider in Settings → Providers.
EOF
