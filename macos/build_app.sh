#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PKG_DIR="$REPO_ROOT/macos/GeminiMCPApp"
LOCALES_DIR="$REPO_ROOT/desktop/locales"

VERSION=""
OUTPUT_DIR="$REPO_ROOT/dist"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--version <X.Y.Z>] [--output-dir <dir>]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "$VERSION" ]]; then
  VERSION="$(python3 -c '
import pathlib, re
text = pathlib.Path("'"$REPO_ROOT/pyproject.toml"'").read_text(encoding="utf-8")
m = re.search(r"(?m)^\s*version\s*=\s*\"([^\"]+)\"", text)
print(m.group(1) if m else "0.0.0")
')"
fi

VERSION="${VERSION#v}"
VERSION="${VERSION#V}"
SHORT_VERSION="$(printf '%s' "$VERSION" | grep -Eo '^[0-9]+\.[0-9]+\.[0-9]+' || true)"
if [[ -z "$SHORT_VERSION" ]]; then
  SHORT_VERSION="0.0.0"
fi

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR_ABS="$(cd "$OUTPUT_DIR" && pwd)"

echo "[1/4] Building SwiftPM release target GeminiMCPApp..."
swift build -c release --package-path "$PKG_DIR"
BIN_DIR="$(swift build -c release --show-bin-path --package-path "$PKG_DIR")"
BIN_PATH="$BIN_DIR/GeminiMCPApp"

if [[ ! -f "$BIN_PATH" ]]; then
  echo "Compiled binary not found at $BIN_PATH" >&2
  exit 1
fi

STAGE_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/gcu-mac-app-XXXXXX")"
trap 'rm -rf "$STAGE_ROOT"' EXIT

PKG_FOLDER_NAME="Open-Computer-Use-v${VERSION}-macOS-Beta"
PACKAGE_DIR="$STAGE_ROOT/$PKG_FOLDER_NAME"
APP_BUNDLE="$PACKAGE_DIR/Open Computer Use.app"
CONTENTS_DIR="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_LOCALES="$CONTENTS_DIR/Resources/locales"

mkdir -p "$MACOS_DIR" "$RESOURCES_LOCALES"
cp "$REPO_ROOT/LICENSE" "$PACKAGE_DIR/LICENSE"

echo "[2/4] Assembling Open Computer Use.app bundle..."
cp "$BIN_PATH" "$MACOS_DIR/GeminiMCPApp"
chmod 755 "$MACOS_DIR/GeminiMCPApp"

cp "$LOCALES_DIR"/*.json "$RESOURCES_LOCALES/"
chmod 644 "$RESOURCES_LOCALES"/*.json
if [[ -f "$REPO_ROOT/mcp-endpoint.example.json" ]]; then
  cp "$REPO_ROOT/mcp-endpoint.example.json" "$PACKAGE_DIR/mcp-endpoint.example.json"
  cp "$REPO_ROOT/mcp-endpoint.example.json" "$CONTENTS_DIR/Resources/mcp-endpoint.example.json"
  chmod 644 "$PACKAGE_DIR/mcp-endpoint.example.json" "$CONTENTS_DIR/Resources/mcp-endpoint.example.json"
fi

cat > "$CONTENTS_DIR/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>Open Computer Use</string>
  <key>CFBundleExecutable</key>
  <string>GeminiMCPApp</string>
  <key>CFBundleIdentifier</key>
  <string>com.sakura.opencomputeruse</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Open Computer Use</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${SHORT_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

echo "[3/4] Ad-hoc signing & verifying Open Computer Use.app..."
codesign --force --deep --sign - "$APP_BUNDLE"
codesign --verify --deep --strict "$APP_BUNDLE"

cat > "$PACKAGE_DIR/README-macOS.md" <<EOF
# Open Computer Use v${VERSION} (macOS)

## 1. First-Launch Quarantine Removal
Because this macOS app is signed Ad-hoc without Apple Notarization, remove Gatekeeper quarantine after dragging \`Open Computer Use.app\` into \`/Applications\`:

\`\`\`bash
xattr -cr "/Applications/Open Computer Use.app"
\`\`\`

## 2. Prerequisites (\`uv\`)
Install \`uv\` if not already installed:

\`\`\`bash
curl -LsSf https://astral.sh/uv/install.sh | sh
\`\`\`

## 3. Grant macOS Privacy Permissions (TCC)
Open both Privacy panes from the menu bar UI (or run below) and toggle **Open Computer Use** (\`com.sakura.opencomputeruse\`) ON:

1. **Accessibility**: \`open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"\`
2. **Screen Recording**: \`open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"\`

## 4. Cold-Start Config & Optional Visual Icon Anchors (\`click_icon\`)
- Missing \`mcp-endpoint.json\` is auto-generated safely on first launch (see included \`mcp-endpoint.example.json\` for customization).
- \`click_icon\` uses \`opencv-python-headless\` when installed (optional on macOS: \`uv sync --extra vision\` or \`pip install "open-computeruse[vision]"\`). If omitted, the service still starts cleanly and falls back gracefully with \`VISUAL_ANCHOR_UNAVAILABLE\`.

## 5. Offline & Live Diagnostics (\`--mac-doctor\`)
Use the **Run --mac-doctor & Copy** button inside the menu bar popover, or run directly in Terminal:

\`\`\`bash
uvx open-computeruse --mac-doctor
\`\`\`
EOF

ZIP_NAME="${PKG_FOLDER_NAME}.zip"
ZIP_PATH="$OUTPUT_DIR_ABS/$ZIP_NAME"
rm -f "$ZIP_PATH"

echo "[4/4] Archiving with ditto..."
ditto -c -k --keepParent "$PACKAGE_DIR" "$ZIP_PATH"

if unzip -l "$ZIP_PATH" | grep -Eq '(/\.git/|__pycache__/|\.pyc$|\.DS_Store$)'; then
  echo "ERROR: Prohibited files found inside $ZIP_PATH" >&2
  exit 1
fi

echo "Built macOS archive: $ZIP_PATH"
