<div align="center">

# open-computeruse

Python 包已改为 `open_computeruse`。旧名 `gemini_computer_use` 会转发到同一套模块并提示弃用，兼容期为一个版本。

**Open Computer Use（伴行）lets you operate your Windows desktop alongside your AI agent — file navigation, app control, UI interaction and QA testing, through one MCP endpoint with explicit user approval.**
**让 Open Computer Use（伴行）陪你一起操作 Windows 桌面：文件导航、应用控制、界面交互与自动化测试，通过一个 MCP 入口并由你明确确认。**

**Windows 为主要支持平台；macOS 为 Beta。**

本项目由 Sakura-0311 独立开发。

[![License: MITNC-1.0](https://img.shields.io/badge/license-MITNC--1.0-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Sakura-0311/open-computeruse)](https://github.com/Sakura-0311/open-computeruse/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%2010--11-blue)
[![macOS Beta](https://img.shields.io/badge/macOS-Beta-lightgrey)](https://github.com/Sakura-0311/open-computeruse/releases/latest)
![Python](https://img.shields.io/badge/python-3.13-blue)

[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](docs/locales/README.zh-TW.md) | [日本語](docs/locales/README.ja-JP.md) | [한국어](docs/locales/README.ko-KR.md) | [Français](docs/locales/README.fr-FR.md) | [Deutsch](docs/locales/README.de-DE.md) | [Italiano](docs/locales/README.it-IT.md) | [Русский](docs/locales/README.ru-RU.md)

</div>

<!-- mcp-name: io.github.Sakura-0311/open-computeruse -->

Windows v3.4.0 的[本地 Agent 连接](docs/local-agents-v3.4.0.md)新增 15 个可写目标；Qoder 国内版已核实使用 `~/.qoder-cn/settings.json` 并移除实验性标注。

Windows v4.1.1 进一步打磨日常体验、界面细节、多语言与稳定性：首开未配公网入口改中性「待配置」并直达远程访问设置，清理高级页空白卡与展开箭头白圆圈，统一自有域名探活与授权排队引导，本地 Agent 测试连接改为严格只读并支持超时真中断，Gemini 子代理补充锁续租与急停子进程树清理，伴行语音加静音/过短拦截与语言切换实时刷新，插件握手后自动变绿，`dsh-Sidekick` 核对放宽至 DSH `0.3.1`/`0.3.2` 规划接口，补齐旧名 `open-computer-use.exe` 兼容、完整卸载选项、休眠唤醒探活、日志轮转与端口占用诊断。

Windows v4.2.0 新增 **协同模式**（默认全关、逐对开启、授权不传递，本版仅开放「消息直达」档，委派操作档暂未开放）：包含批准矩阵、实时 **Agent 交流区**（旁观、暂停/恢复整条链、取消未送达、点开全文、以用户身份插话标注）、时间线审计、下放为子功能的蜂群模式（成员权限只读协同矩阵），以及不抢焦点、可贴左/右边缘、适配混合 DPI 的窄条侧边栏与 1+2 消息可视化（光路脉冲五态 + 蜂群信标接力 + 关闭系统动画降级）。同时修复 Windows 回环端口探测导致主状态永久卡「检查中」的问题，补齐 OS 监听表优先检查、半死监听识别（含占用进程与 PID）、总超时兜底及重试探测 / 直接启动 / 查看占用进程操作条。

Windows v4.2.1 是针对协同模式与端口诊断的安全与稳定性补丁：补全敏感凭据形态拦截（覆盖 Open Computer Use 自有全部令牌格式、JSON 与下划线键值、JWT、GitHub/AWS 密钥、零宽字符剥离、URL/Base64 还原复扫以及带连字符/空格/远关键词六位码）；修复超过 200 条消息后最新消息从交流区与侧边栏消失的问题；将旧协调工具（`agent_register`、`hub_mail`、`hub_task`、`hub_dispatch`）统一纳入协同与蜂群总闸，关闭协同即关闭全部多 Agent 互通，不保留兼容双轨；补齐回传远程门禁与双参数身份校验、急停与终态不可复活/不可覆盖保护、手改委派档位一致降级显示、蜂群广播单链上限与密钥脱敏落痕及统一剪裁、用户插话全体可达与已读确认、蜂群排队分支琥珀色呼吸与减少动画闪烁、动画定时器停表与字典剪枝、`WM_DPICHANGED` 响应、极窄高缩放字幕避让、离线节点状态保留、急停瞬时锁存，以及端口探测状态切换刷新与重试恢复。

Windows v4.3.0 是针对更新器、多 Agent 安全门禁、急停回执与首次安装 `uv` 引导的热修版：修复桌面端更新器在正常响应路径遇到 `304 Not Modified` 的异常，并与 `updater.py` 对齐 `update-state.json`（补齐 `tag_name`、`release_source`）；将 `hub_lock` 纳入统一蜂群与急停门禁，`hub_task` 的 `claim_next` 与 `update assigned_to` 按单向批准矩阵过滤校验，并在 `require_swarm_gate` 中拦截全局暂停；补齐 `hub_task` 全文本入参敏感信息扫描，将密钥形态检测升级为 NFKC 归一化、剔除全部 `Cf`/`Cc` 不可见字符、循环 URL 解码、Base64/Hex 复扫，覆盖驼峰与中文键名、强密码字符集、数据库 URI、常见厂商前缀及分组六位码；保留 `fp_`、`full-access-`、`local_user` 审计来源与脱敏后的明细，移除急停互通落盘的静默吞错并在失败时降级回执支持重试，同时在 `user_interject` 增加急停拦截；修复 `start-public.py` 代理路径过滤误将 `\r`/`\n` 写成双字符的问题，并改进缺少 `uv` 时的引导，动态读取注册表 `PATH` 与 `WinGet\Links\uv.exe`，提供「复制命令 / 重新检测」按钮。

Windows v4.6.3 新增网页版 AI 经 MCP 接入群聊（Gemini 网页版 / Claude 网页版 / Meta Muse）、品牌图标与精简圆形额度环/叠加头像，以及矩阵默认放行、在线检测与唤醒修复：
- **网页版 AI 经 MCP 接入（`gemini.google.com`、`claude.ai`、Meta Muse）**：我统一了 OAuth 2.1 审批流，修复了反代场景下的 `X-Forwarded-Proto` 与 Chromium CSP3 `form-action` 跨源跳转（改为同源 `<meta http-equiv="refresh">` 桥接），将实验开关 `web-mcp-settings.json` 在安全/完全模式间共享持久化，补齐了完全模式 refresh token 持久化与会话跨刷新稳定，增加了未连入旧网页主体去重归档与最近活跃跟踪，并对齐全部 9 份桌面语言包（各 **2163 键**）。三家网页端按当前策略与本机成员一致开放完整 MCP 工具（含桌面操控与群聊），急停与授权拦截保留。
- **品牌图标、顶部精简头像栏与滚动流畅度**：我嵌入了 Gemini、Meta Muse 与 Claude 网页版透明品牌图标，将群聊顶部成员条改为「单实例图标 + 圆形剩余额度进度环、多实例叠加显示（`×N`），点开后再看各实例与额度」；用签名差异刷新替代了实例页与连接首页每秒全量清空重建，并补齐了 60fps 顺滑滚轮滚动。
- **矩阵默认放行、真实在线检测与 `room_wake` 唤醒修复**：我修复了预测指纹查边漏判导致的 `MATRIX_NOT_APPROVED`，拉入房间即原子建立双向 `message` 边并为存量房间补边（`backfill_room_edges_v1`），默认广播模式改为 `deliver_to_approved`（单个手动 `off` 不再拖垮全群广播）；新增 Windows 本机进程存活判定与远程最近活跃心跳，并在群「反重力」完成 `room_wake` 256 ms 唤醒与自动回复实测（L2 默认仍关闭，可通过 `OCU_ROOM_WAKE_L2=1` 按需开启；L3 保持关闭）。

Windows v4.6.1 是针对 v4.6.0 真机实测问题的热修版：
- **Antigravity 与 OpenCode 额度直读和显示修复**：我更新了 Antigravity 本地 LS 发现逻辑（按存活 PID 优先、优先使用 `application/json` 调用 `RetrieveUserQuotaSummary`、解析嵌套 `response.groups[].buckets[]`），并将原始 `3p` / `gemini` 窗口名显示为友好的 `Claude / GPT` 与 `Gemini` 标签；同时修好了安全/完全模式下的默认 CLI 主目录发现、双窗口按最低剩余百分比取值、隐藏无绑定实例的空池，并适配 OpenCode `session_v2` 的 `time_updated`/`time_created` 时间列与简洁模型名。
- **完全模式地址、急停键解耦、滚轮与插件开关修复**：我兼容了从 v4.5.0 stdio 进程升级时的旧 `Esc` 互斥量，修好了连接页完全模式切换、公网与 OAuth 地址展示及真实端口显示；将急停键改键拆为独立小弹窗不再混入高级设置；将本机群聊收发与正常退出流程从桌面急停解耦（主动桌面急停时远程调用仍按 fail-closed 拦截）；修复了嵌套滚动区的鼠标滚轮下滑；让完全模式下的“插件完全模式”开关可直接点击并弹窗确认；将 EgoLite 实验支持放宽为签名校验通过的 `0.6.5.39+`；补齐了群聊空态收起房表按钮、主题化发送按钮与复选框修复，并同步对齐全部 9 份桌面语言包（各 **2061 键**）。

Windows v4.6.0 是覆盖伴行、多接口隔离、多 Agent 群聊、额度监控与全局桌面 UI 统一的大版本升级：
- **伴行截图知情授权、全桌面直控、本地流式语音与断点恢复**：我为伴行新增了明确告知接收方地址的截图授权弹窗（仅直连本机或白名单 HTTPS 规划模型可开启截图，选“否”切回纯 UIA 无图观察；主观察与只读 `_peek` 追问遇到密码/凭据或受保护窗口均整窗跳过）；新增主动启用的全桌面直控范围（仅本次会话 / 永久直到撤销，支付、删除、提交等 L3 拦截保留）；新增可选的离线 sherpa-onnx 流式语音包（约 492 MB，SHA-256 校验、音频不落盘）用于按住说话实时字幕与任务中本地喊停；新增 DPAPI 加密预写检查点，异常中断后展示恢复卡片且不自动重试。
- **多接口实例扩展与可解锁委派档**：我将多实例隔离、身份指纹与实例凭据扩展至 Codex、Claude Code、Antigravity、Cursor、OpenCode、Continue、Cline、Roo Code 等客户端（详见[多接口升级说明](docs/multi-interface-upgrade-notes.md)）；补齐矩阵局部范围预设（`selected_nodes`、`clear_subset`）与离线旧节点清理；批准矩阵仍默认全关、委派档默认锁定，但现在支持用户经风险确认后主动解锁委派档（`unlock`）并随时锁定降级（`lock`）或一键全关（`disable-all`）。
- **多 Agent 群聊与额度管理**：我新增了原生多 Agent 群聊（自动两两开通 message 互通、`@` 定向消息、委派任务状态与上下文摘要查看、六层敏感文件扫描与一次性下载票据/SHA-256 校验），并对已绑定的受限远程主体（如 Muse）实行 fail-closed 五工具白名单隔离。同时新增离线优先的额度监控（Codex JSONL、Antigravity LS、Claude 本地消耗、OpenCode DB）、5 小时/周双窗口展示、默认关闭的云端额度查询开关、诚实的「未登录 / LS未运行 / 估算」标注、账户池治理与 20%/10%/耗尽告警。
- **全局 UI 统一与自定义急停键**：我按可扩展皮肤注册表重构了桌面控制台（4 套内置皮肤 × 浅色/深色/跟随系统）、可持久化的 8 路由可折叠左导航、连接首页总览、逐实例卡片（带风险确认的快捷矩阵预设）、2×2 设置总览与统一日志中心（审计/安装/隧道/Agent 日志）、自动更新开关，以及可自定义急停快捷键（默认 `Esc`，统一保存在 `%LOCALAPPDATA%\OpenComputerUse\stop-hotkey.json` 供桌面端与安全/完全模式后端共用；改键后会替换全局唯一注册的急停键，伴行任务期间 `Esc` 仍有效）。全部 9 份桌面语言包已对齐（各 **2052 键**，含恢复的 `v46.*` 文案与全部新界面本地化，无缺无余）。

**v4.6.0 适用范围与验收说明：** Windows 为主要支持平台；macOS 仍为 Beta。真连 Muse、真实账号与云端额度、物理键盘改键、新 UI 真机、真人抢鼠标、真实麦克风流式语音与喊停、实际拉起微信、实体混合 DPI 双屏、真实外部模型与多实例真机仍有未覆盖场景，具体验收范围见发行说明。

Windows v4.5.0 是伴行的一次大升级（参考社区 Skydive R4 实践并按主线安全规则重构）：
- **本机自动选窗修复**：我修好了“点查看详情”等短续句、中文前缀空格、句首应用名和常用系统应用别名，并将 Orca 控制台排除在无目标默认前台之外；模糊或否定目标拒绝猜窗，反重力保留 B3 隐私边界。
- **安全应用发现与拉起/恢复**：我补齐了已开/最小化/隐藏托盘窗口恢复、App Paths、桌面/开始菜单快捷方式、Uninstall 注册表双视图、固定盘已知目录与 Explorer 任务栏/桌面 UIA 精准调用，拒绝危险工具、脚本、重解析点与带参快捷方式。
- **直控开关与 `HumanTakeoverPause` 默认调整**：我引入了独立的「直控」开关（`DirectControl` 默认 `false`），并将「移动鼠标时暂停任务」默认改为 `false`，同时保留急停键、语音喊停、键盘按键与鼠标点击的无条件暂停/停止。
- **规划提速与有界回放（感谢社区成员 `werandl`）**：我新增了 Antigravity ACP 空白预热（180 秒）与任务内热会话复用、受控两步微批、120 ms 高亮淡出、轻量 `feedback_signal` 检测以及预留生命周期槽位的有界 FIFO 回放队列（v4.5.0 时期 9 份语言包对齐为 1481 键）。

Windows v4.4.0 带来纯净白/深色外观重设计、多 Antigravity 实例隔离接入与完全访问生命周期修复：
- **纯净白浅色与深色主题**：我按统一的外观 token 重做了控制台、普通对话框、设置页、协同/伴行页与浏览器扩展引导页，支持浅色 / 深色 / 跟随系统原子保存与动态切换，修复了主按钮早创建遗漏样式及德语、俄语三节点状态标签裁切问题。
- **多 Antigravity 实例接入与隔离**：我补齐了 `--user-data-dir` 进程枚举、profile 指纹身份、可持久改名、逐实例 MCP 配置写入（写入前备份、目录句柄锁定、拒绝硬链接/符号链接与指纹不一致），并派生实例专属 HTTP/stdio 凭据与收紧 ACL；每个实例对应独立协同节点，批准矩阵默认全关、委派档保持锁定。
- **完全访问生命周期修复**：我收紧了优雅关机校验，确保 L3/本机取消与超时退出码下启动器自动退出不再卡住等回车，结束完全访问后只恢复原模式而不连带关闭主控制台。
- **无公网本地伴行与 Antigravity 兼容修复（感谢社区成员 `werandl`）**：我选择性合入了 `werandl` 贡献的 4 项修复——未配置公网网关时完全访问不再反复拉起无效隧道进程；无公网配置时可在安全日常下从控制台直接启动本地伴行（支持 `--sidekick-local`）；兼容 Antigravity ACP 的 `usage_update` 计数事件（仅元数据校验）；使用反重力且目标窗口不明确时改走本机选窗，不向模型外发其他候选窗口标题。
- **9 种语言同步更新**：全部 9 份桌面语言包（各 1469 键）已同步新增主题、多实例与本地伴行文案。

Windows v4.0.0 改进了控制台后台响应、远程代次、急停门禁和有界图像处理。Pillow 仍为默认编码器，原生 PNG 与大帧实验默认关闭。macOS 仍为 Beta；合成测试不等于真实桌面或模型验收。

Windows v3.9.0 新增主动启用的实验性 ACP 通用接入（原生程序或 Node 入口双指纹），加强可撤销的 MCP 单步配对。支持的本机登录可复用；ACP 不是沙箱，合成协议测试不代表真实厂商模型任务已验。[Agent 兼容范围与风险](docs/agent-compatibility-roadmap-3.9-4.0.md)。
伴行原生 ACP 新增本地入口自动检测与单候选路径带入；多候选主动选择、未找到可手选。检测不启动 Agent、不自动授权，也不代表连接已验证。

Windows v3.8.0 重做伴行胶囊框、支持共享规划模型连接及默认／锁定优先级，并将控制台详细设置归入九个独立菜单页。[3.8.0 Windows 指南](docs/sidekick-v3.8.0.md)。原 3.7.1 浏览器及自有域名功能仍保留。

**伴行（Sidekick）是受 Skydive 体验启发的独立开源复刻。** 参考这种交互方式——悬浮胶囊直接说话、字幕实时回话、任务进度看得见、随时打断或接管——伴行将这些体验重新实现为：语音或文字下指令，Agent 在你的真实桌面上干活，你随时能停、能接管。伴行是本项目的独立实现，与 Skydive 无隶属或背书关系；规划模型与语音路线由你自己选（本地模型、自带 API key 或配对 Agent），默认不向任何地方外发。

控制台插件及插件完全访问默认关闭；环境配置自动准备 Native Host，缺少安装时在所选浏览器打开本地安装指引。Windows 稳定版 Chrome/Edge 不接受通过启动参数直接打开内部扩展管理页，用户复制指引中的地址至浏览器地址栏、加载已解压扩展并刷新检测，仍须确认安装及逐站点授权。可选的 [EgoLite 实验探针](docs/egolite-optional-v3.7.1.md) 默认关闭，Windows 固定合成测试页的读取与清理已真机验收，不属于通用浏览器后端。

**Shell 并不是操作系统沙箱。** 默认每条命令仍须明确本机确认。Windows 控制台允许用户主动为合格的已认证来源创建长期权限，包含明确接受风险后的 L3 Shell（默认关闭）；已授权且匹配的操作不重复弹窗，未授权仍申请。Shell 可访问同用户数据与网络，也可能继承管理员权限；data_roots 只约束文件工具。完全访问启动、远程总开关、目标保护、停止与实际提交前复核均保留。[控制台预授权说明](docs/console-preauthorization-3.9.md)。

浏览器输入绑定来源：固定节点点击、有限文本框输入，隔离浏览器支持固定文档滚动。原始按键及 CDP 原始滚动不可用；有跨源 iframe 的页面在逐来源批准后仅可读取。固定 DOM 事件是合成事件；网站必须使用可信键鼠输入时，请切换真人接管。跨源下载重定向直接拒绝；不提供模型任意 JavaScript 执行。

## 📦 下载 / Downloads

每个 Release 提供 9 个独立的 Windows x64 语言包，包内含本地化 `README.md` / `QuickStart.txt` 与 `package-locale.json`。`opencomputeruse.exe` 运行时可在 9 种语言间随时切换（保存在 `%LOCALAPPDATA%\OpenComputerUse\ui-preferences.json`），热更新按当前语言自动匹配对应包（回退 `en-US`），并以 `SHA256SUMS.txt` 校验完整性。

| Language | Locale | Windows x64 | Guide |
| --- | --- | --- | --- |
| 简体中文 | `zh-CN` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-zh-CN.zip) | [指南](docs/locales/README.zh-CN.md) |
| 繁體中文 | `zh-TW` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-zh-TW.zip) | [指南](docs/locales/README.zh-TW.md) |
| English | `en-US` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-en-US.zip) | [指南](docs/locales/README.en-US.md) |
| 日本語 | `ja-JP` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-ja-JP.zip) | [指南](docs/locales/README.ja-JP.md) |
| 한국어 | `ko-KR` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-ko-KR.zip) | [指南](docs/locales/README.ko-KR.md) |
| Français | `fr-FR` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-fr-FR.zip) | [指南](docs/locales/README.fr-FR.md) |
| Deutsch | `de-DE` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-de-DE.zip) | [指南](docs/locales/README.de-DE.md) |
| Italiano | `it-IT` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-it-IT.zip) | [指南](docs/locales/README.it-IT.md) |
| Русский | `ru-RU` | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64-ru-RU.zip) | [指南](docs/locales/README.ru-RU.md) |
| 默认版（简体中文内容，供旧版更新器使用） | — | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-win64.zip) | — |
| macOS Beta | — | [⬇ 下载 ZIP](https://github.com/Sakura-0311/open-computeruse/releases/download/v4.6.3/Open-Computer-Use-v4.6.3-macOS-Beta.zip) | — |

**macOS Beta 架构：** macOS ZIP 必须包含同时具备 Apple Silicon（arm64）和 Intel（x86_64）两个 Mach-O 架构的通用 Swift 启动器，目标系统为 macOS 13.0 及以上。任一架构无法用 SDK 交叉构建时，发版打包将失败，不以通用包名称发布单架构文件。Python 后端通过 uv 按本机架构安装；架构及构建校验不等于两种架构均完成实体 Mac 真机验收，也不代表所有功能在两种架构完全一致。

- **最新版本 / Latest Release**：<https://github.com/Sakura-0311/open-computeruse/releases/latest>
- **PyPI / `--stdio` CLI**：`pip install open-computeruse` → `open-computeruse --stdio`

> **⚠ 浏览器插件别漏装（很多人不知道这一步）**
> 发行包里的 `extension/` 文件夹是配套的 Chrome / Edge 标签桥插件。让客户端操作你**已经登录好的真实浏览器标签页**靠的就是它；不装的话只能走隔离浏览器，很容易被 Chrome 的安全策略拦截，干活费劲。
> 加载只需一次：Chrome 打开 `chrome://extensions`（Edge 打开 `edge://extensions`）→ 开启右上角「开发者模式」→ 点「加载已解压的扩展程序」→ 选择发行包解压目录里的 `extension` 文件夹。按[插件设置说明](docs/browser-tabs-v3.7.1.md)保存站点、注册 Native Host 并重启服务。桥接成功后，在目标标签页点扩展图标，输入控制台给出的一次性码即可配对。

## 给 Agent 的安装教程

> 本节写给替用户安装的 AI Agent（Claude Code、Codex、WorkBuddy、Qoder 等）。人类用户看上面的下载区和 QuickStart 即可。Agent 请整节读完再动手，不要跳步，不要凭经验猜文件用途。

### 先选路线（决定装什么）

| 用户想要的效果 | 路线 | 需要什么 |
| --- | --- | --- |
| 本地 Agent 客户端直接控制电脑（Claude Code / Codex / Orca / T3 Code 等） | **A. stdio** | 只需 Python 包，不用控制台、不用公网 |
| 网页版 Gemini（或其它云端客户端）连进来控制电脑 | **B. 控制台 + 公网入口** | 发行包 + 本机环境 + 一条公网路线（无域名模式或自备 VPS 反代） |
| 本机其它程序走 HTTP 调 MCP | **C. 本地 HTTP** | 发行包 + 本机环境，监听 `127.0.0.1:8001` |

### 路线 A：stdio（最简单，优先推荐）

```powershell
uvx --from open-computeruse open-computeruse --stdio
# 或 pip install open-computeruse 后：open-computeruse --stdio
```

本地 stdio 预授权仅适用于使用 `--stdio --no-bridge` 的独立直连；默认共享中心（`--stdio`）仍使用原审批流程。

在客户端的 MCP 配置里把上面这条登记为 stdio server 即可。验证：客户端能列出工具（如 `list_windows`、`screenshot`）即装好。此路线不需要下载发行包、不需要浏览器插件、不需要公网。

### 路线 B / C：发行包安装（严格按顺序）

1. **解压到固定文件夹**。从本仓库 Releases 下载对应语言的 Windows ZIP，完整解压到一个长期保留的目录（例如 `D:\OpenComputerUse`）。禁止在压缩包里直接运行，禁止只把 `opencomputeruse.exe` 单独拷出来运行——控制台靠同目录的 `start-public.py` 和 `src\` 定位项目，单独拷走必然报「未找到本机 V2 环境」。
2. **先装 uv**（`install.ps1` 的硬前置，缺了它第一步就失败）：`winget install astral-sh.uv`，装完**重开一个终端**再继续。验证：`uv --version` 有输出。
3. **运行安装脚本**：在解压目录执行 `powershell -ExecutionPolicy Bypass -File .\install.ps1`。它用 uv 建 `.venv`（Python 3.13）并下载隔离浏览器，耗时几分钟，网络差时更久，不要中途杀掉。验证：`.venv\Scripts\python.exe` 存在。
4. **启动控制台**：双击同目录的 `opencomputeruse.exe`（不要改名，更新器靠这个文件名定位）。本地 HTTP 路线也可以直接跑 `start.cmd`。
5. **（仅路线 B）配公网入口**，二选一：
   - **无域名模式**：先装 Tailscale 并登录，然后在控制台设置里开启无域名（Funnel）模式，控制台会给出公网 URL。这是最适合普通用户的路线。
   - **自备 VPS 反代**：按本文「公网反向代理配置」一节部署，需要用户自己的域名和服务器。
   - 没有公网入口时控制台的「启动 MCP」按钮是灰的，这是正常状态，不是故障。
6. **连接客户端**：将公网 URL（形如 `https://<host>/mcp`）填入 Gemini 自定义应用。授权时本机控制台显示具体请求；请用户核对后点击“批准并显示验证码”，再亲自填入验证码（请求有效期 5 分钟）。重复点击不会覆盖待确认请求，须先批准、拒绝或等待过期。Agent 不得猜测或重复使用验证码。
7. **装浏览器插件**（要操作用户真实 Chrome/Edge 标签页时）：按本文顶部「浏览器插件别漏装」的步骤加载包内 `extension\` 文件夹。这一步要在浏览器界面里点，Agent 应把步骤发给用户操作，不要试图改注册表绕过。
8. **验收**：本地 `http://127.0.0.1:8001/mcp` 未授权请求返回 `401` 说明服务在跑；`http://127.0.0.1:8001/_hub/admin/status` 能返回状态 JSON；最后让客户端实际调一次截图类工具，拿到真实桌面状态才算装完。

### 常见报错对照（先查表，不要乱改代码）

| 现象 | 真实原因 | 处理 |
| --- | --- | --- |
| 「未找到本机 V2 环境或公网配置」 | `.venv` 没装，或没配公网入口，或 EXE 不在项目文件夹里 | 回到第 1 / 3 / 5 步逐项核对 |
| `install.ps1` 报 `uv` 不是命令 | 没装 uv，或装完没重开终端 | 第 2 步 |
| PowerShell 拒绝运行脚本 | 执行策略拦截 | 用第 3 步的 `-ExecutionPolicy Bypass` 写法，不要改系统全局策略 |
| 端口 8001 被占用 | 多半是已有实例在跑 | 先查 `/_hub/admin/status`，确认是本程序就不要重复启动；不要盲目杀进程 |
| Gemini 提示「必须关联账号才能使用此自定义应用」 | 授权同意页没走到输码那步，或用了上一轮的旧码 | 只点一次「下一步」，立刻在新开的页面输最新 6 位码；控制台的授权进度卡会显示卡在哪一步 |
| 用到一半断连、反复要输码 | 旧版本令牌刷新丢包误杀会话 | 更新到 v3.0.3 或更新版本 |

### Agent 红线

- 不要为了「装上」而修改 `src\` 源码、关闭 OAuth、或把服务绑到 `0.0.0.0` 裸奔公网；公网暴露必须走上面的两条路线之一。
- 不要读取或回显 `.state\`、`%LOCALAPPDATA%\OpenComputerUse\` 里的令牌、密钥、公网随机路径；向用户汇报时只说状态，不贴凭据。
- 完全访问模式的本地确认和验证码输入必须由用户本人完成，Agent 只负责把步骤说清。
- 装完把「用了哪条路线、公网 URL 的域名部分、验收结果」汇报给用户即可，不要把整份日志贴回去。

## 📑 目录

- [给 Agent 的安装教程](#给-agent-的安装教程)
- [完全访问 Phase 2（本地开发）](#完全访问-phase-2本地开发)
- [Windows 桌面应用](#windows-桌面应用)
- [启动与连接](#启动与连接)
- [工具配置](#工具配置)
- [桌面控制会话](#桌面控制会话)
- [后台窗口操作](#后台窗口操作)
- [独立浏览器](#独立浏览器)
- [操作范围](#操作范围)
- [核验和回滚](#核验和回滚)
- [V2 公网连接](#v2-公网连接)
- [公网反向代理配置（以 Caddy 为例）](#公网反向代理配置以-caddy-为例)
- [常见问题 FAQ](#常见问题-faq)
- [鸣谢](#鸣谢)

## 完全访问 Phase 2（本地开发）

完全访问与安全日常共用本机 MCP 入口 `127.0.0.1:8001/mcp` 和现有 V2 SSH 转发 `127.0.0.1:18001 → 127.0.0.1:8001`。在桌面控制台切换模式并启动；直接在可见 Windows Console Host 中启动时可传 `--access-mode full`，或设置 `GEMINI_MCP_ACCESS_MODE=full`。默认模式为 `safe`。完全访问仍要求本机确认、非提权会话、每次启动生成的一次性 Bearer 凭据，并保留全局单键 `Esc` 急停（提权会话默认拒绝，本机所有者可显式放行，见「管理员（提权）会话下启动完全访问」）。两个模式互斥，不再有 `19451` 服务或独立隧道。

可选 `--full-access-settings` 指向独立 TOML 文件，支持隔离浏览器的 `browser_allowed_hosts`、`browser_headless`、`browser_channel`、`browser_upstream_proxy`、`allow_browser_visibility_override`，以及精确 HTTPS `allowed_origins` 和默认关闭的 `trace_mcp_transport`。本机启动确认后，模式、策略、启动设置和凭据在内存中锁定。磁盘配置变动在下次本机启动时生效。

先调用 `begin_desktop_session`，再把任务令牌传给 `select_window`、`shell_run` 或 `filesystem`。窗口租约依附 15 分钟任务，显示布局或 DPI 变化后重新选择。可选择当前用户的常规非提权主窗口，服务控制台和确认弹窗、锁屏、安全桌面、凭据面和提权窗口受保护。隔离浏览器支持配置 HTTPS 允许域和上游代理。通过 `get_status` 的 `effective_capabilities` 查看实际范围，结束任务调用 `end_desktop_session`。

- `shell_run` 接受 `engine`（`powershell` 或 `cmd`）、`command`、可选 `cwd` 和 `timeout_s`。默认工作目录为第一个数据根，未配置时使用当前用户主目录。整台独立实例同时执行一条 Shell 命令，Job 默认提交内存限额 1024 MiB、最多 16 个进程、30 秒超时，单次硬上限 180 秒。stdout 和 stderr 并发排空，各保留 128 KiB，并返回退出码、毫秒耗时和截断标志。急停、任务结束、取消、超时和服务退出会终止整棵进程树，根进程提前退出也会清理后代。动作已派发且结果无法确认时，先核对结果再重试。
  macOS Beta 的 `zsh` 后端仅通过合成验证。macOS 尚未实现必需的逐次原生 L3 本机确认，因此本版无法通过正常的 macOS MCP 路径批准或执行 Shell 命令，不应视为用户可用的 Shell 功能。后端实现沿用任务授权、超时限制及每路 128 KiB 输出上限。急停和撤销会终止已登记的 POSIX 进程组；若无法确认清理，OCU 将报告结果未知，并禁止继续执行 Shell 直到重启。POSIX 进程组不同于 Windows Job Object，不能确保主动脱离进程组的进程受到约束，也不具有 Windows Job 的进程数及内存限额。
- Shell 继承当前非提权 Windows 令牌。普通用户和使用 UAC 筛选令牌的管理员账户均可启动。提权、UIAccess 和高完整性令牌会被拒绝；已按「管理员（提权）会话下启动完全访问」开启 `GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS=1` 的机器除外，此时 Shell 继承提权令牌。规则拦截显式格式化、原始磁盘、关机重启、提权和控制面路径。间接脚本仍具有同用户读写能力，因此磁盘控制面存在已接受的残留风险。实例凭据仅在内存持有。审计和传输追踪仅记录操作元数据，命令、输出和文件内容由经过认证的 MCP 响应交付。
- `filesystem` 接受 `operation`、绝对 `path`，写入时提供 `text`，移动时提供绝对 `destination`。只有本机配置的 `data_roots` 内可以访问。支持列表、读取、创建或覆盖文本、创建目录、同卷移动和删除。删除文件或空目录须逐次本机确认。文本最多 256 KiB，二进制读取只返回元数据和 SHA-256 摘要。大二进制摘要覆盖前 256 KiB，并标记摘要范围。写入使用同目录暂存文件，落盘并关闭后复核目标身份，再通过同卷原子替换提交。支持 NTFS、exFAT 和 FAT32。可移动本地卷仅在 `data_roots` 显式授权盘符根目录或子目录后开放。UNC、设备路径、备用数据流、重解析点、硬链接及系统和控制面路径受保护。

源码版本 1.7.5 提供 Windows 窗口控制和独立 Chromium，并可显式启用 Chrome 单标签页。MCP Streamable HTTP 唯一监听 **http://127.0.0.1:8001/mcp**。`mcp-endpoint.json` 是本机监听、路径与 SSH 转发映射的单一配置源。

Google 连接器收到的结构化数据以 JSON 文本返回。控制台分别显示公网隧道状态和最后一次通过鉴权的 Google 请求状态。HTTP 响应成功表示服务已发出响应，Gemini 最终能否使用其中的图片需在客户端核对。

MCP 传输追踪默认关闭。需要排查会话 404 或瞬断时，在 `.state/config.toml` 临时设置 `trace_mcp_transport = true` 并重启。每个 HTTP 请求在 `.state/transport-trace.jsonl` 留下一条 `schema_version: 2` 记录，包括 UTC 毫秒时间、请求关联号、HTTP 方法、脱敏路径、状态、耗时、会话池和断流状态。已鉴权请求可用 `sid_in` 和 `sid_issued` 的短哈希关联同一进程中的会话。SDK 已读取且可安全解析的 JSON-RPC 请求会附带已知的方法和工具名。主动关闭记录 `terminated`，SDK 空闲回收单独记录 `idle_timeout`。响应头尚未发出的断开以空状态码记录。

追踪行上限为 1 KiB，每 1 MiB 轮转并保留一个历史文件。记录只包含诊断字段，省略凭据、完整会话 ID、Cookie、工具参数、网页和响应正文。升级时，现有追踪文件可能同时包含旧记录和版本 2 记录。

普通 MCP 和 Gemini 连接器各自使用独立的 HTTP 会话池。两者的有状态传输会话默认在空闲 300 秒（5 分钟）后释放。Gemini 连接器的会话模式授权有效期独立计算，最长 15 分钟。窗口访问通过同一任务的 `desktop_session` 和 `lease` 延续，结束任务时可用 `end_desktop_session` 立即释放授权。

## Windows 桌面应用

双击 Windows 桌面的 `opencomputeruse.exe`，点击「启动 MCP」启动本机服务与独立公网隧道。公网 MCP 探测通过后显示「已连接」。「停止 MCP」或关闭窗口会关闭本应用启动的服务和隧道。

「暂停控制」保持 MCP 连接，拒绝新的控制操作。已经派发给 Windows 或浏览器的操作可能完成，界面在当前调用退出后显示「已暂停」。只能在本机点击「继续控制」，恢复后需要重新观察窗口。`Ctrl+Alt+F11` 急停会终止控制子进程的 Windows Job Object，并阻止新的控制调用。状态查询仍可用，恢复控制需要本机重启 V2。

在地址卡选择「复制地址」即可粘贴到 Gemini，连接名称填写 `open-computeruse`。地址默认遮蔽，显示后按 `Esc` 或切换窗口会重新遮蔽。「复制地址」也可在服务停用时使用。地址受当前 Windows 用户的 DPAPI 保护。

打开标题栏的「授权设置」，选择本次会话或 1–480 分钟，再选择「完全权限」或「按范围自定义」。完全权限在任务首次本地批准后放行本机支持范围内的所有桌面和 MCP 操作。识别到删除用户数据时逐次确认。切换模式会保留自定义勾选。更改权限范围或有效期会撤销已有窗口与 MCP 任务授权，也可以随时点击「撤销现有授权」。

此 EXE 使用本机已经部署的 V2 环境与凭据，可从项目目录或 Windows 桌面启动。源码位于 `desktop`，运行 `.\desktop\build.ps1` 生成 Windows x64 EXE。安装、迁移或排障可用下方命令行方式。

## 启动与连接

1. 首次安装运行 `install.ps1`。依赖使用 uv 托管的 Python 3.13 和独立环境，版本由 `uv.lock` 固定。
2. 双击 `start.cmd`。正常退出按 `Ctrl+C`。端口已被占用时，启动会失败。
3. 要在客户端填写鉴权，在本机交互终端设置 `PYTHONPATH` 为项目的 `src` 后，运行 `.\.venv\Scripts\python.exe -m open_computeruse token`。令牌由当前 Windows 用户的 DPAPI 保护。通过客户端的凭据配置入口填写 `Authorization: Bearer <V2 值>`。
4. 先调用 `get_status`。使用 `list_windows` 获取候选，使用 `select_window`（或 `select_foreground`）绑定窗口并在需要时申请本机批准。后续操作使用该窗口的 `lease` 和任务的 `desktop_session`。完全权限模式首次批准后，可在同一任务中切换到其他受支持窗口。窗口标题变化后重新观察即可。按 `Ctrl+Alt+F11` 或调用 `emergency_stop` 停止控制，在本机重启 V2 恢复。

## 工具配置

安全模式下，`gemini_v1_lean` 列出 9 项工具，通过 `call_extended_tool` 调用 `gemini_subagent`。`gemini_v1_compact` 默认列出 17 项工具，包含 `gemini_subagent`。在本机 `.state/config.toml` 设置 `tool_profile = "gemini_v1_full"` 并重启可在安全模式下使用 68 项工具。旧的 `desktop_minimal`、`background_automation` 和 `web_isolated` 配置仍可选择。`get_status` 返回当前工具配置、审批模式和急停键。精简客户端可用任务结束工具主动释放租约，本机可用 Ctrl+Alt+F11 急停。

默认说明由 `src/open_computeruse/tool_descriptions.json` 提供。可在 `.state/tool-descriptions` 放置命名的 JSON 对象，按工具名为每项填写一条说明，再用 `tool_description_template` 指定文件名，不含扩展名。模板只更改工具说明。

## 桌面控制会话

会话模式是默认值，普通 MCP 任务最长 120 分钟，Google 连接器最长 15 分钟。首次授权会返回 `desktop_session`；跨工具继续任务时传入该令牌，可共用首次授权的操作范围。无状态客户端尤其需要传递此令牌。结束仍有效且属于当前客户端的任务时，一次 `end_desktop_session` 即可释放任务、窗口租约和该任务所属的隔离浏览器。若只想关闭浏览器并继续使用任务，调用 `browser_isolated_close`。保存新的权限范围或有效期会立即撤销旧令牌。

支持的桌面目标包括记事本、浏览器、Word、Excel、PowerPoint、画图、计算器和普通文件资源管理器窗口。候选窗口获批前只返回程序名、是否前台以及匿名引用。前台工具需要已获批的窗口位于前台。

可在「授权设置」中打开本机应用名单，加入固定磁盘上的受支持图形程序。已登记应用必须由用户先打开，MCP 核对程序路径和文件指纹后才能发现窗口。更换程序版本后需重新登记。移除或添加应用会撤销当前任务和窗口授权，任务内权限仍由原有模式决定。

`observe_window` 默认返回截图、观察引用、UIA 树和焦点状态。可分别请求截图或结构化状态。前台截图优先使用 Windows Graphics Capture，核对物理边界后裁到客户区。采集进程复用已加载的依赖，每次仍新建针对目标窗口的原生采集会话并复查保护状态。`observe_screen` 和 `observe_window` 默认比较 WebP 和 PNG 的编码大小，长边最多 1280 像素，WebP 质量 80。可显式指定 WebP、JPEG 及 `quality` 或 `max_edge`，也可用 `image_format="png"` 获取原尺寸的无损截图。返回的 `width`、`height` 与 `pixel_to_screen_scale` 对应传出的图片。

`include_ocr` 默认为 `false`。传入 `include_ocr=true` 或调用 `read_window_ocr` 可读取文字。OCR 和点击复核使用原无损帧。OCR 选区使用四边坐标，右边界和下边界不包含。压缩截图响应里的 `capture_size` 是 OCR 选区和后台 OCR 坐标使用的原图尺寸。前台 OCR 返回物理屏幕坐标。RapidOCR 按阅读顺序识别至多 24 个文字区域，达到识别或输出上限时返回 `truncated=true`。模型在本机复用，空闲、取消或超时后回收进程。

`observe_window(annotate=true)` 可在截图上显示编号控件框。UIA 没有可标记控件时，标注请求会通过 OCR 寻找可见文字，识别不到文字时显示视觉网格。编号只在本次观察中有效，`marks.items[].rect` 使用 `capture_size` 对应的像素，前台的 `screen_point` 可配合本次观察令牌用于现有坐标工具。后台图片的标注用于观察。

UIA 观察默认省略 `IsOffscreen=true` 的控件，仍在遍历限额内寻找可见后代。可传 `max_depth` 限制树深，深度 0 仅检查根节点。确需查看离屏控件时可用 `include_offscreen=true`。如果遍历未覆盖完整范围，响应会标记 `truncated`，并省略需经过完整敏感字段检查的文档正文和选中文本。`focus_element` 可按新快照中的 UIA 引用设置焦点。

- `fill_field` 按精确 UIA 名称或 Automation ID 聚焦并替换单个可编辑字段，`submit=true` 额外校验焦点后按 Enter。默认用 Unicode 键盘输入。指定 `method="paste"` 时，需要开启剪贴板工具并在本机一次性批准替换剪贴板。工具在发送前核对粘贴内容。
- `interact_and_wait` 使用 `wait_name`、`wait_automation_id` 或两者的精确匹配判断控件是否出现。目标状态已成立时跳过动作。查询仅限原租约绑定的前台窗口内同进程控件。独立顶层弹窗即使由同一进程拥有，也需单独选择并授权。动作发出后前台切换时，返回已执行但未核实，请重新观察。
- `observe_compact` 默认返回 48 节点、深度 6 的可见 UIA 树和长边不超过 960 像素的压缩图。传 `include_screenshot=false` 仅返回 UIA 文本，不签发坐标凭证。
- 带截图的前台 `observe_compact` 或 `observe_window` 可为控件返回短 `element_ref`。调用 `click_element` 时，将它与同次 `observation` 一起传入。也可以在 `click`、`drag` 和带坐标的 `scroll` 中传 `coord_space="normalized_1000"`，按观察的客户区使用 0 到 1000 的坐标。
- `find_element` 支持 `selector={"control_type":"Button","name":"保存"}`，`interact_and_wait` 用相同格式的 `wait_selector`。各条件按精确值组合，也可指定 `automation_id`。
- 本机可维护 `.state/adapter_registry.json`，形如 `{"version":1,"profiles":[{"executable":"C:/Apps/App.exe","sha256":"<64 位十六进制摘要>","window_class":"AppWindow","selectors":{"save":{"name":"保存","control_type":"Button"}}}]}`。已授权窗口与程序摘要、窗口类匹配时，`find_element(adapter_key="save")` 可复用该选择器。文件随常规升级保留。
- Explorer 路径查询默认关闭。启用 `enable_explorer_context` 并配置只读命名挂载后，可用 `inspect_window_state(include_app_context=true, app_context_mount="scratch")` 请求挂载内相对目录和选中文件名。活动标签不可唯一确认时，普通 UIA 状态仍可用。
- `batch_actions` 在同一个前台窗口中串行执行 1–8 步。选择或调用原生控件可使用 `click_element` 和精确 `selector`，也可用当前租约的 `element_ref` 或 UIA `runtime_id`。如动作应改变同一窗口标题，下一步使用 `wait_for` 和 `title_contains`。批次可用 `read_window_ocr` 作为末步。失败、切窗或人工接管时停止，回执给出已完成步骤和从 0 开始的失败索引。需要 L3 的动作请单独执行。结果为 `unknown` 时请先核对当前界面。
- `click` 继续使用一次性的截图令牌。`click_element` 的原生动作由独立 UIA 进程送达，超时或交付不确定时返回未知状态。可以用 `post_observation` 获取摘要、UIA 变化或指定区域 OCR；传 `{"mode":"none"}` 跳过回读。
- `read_window_ocr` 在支持简体中文或英语语言包的 Windows 上优先使用 WinRT。局部选区按源截图 `capture_size` 裁剪，小于 1200×400 的选区采用 2× 放大。默认观测用 UIA 文本。启用 `enable_adapter_ocr` 后，精确匹配的本机画像可用 `ui_kind: "self_drawn_ocr"` 触发按需 OCR。显式传 `include_ocr: false` 跳过该规则。
- 本机审批策略位于 `%LOCALAPPDATA%\OpenComputerUse\policy.json`，也可用 `GEMINI_CU_HOME` 指定其目录。已有 `.state/policy.json` 可继续使用，优先于默认的本机数据目录。进程名白名单须同时命中曾在本机允许的精确程序身份。低风险记事本标签切换可跳过逐次确认；原高危、后台和整任务权限继续单独检查。
- 临时剪贴板仍需本机启用 `enable_clipboard_tools`，精简配置通过批次的 `paste_text` 使用。在完整配置中另启用 `enable_private_paste_tool` 可直接调用。对于无法安全备份的剪贴板格式，粘贴会在写入前停止。
- 配置命名工作区并启用 `enable_compact_workspace` 可加入 `workspace_read` 和 `workspace_write`。写入要求有效任务、冻结策略可写挂载以及本机 `allowed_write_dirs` 命中。支持目录根内的 UTF-8 `.txt`、`.md` 和 `.csv` 的新建、覆盖与追加。
- 已配置浏览器域名时，可用 `enable_compact_browser` 加入 `browser_run`。它复用现有隔离浏览器的域名、导航和任务授权，在临时会话中打开一个网址并返回快照后关闭浏览器。紧凑配置最多 20 项工具。
- 派发前台输入时，目标窗口显示可点击穿透的边框。移动实体鼠标超过 25 个物理像素或按 Esc 会中止后续输入。如果已有部分输入送达，先重新观察结果。安全日常全局急停使用 Ctrl+Alt+F11；完全访问实例使用全局 Esc。
- 已绑定窗口或隔离浏览器上的输入动作可传 `return_delta=true` 来核对操作前后的标题、焦点和画面是否变化。数据不可用的项目返回空值，回执中只给出画面是否变化。

按范围自定义可选择首次任务一并授权的能力；未勾选能力仍会逐次确认。完全权限在任务首次本地批准后放行所有受支持的桌面、后台、浏览器、文件区和诊断操作；识别到删除用户数据时单独确认。多行输入只可用于已验证的记事本多行编辑区。

打开 Chrome 中的 HTTPS 页面时优先调用 `navigate_browser`。自定义模式按首页/其他网址的权限项控制确认；完全权限在任务首次批准后可导航。该工具会先验证 Chrome 工具栏地址栏存在，再输入并核对网址后回车。首次资料选择页会提示用户先在本机选择个人资料或访客模式，不会自动选择。Gemini 自己的连接器提示由 Gemini 管理。

## 后台窗口操作

在 Gemini 中提出「在后台操作指定窗口」，使用 `list_windows` 查找窗口，再通过 `select_window` 设置 `background=true`。自定义模式需把后台能力纳入授权；完全权限在任务首次批准后可直接切换到后台窗口。后台授权默认保留当前前台窗口。自定义模式下，已获前台授权的窗口仍需单独批准后台范围。

`inspect_background_window` 读取已授权的后台窗口控件。按新读到的 `runtime_id`，可以触发按钮、切换复选框、替换输入框内容、滚动，或用 `background_expand_collapse` 明确设置支持展开的控件状态。展开和折叠沿用「后台触发或切换控件」授权。完全权限下，识别到删除用户数据时仍会确认。后台动作关闭了 Windows UI Automation 的自动聚焦，目标应用仍可自行弹出新窗口或切换焦点。若工具报告前台发生变化或结果未确认，先重新观察。

窗口被遮挡时可操作仍暴露可访问性接口的控件。后台范围限处于打开状态且未最小化的窗口。可在后台租约下用 `observe_screen(allow_background=true)` 请求 Windows Graphics Capture 截图，或在 `observe_window` 中同时请求截图和结构化信息。后台截图仅用于观察，OCR 使用图片内坐标。系统拒绝捕获受保护窗口，无法获得后台帧时改用已授权的前台截图。快捷键、坐标点击和拖拽需要前台和新的观察引用。

后台 UIA 最多并发四个不同窗口。同一 HWND 在操作结束前保持独占，即使调用来自不同 MCP 会话。窗口忙时返回 `operation_busy`，等待空闲后可刷新状态。

## 独立浏览器

`browser_isolated_snapshot(selector={"role":"heading","name":"标题"})` 只读当前主文档中唯一且可见的匹配文本，最多 256 个 UTF‑8 字节。省略选择器仍返回常规快照。页面触发的对话框会被取消，页面自动下载会被阻止。涉及对话框或下载的写入结果可能未知，可先读快照确认。需要保存的文件通过 `browser_isolated_download` 单独授权。

独立浏览器在本机 `.state/config.toml` 配置 `browser_allowed_hosts` 后启用，示例见 `config.example.toml`。设 `browser_headless = true` 并重启即可在后台运行。`browser_channel` 默认使用随项目安装的 `bundled`，也可明确选用本机安装的 `chrome` 或 `msedge`。各渠道均使用 Chromium 沙箱，只允许配置的 HTTPS 域名。隔离浏览器默认跑在一个用完即弃的子进程里：每次会话开始时拉起、结束时销毁，这样同一进程反复启停驱动导致驱动静默退出的问题就不会出现；把 `browser_host_mode` 设为 `inline` 可退回进程内运行。子进程握手有 15 秒上限，超时直接强杀并返回明确错误码，不会阻塞主服务；子进程崩溃会被计数，短时间内反复崩溃则返回提示需要重启服务的错误。

若本机只能经代理出网（例如 TUN 模式客户端会把域名解析成 198.18 段的 Fake IP），把 `browser_upstream_proxy` 设为 `http://host:port`：域名白名单仍在本机强制校验，DNS 解析与实际连接交给上游代理，浏览器审计记录会带一条上游代理标记；该配置默认关闭，留空即走直连并保留本地 Fake IP 拦截。启用下载还需配置专用绝对路径。设置完成后可通过 `browser_enabled` 查看是否可调用，`browser_configured` 在本次运行中实际完成启动、导航、快照、点击、下载及关闭后才为真。默认 OCR 使用随 RapidOCR 安装的离线模型，也可以配置本机 Tesseract。

`browser_isolated_start` 默认使用临时资料。启用独立客户端凭据和 `enable_persistent_browser_profiles` 后，可按任务指定 `profile="persistent_isolated"`。资料保存在 `.state/browser-profiles` 下，由客户端凭据代际和域名配置隔离。同一凭据可继续使用自己的站点资料，凭据撤销再发放后使用新目录。该功能使用 V2 的专用资料目录。

### Chrome 和 Edge 真实标签页插件

Windows 安全日常和完全访问模式都要显式开启。在控制台「真实标签页插件」选择 Edge 或 Chrome，填入信任的站点，点「保存并启用」。这会设置 `tool_profile = "gemini_v1_real_tab"` 和 `real_tab_allowed_origins`，后者只接受 1 至 32 个精确 HTTPS 来源，例如 `https://example.com`。点「注册 Native Host」，加载解压后的 `extension` 文件夹，重启当前模式的服务。安全日常使用 `.state\config.toml`，完全访问使用 `%LOCALAPPDATA%\OpenComputerUse-FullAccess\tabs.toml`。显式传入 `--full-access-settings` 时以指定文件为准。切换模式后可能需要重新注册。

支持有状态会话的 MCP 客户端可在已授权的前台窗口调用 `browser_real_tab_bind`、`browser_real_tab_snapshot`、`browser_real_tab_click` 和 `browser_real_tab_release`。交互配对使用一次性码，同站点匹配的观察授权可以复用。网页按钮可能触发脚本写入，每次点击都需单独确认。表单、登录和被过滤的敏感控件交给用户处理。同源刷新会使旧引用失效。关闭标签页或离开授权站点后需重新绑定。

安装扩展与 Native Host 的步骤见 [Native Host 说明](native_host/README.md)。桥接走 Native Messaging 和 Named Pipe，无额外 TCP 监听。

可以在本地设置 `browser_domain_routes`，用已有 `browser_allowed_hosts` 中的精确域名预选命名隔离资料或提出 `real_tab` 交接建议。选中命名资料时仍须满足持久资料与独立凭据条件。显式 `profile_name` 优先于命名资料路由。导航拒绝会报告脱敏的 HTTP 状态或人工操作原因。普通 403 与人机校验不会触发自动切轨。对交互式登录或客户端证书，用户可以选择启动新的本地配对，原请求不会自动重放。

检测到同窗口所有的原生文件或证书对话框时，真实标签页进入 `waiting_for_user`。用户自行处理并返回配对的标签页，再调用 `browser_real_tab_snapshot(resume=true)`。V2 复核任务、文档与视口后才返回新引用。隔离轨保留 `browser_isolated_request_handoff` 的显式人工接管。

向 `browser_isolated_start` 传入 `url` 可在启动时完成首次 HTTPS 导航，并在 `navigation` 中返回结果。与 URL 一起传入 `include_snapshot=true` 可同时取得精简的 `snapshot.snapshot_id` 和 `snapshot.elements`。组合启动失败时，服务关闭本次启动的浏览器并释放本次新建的任务。借用的任务与窗口授权仍可用。遇到 `outcome=unknown` 时先核对结果。

已启动的浏览器可用 `browser_isolated_navigate(include_snapshot=true)` 同时导航并读取含无障碍树和引用的快照，也可一起请求 `return_delta`。若返回 `snapshot_error`，导航已经完成，可以单独调用 `browser_isolated_snapshot` 补读。对 `outcome=unknown` 的导航请先核对结果。

`browser_isolated_batch_actions` 最多执行八步。使用 `element_ref` 时必须提供对应的 `snapshot_id`，其余批次可省略。批次内的 `navigate` 步骤必须提供 `url`。导航后可以继续等待文字、滚动或读取快照。新页面的引用应与返回的新 `snapshot_id` 一起在下一次调用提交。批次遇到首个失败或未知结果即停止。

`browser_isolated_snapshot` 可传 `include_console_errors=true` 获取有界的脱敏错误记录。传 `network_idle_timeout_ms` 会等待 500 毫秒无请求，再读取快照。超时仍返回快照并标记 `network_idle=false`。

收到 `browser_disconnected` 后，可用 `browser_isolated_start` 重新启动并获取新租约。恢复后先观察并核对原操作的结果，已发出的点击和表单输入不会自动重放。

### 前台 Chrome 与隔离浏览器的边界

前台 Chrome（navigate_browser）只操作当前获得授权的可见窗口。仅检查 HTTPS 与域名语法格式，拒绝 IP 字面量与本地域名，不做本地 DNS 反查。弹窗确认的是用户愿意打开该 URL，不证明实际连接或重定向的目的地属于公网，最终出站限制仍由浏览器所在网络或代理负责。

隔离浏览器（browser_isolated_*）不继承当前 Chrome 窗口或登录会话。可见和无头模式使用同一套网络策略：限定 HTTPS 允许列表，在建立连接时验证 DNS 并连接合格的公网地址，不因切换可见性而放宽。

### TUN / Fake-IP 代理

如果 HTTPS 导航报“proxy Fake-IP address”，说明 Windows 为目标网站返回了代理合成的地址（例如 198.18.0.0/15），不代表代理实际连接的是公网。隔离浏览器和受控下载不会改用系统代理来绕过公网校验；桌面导航不再做本地 DNS 反查，因此不会据此判断代理的实际出站地址。

如需保留代理，请在实际出站代理上禁止连接回环、私网、链路本地及其他非公网地址。桌面导航不再执行 DNS 前置检查，也不是浏览器出站防火墙；最终连接及重定向的网络边界仍需由部署侧保护。隔离浏览器仍按允许的公网地址建立连接。

## 操作范围

- 先用 UIA 名称或 Automation ID 定位，再用 OCR 或截图。坐标使用物理屏幕像素，截图原点和缩放随图片返回。坐标点击要求最近一次截图，执行后重新观察。
- 遇到多个同名控件时，可用前台 `observe_window` 同时读取截图和控件，再调用 `click_element(lease, runtime_id, observation)` 选择刚观察到的具体控件。操作前再次校验画面和目标。常用按键别名采用同一权限规则，部分数字键盘和标点键仅用于经验证的范围。
- 截图覆盖已授权的单个窗口。相关独立窗口在 `list_windows` 中可返回所属窗口引用，须分别绑定后观察。锁屏、断开的桌面和受保护窗口会拒绝截图。独立浏览器截图会遮挡可识别的表单输入。
- V2 文件区 `.state/workspace` 支持读取、新建和移动 UTF-8 文本。新建和移动均拒绝覆盖。PowerShell 默认禁用。启用后的版本与 UTC 时间诊断在无网络能力的临时 Windows AppContainer 和限额 Job Object 内进行 AST 校验后执行。
- 设置 `enable_scoped_approvals = true` 后，文件区新建、隔离浏览器下载和固定 PowerShell 诊断在同一任务中只对相同参数复用最多五分钟的批准，撤销任务或修改授权设置立即失效。
- 本机可在 `[workspace_mounts]` 配置命名目录。该路径还必须精确出现在冻结策略的相应只读或可写清单里。文件工具使用可选 `mount` 参数，受任务与参数授权约束。`run_powershell` 的 `process_status` 与 `service_status` 是含诊断范围任务下的原生只读操作；启用 `enable_workspace_deletion` 后，`remove_workspace_file` 只在逐次 L3 本机确认后删除经核验的一个文件。
- 文本剪贴板工具属于 `system_power`。使用前须在本机设置 `enable_clipboard_tools = true`，每次仍须持有前台窗口租约并通过本机一次性批准。读取脱敏后返回，写入会替换当前剪贴板。
- `.state/audit.jsonl` 记录风险等级、结果和耗时。删除识别使用 UIA 名称或 Automation ID、网页无障碍名称和回收站目标，也覆盖重点场景中的 Delete 键、用 Enter 或 Space 激活具名删除控件，以及后台工具清空非空输入。无法可靠判定文件是否有备份，所以识别到的删除均要求本机确认。纯像素界面和应用自定义的操作可能没有足够信息判定删除意图。应用白名单、独立浏览器域名白名单、文件区边界、密码字段限制和只读 PowerShell 命令限制继续适用。

## 核验和回滚

服务停止时，在项目 PowerShell 运行以下命令。测试临时启动 8001，验证鉴权、MCP 握手、工具发现、安全门槛、审计和会话关闭。

    $env:PYTHONPATH = Join-Path (Get-Location).ProviderPath 'src'
    & .\.venv\Scripts\python.exe smoke.py

`uninstall.ps1` 删除 V2 运行环境和浏览器缓存，保留配置、鉴权和审计。`-RemoveState` 同时删除 V2 本地状态。启动前基线见 `baseline.md`。

## V2 公网连接

V2 SSH 隧道的主机、端口、账户和 HTTPS 域名从本机未入库的 `.state/ssh-v2/gateway.json` 读取；私钥和固定主机公钥也保存在该目录。服务器端应限制专用账户只允许回环反向转发。默认映射为 VPS `127.0.0.1:18001` 到本机 `127.0.0.1:8001`。示例域名使用 `example.com`；源码包不含本机连接状态或凭据。

P0-b 的独立客户端凭据模式默认为关闭。可在本机交互终端用 `python -m open_computeruse client-token --client spark-web` 或 `--client gemini-windows` 创建或读取对应的 DPAPI 凭据。两端均能通过现有网关送达各自凭据后，再启用 `require_distinct_client_credentials`。启用后，服务只接收两端的独立凭据。撤销命令为 `python -m open_computeruse revoke-client --client <客户端>`，此后该客户端的旧凭据无法通过鉴权。重新发放会要求新建 HTTP 会话和重新授权桌面任务。另一端已有授权仍可使用。

1. 双击 `start-public.cmd`，等待隧道确认回环落点。这个窗口管理本机 V2 服务及 SSH 重连，按 `Ctrl+C` 停止两者。
2. 在本机交互终端从项目目录运行 `.\start-public.cmd --show-url`，读取 V2 的完整 HTTPS 地址。该地址含入口凭据，仅填写到所需的 Gemini MCP 配置，避免转发或记录。
3. 在 Gemini 连接后先调用 `get_status`。真实窗口截图和输入按本指南的本机弹窗流程确认。Gemini 网页已通过同帧 OCR、输入和释放窗口授权实测。各客户端的核验范围见 `acceptance.md`。

已经启动本机版时可用 `tunnel.ps1` 单独管理 V2 SSH 隧道。`tunnel.ps1 -PlanOnly` 仅显示本机配置来源、回环映射和主机密钥验证方式。移机需要重新配置独立密钥和入口凭据。

### 完全访问共用公网入口

详细模式切换、启停步骤、故障排查与两条手动验证命令见[完全访问与共用公网入口操作指南](docs/FULL_ACCESS_TUNNEL_GUIDE.md)。

从零配置 DNS、Caddy、受限 VPS SSH 账户、本机 SSH 主机密钥 pin、`gateway.json` 和 DPAPI 保护的 MCP URL，请按[共用公网入口配置指南](docs/SHARED_PUBLIC_TUNNEL_SETUP.md)操作。若安全日常公网入口已可用，完全访问直接复用它，不需要添加第二条路由或公网地址。

完全访问启动后复用既有 `18001 → 8001` V2 SSH 隧道。控制台每 5 秒发送一次不带凭据的 HTTPS 探测；仅收到 `401` 和 `WWW-Authenticate: Bearer` 时才显示公网入口已连接，并开放地址显示/复制。停止完全访问会关闭本次隧道监管器。云端连接地址从本机加密配置读取；请从授权弹窗复制本次的一次性 Bearer 凭据。

公网启动器开启 TCP 保活，每 10 秒发送 SSH 保活，连续三次无响应时由 SSH 断开并重连。公网连续探测失败且本机服务仍健康时，启动器可单独重启 SSH 子进程。重连退避为 2–20 秒，探测触发的重启至少间隔 90 秒。

### 标准 MCP OAuth 2.1 一键授权

自 v1.7.5+ 起，单一入口 `127.0.0.1:8001/mcp`（及公网反代地址 `https://<domain>/<prefix>/mcp`）内置标准 MCP OAuth 2.1 授权服务，同时保留原有静态/一次性 Bearer Token 兜底兼容：

1. 未认证请求返回 `HTTP 401` 与 `WWW-Authenticate: Bearer resource_metadata="...", scope="mcp:tools"`。
2. 支持 RFC 9728（`/.well-known/oauth-protected-resource`）、RFC 8414（`/.well-known/oauth-authorization-server`）、RFC 7591 动态客户端注册（`/register`）、CIMD、PKCE（仅 `S256`）、Resource Indicators（RFC 8707）与 `iss` 参数（RFC 9207）。
3. 授权确认页（`/authorize`）必须由用户本机明确同意再输入 **6 位一次性验证码**。Windows 控制台先展示客户端、回调地址、签发者、目标资源和连接对端；核对无误后点击“批准并显示验证码”。macOS 或本机交互式终端可在服务运行时执行 `open-computeruse oauth-consent`，核对后输入 `APPROVE`（拒绝请输入 `DENY`）。验证码不会自动输出，也不会保存在 pending 文件中；请在请求发起后 300 秒内填写。
4. `safe` 模式下 `refresh_token` 经 DPAPI 加密持久化并支持轮换，后端重启不用重新关联。`full` 模式默认不持久化、重启即失效；用户可在控制台完全访问页打开「重启后保持连接」开关（或设环境变量 `GEMINI_MCP_PERSIST_FULL_TOKENS=1`、配置 `persist_full_access_tokens = true`）后才持久化：DPAPI 加密、与 safe 分文件存放、只能在 full 模式兑换、有效期 7 天（safe 为 30 天），紧急停止（Esc 或管理端点）会立即吊销并清除，关掉开关后下次启动会删掉已存文件。轮换响应若因网络中断没送达客户端，客户端在 60 秒内用刚换掉的旧令牌重试会被视为重试、在同一令牌族内重新兑换，不会误判为重放而吊销整组会话；超过 60 秒再用旧令牌仍按重放处理、整组吊销。控制台另有保活：服务运行期间阻止系统睡眠，后端意外退出会自动重启（10 分钟内最多 5 次，端口被占用等情形不重启、直接报错）。
5. 最近一次授权走到了哪一步会记录在 `.state/oauth-progress.json`，本机管理状态的 `oauth_authorization` 字段同步可见：`authorize_rejected`（校验未过，`detail` 给出原因）、`consent_pending`（同意页已打开、等输验证码）、`code_rejected`（验证码错误）、`denied`（同意页被拒绝）、`code_accepted`（码已通过、等客户端换令牌）、`token_exchanged`（连接完成）。`consent_pending` 超过有效期仍未完成时，记录带 `expired: true`——客户端只报「关联失败」时，先看这里定位断点。

### 网页版 AI 接入群聊（实验）

在「设置 → 插件与白名单」中手动开启「网页 AI 接入群聊（实验）」开关（默认关闭）后，我可以把 Gemini 网页版（`gemini.google.com`）、Claude 网页版（`claude.ai`）和 Meta Muse 接入并加入群聊：

1. **工具权限与急停兜底**：三家网页成员共用同一套 `oc:<oauth_client_id>` 规范成员键，按当前策略开放完整 MCP 工具（含桌面操控与群聊全工具），同时保留急停与授权拦截；底层受限 `generic_remote` 主体仍保持 5 工具隔离。
2. **默认隧道与反代 4 条件**：开源默认使用 OCU 自带标准隧道，也可选 Tailscale Funnel 或自有域名。自建反代需同时满足：透传公网 `Host` 头（HTTPS 443）、保留 `X-Forwarded-Proto`、SSE 流式直通不缓冲、读取超时 ≥ 60 秒。授权期间请保持公网域名、入口类型和运行模式（safe / full）不变。
3. **开关与撤销语义**：关闭实验开关只禁止新增批准、绑定与拉入，已经 active 的网页成员继续可用，我可以在「实例」页逐个撤销；撤销只停房间资格、矩阵边和未生效预约，不吊销 OAuth 令牌（如需彻底作废令牌，请去「连接」页的已授权客户端列表单独吊销）。
4. **定位与额度**：网页端靠回合内主动同步（`agent_sync`）与短时蹲守（`agent_wait`，上限 10 秒）收发，离线消息持久保存在 SQLite 不丢；网页端不开放额度接口，我一律显示为未知。

### 管理员（提权）会话下启动完全访问

默认情况下，完全访问拒绝在提权会话中启动：桌面控制台以管理员身份运行时，点「启动完全访问」会提示「控制台以管理员身份运行，完全访问要求非授权会话。请以普通用户重新打开。」；命令行启动同样会在令牌校验处失败，本机服务随之起不来。原因是完全访问的 Shell 与应用启动默认只继承非提权令牌，避免能连上本机 MCP 的客户端平白拿到管理员权限。

本机所有者可以显式放行。开关是一个机器级环境变量，桌面控制台与后端认同一个：

1. 以管理员身份打开终端，执行 `setx GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS 1`，然后**完全关闭并重新打开**桌面控制台（已运行的进程读不到新变量）。
2. 再点「启动完全访问」：控制台不再拦截；后端在启动确认框里会把 Shell 标成「提权 Shell（已显式放行）」，并在控制台打印一行提权警告。命令行启动同理，在已设置该变量的终端里运行即可。
3. 放行后的变化：`shell_run` 与应用启动继承提权令牌，命令以管理员权限执行；提权窗口本身仍受 Windows UIPI 保护，不在可控范围；本机确认、一次性凭据和 `Esc` 急停都不变。
4. 撤销放行：执行 `setx GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS ""` 并重启控制台，即恢复默认拒绝。

注意：放行等于把管理员权限交给能通过鉴权的 MCP 客户端，只应在本人独占的机器上开启。

### 其他 MCP 客户端（Orca、T3 Code）

除 Gemini 外，任何支持远程 HTTP MCP + OAuth 2.1 动态注册的客户端都能接入：把公网地址 `https://<domain>/<prefix>/mcp` 交给客户端，授权时按上一节在本机确认页输入 6 位验证码。下面是两个多代理宿主的接法。

**Orca**（服务器在宿主层统一管理，加一次、所有 agent 共用）：

1. 打开 Orca 的 `Settings → MCP servers`，选 **Add a server → Custom server**，粘贴公网 MCP 地址（URL 型服务器）。
2. 该行显示 **Needs sign-in** 时在 Orca 内完成登录：Orca 自行走 OAuth 2.1，本机确认页输入 6 位验证码批准。登录态由 Orca 保存，其下所有 agent 共用，不必逐个 agent 再登。
3. 点开该服务器页面，在 **Agents** 里勾选要使用它的 agent、**Workspaces** 里勾选工作区；新开的会话生效。注意服务器列表按主机（host）管理，本机与远程主机各一份，可用页面顶部的 **Copy from** 从另一台主机复制。
4. 本机直连也可改用命令型服务器：Custom server 里粘贴 `uvx --from open-computeruse open-computeruse --stdio`（或粘贴等价的 `mcpServers` JSON 块），走 stdio、不经公网。

**T3 Code**（应用内不统一配置第三方 MCP，由它运行的各 provider agent 读各自的配置文件，加完要重启会话）：

1. Claude Code：在环境机器上运行 `claude mcp add --transport http open-computeruse https://<domain>/<prefix>/mcp`，再运行 `claude mcp login open-computeruse` 完成 OAuth（本机确认页输入 6 位验证码）。
2. Codex：运行 `codex mcp add open-computeruse --url https://<domain>/<prefix>/mcp`，再运行 `codex mcp login open-computeruse`。
3. Cursor / Grok 等读 `~/.cursor/mcp.json` 的 provider：把本服务按 `mcpServers` 格式写入该文件（远程 HTTP 用 `url` 字段指向公网地址）；OAuth 服务器需先在 T3 项目根目录用 Cursor Agent CLI 执行 `agent mcp login open-computeruse` 完成登录，本地 SDK 自己弹不了 OAuth 授权页。
4. 任一 provider 改完配置后，在 T3 Code 命令面板（`Cmd/Ctrl+K`）执行 **Restart agent session** 才生效；Codex 只在加载会话时读 MCP 配置，已加载的会话恢复时仍用旧配置。
5. 本机直连备选：provider 的配置里改用命令型服务器 `uvx --from open-computeruse open-computeruse --stdio`，不经公网、不走 OAuth。

## 公网反向代理配置（以 Caddy 为例）

如果你通过子路径前缀对外暴露 MCP 服务，**必须同时转发 OAuth 发现与授权端点**，并确保**不要在 `/mcp` 路由上覆盖 `Authorization` 请求头**，否则客户端虽然能看到 `401` 挑战，但无法完成 OAuth 授权或透传动态 Bearer Token。

> 以下 `/your-prefix` 为占位符，请替换为你在本机配置的真实路径前缀，切勿将真实前缀或凭据公开提交。

```caddyfile
# 1. 转发 MCP 主路径（切勿添加 header_up Authorization 覆盖）
@mcp_main path /your-prefix/*
handle @mcp_main {
    reverse_proxy 127.0.0.1:18001 {
        flush_interval -1
    }
}

# 2. 转发 OAuth 元数据与授权端点（按实际端点路径补齐）
@mcp_oauth path /.well-known/oauth-protected-resource* /.well-known/oauth-authorization-server* /authorize /token /register
handle @mcp_oauth {
    reverse_proxy 127.0.0.1:18001 {
        flush_interval -1
    }
}
```

若你的原配置使用 handle_path 剥离前缀，请保持主路径的 handle_path 不变，仅单独新增上述 @mcp_oauth 的 handle 转发块；flush_interval -1 用于保证流式响应低延迟。

常见问题排查（FAQ）

1. 首次打开客户端提示“未找到本机 V2 环境或公网配置”且“启动 MCP”按钮置灰，底部报 config.toml 读取失败

原因：尚未完成本地初始化部署、解压目录不完整，或当前工作目录下缺少/无权读取 config.toml。

解决：

确认压缩包已完整解压到本地非临时目录（避免直接在压缩包内双击运行）。

按 Quick Start 先执行初始化/部署脚本，生成本机运行环境与 config.toml。

检查 config.toml 是否存在、格式是否完整以及当前用户是否具备读取权限，修复后重启客户端。

2. 控制台显示“公网已验证（绿灯）”，但 Gemini 端调用一直返回 401 Unauthorized

原因：控制台绿灯仅代表公网 /mcp 可达并返回了预期的 401 + Bearer 挑战；若反代漏转 .well-known / OAuth 路径，或在反代层覆盖了 Authorization 请求头，客户端就无法完成 OAuth 发现与鉴权。

排查：

浏览器或 curl 访问公网 /.well-known/oauth-protected-resource 与 /.well-known/oauth-authorization-server，确认均返回 200 application/json 而非 404。

检查 Caddy/Nginx 的 /mcp 路由中是否残留固定 Authorization 请求头覆盖，如有请立即移除并重载配置。

修改后在 Gemini 端重新发起 OAuth 授权，并按本机控制台弹窗确认；若使用手动 Bearer 模式，需确保填入的是本次启动生成的最新凭据（服务重启后旧凭据会失效）。

## 常见问题 FAQ

> 提问前先更新到最新版，并带上：版本号、报错原文截图、控制台截图。只说「连不上 / 少东西」没法判断。

### 1. 运行 install.ps1 被拦，报 PSSecurityException / 需要数字签名

这是 Windows 脚本执行策略，不是包坏了。两种解法选一个：

1. 更新到最新版，打开控制台点「一键安装环境」按钮——新版自带绕过执行策略，不用碰脚本。
2. 手动跑（别直接敲文件名）：
   `powershell -ExecutionPolicy Bypass -File <你的路径>\install.ps1`

前提：先装 uv（`winget install astral-sh.uv`，装完重开终端），否则下一步会报 uv 不是命令。装完在同一个文件夹里双击 EXE，不要把 EXE 单独拷出来。

### 2. 浏览器插件连不上（隧道 / Cloudflare 通了也没用）

看到 **Bridge disconnected（桥未连接）** 时先别输码。打开「真实标签页插件」，确认当前模式和浏览器。

1. 缺少 `tool_profile` 或 `real_tab_allowed_origins` 时填写精确 HTTPS 站点，点「保存并启用」，重启服务。若配置未生效，检查是否有环境变量覆盖。
2. 缺少 Native Host 时点「注册 Native Host」。遇到其他程序的注册冲突会停止，不会覆盖。
3. 三项齐全时检查本机服务和 `extension` 加载路径，重新加载插件。主机掉线会自动重试，手动断开后点「重连」。桥已连接后再配对。

### 3. 为什么 Gemini 不能走 A 线路（stdio）？

不是项目不支持，是 Gemini 消费版客户端没有本地 MCP 入口。A 线路需要客户端能在你电脑上启动本地进程，Claude Code、Codex、反重力等本地 Agent 有这个能力；Gemini 网页版 / Windows 客户端本质是云端服务，自定义应用连接从谷歌服务器发起，只能连公网 HTTPS，所以必须走 B 线路：控制台 + 公网入口（无域名模式开 Tailscale Funnel 就行，不用买服务器）+ 输 6 位验证码关联。

一句话：**用 Gemini 走 B，想纯本地不暴露公网就换本地 Agent 客户端走 A。** Gemini CLI 是本地工具，可以走 A；不行的是消费版 Gemini 客户端。

### 4. 反向代理那一步是必做的吗？能让 Agent 自己装吗？

反代**不是必做**，看用法：

- 本地 Agent 客户端用（反重力、Claude Code、Codex 等）：走 A 线路 stdio，不用反代、不用开控制台。
- 只有让网页版 Gemini 这类云端客户端连进来时才需要公网入口，那时开无域名模式（Tailscale Funnel）即可，不一定非要反代、不用买服务器。

可以让 Agent 自己装：README 里有给 Agent 的安装教程，把仓库链接丢给它就行。装在工作区里没问题，装完别再移动整个文件夹。

### 5. 我让 GPT / 其他 AI 改过代码，然后就出问题了

先拿**原版包解压到一个新文件夹**对照试一次：原版能通就是改坏的（最常见是 extension / native_host 的路径和注册被动过），原版也不通再按原版排查。提问时把改动方说的原话 / 报错截图一并发出来。

## 鸣谢

本项目在设计与实现上受益于以下开源项目，特此鸣谢：

- [LXG1218/auto-computer](https://github.com/LXG1218/auto-computer)：电脑自动化操控的思路与实践参考
- [Windows-MCP](https://github.com/CursorTouch/Windows-MCP)：Windows 桌面 MCP 服务的先行实现
