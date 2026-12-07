# Open Computer Use MCP (`v3.0.1`)

[中文版 README](README.md) · [Releases](https://github.com/Sakura-0311/open-computeruse/releases/latest) · [PyPI (`open-computeruse`)](https://pypi.org/project/open-computeruse/)

Cross-platform **Windows & macOS** Computer Use MCP server powered by the **`v3.0.1` Ultra-Lean Architecture** (11 core tools, compact line-oriented UIA/DOM DSL, background-first mouse-free control, local OCR, zero-token Playbook replay, client-side OpenCV icon anchors, and `cdp_attach` browser bridge) with **OAuth 2.1 + PKCE**, window leases, password-field redaction, destructive-delete confirmations, and hardware `Esc` / `Ctrl+Alt+F11` emergency stop.

---

## Windows & macOS Native Capabilities Matrix

| Capability | Windows Native Backend | macOS Native Backend (macOS 13+) |
| --- | --- | --- |
| **Screen Capture** | Windows Graphics Capture (`windows-capture` WGC) | `ScreenCaptureKit` / CoreGraphics |
| **Accessibility / UI Tree** | Windows UI Automation (`UIA` + isolated background worker) | macOS `AXUIElement` native tree |
| **Local OCR (`click_text` / `wait_text`)** | WinRT OCR / RapidOCR | Apple Vision Framework (`VNRecognizeTextRequest`) |
| **Visual Icon Anchors (`click_icon`)** | Built-in `opencv-python-headless` multi-scale NCC | Optional `[vision]` extra (graceful `VISUAL_ANCHOR_UNAVAILABLE` if omitted) |
| **Desktop Tray / Menu Bar App** | C# WPF `Gemini MCP.exe` (9-language switcher + SHA256 updater) | SwiftUI Menu Bar `Open Computer Use.app` (`--mac-doctor` + TCC setup) |
| **Browser Automation** | `browser_batch` isolated sandbox + policy-gated Chrome/Edge `cdp_attach` | `browser_batch` isolated sandbox + policy-gated Chromium `cdp_attach` |
| **Security Guardrails** | Window Lease, `foreground_input` mutex, `IsPassword` redaction, `Ctrl+Alt+F11` / `Esc` | Window Lease, `AXSecureTextField` redaction, TCC deep-links, `Esc` emergency stop |
| **Local Config & State** | Project `.state/` & `%LOCALAPPDATA%\GeminiComputerUse*` | `~/Library/Application Support/GeminiComputerUse*` (or `.state/`) |

---

## v3.0.1 Core Features

1. **`gemini_v1_lean` 11-Tool Mode (Default)**:
   - Reduces exposed MCP schemas from 67 tools down to **11 core tools** (~21 KB total schema, ~75% reduction), routing extended tools cleanly on demand via `call_extended_tool`. Set `GEMINI_MCP_TOOL_PROFILE=full` if you need all tools exposed upfront.
   - **Background-First, Non-Mouse Default**: `select_and_observe(target="match")` defaults to `background=true` without stealing foreground focus or grabbing the mouse; `batch_actions` natively executes `background_invoke`, `background_toggle`, `background_expand_collapse`, `background_set_value`, `background_scroll`, and background `click_element`.
2. **Zero-Screenshot UIA/DOM DSL & On-Demand Vision Fallback**:
   - Returns ultra-compact line-oriented UIA DSL and incremental `uia_delta` by default; compressed WebP screenshots attach only when UIA is weak (`<= 2` effective controls) or `need_vision=true`.
3. **Local OCR Click & Wait (`click_text` / `wait_text`)**:
   - Uses native WinRT OCR / macOS Vision OCR locally without uploading images to match and click/wait on text.
4. **Playbook Recording, Compilation & Zero-Token Replay (`playbook`)**:
   - Buffers non-password session steps (`playbook_hint` at threshold), compiles parameterized `{{var}}` templates via longest-first substitution, replays up to 50 steps with zero intermediate LLM tokens, and provides `heal_context` + `patch_step` + `resume_from` recovery on failure.
5. **Event-Driven Adaptive Waiting (`wait_mode="adaptive"`)**:
   - Uses `25ms` UIA readiness probes and `100ms` OCR/icon readiness probes, eliminating fixed `settle_ms` sleeps.
6. **Real Browser CDP Bridge (`browser_batch`)**:
   - Runs sandboxed steps in `mode="isolated"` by default; when policy-enabled (`allow_cdp_attach: true` or `GEMINI_MCP_ALLOW_CDP_ATTACH=1`), supports `mode="cdp_attach"` over loopback (`127.0.0.1` / `localhost` / `[::1]`) while strictly disconnecting without closing user tabs.
7. **Client-Side Visual Icon Anchors (`click_icon` / `capture_icon_anchor`)**:
   - Uses multi-scale OpenCV normalized cross-correlation for icon-only UIs; ordinary non-password coordinate `click` steps automatically capture `40x40` texture slices and auto-promote to `click_icon` during `playbook(action="save", from_recent=true)`.
8. **Zero-Friction Cold Start**:
   - Missing `mcp-endpoint.json` is automatically generated from safe defaults on first launch of `Gemini MCP.exe`, `Open Computer Use.app`, or the Python server (see [mcp-endpoint.example.json](mcp-endpoint.example.json) for customization).

---

## Quick Start (Windows)

1. Download the locale archive (e.g., `Open-Computer-Use-v3.0.1-win64-en-US.zip`) from [Releases](https://github.com/Sakura-0311/open-computeruse/releases/latest) and extract it to a permanent folder.
2. Run `install.ps1` in PowerShell (or `uv sync`) to initialize the Python 3.13 environment. `mcp-endpoint.json` is auto-generated on first run if absent.
3. Launch **`Gemini MCP.exe`**, choose **Safe Daily** (default) or **Full Access**, click **Start MCP**, and click **Copy URL** for Gemini's custom MCP connector.
4. For local `--stdio` clients (Claude Desktop / Cursor / Codex):

```json
{
  "mcpServers": {
    "gemini-computer-use": {
      "command": "open-computeruse",
      "args": ["--stdio"]
    }
  }
}
```

---

## macOS Quick Start (Apple Silicon & Intel, macOS 13+)

1. **Install `uv` if not already installed**:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

2. **Install `Open Computer Use.app`**:
   - Download `Open-Computer-Use-v3.0.1-macOS-Beta.zip` from [Releases](https://github.com/Sakura-0311/open-computeruse/releases/latest), extract it, drag `Open Computer Use.app` into `/Applications`, and remove the Gatekeeper quarantine flag (Ad-hoc signed):

```bash
xattr -cr "/Applications/Open Computer Use.app"
```

3. **Grant macOS TCC Privacy Permissions**:
   - Launch `Open Computer Use.app` from the menu bar and enable **Open Computer Use** (`com.sakura.opencomputeruse`) under both panes:
     - **Accessibility**: `open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"`
     - **Screen Recording**: `open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"`
   - If either permission is missing, tool calls propagate `MACOS_ACCESSIBILITY_DENIED` / `MACOS_SCREEN_RECORDING_DENIED` with direct System Settings deep links.
4. **Optional: Enable OpenCV Visual Icon Anchors (`click_icon`) on macOS**:
   - To keep the base macOS install lightweight across macOS 13+, `opencv-python-headless` is optional (`[vision]` extra). Without it, the server starts normally and `click_icon` returns `VISUAL_ANCHOR_UNAVAILABLE`. To enable it (recommended on macOS 15+):

```bash
uv sync --extra vision
# or:
pip install "open-computeruse[vision]"
```

5. **Source Build, Diagnostics & State Paths**:
   - Build from source: `bash macos/build_app.sh` (outputs `dist/Open-Computer-Use-v3.0.1-macOS-Beta.zip`).
   - Run self-diagnostics: `uv run python -m gemini_computer_use --mac-doctor`.
   - Local state & config directories on macOS: `~/Library/Application Support/GeminiComputerUse/` and `~/Library/Application Support/GeminiComputerUseMCP/` (or project `.state/` when running from source; `mcp-endpoint.json` is auto-created on first run).
6. **Uninstall on macOS**:
   - Quit the menu bar app and remove `/Applications/Open Computer Use.app`:

```bash
rm -rf "/Applications/Open Computer Use.app"
# Optional: remove saved policies, playbooks, and OAuth state:
rm -rf ~/Library/Application\ Support/GeminiComputerUse ~/Library/Application\ Support/GeminiComputerUseMCP
```
