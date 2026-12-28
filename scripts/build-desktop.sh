#!/usr/bin/env bash
# Build Salfa desktop installers locally for the current OS.
#
#   ./scripts/build-desktop.sh                    # default targets for this OS
#   ./scripts/build-desktop.sh --linux AppImage   # pass electron-builder args through
#
# Copies the standalone salfa binary into desktop/bin (SALFA_BIN overrides the source;
# default: dist-bin/salfa-<os>-<arch> from scripts/build-release.sh --binary, else `salfa`
# from PATH), then runs electron-builder in desktop/. Output: desktop/dist/.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DESKTOP="$ROOT/desktop"
OS="$(uname -s)"
ARCH="$(uname -m)"

case "$OS" in
  Linux) BIN_NAME="salfa"; DEFAULT_BIN="$ROOT/dist-bin/salfa-linux-x86_64" ;;
  Darwin)
    BIN_NAME="salfa"
    if [ "$ARCH" = "arm64" ]; then DEFAULT_BIN="$ROOT/dist-bin/salfa-macos-arm64"; else DEFAULT_BIN="$ROOT/dist-bin/salfa-macos-x86_64"; fi
    ;;
  MINGW*|MSYS*|CYGWIN*) BIN_NAME="salfa.exe"; DEFAULT_BIN="$ROOT/dist-bin/salfa-windows-x86_64.exe" ;;
  *) echo "error: unsupported OS $OS" >&2; exit 1 ;;
esac

BIN="${SALFA_BIN:-}"
if [ -z "$BIN" ]; then
  if [ -f "$DEFAULT_BIN" ]; then BIN="$DEFAULT_BIN"; else BIN="$(command -v "$BIN_NAME" || true)"; fi
fi
if [ -z "$BIN" ] || [ ! -f "$BIN" ]; then
  echo "error: no Salfa binary found. Run ./scripts/build-release.sh --binary first, or set SALFA_BIN=/path/to/salfa." >&2
  exit 1
fi

echo "▸ Backend binary: $BIN -> desktop/bin/$BIN_NAME"
mkdir -p "$DESKTOP/bin"
cp "$BIN" "$DESKTOP/bin/$BIN_NAME"
chmod +x "$DESKTOP/bin/$BIN_NAME" 2>/dev/null || true

cd "$DESKTOP"
if [ ! -d node_modules ]; then
  npm ci --no-fund --no-audit || npm install --no-fund --no-audit
fi
npm run dist -- "$@"
echo "▸ Desktop installers in desktop/dist/:"
ls -1 "$DESKTOP/dist" | grep -Ev '^(linux-unpacked|win-unpacked|mac|builder-|.*\.yml$|.*\.blockmap$)' || true
