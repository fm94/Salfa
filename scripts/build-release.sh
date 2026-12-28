#!/usr/bin/env bash
# Build Salfa release artifacts locally: web UI → wheel + sdist (+ optional standalone binary).
#
# Usage: ./scripts/build-release.sh [--binary] [--skip-frontend]
#   --binary         also build the standalone executable with PyInstaller (needs pyinstaller)
#   --skip-frontend  reuse the existing frontend/dist instead of rebuilding it
#
# Outputs: dist/salfa-<version>-*.whl, dist/salfa-<version>.tar.gz and (with --binary)
#          dist-bin/salfa-<os>-<arch>[.exe].  CI does the same in .github/workflows/release.yml.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
BINARY=0
SKIP_FE=0
for arg in "$@"; do
  case "$arg" in
    --binary) BINARY=1 ;;
    --skip-frontend) SKIP_FE=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;35m▸\033[0m %s\n' "$1"; }
die() { printf '\033[1;31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || PY=python

if [ "$SKIP_FE" = 0 ]; then
  command -v npm >/dev/null 2>&1 || die "npm is required to build the web UI (or pass --skip-frontend if frontend/dist exists)"
  say "Building the web UI (npm ci + npm run build)"
  (cd frontend && (npm ci --no-fund --no-audit --silent 2>/dev/null || npm install --no-fund --no-audit --silent) && npm run build --silent)
fi
[ -f frontend/dist/index.html ] || die "frontend/dist is missing — run without --skip-frontend"
say "Copying the web UI into the package (backend/salfa/web_dist)"
rm -rf backend/salfa/web_dist
cp -r frontend/dist backend/salfa/web_dist

say "Building wheel + sdist"
rm -rf dist
mkdir -p dist
"$PY" -m build backend --outdir dist >/dev/null 2>&1 || die "python -m build failed — install it: $PY -m pip install build"
ls -1 dist

if [ "$BINARY" = 1 ]; then
  "$PY" -c "import PyInstaller" >/dev/null 2>&1 || die "PyInstaller is not installed — $PY -m pip install pyinstaller"
  say "Building the standalone binary (PyInstaller)"
  rm -rf dist-bin
  "$PY" -m PyInstaller packaging/salfa.spec --noconfirm --distpath dist-bin --workpath build/pyinstaller >/dev/null
  OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
  case "$OS" in
    linux*) OS=linux ;;
    darwin*) OS=macos ;;
  esac
  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64|amd64) ARCH=x86_64 ;;
    arm64|aarch64) ARCH=arm64 ;;
  esac
  if [ -f dist-bin/salfa.exe ]; then
    mv dist-bin/salfa.exe "dist-bin/salfa-${OS}-${ARCH}.exe"
  elif [ -f dist-bin/salfa ]; then
    mv dist-bin/salfa "dist-bin/salfa-${OS}-${ARCH}"
  else
    die "PyInstaller did not produce dist-bin/salfa"
  fi
  say "Binary built in dist-bin/ ($(ls dist-bin/salfa-* 2>/dev/null || echo missing))"
fi

say "Done. Version $("$PY" -c "import re,sys; print(re.search(r'__version__ = \"([^\"]+)\"', open('backend/salfa/__init__.py').read()).group(1))")"
