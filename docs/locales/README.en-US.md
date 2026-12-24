# Open Computer Use MCP (v4.0.0) — English Quick Start

> Default UI language for this archive: **English (`en-US`)** via `package-locale.json`. You can switch between all 9 languages anytime using the top-right dropdown in `opencomputeruse.exe`; preferences persist under `%LOCALAPPDATA%\OpenComputerUse\`.

## 1. Quick Start (Desktop Console & Remote HTTPS)

1. Extract this archive into a permanent folder.
2. Run `install.ps1` in PowerShell to prepare `.venv` dependencies (or run `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`).
3. Launch **`opencomputeruse.exe`**, choose **Safe Daily** (default) or **Full Access**, and click **Start MCP**.
4. Click **Copy URL** to copy your HTTPS MCP endpoint into your Gemini custom MCP connector.

### Local `--stdio` Mode (Claude Desktop / Cursor / Codex)

```json
{
  "mcpServers": {
    "open-computeruse": {
      "command": "open-computeruse",
      "args": ["--stdio"]
    }
  }
}
```

Local stdio preauthorizations apply only to the direct connection using `--stdio --no-bridge`; the default shared hub (`--stdio`) continues to use normal approval.

## 2. Tunnel & OAuth 2.1 Configuration

- Tunnel config stays in `.state/`, while **OAuth 2.1 dynamically registered clients (`oauth-clients.json`), UI locale preferences, and updater state are persisted under `%LOCALAPPDATA%\OpenComputerUse\`**.
- Missing `mcp-endpoint.json` is automatically generated on first launch (see `mcp-endpoint.example.json` for customization).
- **Lean profile** — `gemini_v1_lean` lists 9 tools in safe mode and 11 in Full Access, background-first UIA calls without moving the mouse, zero-screenshot UIA/DOM DSL, local OCR `click_text`/`wait_text`, 50-step zero-token Playbooks, and client-side OpenCV `click_icon`.
- In-place hot updates verify `SHA256SUMS.txt` and never overwrite user settings or OAuth credentials, so existing MCP clients keep working without re-pairing.

## 3. Security Guardrails

- Global emergency stop: `Ctrl+Alt+F11` in Safe Daily, `Esc` in Full Access. During foreground input `Esc` aborts subsequent input, but is not the Safe Daily global emergency stop.
- Window binding, password-field blocking, delete confirmation prompts, and `data_roots` boundaries remain active across updates.
- **Full Access** requires a non-elevated session with Windows Console Host as the default terminal.

## 4. Troubleshooting

- **Port busy / failed start**: Ensure no older `opencomputeruse.exe` or background Python server is holding the loopback port.
- **OAuth errors**: Confirm `%LOCALAPPDATA%\OpenComputerUse\oauth-clients.json` is readable and the public tunnel domain matches your MCP URL.
- **Updater logs**: Check `%LOCALAPPDATA%\OpenComputerUse\update.log`.

## Domainless Extension Mode (Tailscale Funnel)

If you do not have a custom domain or VPS, use Tailscale Funnel to get a fixed public HTTPS endpoint (`https://<node>.<tailnet>.ts.net/mcp`):

1. Install and sign in to Tailscale on this PC.
2. Enable HTTPS and Funnel for this node in the Tailscale admin console.
3. Start the local service in `opencomputeruse.exe`, toggle on **Domainless Extension (Tailscale Funnel)**, and copy the public MCP URL.

## Real tab extension · Bridge disconnected

Select the mode and browser, save the sites, register Native Host, load the `extension` folder and restart the service. Wait for a connection before entering a code. Matching read grants are reusable. Every real button click requires confirmation. Bind again after closing the tab.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick: native ACP (experimental)

Open the local model connection and choose ACP. OCU looks for eligible local CLI or known Node entrypoints without launching agents. One candidate can fill the path; choose among multiple candidates or browse manually if none is found. Detection is not login, connection, or permission. Explicit confirmation and connection testing are still required.
