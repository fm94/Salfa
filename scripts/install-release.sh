#!/usr/bin/env sh
# Install the latest standalone Salfa binary from GitHub Releases (no Python or Node needed).
#
#   curl -fsSL https://github.com/fm94/Salfa/releases/latest/download/install.sh | sh
#
# Environment overrides: SALFA_BIN_DIR (default ~/.local/bin), SALFA_DOWNLOAD_BASE (mirror/self-test).
set -eu

REPO="fm94/Salfa"
BASE="${SALFA_DOWNLOAD_BASE:-https://github.com/$REPO/releases/latest/download}"
BIN_DIR="${SALFA_BIN_DIR:-$HOME/.local/bin}"

say() { printf '\033[1;35m▸\033[0m %s\n' "$1"; }
fail() { printf '\033[1;31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

OS="$(uname -s)"
ARCH="$(uname -m)"
case "$OS" in
  Linux) PLATFORM=linux ;;
  Darwin) PLATFORM=macos ;;
  *) fail "unsupported OS: $OS — on Windows run install.ps1 (https://github.com/$REPO/releases/latest/download/install.ps1) or download salfa-windows-x86_64.exe" ;;
esac
case "$ARCH" in
  x86_64|amd64) ARCH=x86_64 ;;
  arm64|aarch64) ARCH=arm64 ;;
  *) fail "unsupported architecture: $ARCH" ;;
esac
if [ "$PLATFORM" = linux ] && [ "$ARCH" != x86_64 ]; then
  fail "no prebuilt Linux $ARCH binary is published — install the Python wheel or build from source (see README)"
fi
if [ "$PLATFORM" = macos ] && [ "$ARCH" = x86_64 ]; then
  fail "no prebuilt Intel macOS binary is published — install the Python wheel or build from source (see README); Apple Silicon Macs use salfa-macos-arm64"
fi
ASSET="salfa-${PLATFORM}-${ARCH}"

command -v curl >/dev/null 2>&1 || fail "curl is required"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT INT TERM
say "Downloading $ASSET from GitHub Releases"
curl -fsSL "$BASE/$ASSET" -o "$TMP/$ASSET" || fail "download failed: $BASE/$ASSET"
curl -fsSL "$BASE/SHA256SUMS.txt" -o "$TMP/SHA256SUMS.txt" || fail "could not download SHA256SUMS.txt — refusing to install without checksum verification"
LINE="$(awk -v a="$ASSET" 'length($1)==64 && ($2==a || $2=="*"a) {print; exit}' "$TMP/SHA256SUMS.txt")"
if [ -z "$LINE" ]; then
  fail "SHA256SUMS.txt does not list $ASSET — refusing to install without checksum verification"
fi
printf '%s\n' "$LINE" > "$TMP/asset.sha256"
say "Verifying SHA-256 checksum"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$TMP" && sha256sum -c asset.sha256 >/dev/null) || fail "checksum verification failed for $ASSET"
elif command -v shasum >/dev/null 2>&1; then
  (cd "$TMP" && shasum -a 256 -c asset.sha256 >/dev/null) || fail "checksum verification failed for $ASSET"
else
  fail "neither sha256sum nor shasum is available — cannot verify the download"
fi

mkdir -p "$BIN_DIR"
if command -v install >/dev/null 2>&1; then
  install -m 755 "$TMP/$ASSET" "$BIN_DIR/salfa"
else
  cp "$TMP/$ASSET" "$BIN_DIR/salfa"
  chmod 755 "$BIN_DIR/salfa"
fi
if [ "$PLATFORM" = macos ]; then
  # downloaded files carry the quarantine flag; unsigned binaries need it cleared once
  xattr -d com.apple.quarantine "$BIN_DIR/salfa" 2>/dev/null || true
fi

say "Installed $("$BIN_DIR/salfa" --version 2>/dev/null || echo "salfa") -> $BIN_DIR/salfa"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) printf '\n  %s is not on your PATH. Add this to your shell profile:\n    export PATH="%s:$PATH"\n' "$BIN_DIR" "$BIN_DIR" ;;
esac
cat <<EOF

  Salfa is ready.

  Start it:    salfa serve      (opens http://127.0.0.1:8788)
  Health:      salfa doctor
  Data:        ~/.salfa (keep it across updates)
  Update:      re-run this installer — it replaces the binary with the latest release
EOF
