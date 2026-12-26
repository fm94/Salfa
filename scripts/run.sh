#!/usr/bin/env sh
# Start Salfa (backend + web UI). Extra arguments go to `salfa serve`.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/backend/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "backend/.venv is missing — run ./scripts/install.sh first." >&2
  exit 1
fi
exec "$PY" -m salfa serve "$@"
