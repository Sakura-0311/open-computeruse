# Local Agent planner capability investigation (3.8.0)

> This is the original paired-route capability investigation, not the current release compatibility matrix. The final 3.8.0 candidate additionally provides separate, opt-in experimental [Codex](experimental-native-codex.md) and [DSH Host](dsh-host-companion.md) routes, with their stated limitations. The findings below about ordinary CLI inference remain unchanged.
> 本文记录原配对路线能力调查，并非最终发行兼容矩阵。3.8.0 另提供独立、主动启用的实验性 [Codex](experimental-native-codex.md) 与 [DSH Host](dsh-host-companion.md) 路线及其明确边界，下文普通 CLI 推理调查结果不变。

## Original result / 原始调查结果

At the time of this investigation, ordinary direct use of an already logged-in third-party Agent was **not supported**. The installed local Agent connection is an MCP configuration, not a proof of login or a no-tool inference API. We will not automatically launch a vendor CLI or choose the first detected Agent. The planner connection now prioritizes an explicit paired Agent route without a cloud API key, and separately labels the API fallback. A paired route is the existing, user-initiated `ocu-text-agent` bridge, not direct native Agent invocation. It cannot give the Agent desktop execution/approval tools through that bridge.

**本次原始调查中普通直连未支持。** 控制台已有 MCP 配置不能证明 Agent 已登录，也不能证明具备安全无工具推理接口。不会自动启动第三方 CLI，不会在多个 Agent 中静默选择。规划连接优先提供现有手动配对路线（不需要云端 API Key），API 另列为主动选择的备用路线；绝不将配对或 API 冒充厂商原生直连。配对服务仅能申请一步、读取已授权观察、提交当前快照单个候选，执行和 L3 逐次确认仍由 OCU 原门处理。

## Verified capability matrix

| Agent | Read-only installed evidence | Native no-tool direct planner | Reason / official evidence |
|---|---|---|---|
| Codex | CLI 0.163.0; actual `exec --help`, `app-server --help` | Blocked | [Exact 0.163.0 temporary structured TUI helper](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/tui/src/temporary_structured_request.rs) uses empty environments/dynamic tools/selected roots, disables built-ins and reads the entire effective config to disable each MCP explicitly. No public RPC for the internal helper. [Config merge source](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/config/src/merge.rs) deep-merges tables, so an empty MCP table does not erase existing entries; [config/read parameters](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/app-server-protocol/schema/json/v2/ConfigReadParams.json) have no MCP-name-only projection. [MCP status source](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/codex-mcp/src/mcp/mod.rs) creates an eager connection set. Neither reading full config potentially containing credentials nor launching arbitrary MCP to list names is acceptable. [Exec source](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/exec/src/lib.rs) retains an execution environment; disabling shell alone does not remove environment tools. |
| OpenCode | CLI 1.18.34; actual `run --help`, `--pure` | Blocked | [Exact v1 config loader](https://github.com/anomalyco/opencode/blob/v1.18.34/packages/opencode/src/config/config.ts) merges account/well-known/managed config and external MCP after inline config. `--pure` disables external plugins, not all other MCP starts. Permission restrictions on model-facing calls do not prove no arbitrary server bootstrap. |
| DeepSeek Harness | Installed official npm metadata @deepseek-ai/dsh 0.1.7-alpha.1; installed package README only | Blocked | The installed sdk-minimal README explicitly retains a persistent shell with danger-full-access and requires environment API key while omitting managed credentials; headless inherits ordinary base tools. [Official CLI guide](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/README.md), [headless reference](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md). No login-reusing inference-only mode verified. The local wrapper's help attempted a profile bootstrap and was denied by the sandbox, so it was not invoked again. |
| Claude Code | Not found in installed executable checks | Unverified / blocked | [Official CLI flags](https://code.claude.com/docs/en/cli-reference) can disable built-in tools, but managed MCP/configuration caveats and exact installed version must be verified. No installed integration was exercised. |
| Gemini CLI, Cursor, other configured vendors | Console's cached MCP detection only; no verified capability to run a native planning turn | Unverified / blocked | No proven no-tool/no-MCP/native-auth mode in this QA. No automatic subprocess, no inference request. |

No direct vendor audio/ASR capability was verified. No vendor login status, credentials, tokens, model inference, paid requests or actual user's browser/desktop contents were inspected or invoked. No changes to third-party Agent configs.

## Practical fallback / 可用配对路线

Open the unified Local Agent / planner connection dialog. Select the paired local Agent route, copy the optional separate stdio MCP setup, merge **a separate server** named `ocu-text-agent` into the chosen Agent's configuration (do not replace the main MCP configuration), have that Agent call `connect_bar`, and enter its pairing code in the masked field. The copied command uses the installed OCU runtime Python, `-m open_computeruse.text_agent`. The code is a local short-lived pairing credential, not an API key; the same live stdio handshake renews its one-hour lifetime, and an expired code or Hub/session restart requires re-pairing. Stored values are DPAPI encrypted and never displayed. Testing validates only the pairing handshake, not supplier authentication or a model response. No silent cross-provider fallback.

现有配对路线：使用独立的 `ocu-text-agent` stdio MCP，**合并新增服务而非覆盖主 MCP 配置**；让选定的 Agent 调用 `connect_bar` 后填入隐藏的配对码。配对码不是 API Key，同一存活的 stdio 配对握手会续期一小时，过期或 Hub/会话重启后需重新配对。连接测试只验证配对，不代表登录状态或模型推理成功。显式锁定 > 默认 > 跟随已选择的连接，失效时不会静默切换其他供应商。

## Reproducible isolated evidence

- Actual real OCU stdio bridge subprocess, two fake Agent clients and temporary authenticated loopback fixture hub, no actual model requests or desktop actions. Exact tool list: connect/request/collect/propose; authorized frame only, different client's candidate rejected, one current element reference accepted by OCU's parser, same candidate replay rejected.
- Real C# DPAPI isolated settings: paired local route no cloud key, no direct audio claim, priority and disconnect without implicit fallback. Existing action/security tests retained.
- Windows C#5 build; nine locales for source choice, capability and pairing/expiry explanations.

Future direct integration is gated on a vendor-supported explicitly no-environment/no-tool/no-MCP native-auth interface with a positive, non-secret capability proof and separate user acceptance, not prompt instructions alone.
