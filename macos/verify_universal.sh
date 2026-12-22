#!/usr/bin/env bash
# Strict architecture gate for the universal macOS-Beta asset. On a real Mac,
# lipo reads Mach-O metadata; these checks do not exercise either architecture.
set -euo pipefail

verify_binary() {
  local binary="$1" arches
  if [[ ! -f "$binary" ]]; then
    echo "ERROR: Missing macOS launcher: $binary" >&2
    return 1
  fi
  lipo "$binary" -verify_arch arm64 x86_64
  arches="$(lipo -archs "$binary")"
  case "$arches" in
    "arm64 x86_64"|"x86_64 arm64") ;;
    *) echo "ERROR: Expected exactly arm64 and x86_64, found: $arches" >&2; return 1 ;;
  esac
  echo "Verified universal launcher slices: $arches"
}

case "${1:-}" in
  --binary)
    [[ $# -eq 2 ]]
    verify_binary "$2"
    ;;
  --app)
    [[ $# -eq 2 ]]
    verify_binary "$2/Contents/MacOS/GeminiMCPApp"
    codesign --verify --deep --strict --all-architectures "$2"
    ;;
  --archive)
    [[ $# -eq 3 ]]
    ARCHIVE="$2"
    VERSION="$3"
    [[ "$VERSION" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
    ENTRY="Open-Computer-Use-v${VERSION}-macOS-Beta/Open Computer Use.app/Contents/MacOS/GeminiMCPApp"
    unzip -tq "$ARCHIVE"
    ENTRIES="$(unzip -Z1 "$ARCHIVE")"
    if [[ "$(grep -Fxc -- "$ENTRY" <<< "$ENTRIES" || true)" != 1 ]]; then
      echo "ERROR: Expected exactly one launcher entry in macOS archive" >&2
      exit 1
    fi
    # Extract only the known launcher bytes to a fresh temporary file, never
    # expand arbitrary ZIP paths. Verify the exact bytes intended for delivery.
    TMP_BASE="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
    TMP_VERIFY="$(mktemp -d "$TMP_BASE/ocu-macos-verify-XXXXXX")"
    cleanup_verify() {
      if [[ -d "$TMP_VERIFY" && ! -L "$TMP_VERIFY" && "$(dirname "$TMP_VERIFY")" == "$TMP_BASE" && "$(basename "$TMP_VERIFY")" == ocu-macos-verify-* ]]; then
        rm -rf -- "$TMP_VERIFY"
      fi
    }
    trap cleanup_verify EXIT
    unzip -p "$ARCHIVE" "$ENTRY" > "$TMP_VERIFY/GeminiMCPApp"
    verify_binary "$TMP_VERIFY/GeminiMCPApp"
    ;;
  *) echo "Usage: $0 --binary FILE | --app APP | --archive ZIP VERSION" >&2; exit 2 ;;
esac
