# OCU 3.9 / 4.0：分版实施与验收

This is a development contract, not a statement of shipped or live-tested compatibility.
本文是开发和验收约定，不是已发布、已真机通过的兼容声明。

## 3.9.0: bring any Agent to Sidekick

Three interoperable lanes:

1. **Native/pinned provider routes.** Keep the existing experimental Codex and DSH Host integrations. Add a protocol-based ACP route for locally installed, explicitly selected compatible vendors or a custom ACP implementation. No automatic login, installation, credential import, arbitrary shell command, or silent provider switch.
2. **Universal MCP pairing.** Any Agent implementing the required stdio MCP tool calls can pair with OCU using a separate `ocu-text-agent` server. The Agent user starts the tool conversation; a plain MCP installation is not proof that OCU can wake that Agent or access its model. Document manual fallback for unsupported native launchers. Keep code masked, scoped, short-lived and revocable. After upgrading from 3.8, restart the Agent MCP server/client and call connect_bar again to obtain the new generation-bound code. 从 3.8 升级后请重启 Agent 的 MCP 服务或客户端，并重新调用 connect_bar 获取代次绑定的新配对码。
3. **API/other local model route.** Existing explicit API key and custom endpoint options remain; no forced new credentials when a supported native/paired route exists.

ACP is a protocol for agents, not a sandbox or an inference-only endpoint. No filesystem, terminal, MCP servers, or tool permission capabilities are supplied by OCU. A request for agent tool execution is rejected, and any unexpected/late response fails closed. A vendor may already have its own tools, which can run outside OCU's approval boundary. Native ACP must remain an explicit, default-off experimental route with risk confirmation; users can disconnect instantly. No selected window data or credentials before the original OCU approval gates. ACP receives text only; do not implicitly claim image/audio capability. Model outputs are candidates, never execution permissions.

### Official compatibility evidence (2026-12-22)

| Agent | Vendor/registry entry | Route |
| --- | --- | --- |
| Codex | Existing pinned app-server | Existing experimental adapter; optionally ACP adapter only when explicitly supported |
| DSH | Existing DSH Host | Existing official-version Host route |
| Antigravity | [Official ACP](https://antigravity.google/docs/cli/acp/) | `agy acp` |
| Gemini CLI | [ACP mode](https://geminicli.com/docs/cli/acp-mode/) | `gemini --acp` |
| Qoder | [ACP](https://docs.qoder.com/cli/acp) | `qoder --acp` |
| OpenCode | [ACP CLI](https://opencode.ai/docs/cli/acp/) | `opencode acp` |
| GitHub Copilot | [CLI reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference) | `copilot --acp` |
| Qwen Code | [Official docs](https://qwenlm.github.io/qwen-code-docs/en/developers/architecture/) | `qwen --acp` |
| Kimi | [ACP](https://moonshotai.github.io/kimi-code/en/reference/kimi-acp) | `kimi acp` |
| Claude Code | [ACP adapter](https://github.com/agentclientprotocol/claude-agent-acp) | separately installed upstream adapter, not native Claude CLI ACP |
| Cline | [ACP registry entry](https://raw.githubusercontent.com/agentclientprotocol/registry/main/cline/agent.json) | `cline --acp` |
| Cursor | [ACP registry entry](https://raw.githubusercontent.com/agentclientprotocol/registry/main/cursor/agent.json) | `cursor-agent acp`, official Windows shell wrapper is not automatically executed |
| Grok Build | [Official ACP](https://docs.grok.com/build/cli/headless-scripting) | `grok --no-auto-update agent stdio` with announced cached-login authentication only; no key import |
| Other registry vendors | [ACP protocol matrix](https://github.com/agentclientprotocol/registry/blob/main/.protocol-matrix/latest.md) | use a compatible explicit custom entrypoint or MCP pairing |
| Other / future | [ACP protocol and security](https://agentclientprotocol.com/protocol/v1/security) or MCP stdio | explicit custom ACP or generic manual MCP pairing |

The commands above are documentary capability evidence, not commands to execute blindly. A registry initialize test does not prove login, model reply, permission behavior, or complete Sidekick behavior. Vendor versions and native launcher formats are checked individually. Windows shell shims are not executed by the experimental native route. Unsupported installations remain available through the explicit MCP pairing path where the client supports it. No agent is automatically opened or invoked merely because it is detected. MCP sampling is not universally supported and is deprecated in MCP 2026-07-28; never assume generic sampling or background wake-up. See [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/deprecated.md).

### Local ACP discovery

The Windows local model editor offers read-only discovery of exact supported native CLI names on bounded fixed-drive PATH entries and explicitly recognized Node packages/layouts (Gemini CLI, Qwen Code and the upstream Claude ACP adapter), plus the exact native OpenCode npm layout (opencode-ai/bin/opencode.exe). If the OpenCode executable advertises bun.exe as its original filename, discovery lists it as unsupported without allowing selection, fingerprinting or launch: that metadata cannot establish a distinct trusted standalone binary. The existing interpreter rejection remains unchanged. An eligible single candidate can fill its vendor and path. Multiple candidates need explicit selection; missing or unsupported entries remain manually selectable, including custom ACP. Discovery neither executes the detected program nor verifies publisher, sign-in or model functionality. It does not save settings, install software, grant permission or enable a route. The existing explicit test/consent and full executable or dual Node fingerprints remain authoritative. Existing saved paths are not overwritten.

### 3.9 gate

- Fresh/upgrade defaults, explicit route selection & risk confirmation, independent disconnect/revoke; DPAPI settings; no secrets in UI/logs.
- Bound executable identity, consent generation, model/route identity and active cancellation; stale, changed, timeout, unpaired, replayed and malformed response cannot dispatch.
- Tests exercise ACP initialize/session/new/session/prompt, hostile peer, tool/permission requests, max limits, cancellation/retirement, and authentic final text via synthetic executable. Pairing tests cover lifecycle and strict permission boundary.
- Actual independently installed clients are marked validated only after an authenticated real model reply and a safe controlled Sidekick action. No live account test means status is "protocol compatible / not live-tested", never "fully supported".
- Existing desktop authorization gates, scoped/long-term permissions, formal L3 risk actions, remote off by default, screenshot safety, stop receipts, sensitive windows, nine locales, extension and installer regressions are preserved.
- Full Windows local test gate plus hosted Windows/macOS reproducible CI; release only after user confirmation. No publishing historical private source.

## 4.0.0: measurable fluidity, not a language rewrite

Freeze the 3.9.0 baseline before 4.0 changes. Collect cold and warm P50/P95/P99, wall/CPU time, peak memory, payload sizes and failure counts in repeatable synthetic fixtures and separately authorized real Windows fixtures. Run at least 100 warm repetitions x 3 interleaved rounds where feasible, across 1080p/1440p/4K and 100%/125% DPI.

Prioritize capture session and frame copy, image decode/crop/resize/JPEG/base64, UIA cross-process round trips, IPC copies/threads, polling and WPF responsiveness. Existing native Pillow/WGC components mean a Rust port must prove reduced copy/encoding/IPC cost rather than assume faster math. Only after measurement adopt a small Rust library/worker with bounded data, pinned builds, cancel/timeout/error handling and fallback/rollback. No Rust migration of policy, credential handling, target identity, L3 approval, stop barrier or final input commit.

Candidate acceptance targets (not measurements yet): WGC warm P95 -30%, image CPU -30%, UIA P95 -20%, local observe/execute/feedback excluding vendor inference P95 -25%, UI state feedback P95 <=100ms, small local IPC P95 <=20ms; no reduced task success ratio, no safety regression, no increased peak memory. Model-network latency reported separately.

4.0.0 ships only after 3.9.0 compatibility gate and separate performance/security regression. Do not migrate established C drive OCU until 4.0.0 release is confirmed; new development artefacts prefer D drive.