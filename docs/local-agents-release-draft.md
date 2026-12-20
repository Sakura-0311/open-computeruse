# v3.4.0 发版清单与说明草稿

建议版本为 v3.4.0。当前仍是 v3.3.0，以下步骤待维护者确认。

## 发版清单

- [ ] 对照 [验收记录](local-agents-validation.md)，确认客户端兼容范围和遗留测试失败的处理方式。
- [ ] 复核最新 main 的变更，确认只带入连接器、界面、文案、测试和说明。排除本机配置、备份、临时测试目录和令牌。
- [ ] 确认发版授权后再统一更新 pyproject.toml、uv.lock、Python 包版本、桌面 AssemblyInfo、MCP 客户端版本、server.json、文档和发布工作流中的说明。检查仓库中其余版本引用。
- [ ] 用 Windows x64 构建控制台，核对 Open Computer Use.exe 和 Gemini MCP.exe 两个入口。运行完整测试、九语一致性检查和独立配置验收。
- [ ] 在临时目录构建九语安装包、默认包和 Python 分发包。核对资源、版本、SHA256SUMS、升级与回退，确认压缩包不含备份或凭据。
- [ ] 审阅变更后提交。建议提交信息为「让控制台识别更多本地 Agent，并验证工具能否实际调用」。
- [ ] 得到推送及发布确认后再推送分支、合并和推送版本标签。推送 v 开头的标签会触发 Release 工作流。
- [ ] 核对 GitHub Release、Python 包与 MCP Registry 的实际发布结果，再下载正式产物复测全新安装、旧版升级、令牌轮换和撤销。

## 中文说明草稿

### v3.4.0 · 从控制台连接更多本地 Agent

在 Windows 控制台的「本地 Agent 连接」中，选择独立 stdio 或本地 HTTP，再打开已安装工具旁的开关。新增 OpenCode、Trae 和 Qoder 的国内版与国际版、WorkBuddy、CodeBuddy、Windsurf、VS Code、Cline、Roo Code、Continue、Zed、Kimi Code 和 Gemini CLI。

Qoder 国内版为实验性支持。尚未确认客户端会读取 ~/.qoder-cn/mcp.json，请在重启后核对工具列表。

开启后请重启对应工具。WorkBuddy 还需要点一次「信任」。点击「测试连接」后，只有成功调用 get_status 才会显示已连接。HTTP 配置使用本机令牌，轮换时可同步，撤销后可自动清理。

DeepSeek Harness 只提供打开配置文件的入口，控制台不会修改补丁。豆包请使用「复制豆包连接信息」，在桌面端新建自定义连接器后粘贴。复制内容含令牌，请勿分享，令牌轮换后需重新粘贴。

## English release notes draft

### v3.4.0 · Connect more local agents from the console

In the Windows console, choose isolated stdio or local HTTP under Local Agent Connections and turn on an installed tool. New integrations include OpenCode, both regional editions of Trae and Qoder, WorkBuddy, CodeBuddy, Windsurf, VS Code, Cline, Roo Code, Continue, Zed, Kimi Code and Gemini CLI.

Qoder CN support is experimental. We could not confirm that the client reads ~/.qoder-cn/mcp.json. Check its tool list after restarting.

Restart the client after enabling it. In WorkBuddy, also select Trust. Test Connection shows Connected only after a successful get_status call. Local HTTP connections can sync a rotated local token. Revoking the token removes managed HTTP entries.

For DeepSeek Harness, the console opens the configuration file without editing its patch. For Doubao, copy the connection details and paste them into a new custom connector in the desktop app. The clipboard includes a token. Keep it private and paste fresh details after rotation.
