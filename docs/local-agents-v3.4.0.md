# Open Computer Use v3.4.0

[配置路径与验收记录](local-agents-validation.md) · [GitHub Release](https://github.com/Sakura-0311/open-computeruse/releases/tag/v3.4.0)

### v3.4.0 · 从控制台连接更多本地 Agent

在 Windows 控制台的「本地 Agent 连接」中，选择独立 stdio 或本地 HTTP，再打开已安装工具旁的开关。新增 OpenCode、Trae 和 Qoder 的国内版与国际版、WorkBuddy、CodeBuddy、Windsurf、VS Code、Cline、Roo Code、Continue、Zed、Kimi Code 和 Gemini CLI。

Qoder 国内版已核实从 `~/.qoder-cn/settings.json` 加载顶层 `mcpServers`，并已移除实验性标注。

开启后请重启对应工具。WorkBuddy 还需要点一次「信任」。点击「测试连接」后，只有成功调用 `get_status` 才会显示已连接。HTTP 配置使用本机令牌，轮换时可同步，撤销后可自动清理。

DeepSeek Harness 只提供打开配置文件的入口，控制台不会修改补丁。豆包请使用「复制豆包连接信息」，在桌面端新建自定义连接器后粘贴。复制内容含令牌，请勿分享，令牌轮换后需重新粘贴。

### v3.4.0 · Connect more local agents from the console

In the Windows console, choose isolated stdio or local HTTP under Local Agent Connections and turn on an installed tool. New integrations include OpenCode, both regional editions of Trae and Qoder, WorkBuddy, CodeBuddy, Windsurf, VS Code, Cline, Roo Code, Continue, Zed, Kimi Code and Gemini CLI.

Qoder CN reads top-level `mcpServers` from `~/.qoder-cn/settings.json`; the experimental label has been removed.

Restart the client after enabling it. In WorkBuddy, also select Trust. Test Connection shows Connected only after a successful `get_status` call. Local HTTP connections can sync a rotated local token. Revoking the token removes managed HTTP entries.

For DeepSeek Harness, the console opens the configuration file without editing its patch. For Doubao, copy the connection details and paste them into a new custom connector in the desktop app. The clipboard includes a token. Keep it private and paste fresh details after rotation.

## 发版核对清单

- 对照修复后的 main 和功能分支全仓结果，核对客户端兼容范围。
- 检查 Python、uv.lock、server.json、桌面程序集、MCP 客户端版本、下载链接和发行说明。
- 编译 Windows 控制台，核对九种界面语言、两个可执行文件入口和 XAML 资源。
- 核对九个语言包、默认包、macOS 应用、wheel、源码包和校验文件，排除本机配置与凭据。
- 确认 GitHub、PyPI 和 MCP Registry 的版本一致，下载产物校验后实际调用 get_status。
