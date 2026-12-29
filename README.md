<div align="center">

# open-computeruse

Python now uses `open_computeruse`. The old import `gemini_computer_use` forwards to it for one release and issues a deprecation warning.

**Open Computer Use（伴行）lets you operate your Windows desktop alongside your AI agent — file navigation, app control, UI interaction and QA testing, through one MCP endpoint with explicit user approval.**

**Windows is the primary platform; macOS is Beta.**

An independent project by Sakura-0311.

[![License: MITNC-1.0](https://img.shields.io/badge/license-MITNC--1.0-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Sakura-0311/open-computeruse)](https://github.com/Sakura-0311/open-computeruse/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%2010--11-blue)
[![macOS Beta](https://img.shields.io/badge/macOS-Beta-lightgrey)](https://github.com/Sakura-0311/open-computeruse/releases/latest)
![Python](https://img.shields.io/badge/python-3.13-blue)

[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](docs/locales/README.zh-TW.md) | [日本語](docs/locales/README.ja-JP.md) | [한국어](docs/locales/README.ko-KR.md) | [Français](docs/locales/README.fr-FR.md) | [Deutsch](docs/locales/README.de-DE.md) | [Italiano](docs/locales/README.it-IT.md) | [Русский](docs/locales/README.ru-RU.md)

</div>

<!-- mcp-name: io.github.Sakura-0311/open-computeruse -->

**Shell is not an OS sandbox.** By default each command requires explicit local confirmation. In the Windows console, users may actively save a scoped long-term permission for an eligible authenticated source, including L3 Shell after inline risk acknowledgment (off by default); matching unexpired permissions avoid duplicate pop-ups and missing permissions still require approval. Shell can access same-user data and networks, may inherit administrator rights, and data_roots only restricts filesystem tools. Full-access activation, remote gating, protected targets, stop and final dispatch checks remain. [Console preauthorization](docs/console-preauthorization-3.9.md).

Browser input is origin-bound: fixed node clicks and supported text fields, and fixed-document scrolling in isolated mode. Raw browser key presses and raw CDP scrolling are unavailable. Cross-origin iframe documents are read-only after per-origin approval. Fixed DOM events are synthetic; websites requiring trusted keyboard/input events must use human takeover. Cross-origin download redirects are refused. Agent-authored JavaScript is not exposed.

## 📦 Downloads

Windows v3.4.0 adds [local agent connections](docs/local-agents-v3.4.0.md) for 15 more clients and editions. Qoder CN now uses `~/.qoder-cn/settings.json` directly.

Windows v4.1.1 polishes everyday stability, UI details, and multi-language completeness: neutral "Setup needed" onboarding with a direct Remote Access button, cleaner Advanced/About dark styling, unified custom-domain status probes and OAuth pending-request guidance, strictly read-only local Agent probes with real cancellation, safer Gemini subagent lock renewal and child cleanup, Sidekick voice silence gating and live language refresh, automatic browser-extension reconnect status, widened `dsh-Sidekick` LLM contract compatibility for DSH `0.3.1`/`0.3.2`, legacy `open-computer-use.exe` compatibility, expanded uninstall options, wake-from-sleep probing, log rotation, and structured port-conflict diagnostics.

Windows v4.2.0 introduces **Collaboration Mode** (default all off, pairwise approval, non-transitive authorization, direct-message tier only — delegation stays closed in this release): approval matrix, live **Agent Chat** viewer (observe, pause/resume chains, cancel queued items, view full text, and interject labeled as User), audit timeline, Swarm sub-feature (read-only projection of the matrix), a non-focus-stealing Left/Right **Edge Sidebar** with mixed-DPI docking, and 1+2 message visualization (5-state light-path pulses + Swarm beacon relay with reduced-motion fallback). It also fixes the Windows loopback port probe hang that could leave the console stuck on "Checking", adding instant OS listener-table checks, half-dead listener detection with owner PID, total-timeout fallback, and Retry / Start Directly / Inspect Process actions.

Windows v4.2.1 is a security and stability patch for Collaboration Mode and port diagnostics: it expands secret-pattern blocking to cover all Open Computer Use token formats, JSON/underscore keys, JWT, GitHub/AWS keys, zero-width/URL/Base64 variants, and hyphenated/spaced/far-keyword 6-digit codes; fixes the 200-message snapshot cutoff so the latest messages always appear; brings legacy coordination tools (`agent_register`, `hub_mail`, `hub_task`, `hub_dispatch`) under the unified Collaboration/Swarm approval gate (turning Collaboration off now disables all multi-Agent interop with no bypass track); enforces terminal-state and emergency-stop protections on replies, identity/remote checks on both claim fields and reply paths, consistent clamping of manually edited `delegate` DB entries, Swarm broadcast chain caps, read-once user interjections, accurate amber breathing for queued Swarm branches, reduced-motion blinking, animation-timer shutdown/pruning, `WM_DPICHANGED` handling, narrow high-DPI subtitle clearance, offline node status, and immediate port-probe UI refresh and `Faulted` recovery.

Windows v4.3.0 is a focused hotfix for the updater, multi-Agent security gates, emergency stop receipts, and first-run `uv` setup: it handles HTTP `304 Not Modified` on the normal response path in `UpdateManager` and aligns `update-state.json` (`tag_name`, `release_source`) with `updater.py`; brings `hub_lock` under the unified Swarm/emergency gate, filters `hub_task` `claim_next` and `update assigned_to` by directional matrix edges, and rejects `global_paused` inside `require_swarm_gate`; scans all text fields on `hub_task` and upgrades secret-pattern detection with NFKC normalization, `Cf`/`Cc` stripping, iterative URL decoding, Base64/Hex decoding, CamelCase/Chinese keys, strong-password charsets, DB URIs, provider prefixes, and grouped 6-digit codes; retains `fp_`/`full-access-`/`local_user` audit IDs and redacted detail strings, reports unconfirmed interop emergency-stop failures honestly with retry, and blocks `user_interject` after emergency stop; fixes `start-public.py` proxy path filtering (`\r`/`\n` literals) and updates missing-`uv` onboarding with dynamic registry/`WinGet\Links` discovery plus Copy Command and Re-check controls.

Windows v4.6.2 adds web AI MCP integration (Gemini Web, Claude Web, and Meta Muse), brand icons with compact circular quota rings / stacked avatars, and Group Chat Matrix, presence, and wake fixes:
- **Web AI MCP integration (`gemini.google.com`, `claude.ai`, Meta Muse)**: I unified OAuth 2.1 consent approval, fixed reverse-proxy `X-Forwarded-Proto` handling and Chromium CSP3 `form-action` redirects via a same-origin `<meta http-equiv="refresh">` bridge, persisted `web-mcp-settings.json` across Safe and Full Access modes, enabled Full Access token-refresh persistence and session stability, deduplicated stale unconnected web principals with live activity tracking, and synced all 9 desktop language packs (**2163 keys each**). Web AI clients receive full MCP tools (desktop observation/control and group chat) with emergency stop and explicit approval preserved.
- **Brand icons, compact header & smoother scrolling**: I embedded transparent brand icons for Gemini, Meta Muse, and Claude Web, redesigned the Group Chat header to show compact icon + circular remaining-quota rings (grouping multiple instances of the same agent into stacked `×N` avatars with quota shown on click), replaced 1-second full list rebuilds on Instances/Connection Home with signature-diffed updates, and added 60fps smooth wheel scrolling.
- **Matrix default-approved edges, live presence & wake fixes**: I fixed predicted-fingerprint edge lookup so `room_send` broadcasts no longer hit `MATRIX_NOT_APPROVED`, atomically granted bidirectional `message` edges on invite with startup backfill (`backfill_room_edges_v1`), switched default broadcast mode to `deliver_to_approved` (so one manually `off` edge never blocks the whole room), added live Windows local-process presence detection alongside remote activity heartbeats, and verified cross-process `room_wake` delivery (256 ms wake + auto-reply in room「反重力」; L2 remains opt-in via `OCU_ROOM_WAKE_L2=1` and L3 stays off).

Windows v4.6.1 is a focused hotfix based on live Windows testing of v4.6.0:
- **Real-time Antigravity & OpenCode quota fixes**: I updated Antigravity local LS quota discovery to prioritize live PIDs, call `RetrieveUserQuotaSummary` with `application/json` first, parse nested `response.groups[].buckets[]`, and display friendly `Claude / GPT` and `Gemini` window labels instead of raw `3p` keys. I also fixed Safe/Full Access default CLI home discovery, picked the worst remaining bucket when multiple windows share a type, hid empty orphan pools, and updated OpenCode `session_v2` collection to use `time_updated`/`time_created` and clean model IDs.
- **Full Access, hotkey upgrade, wheel scrolling & plugin switch**: I restored legacy `Local\OpenComputerUseEscOwner` mutex compatibility when upgrading from v4.5.0 stdio sessions, fixed Connection Home Full Access mode switching / public & OAuth URL display / real port diagnostics, separated emergency-stop key editing into a focused dialog apart from Advanced settings, decoupled normal Group Chat messaging and clean shutdown from desktop emergency stop (keeping remote callers fail-closed during active desktop emergency stop), fixed nested mouse-wheel scrolling across pages, made the Plugin Full Access toggle directly clickable with confirmation in Full Access mode, widened EgoLite experimental support to signature-verified `0.6.5.39+`, added an empty-state room-list collapse button, themed the Group Chat Send button and Quota checkboxes, and aligned all 9 desktop language packs (**2061 keys each**).

Windows v4.6.0 brings a major platform upgrade across Sidekick, Multi-Interface instance isolation, Multi-Agent Group Chat, Quota Monitoring, and a unified desktop UI:
- **Sidekick opt-in screenshot consent, whole-desktop direct control, streaming voice & checkpoints**: I added explicit opt-in screenshot disclosure showing the exact direct planning model destination (`Yes` enables screenshots for direct allowlisted/loopback routes, `No` stays text-only UIA; password/credential/sensitive windows are skipped wholesale on both main observation and read-only `_peek` follow-ups), explicit opt-in whole-desktop direct control (`This session` or `Until revoked`, with L3 guards intact), an optional offline sherpa-onnx streaming ASR/KWS voice pack (~492 MB, SHA-256 verified, audio never persisted) for live push-to-talk captions and local voice stop, and DPAPI-protected write-ahead checkpoints for interrupted-task recovery without automatic retry.
- **Multi-Interface instances & unlockable delegation tier**: I generalized multi-instance isolation and identity fingerprints across Codex, Claude Code, Antigravity, Cursor, OpenCode, Continue, Cline, and Roo Code (see [Multi-interface upgrade notes](docs/multi-interface-upgrade-notes.md)), added matrix preset subset scopes (`selected_nodes`, `clear_subset`) and stale-node pruning, and made the collaboration delegation tier explicitly unlockable/lockable (`unlock`/`lock` with local risk confirmation; all edges still default off and delegation still starts locked).
- **Multi-Agent Group Chat & Quota Management**: I added native multi-Agent Group Chat with auto-configured pairwise message interop, `@` targeted replies, task status & context summary viewers, six-layer secret-scanned file sharing (one-time tickets + SHA-256/size checks), and fail-closed 5-tool isolation for bound remote principals (e.g. Muse). Alongside it, I added an offline-first Quota Monitor (Codex JSONL, Antigravity LS, Claude local usage, OpenCode DB), dual-window (5h + weekly) breakdown, opt-in cloud quota toggle (default off), honest `Not logged in` / `LS not running` / `Estimated` states, pool governance, and 20%/10%/exhausted alerts.
- **Unified Desktop UI & customizable emergency stop key**: I rebuilt the desktop console with an extensible skin registry (4 built-in skins × light/dark/system), persisted collapsible 8-route navigation rail, Connection Home dashboard, per-instance cards with confirmed quick matrix presets, a 2×2 Settings overview with Unified Log Center (Audit / Install / Tunnel / Agent) and auto-update toggle, and a customizable emergency stop hotkey (default `Esc`, stored in `%LOCALAPPDATA%\OpenComputerUse\stop-hotkey.json` and shared by desktop and backend Safe/Full Access modes; rebinding replaces the global stop key while `Esc` remains active during Sidekick tasks). All 9 desktop language packs are synced (**2052 keys each**, exact parity).

**v4.6.0 scope & verification status:** Windows is the primary platform; macOS remains Beta. Live remote Muse connection, real account/cloud quota APIs, physical keyboard stop-key rebinding, physical-machine verification of the new unified UI, real-person mouse takeover, real microphone streaming ASR / voice stop, actual WeChat launch, mixed-DPI multi-monitor, real external models, and real multi-instance user machines still have unverified scenarios; see the release notes for the exact acceptance scope.

Windows v4.5.0 brought a major Sidekick upgrade inspired by the community Skydive R4 exploration:
- **Local window auto-selection fix**: I fixed short continuation verbs (e.g. "点查看详情"), Chinese prefix spacing, leading app labels, and common system app aliases while excluding Orca consoles from unscoped default foreground selection. Ambiguous or negated targets refuse to guess, and Antigravity keeps its strict B3 privacy boundary (never sending other window titles to the model).
- **Safe app discovery & launch/restore**: I added local discovery across open/minimized/hidden tray windows, App Paths, user/public desktop and Start Menu shortcuts, Uninstall registry entries (both views), known fixed-drive paths, and pinned Explorer taskbar/desktop UIA items, rejecting dangerous tools, scripts, reparse points, and parameterized shortcuts.
- **Direct Control switch & `HumanTakeoverPause` default**: I replaced the legacy low-risk auto-execute flag with an explicit **Direct Control** switch (`DirectControl`, default `false`) and changed `HumanTakeoverPause` ("Pause on mouse movement") default to `false` while keeping emergency stop, voice stop, keyboard input, and mouse clicks unconditional.
- **Faster planning & bounded replay (thanks to `werandl`)**: I added standby Antigravity ACP warm-up (180 s) with task-local session reuse, validated 2-step micro-batches, 120 ms highlight fade, fast `feedback_signal` checks, and a bounded FIFO replay queue reserving lifecycle slots (9 desktop language packs synced at 1481 keys in v4.5.0).

Windows v4.4.0 refreshes the console with a clean light/dark theme system, adds isolated multi-instance Antigravity support, and tightens two Full Access lifecycle edges:
- **Pure-white light & dark theme system**: I redesigned the console, dialogs, settings pages, collaboration/sidekick views, and extension helper pages around unified light/dark/system tokens, with atomic preference saving, dynamic primary-button styling, and wrapped three-node status labels for German and Russian.
- **Multi-instance Antigravity support**: I added `--user-data-dir` process enumeration, profile-fingerprint identity, persistent display renaming, per-instance MCP config backup and handle-pinned fingerprint verification before writing (refusing mismatches and hardlinks), per-instance derived HTTP/stdio credentials with ACL tightening, and separate collaboration nodes whose approval matrix defaults all off with delegation locked.
- **Full Access lifecycle fixes**: I confirmed graceful interrupt checks so L3/local cancellation and timeout statuses let the launcher exit automatically without waiting for Enter, and stopping Full Access restores the previous mode without closing the main console.
- **Local-only Sidekick & Antigravity compatibility (thanks to `werandl`)**: I selectively merged four fixes contributed by `werandl`: skipping tunnel supervisor launches in Full Access when no SSH gateway is configured, allowing local-only Sidekick startup from the console (and via `--sidekick-local`) without remote configuration, accepting ACP `usage_update` counter events as validated metadata only, and routing ambiguous Antigravity target picks to the on-device window picker so other window titles stay local.
- **9-locale sync**: All 9 desktop language packs are updated with the new appearance, multi-instance, and local Sidekick strings (`1469` keys each, exact parity).

Windows v4.0.0 improved background console responsiveness, remote generation and emergency-stop safeguards, and bounded image processing. Pillow remains the default; the native PNG and large-frame experiments are default off. macOS remains Beta; synthetic tests are not real desktop or provider acceptance.

Windows v3.9.0 adds opt-in experimental ACP native and Node entrypoint connections, and revocable one-step MCP pairing. Compatible installed Agents can reuse their supported local login; ACP is not a sandbox and no real vendor support is inferred from protocol fixtures. [Agent compatibility and risks](docs/agent-compatibility-roadmap-3.9-4.0.md).
The local ACP route can now discover candidate installed CLI/known Node entrypoints and fill a unique path without launching or authorizing an Agent. Multiple or missing candidates remain an explicit choice; detection is not connection verification.

Windows v3.8.0 reorganizes Sidekick into a compact capsule visible in ordinary idle screenshots, with protected task execution, adds a keyless paired Agent connection with explicit API alternatives, opt-in experimental Codex and dsh-Sidekick (DSH Host) native connections, and locked/default choices, and moves detailed controls into nine Settings pages. [3.8.0 Windows guide](docs/sidekick-v3.8.0.md). The previous 3.7.1 browser and custom-domain features remain available.

**Sidekick is an independent, open-source recreation inspired by the Skydive experience.** Its interaction model — a floating capsule you talk to, live subtitles that answer back, visible task progress, and instant interrupt/takeover — is recreated openly as Sidekick （伴行）: voice or text in, the agent works on your real desktop, and you can stop it or take over at any moment. Sidekick is an independent implementation by this project, not affiliated with or endorsed by Skydive; the planning model and speech route are yours to choose (local model, your own API key, or a paired Agent), and nothing is sent anywhere by default.

The console now defaults plugin and plugin Full Access off. Environment setup prepares Native Host and launches the bundled offline installation guide when installation is needed. Stable Windows Chrome/Edge do not accept their internal extensions manager as a normal launch argument, so copy the shown address into the browser address bar, load the unpacked extension and refresh the console. User confirmation and separate per-site grants are required. The optional [experimental EgoLite probe](docs/egolite-optional-v3.7.1.md) is off by default; the fixed synthetic test-page read and cleanup were live-verified on Windows, not general browser operations.

Each release ships 9 separate Windows x64 language packages, each containing a localized `README.md` / `QuickStart.txt` and `package-locale.json`. `opencomputeruse.exe` can switch between the 9 languages at runtime at any time (saved in `%LOCALAPPDATA%\OpenComputerUse\ui-preferences.json`); hot updates automatically match the package for the current language (falling back to `en-US`) and verify integrity against `SHA256SUMS.txt`.

| Language | Locale | Windows x64 | Guide |
| --- | --- | --- | --- |
| English | `en-US` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-en-US.zip) | [Guide](docs/locales/README.en-US.md) |
| 简体中文 | `zh-CN` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-zh-CN.zip) | [Guide](docs/locales/README.zh-CN.md) |
| 繁體中文 | `zh-TW` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-zh-TW.zip) | [Guide](docs/locales/README.zh-TW.md) |
| 日本語 | `ja-JP` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-ja-JP.zip) | [Guide](docs/locales/README.ja-JP.md) |
| 한국어 | `ko-KR` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-ko-KR.zip) | [Guide](docs/locales/README.ko-KR.md) |
| Français | `fr-FR` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-fr-FR.zip) | [Guide](docs/locales/README.fr-FR.md) |
| Deutsch | `de-DE` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-de-DE.zip) | [Guide](docs/locales/README.de-DE.md) |
| Italiano | `it-IT` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-it-IT.zip) | [Guide](docs/locales/README.it-IT.md) |
| Русский | `ru-RU` | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64-ru-RU.zip) | [Guide](docs/locales/README.ru-RU.md) |
| Default (Simplified Chinese content, no locale suffix; for older updaters) | — | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-win64.zip) | — |
| macOS Beta | — | [⬇ Download ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.2/Open-Computer-Use-v4.6.2-macOS-Beta.zip) | — |

**macOS Beta architecture:** the macOS ZIP is gated on a universal Swift launcher containing both Apple Silicon (arm64) and Intel (x86_64) Mach-O slices. It targets macOS 13.0+; if either SDK cross-build fails, release packaging stops rather than publishing a thin binary under the generic name. The Python backend is installed for the local architecture via uv. Architecture/build verification is not physical-Mac testing or a guarantee of feature parity on both architectures.

- **Latest Release**: <https://github.com/Sakura-0311/open-computeruse/releases/latest>
- **PyPI / `--stdio` CLI**: `pip install open-computeruse` → `open-computeruse --stdio`

> **⚠ Don't skip the browser extension (many people miss this step)**
> The `extension/` folder in the release package is the companion Chrome / Edge tab-bridge extension. It is what lets the client operate **your real, already-signed-in browser tabs**; without it you can only use the isolated browser, which is easily blocked by Chrome's security policies and much harder to work with.
> Loading it is a one-time step: in Chrome open `chrome://extensions` (in Edge, `edge://extensions`) → turn on "Developer mode" in the top-right → click "Load unpacked" → select the `extension` folder inside the extracted release directory. [Save trusted sites, register the Native Host and restart the service](docs/browser-tabs-v3.7.1.md). Once connected, click the extension icon on the target tab and enter the one-time code shown by the console to pair.

## Installation guide for Agents

> This section is written for AI Agents installing on behalf of a user (Claude Code, Codex, WorkBuddy, Qoder, etc.). Human users can just read the Downloads section above and the QuickStart. Agents: read this whole section before acting; do not skip steps, and do not guess what files are for.

### First pick a route (this decides what to install)

| What the user wants | Route | What is needed |
| --- | --- | --- |
| A local Agent client controlling the computer directly (Claude Code / Codex / Orca / T3 Code, etc.) | **A. stdio** | Just the Python package; no console, no public network |
| Web Gemini (or another cloud client) connecting in to control the computer | **B. Console + public entry point** | Release package + local environment + one public route (no-domain mode or your own VPS reverse proxy) |
| Other local programs calling MCP over HTTP | **C. Local HTTP** | Release package + local environment, listening on `127.0.0.1:8001` |

### Route A: stdio (simplest, recommended first)

```powershell
uvx --from open-computeruse open-computeruse --stdio
# or after pip install open-computeruse: open-computeruse --stdio
```

Local stdio preauthorizations apply only to the direct connection using `--stdio --no-bridge`; the default shared hub (`--stdio`) continues to use normal approval.

Register the command above as a stdio server in the client's MCP configuration. Verify: the client can list tools (e.g. `list_windows`, `screenshot`) and you are done. This route needs no release package, no browser extension, and no public network.

### Routes B / C: release package install (follow the order strictly)

1. **Extract to a fixed folder.** Download the Windows ZIP for the right language from this repo's Releases and extract it fully into a directory you will keep long-term (e.g. `D:\OpenComputerUse`). Never run it from inside the archive, and never copy `opencomputeruse.exe` out on its own — the console locates the project via `start-public.py` and `src\` in the same directory, so a lone copy will always report "local V2 environment not found".
2. **Install uv first** (a hard prerequisite of `install.ps1`; without it the first step fails): `winget install astral-sh.uv`, then **open a new terminal** before continuing. Verify: `uv --version` prints a version.
3. **Run the install script**: in the extracted directory, run `powershell -ExecutionPolicy Bypass -File .\install.ps1`. It uses uv to create `.venv` (Python 3.13) and downloads the isolated browser; this takes a few minutes, longer on a poor network — do not kill it midway. Verify: `.venv\Scripts\python.exe` exists.
4. **Start the console**: double-click `opencomputeruse.exe` in the same directory (do not rename it; the updater locates it by this filename). For the local HTTP route you can also run `start.cmd` directly.
5. **(Route B only) Set up the public entry point**, pick one:
   - **No-domain mode**: install Tailscale and sign in, then enable no-domain (Funnel) mode in the console settings; the console will show a public URL. This is the best route for most users.
   - **Your own VPS reverse proxy**: deploy per the "Public reverse proxy configuration" section below; requires the user's own domain and server.
   - Without a public entry point, the console's "Start MCP" button is greyed out. That is the normal state, not a fault.
6. **Connect the client**: enter the public URL (of the form `https://<host>/mcp`) into Gemini's custom app. During authorization the local console presents the exact pending request: verify its details and choose **Approve and show code** to obtain the six-digit one-time code (valid within 5 minutes of the request). The user must enter it themselves; the Agent must not guess or reuse a code. Repeated clicks while a request is pending cannot replace it. Approve or deny that request, or wait for it to expire before starting a new one.
7. **Install the browser extension** (when operating the user's real Chrome/Edge tabs): load the package's `extension\` folder following the "Don't skip the browser extension" steps at the top of this document. This step requires clicking in the browser UI; the Agent should send the steps to the user to perform, not try to bypass it via the registry.
8. **Verify**: an unauthenticated request to local `http://127.0.0.1:8001/mcp` returning `401` means the service is running; `http://127.0.0.1:8001/_hub/admin/status` returns status JSON; finally have the client actually call a screenshot tool once — only a real desktop state counts as installed.

### Common errors (check the table first, don't randomly edit code)

| Symptom | Real cause | Fix |
| --- | --- | --- |
| "Local V2 environment or public configuration not found" | `.venv` not installed, or no public entry point configured, or the EXE is not in the project folder | Recheck steps 1 / 3 / 5 one by one |
| `install.ps1` says `uv` is not a command | uv not installed, or terminal not reopened after installing | Step 2 |
| PowerShell refuses to run the script | Execution policy block | Use the `-ExecutionPolicy Bypass` form from step 3; do not change the global system policy |
| Port 8001 already in use | Most likely an instance is already running | Check `/_hub/admin/status` first; if it is this program, do not start another; do not blindly kill processes |
| Gemini says "you must link an account to use this custom app" | The consent page never reached the code-entry step, or last round's old code was used | Click "Next" only once, then immediately enter the latest 6-digit code on the newly opened page; the console's authorization progress card shows where it is stuck |
| Disconnects mid-use, repeatedly asks for a code | Old versions had a token-refresh packet-loss bug that killed sessions | Update to v3.0.3 or newer |

### Agent red lines

- Do not modify `src\` source, disable OAuth, or bind the service to `0.0.0.0` exposed raw to the public internet just to "get it installed"; public exposure must go through one of the two routes above.
- Do not read or echo tokens, keys, or the random public path from `.state\` or `%LOCALAPPDATA%\OpenComputerUse\`; when reporting to the user, state status only, never paste credentials.
- The local confirmation for full-access mode and code entry must be done by the user personally; the Agent only explains the steps clearly.
- When done, report "which route was used, the domain part of the public URL, and the verification result" to the user; do not paste the whole log back.

## 📑 Table of contents

- [Installation guide for Agents](#installation-guide-for-agents)
- [Full Access Phase 2 (local development)](#full-access-phase-2-local-development)
- [Windows desktop app](#windows-desktop-app)
- [Startup and connection](#startup-and-connection)
- [Tool profiles](#tool-profiles)
- [Desktop control sessions](#desktop-control-sessions)
- [Background window operations](#background-window-operations)
- [Isolated browser](#isolated-browser)
- [Scope of operations](#scope-of-operations)
- [Verification and rollback](#verification-and-rollback)
- [V2 public connection](#v2-public-connection)
- [Public reverse proxy configuration (Caddy example)](#public-reverse-proxy-configuration-caddy-example)
- [FAQ](#faq)
- [Acknowledgements](#acknowledgements)

## Full Access Phase 2 (local development)

Full access and safe-daily mode share the local MCP entry point `127.0.0.1:8001/mcp` and the existing V2 SSH forwarding `127.0.0.1:18001 → 127.0.0.1:8001`. Switch modes in the desktop console and start; when starting directly in a visible Windows Console Host you can pass `--access-mode full`, or set `GEMINI_MCP_ACCESS_MODE=full`. The default mode is `safe`. Full access still requires local confirmation, a non-elevated session, a one-time Bearer credential generated at each start, and keeps the global single-key `Esc` emergency stop (elevated sessions are refused by default; the local owner can explicitly allow them — see "Starting full access in an administrator (elevated) session"). The two modes are mutually exclusive; there is no longer a `19451` service or a separate tunnel.

The optional `--full-access-settings` points to a standalone TOML file supporting the isolated browser's `browser_allowed_hosts`, `browser_headless`, `browser_channel`, `browser_upstream_proxy`, `allow_browser_visibility_override`, plus exact HTTPS `allowed_origins` and the default-off `trace_mcp_transport`. After local start confirmation, the mode, policy, start settings and credentials are locked in memory. On-disk configuration changes take effect at the next local start.

Call `begin_desktop_session` first, then pass the task token to `select_window`, `shell_run` or `filesystem`. Window leases attach to a 15-minute task; reselect after display layout or DPI changes. Regular non-elevated main windows of the current user can be selected; the service console and confirmation popups, lock screen, secure desktop, credential surfaces and elevated windows are protected. The isolated browser supports configured HTTPS allowlist domains and an upstream proxy. Check the effective scope via `effective_capabilities` in `get_status`, and call `end_desktop_session` when the task ends.

- `shell_run` accepts `engine` (`powershell` or `cmd`), `command`, optional `cwd` and `timeout_s`. The default working directory is the first data root, or the current user's home directory if none is configured. A whole standalone instance runs one shell command at a time; the Job defaults to a 1024 MiB committed-memory limit, at most 16 processes, and a 30-second timeout, with a hard per-call cap of 180 seconds. stdout and stderr are drained concurrently, each retaining 128 KiB, and the exit code, elapsed milliseconds and truncation flags are returned. Emergency stop, task end, cancellation, timeout and service exit terminate the whole process tree; descendants are also cleaned up if the root process exits early. If an action was dispatched and the result cannot be confirmed, verify the result before retrying.
  On macOS Beta, the `zsh` backend has synthetic verification only. The required per-command native L3 confirmation is not implemented on macOS, so Shell commands cannot be approved or executed through the normal macOS MCP route in this release. Do not treat the backend as end-user Shell support. Its implementation retains the task authorization, timeout limit and 128 KiB per-stream output cap. Emergency stop and revocation terminate the registered POSIX process group; if cleanup cannot be confirmed, OCU reports an unknown outcome and blocks further shell commands until restart. Unlike Windows Job Objects, POSIX groups cannot guarantee containment of processes that deliberately leave their group, or enforce those Windows Job process/memory limits.
- The shell inherits the current non-elevated Windows token. Regular users and administrator accounts using a UAC filtered token can both start it. Elevated, UIAccess and high-integrity tokens are refused — except on machines where `GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS=1` has been enabled per "Starting full access in an administrator (elevated) session", in which case the shell inherits the elevated token. Rules block explicit formatting, raw disks, shutdown/restart, elevation and control-plane paths. Indirect scripts still have same-user read/write capability, so the disk control plane carries an accepted residual risk. Instance credentials are held only in memory. Audit and transport tracing record only operation metadata; commands, output and file contents are delivered via the authenticated MCP response.
- `filesystem` accepts `operation`, an absolute `path`, `text` when writing, and an absolute `destination` when moving. Access is limited to the locally configured `data_roots`. It supports listing, reading, creating or overwriting text, creating directories, same-volume moves and deletion. Deleting a file or empty directory requires per-action local confirmation. Text is capped at 256 KiB; binary reads return only metadata and a SHA-256 digest. Large binary digests cover the first 256 KiB and mark the digest range. Writes use a same-directory staging file, are flushed and closed, re-verify the target identity, then commit via same-volume atomic replace. NTFS, exFAT and FAT32 are supported. Removable local volumes open only after `data_roots` explicitly authorizes the drive root or a subdirectory. UNC, device paths, alternate data streams, reparse points, hard links, and system and control-plane paths are protected.

Source version 1.7.5 provides Windows window control and an isolated Chromium, and can explicitly enable a single real Chrome tab. MCP Streamable HTTP listens solely on **http://127.0.0.1:8001/mcp**. `mcp-endpoint.json` is the single configuration source for the local listener, path and SSH forwarding mapping.

Structured data received by the Google connector is returned as JSON text. The console separately shows the public tunnel status and the status of the last authenticated Google request. A successful HTTP response means the service sent a response; whether Gemini can ultimately use the images inside must be verified in the client.

MCP transport tracing is off by default. To debug session 404s or transient disconnects, temporarily set `trace_mcp_transport = true` in `.state/config.toml` and restart. Each HTTP request leaves one `schema_version: 2` record in `.state/transport-trace.jsonl`, including UTC millisecond time, request correlation ID, HTTP method, redacted path, status, duration, session pool and disconnect state. Authenticated requests can be correlated within the same process via short hashes of `sid_in` and `sid_issued`. JSON-RPC requests that the SDK has read and can safely parse include the known method and tool names. Active closes are recorded as `terminated`; SDK idle reclamation is recorded separately as `idle_timeout`. Disconnects before response headers are sent are recorded with an empty status code.

Trace lines are capped at 1 KiB, rotated every 1 MiB keeping one history file. Records contain only diagnostic fields, omitting credentials, full session IDs, cookies, tool parameters, web pages and response bodies. After an upgrade, an existing trace file may contain both old records and version 2 records.

Regular MCP and the Gemini connector each use independent HTTP session pools. Both stateful transport sessions are released after 300 seconds (5 minutes) idle by default. The Gemini connector's session-mode authorization validity is calculated independently, up to 15 minutes. Window access continues via the same task's `desktop_session` and `lease`; `end_desktop_session` at task end releases authorization immediately.

## Windows desktop app

Double-click `opencomputeruse.exe` on the Windows desktop and click "Start MCP" to start the local service and the standalone public tunnel. Once the public MCP probe passes it shows "Connected". "Stop MCP" or closing the window shuts down the service and tunnel started by this app.

"Pause control" keeps the MCP connection but refuses new control operations. Operations already dispatched to Windows or the browser may complete; the UI shows "Paused" after the current call exits. Only a local click on "Resume control" resumes, and the window must be re-observed afterwards. The `Ctrl+Alt+F11` emergency stop terminates the control subprocess's Windows Job Object and blocks new control calls. Status queries remain available; resuming control requires restarting V2 locally.

In the address card, choose "Copy address" to paste into Gemini, and set the connection name to `open-computeruse`. The address is masked by default; after revealing it, pressing `Esc` or switching windows re-masks it. "Copy address" also works while the service is stopped. The address is protected by the current Windows user's DPAPI.

Open "Authorization settings" in the title bar, choose this session or 1–480 minutes, then choose "Full permission" or "Custom by scope". Full permission, after the task's first local approval, allows all desktop and MCP operations within the locally supported scope. Detected deletions of user data are confirmed each time. Switching modes preserves the custom checkboxes. Changing the permission scope or validity revokes existing window and MCP task authorizations; you can also click "Revoke existing authorizations" at any time.

This EXE uses the V2 environment and credentials already deployed locally and can be started from the project directory or the Windows desktop. Source lives in `desktop`; run `.\desktop\build.ps1` to build the Windows x64 EXE. For installation, migration or troubleshooting, use the command-line approach below.

## Startup and connection

1. On first install, run `install.ps1`. Dependencies use uv-managed Python 3.13 and an isolated environment, with versions pinned by `uv.lock`.
2. Double-click `start.cmd`. Press `Ctrl+C` to exit normally. If the port is already in use, startup fails.
3. To fill in authentication in the client, in a local interactive terminal set `PYTHONPATH` to the project's `src`, then run `.\.venv\Scripts\python.exe -m open_computeruse token`. The token is protected by the current Windows user's DPAPI. Enter `Authorization: Bearer <V2 value>` through the client's credential configuration entry.
4. Call `get_status` first. Use `list_windows` to get candidates, and `select_window` (or `select_foreground`) to bind a window and request local approval when needed. Subsequent operations use that window's `lease` and the task's `desktop_session`. In full-permission mode, after the first approval you can switch to other supported windows within the same task. After a window title changes, just re-observe. Press `Ctrl+Alt+F11` or call `emergency_stop` to stop control; restart V2 locally to recover.

## Tool profiles

In safe mode, `gemini_v1_lean` lists 9 tools. It exposes `gemini_subagent` through `call_extended_tool`. The compact profile lists 17 tools including `gemini_subagent`. Set `tool_profile = "gemini_v1_full"` in local `.state/config.toml` and restart to list 68 tools in safe mode. The legacy `desktop_minimal`, `background_automation` and `web_isolated` profiles remain selectable. `get_status` returns the current tool profile, approval mode and emergency-stop key. Compact clients can proactively release leases with the task-end tool; locally, Ctrl+Alt+F11 is the emergency stop.

Default descriptions come from `src/open_computeruse/tool_descriptions.json`. You can place named JSON objects in `.state/tool-descriptions`, one description per tool name, then point `tool_description_template` at the filename without extension. Templates only change tool descriptions.

## Desktop control sessions

Session mode is the default; regular MCP tasks last up to 120 minutes, the Google connector up to 15 minutes. The first authorization returns a `desktop_session`; pass that token across tools to continue the task and share the first authorization's scope. Stateless clients especially need to pass this token. When ending a still-valid task belonging to the current client, one `end_desktop_session` releases the task, window leases and that task's isolated browser. To only close the browser and keep the task, call `browser_isolated_close`. Saving a new permission scope or validity immediately revokes old tokens.

Supported desktop targets include Notepad, browsers, Word, Excel, PowerPoint, Paint, Calculator and regular File Explorer windows. Before approval, candidate windows return only the program name, whether it is foreground, and an anonymous reference. Foreground tools require the approved window to be in the foreground.

In "Authorization settings" you can open the local app allowlist and add supported GUI programs on fixed disks. A registered app must first be opened by the user; MCP verifies the program path and file fingerprint before it can discover the window. Re-register after changing the program version. Removing or adding an app revokes current task and window authorizations; in-task permissions are still governed by the original mode.

`observe_window` returns a screenshot, observation reference, UIA tree and focus state by default. Screenshot or structured state can be requested separately. Foreground screenshots prefer Windows Graphics Capture, verify physical bounds, then crop to the client area. The capture process reuses loaded dependencies but still creates a fresh native capture session per target window and re-checks protection state. `observe_screen` and `observe_window` by default compare WebP and PNG encoded sizes, with the long edge capped at 1280 pixels and WebP quality 80. You can explicitly specify WebP or JPEG plus `quality` or `max_edge`, or use `image_format="png"` for a full-size lossless screenshot. The returned `width`, `height` and `pixel_to_screen_scale` correspond to the transmitted image.

`include_ocr` defaults to `false`. Pass `include_ocr=true` or call `read_window_ocr` to read text. OCR and click verification use the original lossless frame. OCR regions use four-edge coordinates, with the right and bottom edges exclusive. The `capture_size` in compressed screenshot responses is the original image size used for OCR regions and background OCR coordinates. Foreground OCR returns physical screen coordinates. RapidOCR recognizes up to 24 text regions in reading order; hitting the recognition or output limit returns `truncated=true`. The model is reused locally and its process is reclaimed when idle, cancelled or timed out.

`observe_window(annotate=true)` can overlay numbered control boxes on the screenshot. When UIA has no markable controls, the annotation request looks for visible text via OCR, and shows a visual grid if no text is recognized. Numbers are valid only for this observation; `marks.items[].rect` uses pixels corresponding to `capture_size`, and the foreground `screen_point` can be used with this observation's token in the existing coordinate tools. Background image annotations are for observation only.

UIA observation omits `IsOffscreen=true` controls by default while still searching for visible descendants within the traversal budget. Pass `max_depth` to limit tree depth; depth 0 checks only the root node. Use `include_offscreen=true` when you truly need offscreen controls. If traversal does not cover the full range, the response marks `truncated` and omits document body text and selected text that require a complete sensitive-field check. `focus_element` can set focus by UIA reference from a fresh snapshot.

- `fill_field` focuses and replaces a single editable field by exact UIA name or Automation ID; `submit=true` additionally verifies focus then presses Enter. Unicode keyboard input is used by default. With `method="paste"`, clipboard tools must be enabled and replacing the clipboard approved locally one time. The tool verifies the paste content before sending.
- `interact_and_wait` uses exact matches of `wait_name`, `wait_automation_id`, or both to determine whether a control has appeared. If the target state already holds, the action is skipped. Queries are limited to same-process controls inside the original lease-bound foreground window. Standalone top-level popups, even from the same process, must be selected and authorized separately. If the foreground switches after the action is sent, it returns executed-but-unverified; re-observe.
- `observe_compact` returns a 48-node, depth-6 visible UIA tree and a compressed image with long edge at most 960 pixels by default. Pass `include_screenshot=false` to return only UIA text, without issuing coordinate credentials.
- Foreground `observe_compact` or `observe_window` with a screenshot can return short `element_ref`s for controls. When calling `click_element`, pass it together with the same `observation`. You can also pass `coord_space="normalized_1000"` in `click`, `drag` and coordinate-bearing `scroll` to use 0-to-1000 coordinates relative to the observed client area.
- `find_element` supports `selector={"control_type":"Button","name":"Save"}`; `interact_and_wait` uses the same format for `wait_selector`. Conditions combine by exact value, and `automation_id` can also be specified.
- Locally you can maintain `.state/adapter_registry.json`, shaped like `{"version":1,"profiles":[{"executable":"C:/Apps/App.exe","sha256":"<64-hex digest>","window_class":"AppWindow","selectors":{"save":{"name":"Save","control_type":"Button"}}}]}`. When an authorized window matches the program digest and window class, `find_element(adapter_key="save")` can reuse that selector. The file is preserved across regular upgrades.
- Explorer path queries are off by default. After enabling `enable_explorer_context` and configuring read-only named mounts, use `inspect_window_state(include_app_context=true, app_context_mount="scratch")` to request relative directories and selected filenames inside the mount. If the active tab cannot be uniquely confirmed, regular UIA state remains available.
- `batch_actions` executes 1–8 steps serially in the same foreground window. Selecting or invoking native controls can use `click_element` and an exact `selector`, or the current lease's `element_ref` or UIA `runtime_id`. If an action should change the same window's title, the next step can use `wait_for` with `title_contains`. A batch can end with `read_window_ocr`. It stops on failure, window switch or human takeover; the receipt gives completed steps and the 0-based failure index. Actions requiring L3 should be executed separately. If the result is `unknown`, verify the current UI first.
- `click` continues to use a one-time screenshot token. `click_element`'s native action is delivered by a separate UIA process; timeouts or uncertain delivery return an unknown state. Use `post_observation` to get a summary, UIA changes or OCR of a specified region; pass `{"mode":"none"}` to skip readback.
- `read_window_ocr` prefers WinRT on Windows with Simplified Chinese or English language packs. Local regions are cropped by the source screenshot's `capture_size`; regions smaller than 1200×400 are upscaled 2×. Default observation uses UIA text. With `enable_adapter_ocr` enabled, an exactly matching local profile can trigger on-demand OCR via `ui_kind: "self_drawn_ocr"`. Explicitly passing `include_ocr: false` skips that rule.
- The local approval policy lives at `%LOCALAPPDATA%\OpenComputerUse\policy.json`; `GEMINI_CU_HOME` can also specify its directory. An existing `.state/policy.json` keeps working and takes precedence over the default local data directory. The process-name allowlist must also match the exact program identity previously allowed locally. Low-risk Notepad tab switches can skip per-action confirmation; the original high-risk, background and whole-task permissions are still checked separately.
- The temporary clipboard still requires locally enabling `enable_clipboard_tools`; the compact profile uses it via the batch `paste_text`. In the full profile, additionally enabling `enable_private_paste_tool` allows calling it directly. For clipboard formats that cannot be safely backed up, pasting stops before writing.
- Configuring named workspaces and enabling `enable_compact_workspace` adds `workspace_read` and `workspace_write`. Writes require a valid task, a frozen-policy writable mount, and a hit in the local `allowed_write_dirs`. Creating, overwriting and appending UTF-8 `.txt`, `.md` and `.csv` inside the directory root are supported.
- With browser domains configured, `enable_compact_browser` adds `browser_run`. It reuses the existing isolated browser's domain, navigation and task authorization, opens one URL in a temporary session, returns a snapshot, then closes the browser. The compact profile has at most 20 tools.
- When dispatching foreground input, the target window shows a click-through border. Moving the physical mouse more than 25 physical pixels or pressing Esc aborts subsequent input. If some input was already delivered, re-observe the result first. Safe-daily global emergency stop is Ctrl+Alt+F11; the full-access instance uses global Esc.
- Input actions on a bound window or the isolated browser can pass `return_delta=true` to verify whether title, focus and picture changed across the operation. Unavailable items return null; the receipt only reports whether the picture changed.

Custom-by-scope lets you choose capabilities authorized together at the first task; unchecked capabilities are still confirmed each time. Full permission, after the task's first local approval, allows all supported desktop, background, browser, file-area and diagnostic operations; detected deletions of user data are confirmed separately. Multi-line input is only available in verified Notepad multi-line edit areas.

When opening an HTTPS page in Chrome, prefer `navigate_browser`. Custom mode controls confirmation by the home-page/other-URL permission items; full permission can navigate after the task's first approval. The tool first verifies the Chrome toolbar address bar exists, then types and verifies the URL before pressing Enter. A first-run profile picker prompts the user to choose a personal profile or guest mode locally first; it never chooses automatically. Gemini's own connector prompts are managed by Gemini.

## Background window operations

In Gemini, ask to "operate a specified window in the background", use `list_windows` to find the window, then `select_window` with `background=true`. Custom mode must include the background capability in the authorization; full permission can switch to a background window directly after the task's first approval. Background authorization keeps the current foreground window by default. In custom mode, a window already authorized for foreground still needs separate approval for background scope.

`inspect_background_window` reads controls of an authorized background window. By a freshly read `runtime_id` you can trigger buttons, toggle checkboxes, replace input contents, scroll, or use `background_expand_collapse` to explicitly set the state of controls that support expand/collapse. Expand and collapse reuse the "background trigger or toggle control" authorization. Under full permission, detected deletions of user data are still confirmed. Background actions disable Windows UI Automation's automatic focusing; the target app may still pop up new windows or switch focus on its own. If the tool reports a foreground change or an unconfirmed result, re-observe first.

When a window is occluded, controls that still expose an accessibility interface can be operated. Background scope is limited to windows that are open and not minimized. Under a background lease you can request a Windows Graphics Capture screenshot with `observe_screen(allow_background=true)`, or request screenshot plus structured info together in `observe_window`. Background screenshots are for observation only; OCR uses in-image coordinates. The system refuses to capture protected windows; when no background frame can be obtained, use an authorized foreground screenshot instead. Shortcuts, coordinate clicks and drags require foreground and a fresh observation reference.

Background UIA runs at most four different windows concurrently. The same HWND stays exclusive until the operation ends, even if calls come from different MCP sessions. A busy window returns `operation_busy`; wait for it to free up, then refresh state.

## Isolated browser

`browser_isolated_snapshot(selector={"role":"heading","name":"Title"})` read-only reads the unique visible matching text in the current main document, at most 256 UTF-8 bytes. Omitting the selector returns the regular snapshot. Page-triggered dialogs are cancelled and page auto-downloads are blocked. Write results involving dialogs or downloads may be unknown; read a snapshot first to confirm. Files that need saving go through the separately authorized `browser_isolated_download`.

The isolated browser is enabled after configuring `browser_allowed_hosts` in local `.state/config.toml`; see `config.example.toml` for an example. Set `browser_headless = true` and restart to run in the background. `browser_channel` uses the project-installed `bundled` by default, or can explicitly choose a locally installed `chrome` or `msedge`. All channels use the Chromium sandbox and allow only configured HTTPS domains. The isolated browser by default runs in a disposable subprocess: started at each session begin and destroyed at end, so the problem of repeatedly starting/stopping the driver in the same process causing silent driver exit no longer occurs; set `browser_host_mode` to `inline` to revert to in-process running. The subprocess handshake has a 15-second cap; on timeout it is force-killed and returns a clear error code without blocking the main service; subprocess crashes are counted, and repeated crashes in a short time return an error indicating the service needs a restart.

If the local machine can only reach the internet via a proxy (e.g. a TUN-mode client resolving domains to 198.18-range Fake IPs), set `browser_upstream_proxy` to `http://host:port`: the domain allowlist is still enforced locally, while DNS resolution and the actual connection are handed to the upstream proxy, and browser audit records carry an upstream-proxy marker; this is off by default, and leaving it empty means direct connection with local Fake-IP blocking retained. Enabling downloads also requires configuring a dedicated absolute path. After setup, `browser_enabled` shows whether it is callable; `browser_configured` becomes true only after this run has actually completed startup, navigation, snapshot, click, download and close. Default OCR uses the offline model installed with RapidOCR, or a local Tesseract can be configured.

`browser_isolated_start` uses a temporary profile by default. After enabling standalone client credentials and `enable_persistent_browser_profiles`, a task can specify `profile="persistent_isolated"`. Profiles live under `.state/browser-profiles`, isolated by client credential generation and domain configuration. The same credential can keep using its own site data; after revocation and reissue a new directory is used. This feature uses V2's dedicated profile directory.

### Chrome and Edge extension for real tabs

On Windows, both Safe Daily and Full Access require explicit setup. In **Real tab extension**, select Edge or Chrome, enter only the HTTPS sites you trust and choose **Save and enable**. This sets `tool_profile = "gemini_v1_real_tab"` and `real_tab_allowed_origins` (1–32 exact origins such as `https://example.com`). Select **Register Native Host** for this browser. Load the unpacked `extension` folder and restart the service in this mode. Safe Daily uses `.state\config.toml`. Full Access uses `%LOCALAPPDATA%\OpenComputerUse-FullAccess\tabs.toml` unless an explicit `--full-access-settings` file is supplied. Switching modes can require registering the host again.

A stateful MCP client can request `browser_real_tab_bind`, `browser_real_tab_snapshot`, `browser_real_tab_click` and `browser_real_tab_release` for an authorized foreground window. Interactive pairing uses a one-time code. Matching observation grants can be reused for the same site. Every exposed webpage button requires separate approval because JavaScript can cause side effects. Forms, sign-in and excluded controls stay manual. Reloading the same origin invalidates old references. Closing a tab or leaving its origin requires a new binding.

For extension and Native Host installation steps, see the [Native Host guide](native_host/README.md). The bridge uses Native Messaging and Named Pipes, with no extra TCP listener.

You can set `browser_domain_routes` locally to preselect a named isolated profile, or propose a `real_tab` handoff, using exact domains already in `browser_allowed_hosts`. Selecting a named profile still requires the persistent-profile and standalone-credential conditions. An explicit `profile_name` takes precedence over named-profile routing. Navigation refusals report a redacted HTTP status or human-action reason. Ordinary 403s and human-verification challenges do not trigger automatic track switching. For interactive sign-in or client certificates, the user can choose to start a new local pairing; the original request is not replayed automatically.

When a native file or certificate dialog owned by the same window is detected, the real tab enters `waiting_for_user`. The user handles it themselves and returns to the paired tab, then calls `browser_real_tab_snapshot(resume=true)`. V2 re-verifies the task, document and viewport before returning new references. The isolated track keeps the explicit human takeover of `browser_isolated_request_handoff`.

Passing `url` to `browser_isolated_start` completes the first HTTPS navigation at startup and returns the result in `navigation`. Passing `include_snapshot=true` with the URL also returns a compact `snapshot.snapshot_id` and `snapshot.elements`. If combined startup fails, the service closes the browser started this time and releases the task newly created this time. Borrowed tasks and window authorizations remain usable. On `outcome=unknown`, verify the result first.

An already-started browser can use `browser_isolated_navigate(include_snapshot=true)` to navigate and read a snapshot with the accessibility tree and references together, and can also request `return_delta`. If it returns `snapshot_error`, navigation has already completed; read separately with `browser_isolated_snapshot` to fill in. For `outcome=unknown` navigations, verify the result first.

`browser_isolated_batch_actions` executes at most eight steps. When using `element_ref`, the corresponding `snapshot_id` must be provided; other batches may omit it. A `navigate` step inside a batch must provide `url`. After navigation you can keep waiting for text, scrolling or reading snapshots. References from a new page should be submitted on the next call together with the returned new `snapshot_id`. A batch stops at the first failure or unknown result.

`browser_isolated_snapshot` can pass `include_console_errors=true` for bounded, redacted error records. Passing `network_idle_timeout_ms` waits for 500 milliseconds without requests, then reads the snapshot. On timeout it still returns the snapshot and marks `network_idle=false`.

After receiving `browser_disconnected`, use `browser_isolated_start` to restart and get a new lease. After recovery, observe and verify the result of the original operation first; clicks and form input already sent are not replayed automatically.

### Boundary between foreground Chrome and the isolated browser

Foreground Chrome (navigate_browser) operates only the currently authorized visible window. It checks only HTTPS and domain syntax, refuses IP literals and local domains, and does no local DNS reverse lookup. The popup confirms the user is willing to open that URL; it does not prove the actual connection or redirect destination is public, and final egress restrictions remain the responsibility of the browser's network or proxy.

The isolated browser (browser_isolated_*) does not inherit the current Chrome window or sign-in session. Visible and headless modes use the same network policy: restricted to the HTTPS allowlist, verifying DNS at connection time and connecting to qualified public addresses, with no relaxation for visibility changes.

### TUN / Fake-IP proxies

If HTTPS navigation reports "proxy Fake-IP address", Windows returned a proxy-synthesized address for the target site (e.g. 198.18.0.0/15), which does not mean the proxy actually connects to the public internet. The isolated browser and controlled downloads will not switch to the system proxy to bypass public-address verification; desktop navigation no longer does local DNS reverse lookup, so it will not judge the proxy's actual egress address from this.

If you need to keep the proxy, forbid connections to loopback, private, link-local and other non-public addresses on the actual egress proxy. Desktop navigation no longer performs DNS pre-checks and is not a browser egress firewall; the network boundary for final connections and redirects still needs deployment-side protection. The isolated browser still connects via allowed public addresses.

## Scope of operations

- Locate by UIA name or Automation ID first, then OCR or screenshot. Coordinates use physical screen pixels; the screenshot origin and scale are returned with the image. Coordinate clicks require the most recent screenshot, and re-observe after execution.
- With multiple controls of the same name, use foreground `observe_window` to read the screenshot and controls together, then call `click_element(lease, runtime_id, observation)` to pick the specific control just observed. The picture and target are re-verified before operating. Common key aliases follow the same permission rules; some numpad and punctuation keys are only for verified scopes.
- Screenshots cover a single authorized window. Related standalone windows can return their owning-window reference in `list_windows` and must be bound separately before observation. Lock screen, disconnected desktops and protected windows refuse screenshots. Isolated-browser screenshots mask recognizable form input.
- The V2 file area `.state/workspace` supports reading, creating and moving UTF-8 text. Creation and moves both refuse to overwrite. PowerShell is disabled by default. When enabled, version and UTC-time diagnostics execute after AST validation inside a network-less temporary Windows AppContainer and a capped Job Object.
- With `enable_scoped_approvals = true`, file-area creation, isolated-browser downloads and fixed PowerShell diagnostics reuse approval for identical parameters within the same task for up to five minutes; revoking the task or changing authorization settings invalidates it immediately.
- Named directories can be configured locally in `[workspace_mounts]`. The path must also appear exactly in the frozen policy's corresponding read-only or writable list. File tools use the optional `mount` parameter, constrained by task and parameter authorization. `run_powershell`'s `process_status` and `service_status` are native read-only operations under a diagnostics-scoped task; with `enable_workspace_deletion` enabled, `remove_workspace_file` deletes one verified file only after per-action L3 local confirmation.
- Text clipboard tools belong to `system_power`. Before use, set `enable_clipboard_tools = true` locally; each use still requires a foreground window lease and one-time local approval. Reads are redacted before returning; writes replace the current clipboard.
- `.state/audit.jsonl` records risk level, result and duration. Deletion detection uses UIA names or Automation IDs, web accessibility names and Recycle Bin targets, and also covers the Delete key in key scenarios, activating a named delete control with Enter or Space, and background tools clearing a non-empty input. Whether a file has a backup cannot be reliably determined, so detected deletions all require local confirmation. Pure-pixel UIs and app-custom operations may not provide enough information to judge deletion intent. The app allowlist, isolated-browser domain allowlist, file-area boundaries, password-field restrictions and read-only PowerShell command restrictions continue to apply.

## Verification and rollback

With the service stopped, run the following in the project PowerShell. The test temporarily starts 8001 and verifies authentication, the MCP handshake, tool discovery, safety gates, auditing and session close.

    $env:PYTHONPATH = Join-Path (Get-Location).ProviderPath 'src'
    & .\.venv\Scripts\python.exe smoke.py

`uninstall.ps1` removes the V2 runtime environment and browser cache, keeping configuration, authentication and audit. `-RemoveState` also removes V2 local state. See `baseline.md` for the pre-start baseline.

## V2 public connection

The V2 SSH tunnel's host, port, account and HTTPS domain are read from the local, uncommitted `.state/ssh-v2/gateway.json`; the private key and pinned host public key are also stored in that directory. The server side should restrict the dedicated account to loopback reverse forwarding only. The default mapping is VPS `127.0.0.1:18001` to local `127.0.0.1:8001`. Example domains use `example.com`; the source package contains no local connection state or credentials.

P0-b standalone client credential mode is off by default. In a local interactive terminal, use `python -m open_computeruse client-token --client spark-web` or `--client gemini-windows` to create or read the corresponding DPAPI credential. Once both ends can deliver their own credentials through the existing gateway, enable `require_distinct_client_credentials`. Once enabled, the service accepts only the two ends' standalone credentials. The revocation command is `python -m open_computeruse revoke-client --client <client>`; afterwards that client's old credentials fail authentication. Reissuing requires a new HTTP session and re-authorizing the desktop task. The other end's existing authorization remains usable.

1. Double-click `start-public.cmd` and wait for the tunnel to confirm the loopback landing point. This window manages the local V2 service and SSH reconnection; press `Ctrl+C` to stop both.
2. In a local interactive terminal, from the project directory run `.\start-public.cmd --show-url` to read V2's full HTTPS address. That address contains the entry credential; enter it only into the required Gemini MCP configuration, and avoid forwarding or recording it.
3. After connecting in Gemini, call `get_status` first. Real window screenshots and input are confirmed via this guide's local popup flow. Gemini web has been verified end-to-end with same-frame OCR, input and window-authorization release. See `acceptance.md` for each client's verification scope.

If the local version is already running, use `tunnel.ps1` to manage the V2 SSH tunnel separately. `tunnel.ps1 -PlanOnly` only shows the local configuration source, loopback mapping and host-key verification method. Moving machines requires reconfiguring the standalone key and entry credential.

### Full access sharing the public entry point

For detailed mode switching, start/stop steps, troubleshooting and two manual verification commands, see the [Full Access and Shared Public Entry Point guide](docs/FULL_ACCESS_TUNNEL_GUIDE.md).

To configure DNS, Caddy, the restricted VPS SSH account, the local SSH host-key pin, `gateway.json` and the DPAPI-protected MCP URL from scratch, follow the [Shared Public Entry Point setup guide](docs/SHARED_PUBLIC_TUNNEL_SETUP.md). If the safe-daily public entry point already works, full access reuses it directly; no second route or public address is needed.

After full access starts, it reuses the existing `18001 → 8001` V2 SSH tunnel. The console sends an unauthenticated HTTPS probe every 5 seconds; only on receiving `401` and `WWW-Authenticate: Bearer` does it show the public entry point as connected and enable address display/copy. Stopping full access closes this run's tunnel supervisor. The cloud connection address is read from the local encrypted configuration; copy this run's one-time Bearer credential from the authorization popup.

The public launcher enables TCP keepalive, sends an SSH keepalive every 10 seconds, and SSH disconnects and reconnects after three consecutive misses. If public probes keep failing while the local service is still healthy, the launcher can restart the SSH subprocess on its own. Reconnection backoff is 2–20 seconds; probe-triggered restarts are at least 90 seconds apart.

### Standard MCP OAuth 2.1 one-click authorization

Since v1.7.5+, the single entry point `127.0.0.1:8001/mcp` (and the public reverse-proxy address `https://<domain>/<prefix>/mcp`) has a built-in standard MCP OAuth 2.1 authorization service, while retaining the original static/one-time Bearer Token as fallback compatibility:

1. Unauthenticated requests return `HTTP 401` with `WWW-Authenticate: Bearer resource_metadata="...", scope="mcp:tools"`.
2. Supports RFC 9728 (`/.well-known/oauth-protected-resource`), RFC 8414 (`/.well-known/oauth-authorization-server`), RFC 7591 dynamic client registration (`/register`), CIMD, PKCE (`S256` only), Resource Indicators (RFC 8707) and the `iss` parameter (RFC 9207).
3. The authorization consent page (`/authorize`) forces the user to explicitly approve and enter a **6-digit one-time code**, preventing silent remote consent if the public link leaks. In the local Windows console, verify the client, redirect address, resource, issuer and connection source, then select **Approve and show code**; the code is released only after explicit local approval. On macOS or in a local interactive terminal, run `open-computeruse oauth-consent` while the service is running, verify the request and type `APPROVE` (or `DENY`). Then enter the one-time code on the browser consent page within 300 seconds. No code is automatically printed or written to a pending file.
4. In `safe` mode, `refresh_token` is DPAPI-encrypted, persisted and rotated, so backend restarts don't require re-linking. In `full` mode it is not persisted by default and dies on restart; the user can turn on the "Keep connection after restart" switch on the console's full-access page (or set environment variable `GEMINI_MCP_PERSIST_FULL_TOKENS=1`, or config `persist_full_access_tokens = true`) to persist it: DPAPI-encrypted, stored in a separate file from safe, redeemable only in full mode, valid 7 days (safe is 30 days); emergency stop (Esc or the admin endpoint) immediately revokes and clears it, and turning the switch off deletes the stored file at next startup. If a rotation response is lost to a network interruption, a client retrying within 60 seconds with the just-rotated-out old token is treated as a retry and re-redeems within the same token family, not misjudged as replay revoking the whole session; using the old token after 60 seconds is still treated as replay and revokes the whole group. The console also has keepalive: it prevents system sleep while the service runs, and the backend auto-restarts after unexpected exit (at most 5 times in 10 minutes; cases like a taken port do not restart and error out directly).
5. How far the most recent authorization got is recorded in `.state/oauth-progress.json`, mirrored in the local admin status's `oauth_authorization` field: `authorize_rejected` (validation failed, `detail` gives the reason), `consent_pending` (consent page opened, waiting for the code), `code_rejected` (wrong code), `denied` (consent page denied), `code_accepted` (code passed, waiting for the client to exchange tokens), `token_exchanged` (connection complete). If `consent_pending` exceeds its validity without completing, the record carries `expired: true` — when the client only reports "linking failed", look here first to locate the break point.

### Starting full access in an administrator (elevated) session

By default, full access refuses to start in an elevated session: when the desktop console runs as administrator, clicking "Start full access" prompts "The console is running as administrator; full access requires a non-elevated session. Please reopen as a regular user."; command-line startup likewise fails at token verification and the local service won't come up. The reason: full access's shell and app launching inherit only the non-elevated token by default, so clients that can reach the local MCP don't gain administrator rights for free.

The local owner can explicitly allow it. The switch is a machine-level environment variable, recognized by both the desktop console and the backend:

1. Open a terminal as administrator, run `setx GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS 1`, then **fully close and reopen** the desktop console (already-running processes can't read the new variable).
2. Click "Start full access" again: the console no longer blocks; the backend's start confirmation dialog labels the shell "Elevated shell (explicitly allowed)" and prints an elevation warning line in the console. Command-line startup works the same way, in a terminal where the variable is set.
3. What changes after allowing: `shell_run` and app launching inherit the elevated token and commands run with administrator rights; elevated windows themselves remain protected by Windows UIPI and out of control scope; local confirmation, the one-time credential and the `Esc` emergency stop are unchanged.
4. To revoke: run `setx GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS ""` and restart the console to restore the default refusal.

Note: allowing this hands administrator rights to MCP clients that pass authentication; only enable it on a machine exclusively your own.

### Other MCP clients (Orca, T3 Code)

Beyond Gemini, any client supporting remote HTTP MCP + OAuth 2.1 dynamic registration can connect: give the client the public address `https://<domain>/<prefix>/mcp`, and enter the 6-digit code on the local consent page during authorization as described above. Here are two multi-agent hosts.

**Orca** (servers managed uniformly at the host layer; add once, shared by all agents):

1. Open Orca's `Settings → MCP servers`, choose **Add a server → Custom server**, and paste the public MCP address (a URL-type server).
2. When that row shows **Needs sign-in**, complete sign-in inside Orca: Orca runs OAuth 2.1 itself; enter the 6-digit code on the local consent page to approve. The sign-in state is saved by Orca and shared by all agents under it; no per-agent sign-in needed.
3. Open that server's page, check the agents that should use it under **Agents** and the workspaces under **Workspaces**; new sessions take effect. Note the server list is managed per host, with separate lists for local and remote hosts; use **Copy from** at the top of the page to copy from another host.
4. For local direct connection, you can instead use a command-type server: paste `uvx --from open-computeruse open-computeruse --stdio` into Custom server (or paste the equivalent `mcpServers` JSON block), going over stdio with no public network.

**T3 Code** (the app doesn't configure third-party MCP uniformly; each provider agent it runs reads its own config file, and sessions must be restarted after adding):

1. Claude Code: on the environment machine run `claude mcp add --transport http open-computeruse https://<domain>/<prefix>/mcp`, then `claude mcp login open-computeruse` to complete OAuth (enter the 6-digit code on the local consent page).
2. Codex: run `codex mcp add open-computeruse --url https://<domain>/<prefix>/mcp`, then `codex mcp login open-computeruse`.
3. Cursor / Grok and other providers reading `~/.cursor/mcp.json`: write this service into that file in `mcpServers` format (remote HTTP uses the `url` field pointing at the public address); OAuth servers must first run `agent mcp login open-computeruse` in the T3 project root with the Cursor Agent CLI to complete sign-in, as the local SDK can't pop up the OAuth consent page itself.
4. After changing any provider's configuration, run **Restart agent session** from the T3 Code command palette (`Cmd/Ctrl+K`) for it to take effect; Codex reads MCP configuration only when loading a session, and already-loaded sessions keep the old configuration when resumed.
5. Local direct-connection alternative: use a command-type server in the provider's configuration, `uvx --from open-computeruse open-computeruse --stdio`, with no public network and no OAuth.

## Public reverse proxy configuration (Caddy example)

If you expose the MCP service via a subpath prefix, you **must also forward the OAuth discovery and authorization endpoints**, and make sure **not to override the `Authorization` request header on the `/mcp` route**; otherwise clients can see the `401` challenge but cannot complete OAuth authorization or pass through the dynamic Bearer Token.

> `/your-prefix` below is a placeholder; replace it with the real path prefix from your local configuration, and never publicly commit the real prefix or credentials.

```caddyfile
# 1. Forward the MCP main path (never add a header_up Authorization override)
@mcp_main path /your-prefix/*
handle @mcp_main {
    reverse_proxy 127.0.0.1:18001 {
        flush_interval -1
    }
}

# 2. Forward OAuth metadata and authorization endpoints (complete per actual endpoint paths)
@mcp_oauth path /.well-known/oauth-protected-resource* /.well-known/oauth-authorization-server* /authorize /token /register
handle @mcp_oauth {
    reverse_proxy 127.0.0.1:18001 {
        flush_interval -1
    }
}
```

If your original configuration uses handle_path to strip the prefix, keep the main path's handle_path unchanged and only add the @mcp_oauth handle forwarding block above separately; flush_interval -1 keeps streaming responses low-latency.

Troubleshooting (FAQ)

1. On first opening the client it says "local V2 environment or public configuration not found" and the "Start MCP" button is greyed out, with a config.toml read failure at the bottom

Cause: local initialization/deployment not yet completed, the extracted directory is incomplete, or config.toml is missing/unreadable in the current working directory.

Fix:

Confirm the archive was fully extracted to a local non-temporary directory (avoid double-clicking to run inside the archive).

Follow the Quick Start and run the initialization/deployment script first to generate the local runtime environment and config.toml.

Check that config.toml exists, its format is complete, and the current user has read permission; restart the client after fixing.

2. The console shows "public verified (green light)", but Gemini calls keep returning 401 Unauthorized

Cause: the console green light only means the public /mcp is reachable and returns the expected 401 + Bearer challenge; if the reverse proxy misses forwarding the .well-known / OAuth paths, or overrides the Authorization request header at the proxy layer, the client cannot complete OAuth discovery and authentication.

Troubleshooting:

Visit the public /.well-known/oauth-protected-resource and /.well-known/oauth-authorization-server in a browser or with curl, and confirm both return 200 application/json rather than 404.

Check whether the Caddy/Nginx /mcp route still has a fixed Authorization header override; if so, remove it immediately and reload the configuration.

After changing, re-initiate OAuth authorization on the Gemini side and confirm via the local console popup; in manual Bearer mode, make sure you enter the latest credential generated at this startup (old credentials die when the service restarts).

## FAQ

> Before asking, update to the latest version and include: version number, a screenshot of the original error text, and a console screenshot. Just saying "can't connect / something's missing" gives nothing to diagnose.

### 1. Running install.ps1 is blocked, PSSecurityException / digital signature required

This is Windows script execution policy, not a broken package. Pick one of two fixes:

1. Update to the latest version and click the "One-click install environment" button in the console — new versions bypass execution policy themselves, no script handling needed.
2. Run it manually (don't just type the filename):
   `powershell -ExecutionPolicy Bypass -File <your path>\install.ps1`

Prerequisite: install uv first (`winget install astral-sh.uv`, reopen the terminal afterwards), otherwise the next step reports uv is not a command. After installing, double-click the EXE in the same folder; don't copy the EXE out on its own.

### 2. The browser extension can't connect (tunnel / Cloudflare being up doesn't help)

**Bridge disconnected** means pairing is unavailable. Open **Real tab extension** and check the selected browser and mode.

1. For a missing `tool_profile` or `real_tab_allowed_origins`, enter exact HTTPS sites and choose **Save and enable**. Restart the service. Check for an environment override if the profile stays unchanged.
2. For a missing Native Host, choose **Register Native Host**. A conflicting third-party registration is left untouched.
3. With all three checks passing, verify the local service and reload the current `extension` folder. The host retries automatically. After a manual disconnect choose **Reconnect**. Enter a pairing code only once the bridge is connected.

### 3. Why can't Gemini use Route A (stdio)?

It's not that the project doesn't support it; the Gemini consumer client has no local MCP entry point. Route A requires the client to start a local process on your computer, which local Agents like Claude Code, Codex and Antigravity can do; Gemini web / the Windows client are essentially cloud services, and custom-app connections originate from Google's servers, so they can only reach public HTTPS — hence Route B is mandatory: console + public entry point (no-domain mode with Tailscale Funnel is enough, no server purchase needed) + entering the 6-digit code to link.

In one line: **use Route B for Gemini; if you want purely local with no public exposure, switch to a local Agent client and use Route A.** Gemini CLI is a local tool and can use Route A; it's the consumer Gemini client that can't.

### 4. Is the reverse proxy step mandatory? Can an Agent install it itself?

The reverse proxy is **not mandatory**; it depends on usage:

- For local Agent clients (Antigravity, Claude Code, Codex, etc.): use Route A stdio — no reverse proxy, no console.
- Only when a cloud client like web Gemini needs to connect in is a public entry point required, and then no-domain mode (Tailscale Funnel) suffices; a reverse proxy isn't strictly necessary and no server purchase is needed.

Yes, an Agent can install it itself: this README has an installation guide for Agents — just hand it the repo link. Installing inside a workspace is fine; don't move the whole folder afterwards.

### 5. I had GPT / another AI modify the code, and then things broke

First extract the **original package into a new folder** and test against it: if the original works, the modification broke it (most commonly the extension / native_host paths and registration were touched); if the original doesn't work either, troubleshoot against the original. When asking, include what the modifying party said verbatim / error screenshots.

## Acknowledgements

This project benefited in design and implementation from the following open-source projects, with thanks:

- [LXG1218/auto-computer](https://github.com/LXG1218/auto-computer): ideas and practice reference for computer automation control
- [Windows-MCP](https://github.com/CursorTouch/Windows-MCP): a pioneering implementation of a Windows desktop MCP service
