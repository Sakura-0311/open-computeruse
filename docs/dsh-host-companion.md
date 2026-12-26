# dsh-Sidekick / DSH 伴行 Host 插件（实验性）

**Compatibility:** Windows x64, official DeepSeek Harness `0.1.7-alpha.1`, `0.3.0-rc.3`, `0.3.1`, and `0.3.2` only (for `0.3.0-rc.3`, Desktop vendor package contracts were inspected, synthetic compatibility verified, and actual Desktop installation and protected discovery-file creation verified; for `0.3.1` (`@deepseek-ai/dsh@0.1.5-rc.1`) and `0.3.2` (`@deepseek-ai/dsh@0.1.6-alpha.2`), Desktop vendor LLM `prepareCall`/`currentSelection` contracts were inspected and match, while `dsh-experimental-speech-to-text` is absent in both runtimes so local SenseVoice returns `not_ready`; actual alpha.1 Host loading and full Sidekick task integration and voice on any version remain unverified; a real authenticated arithmetic reply (42) was verified on 0.3.0-rc.3 only). This is an optional OCU plugin, not an official DeepSeek product. It uses native Host interfaces; it is not the Orb plugin and does not upgrade DSH. The OCU Windows download includes `dsh_host/dsh-sidekick-4.5.0.tgz` and its SHA-256 sidecar. Installing OCU does not install or turn on the DSH plugin.

**兼容范围：** Windows x64，仅限官方 DSH `0.1.7-alpha.1`、`0.3.0-rc.3`、`0.3.1` 与 `0.3.2`；`0.3.0-rc.3` 已核对 Desktop 厂商包接口并通过合成兼容测试，实际 Desktop 安装和受保护发现文件生成已验证；`0.3.1`（`@deepseek-ai/dsh@0.1.5-rc.1`）与 `0.3.2`（`@deepseek-ai/dsh@0.1.6-alpha.2`）已核对 Desktop `prepareCall`/`currentSelection` 规划接口匹配，但两者运行包均不含 `dsh-experimental-speech-to-text`（本机 SenseVoice 语音会明确返回 `not_ready`）。alpha.1 的真实 Host 加载及各版本的完整伴行任务联调与语音仍待验；仅 0.3.0-rc.3 已验证真实登录模型返回算术答案 42。

**Full companion experience:** [open-computeruse](https://github.com/Sakura-0311/open-computeruse) is the original desktop/MCP application. dsh-Sidekick connects DSH's native planning and local speech to it. With both installed, OCU supplies the compact always-on capsule, subtitles and interruption, supervised computer/browser operations, isolated browser and browser-extension integration, scope-based and L3 approvals, multilingual settings and public-tunnel connectivity. The plugin by itself is not an independent desktop automation engine. The optional package installer guides users to the verified official OCU release; it does not auto-enable any permission.

**完整联装体验：** [open-computeruse 官方仓库](https://github.com/Sakura-0311/open-computeruse) 是原本的完整桌面与 MCP 应用；dsh-Sidekick 复用 DSH 原生规划及本地语音，与 OCU 联装后即可使用小胶囊、字幕、打断、受控电脑／浏览器操控、隔离浏览器、浏览器插件、范围授权及 L3 正式审批、九语言控制台和公网隧道。插件自身不越过 OCU 直接操控电脑。可选联装入口只引导安装经过校验的官方 OCU，不自动打开任何权限。

## 使用方法

1. 解压 OCU Windows 4.5.0 语言包，确认 `dsh_host` 文件夹中的 tgz 与 SHA-256 校验文件。
2. 在正在使用的 DSH 的插件管理页添加这个本地 tgz。如果使用的是 `dsh web` 的 web profile，可在解压目录执行官方本地安装命令：`dsh plugin --profile web add ".\dsh_host\dsh-sidekick-4.5.0.tgz"`。不要把插件装到错误的 profile。安装只注册，不自动启用。
3. 在 DSH 插件管理器里找到 `dsh-sidekick`，核对版本及风险后手动启用。尚未热重载的 Host 需要重启 DSH 才应用插件状态。
4. 打开 OCU「设置 → 连接 → 本地 Agent / 规划连接」，在风险确认后选择实验性 dsh-Sidekick Host 路线。它读取仅在本机授权生成的桥接描述并核验 Host 当前模型，不要求重新填供应商 API Key。真实推理按 DSH 当前模型的额度或计费，不会自动改用另一个供应商。
5. 可在伴行语音设置选择 DSH SenseVoice 本地转写路线。需要 DSH 的官方 SenseVoice 模型已就绪；缺失时先在 DSH 自己的语音设置完成准备。OCU 不自动下载、不上传至另一 ASR 服务。任何语音转写与规划执行都须通过对应同意和授权流程。

停用时，先关闭 OCU 中的 DSH 路线（现有任务被撤销），再关闭 DSH 插件行。不要把真实 Host 的鉴权地址、token 或 API key 发到 OCU 或其他 Agent。插件发现文件中的独立临时桥接令牌也不要分享。

### 可选 OCU 联装

DSH 设置页的 dsh-Sidekick 安装引导提供官方链接和本机运行命令。alpha.1 Web 接口不能可靠证明调用来自本机真人，因此不开放远程安装 API。用户在已验证的插件包目录双击 `Install-OCU.cmd`，或本机执行 `powershell.exe -NoProfile -File ".\install-ocu.ps1"`；安装助手检测常见 OCU 安装，要求本机两次明确确认后才下载固定版本官方包、校验双 SHA256、安全解压至新目录并打开 OCU 自带环境准备界面。不自动运行安装或授权、已有安装不覆盖。下载期间没有单独取消按钮，单次下载有超时；未公开 4.5.0 或验证失败时停止。正式独立 npm 发布之后，才可在本机运行 `npx --package dsh-sidekick@4.5.0 dsh-sidekick-setup`。

The optional setup helper requires a local native confirmation (twice), fixed official release, two matching SHA-256 sources, a protected new destination and a final console launch. The DSH Web settings page provides guidance only, because alpha.1 does not prove local caller identity. Do not run the npm setup command until the package is publicly released. Existing installations are not overwritten, and permissions remain unchanged.

## Setup

Install the bundled local tgz in the **active DSH profile**, leave the individual plugin row disabled until you intend to use it, and explicitly enable the experimental DSH Host route in OCU. Use the bundled checksum and plugin manager; the optional `dsh web` CLI example above applies to the web profile only. No account credential or provider key is copied. The Host's selected model may consume its existing allowance or incur fees. Test connection is a status check, not a model task.

DSH SenseVoice is a separate optional local speech route. It uses an already-ready official speech model and requires explicit consent; no automatic download, network fallback, or microphone capture during setup. Stop the OCU route and disable the dsh-Sidekick plugin to revoke access; a DSH profile without hot reload may need a restart to apply its plugin toggle.

## Security and acceptance / 安全与验收口径

- Plugin bridge: localhost only, random scoped per-start token, protected user-private discovery, version/generation and request checks. No official Host authentication URL or supplier credentials are passed to OCU.
- Planning: direct Host LLM stream, empty tools array; no Session/Agent tool runner. The response is a candidate, not permission. Actual OCU desktop actions still go through the existing observer, single-step execution and L1–L3 authorization system.
- The supplier receives only the bounded text submitted for planning; the selected DSH speech service receives the audio locally. No automatic different-provider fallback. DSH or other installed vendor middleware is not under OCU's control; this remains experimental.
- Official interface references: [DSH 0.1.7-alpha.1 exact source](https://github.com/deepseek-ai/deepseek-harness/tree/c36a83ff6bb95e3f82cf79f9be7c724270a8aa61), [native speech-to-text](https://github.com/deepseek-ai/deepseek-harness/blob/c36a83ff6bb95e3f82cf79f9be7c724270a8aa61/packages/experimental/api-speech-to-text/README.md).
- Synthetic Host/connector tests are not proof of live DSH account planning or real microphone recognition. Actual 0.3.0-rc.3 Desktop installation and protected discovery-file creation were verified. Actual alpha.1 Host loading and full Sidekick task integration and voice on either version still require separate acceptance; one real authenticated arithmetic reply (42) was verified on 0.3.0-rc.3 only.

OCU 授权门不会被放宽；Host 返回的候选动作不是用户许可，L3 仍逐次正式确认。Host 只做无工具的规划推理及本机转写，不启动普通会话、不卡在另一供应商上自动继续。供应商或其他 Host 中间件仍由 DSH 管理，不能宣称 OCU 对其完全隔离。0.3.0-rc.3 Desktop 的实际安装和受保护发现文件生成已验证；alpha.1 的真实 Host 加载及两个版本的完整伴行任务联调与语音仍待验；仅 0.3.0-rc.3 已验证真实登录模型返回算术答案 42，合成测试通过不能代替真实推理和语音结果。
