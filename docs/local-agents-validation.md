# Windows 本地 Agent 连接验收

基线为 origin/main 的 e4bb099，包含 v3.3.0 之后两次测试修正。分支为 feature/local-agent-connectors。当前未改版本，未推送或发布。[发版清单和中英文草稿](local-agents-release-draft.md) 单独存放。

## 配置核对

下表的 ~ 表示 Windows 用户目录。HTTP 地址固定为本机回环地址，授权使用 local_http 长期令牌。除特别说明外，JSON 的服务器键为 mcpServers，stdio 用 command 和 args，HTTP 用 url 和 headers。表中列明了官方文档未覆盖的部分。

| 工具 | 用户级文件 | 核对结果与出处 |
|---|---|---|
| OpenCode | ~/.config/opencode/opencode.json，已有 .jsonc 时也可识别 | [路径](https://opencode.ai/docs/config/)与 [MCP](https://opencode.ai/docs/mcp-servers/)。本机 CLI 1.18.34 用 mcp，桌面内置 2.0.32 用 mcp.servers。优先识别现有层级，空配置优先 PATH CLI，找不到再查内置 CLI。无法判定时拒写。local 用命令数组，remote 用 url、headers、oauth=false。 |
| Trae CN | %APPDATA%/Trae CN/User/mcp.json | [Trae 官方 JSON 和 HTTP 格式](https://docs.trae.cn/ide_add-mcp-servers)。本机国内版 resources/app/out/main.js 的迁移逻辑明确使用 User/mcp.json。 |
| Trae | %APPDATA%/Trae/User/mcp.json | 本机国际版程序也使用 User/mcp.json。格式沿用同一份 Trae 指南，未取得独立国际版路径文档。 |
| Qoder CN（实验性） | ~/.qoder-cn/mcp.json | [Qoder IDE](https://docs.qoder.com/zh/user-guide/chat/model-context-protocol) 确认 mcpServers 和 HTTP URL。国内版目录及应用存在，原来没有 mcp.json。使用本机启动器在隔离目录启动国内版 0.5.14，分别在 mcp.json 和 settings.json 放入独立的本机测试服务。应用进入登录页，登录前两者都未启动，无法确认有效路径。按需求使用 mcp.json，界面与发版说明均标注实验性。 |
| Qoder | ~/.qoder/settings.json | [用户级设置](https://docs.qoder.com/cli/mcp-reference)与 [CLI](https://docs.qoder.com/cli/mcp-servers)。本机文件有两个原有条目。HTTP 用 type=http。 |
| WorkBuddy | ~/.workbuddy/mcp.json | [用户级配置](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide)及[请求头支持](https://www.codebuddy.cn/docs/workbuddy/Changelog)。本机已有文件。HTTP 用 type=http，开启后同一行提示点「信任」。 |
| CodeBuddy | ~/.codebuddy/mcp.json | 按 [IDE 配置](https://www.codebuddy.cn/docs/ide/User-guide/MCP) 使用指定文件。[独立 CLI](https://www.codebuddy.ai/docs/cli/mcp) 优先读取 .mcp.json，已有该文件时 CLI 和 IDE 可能不同步。不会覆盖隐藏文件。 |
| Windsurf | ~/.codeium/windsurf/mcp_config.json | [原厂页面](https://docs.windsurf.com/windsurf/cascade/mcp) 已转向 Devin。按 [GitHub 官方接入指南](https://github.com/github/github-mcp-server/blob/main/docs/installation-guides/install-windsurf.md) 核对旧版 Windsurf 的 serverUrl 与 headers。不写 Devin 配置。 |
| VS Code | %APPDATA%/Code/User/mcp.json | [当前官方参考](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 区分编辑器配置与原生 Copilot 配置。本次按要求使用编辑器默认用户配置 servers，type 为 stdio 或 http。原生 Copilot 的 mcp-config.json 使用 mcpServers，不在写入范围，是否转发取决于编辑器和会话。 |
| Cline | %APPDATA%/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json | [扩展 ID](https://github.com/cline/cline/blob/main/apps/vscode/package.json)、[文件名](https://github.com/cline/cline/blob/main/apps/vscode/src/core/storage/disk.ts)、[连接实现](https://github.com/cline/cline/blob/main/apps/vscode/src/services/mcp/McpHub.ts)。HTTP 用 streamableHttp。 |
| Roo Code | %APPDATA%/Code/User/globalStorage/rooveterinaryinc.roo-cline/settings/mcp_settings.json | [目录](https://github.com/RooCodeInc/Roo-Code/blob/main/src/utils/storage.ts)、[文件名](https://github.com/RooCodeInc/Roo-Code/blob/main/src/shared/globalFileNames.ts)、[协议](https://github.com/RooCodeInc/Roo-Code/blob/main/src/services/mcp/McpHub.ts)。HTTP 用 streamable-http。两款插件均要求对应存储目录存在。 |
| Continue | ~/.continue/mcpServers/open-computeruse.yaml | [独立块](https://docs.continue.dev/customize/deep-dives/mcp)和[配置参考](https://docs.continue.dev/reference)。name、version、schema、mcpServers 列表，HTTP 用 streamable-http 和 requestOptions.headers。保护其他 YAML 和 config.yaml。已有同名非本工具格式的文件时拒写。面向 IDE，独立 CLI 的[自动发现行为可能不同](https://github.com/continuedev/continue/issues/12254)。 |
| Zed | %APPDATA%/Zed/settings.json | [Windows 路径实现](https://github.com/zed-industries/zed/blob/main/crates/paths/src/paths.rs)和 [MCP 文档](https://zed.dev/docs/ai/mcp)。context_servers 下直接放 command、args 或 url、headers。 |
| Kimi Code | ~/.kimi-code/mcp.json，支持 KIMI_CODE_HOME | [官方说明](https://moonshotai.github.io/kimi-code/en/customization/mcp)。url 默认为 HTTP。旧版 ~/.kimi 不在修改范围。 |
| Gemini CLI | ~/.gemini/settings.json | [配置和命令](https://geminicli.com/docs/tools/mcp-server/)。HTTP 用 httpUrl。仅有 Antigravity 创建的 .gemini 目录不算安装。 |
| DeepSeek Harness | $DSH_HOME/profiles/desktop/cordis.patch.yml，默认 ~/.dsh | [官方管理器说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-manager/README.md) 提示补丁可能替换整个 servers 表。本机已找到补丁。只允许打开查看，不写入、不轮换、不删除。 |
| 豆包 | 无文件 | [官方连接器介绍](https://open.doubao.com/document/doubao-developer-guide/skill-integration-guide) 说明连接器用途。按需求提供「豆包桌面端 → 技能·连接器 → 新建自定义连接器 → 粘贴」。按钮复制 http://127.0.0.1:8001/mcp 和 Authorization 请求头，令牌轮换后需重新复制。未在豆包中粘贴真实凭据。 |

## 改动范围

- desktop/LocalAgentConnector.cs 继续管理原有开关、备份、原子替换、轮换、撤销和 MCP 探测。备份和含令牌的临时文件在写入内容前先限制为当前用户可访问。替换前检查并发变更。
- desktop/LocalAgentConnector.Formats.cs 和 desktop/LocalAgentConnector.Cli.cs 是同一个类的分文件实现。新增检测、不同层级的 JSON 与 JSONC 编辑、Continue 独立块和命令适配。OpenCode 2、VS Code、Qoder 国际版、CodeBuddy 和 Gemini CLI 有相应命令时先用隔离目录运行命令，校验后合并目标条目。新增 CLI 命令只接收占位令牌。OpenCode 1 不支持全局添加，OpenCode 和 VS Code 没有对应的删除命令。Claude Code 保留原来的 CLI 路径。
- desktop/DesktopApp.cs、desktop/View.xaml 和 desktop/locales 下全部九份 JSON 更新控制台。刷新后重新验证连接状态，不复用旧的已连接标记。
- tests/test_local_agent_connector.py 和 tests/LocalAgentMatrix.cs 覆盖新增配置、只读保护和工具调用。以上测试编译实际 C# 文件。
- docs/local-agents-validation.md、docs/local-agents-release-draft.md 提供验收记录和发版草稿。

## Windows 真机记录

本机实际扫描命中 Antigravity、Codex、OpenCode、Trae CN、Trae、Qoder CN、Qoder、WorkBuddy、CodeBuddy、DeepSeek Harness。记录中不包含配置中的凭据值。下列三款使用本机已安装的程序与独立测试用户目录，直接调用与 WPF 开关相同的 C# 方法。没有关闭正在工作的桌面会话。重启为客户端进程退出后重新启动，未使用付费模型对话。

| 客户端 | 开启后重新启动与工具验证 | 关闭后再次启动 |
|---|---|---|
| OpenCode CLI 1.18.34 | mcp list 从无条目变为 connected，连接器真实调用 get_status 成功。另用 2.0.32 实际执行全局添加，检查 stdio 与占位 HTTP 均写入 mcp.servers，再移除。 | 列表无条目 |
| Codex CLI 0.163.0 | app-server 的 mcpServerStatus/list 发现 9 个工具，mcpServer/tool/call 调用 get_status 返回 isError=false。连接器独立探测也通过。 | mcp list 无条目 |
| Antigravity CLI | agy mcp list 显示 enabled。重新启动 ACP 会话，观察到 uvx 子进程及 9 份工具定义，包括 get_status.json。连接器调用 get_status 成功。 | agy mcp list 无条目 |

第一次隔离环境改变了 uv 的 Python 查找路径，出现控制台独立探测成功但客户端启动失败。保留真实运行时路径后重新完成上述流程。控制台测试验证 MCP 服务和已写入的参数，不能代替客户端自身的信任确认。其余工具用构造的目录测试，未逐个登录客户端。

## 自动化结果

- Windows x64 桌面构建成功。FullAccessController.cs 的 CS4014 和 DesktopApp.cs 的 CS0414 仍存在。
- 连接器、九语一致性、编译资源和 XAML 加载、分语言打包、令牌、stdio、Registry 和更新器共 19 项通过。追加 CLI 成功合并与锁定文件保护用例后，连接器和语言键、占位符检查再跑 3 项通过。
- 配置矩阵在一个 C# 测试程序中逐项运行。覆盖 15 个可写目标，OpenCode 两种层级分别验证，另测 dsh 只读。覆盖安装痕迹、缺失配置、保留顺序、备份、BOM、JSONC、独立 YAML、关闭、HTTP ACL、轮换、旧令牌拒绝、撤销和回环测试端点的 get_status。无工具、工具返回错误、CLI 失败和文件锁定均不得报告成功。HTTP 用测试令牌和本机模拟 MCP 端点，未轮换或撤销用户的真实令牌。
- 全仓在补齐 OCR、浏览器依赖、生成 UIAutomationCore 类型绑定并隔离测试进程的外部 Git 配置后复跑，487 通过、1 跳过、8 失败。另有 238 个子测试通过和一个 TestGuard 收集警告。对照干净的 e4bb099 时相同八项均可复现。
- 失败涉及 test_full_access_phase_one.py、test_full_access_phase_two.py、test_p2_runtime.py、test_phase1_speed_token_opt.py。主线已加入 gemini_subagent，完整工具数为 68、紧凑工具数为 20，原断言仍按 67、19 或旧名单比较。本次没有修改工具目录和这些断言。发版前需维护者确认旧清单的兼容性要求。

### 复跑方式

使用 Windows PowerShell 或 PowerShell 7，在仓库根目录执行。构建会更新本地两个受 Git 跟踪的可执行文件，验收时已将测试产物另存并还原仓库内的二进制文件。

```powershell
./desktop/build.ps1
$env:PYTHONPATH = "src;tests;."
uv run --frozen --extra ocr --extra browser python -c "import comtypes.client; comtypes.client.GetModule('UIAutomationCore.dll')"
uv run --frozen --extra ocr --extra browser --with pytest --with pyyaml python -m pytest tests/test_local_agent_connector.py tests/test_i18n_and_packaging.py tests/test_full_access_tokens.py tests/test_stdio_and_registry.py tests/test_updater.py -q
uv run --frozen --extra ocr --extra browser --with pytest --with pyyaml python -m pytest tests -q --tb=short
```
