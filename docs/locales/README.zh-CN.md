# Open Computer Use MCP (v4.0.0) — 简体中文使用指南

> 本压缩包默认界面语言为 **简体中文 (`zh-CN`)**（由同目录 `package-locale.json` 指定）。你也可随时在 `opencomputeruse.exe` 顶部语言下拉框中切换其他 8 种语言，设置会持久保存在 `%LOCALAPPDATA%\OpenComputerUse\`。

## 1. 快速启动（桌面控制台 + 远程 HTTPS 模式）

1. 解压本压缩包到任意固定目录（勿放在桌面临时文件夹，避免误删）。
2. 右键使用 PowerShell 运行 `install.ps1` 完成 `.venv` 依赖初始化（或运行 `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`）。
3. 双击启动 **`opencomputeruse.exe`**，在左侧选择运行模式（默认 **安全日常**），点击 **启动 MCP**。
4. 点击 **复制地址** 获取 HTTPS MCP 地址，粘贴到 Gemini 自定义 MCP 连接器配置。

### 本地 `--stdio` 标准入口（适用于 Claude Desktop / Cursor / Codex 等）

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

本地 stdio 预授权仅适用于使用 `--stdio --no-bridge` 的独立直连；默认共享中心（`--stdio`）仍使用原审批流程。

## 2. 公网隧道与 OAuth 2.1 配置

- 隧道与加密 URL 配置保存在本目录 `.state/`；**OAuth 2.1 动态客户端注册记录（`oauth-clients.json`）、界面语言偏好与更新状态统一持久化在 `%LOCALAPPDATA%\OpenComputerUse\`**。
- 首次运行时若缺少 `mcp-endpoint.json` 会自动安全生成，也可参考同目录的 `mcp-endpoint.example.json` 按需自定义监听端口与公网路径。
- **精简配置** `gemini_v1_lean` 在安全模式列出 9 项工具，完全访问模式列出 11 项。默认后台无鼠标 UIA 调用、零截图 UIA/DOM DSL、本机 OCR `click_text`/`wait_text`、Playbook 50 步零 Token 重放与 OpenCV 端侧图标锚点 `click_icon`。
- 执行热更新时，安全更新器会自动跳过并保留所有用户配置与 OAuth 凭证，升级后无需删除或重连 MCP 客户端。

## 3. 安全护栏提示

- 安全日常全局急停使用 `Ctrl+Alt+F11`，完全访问使用 `Esc`；在前台操作期间 `Esc` 可以中止后续输入，但不能替代安全日常全局急停。 删除操作、敏感密码框与窗口 Lease 绑定始终受控。
- **完全访问模式**（`--access-mode full`）开放完整 `PowerShell` 与窗口控制，文件操作仍严格受 `data_roots` 白名单限制，排查完成后建议切回 **安全日常**。

## 4. 常见问题排查

- **端口占用 / 无法启动**：确认本机没有另一个 `opencomputeruse.exe` 或 Python 后端实例占用了配置端口。
- **OAuth 授权失败或连接断开**：查看 `%LOCALAPPDATA%\OpenComputerUse\oauth-clients.json` 是否存在；确保隧道服务端 `/authorize` 与 `/mcp` 指向同一公网域名。
- **自动更新日志**：排查更新问题可查看 `%LOCALAPPDATA%\OpenComputerUse\update.log`（支持 `SHA256SUMS.txt` 校验及失败自动回滚）。

## 无域名扩展模式（Tailscale Funnel）

没有自备域名和 VPS 时，可通过 Tailscale Funnel 获取固定 HTTPS 公网地址（`https://<node>.<tailnet>.ts.net/mcp`）：

1. 在本机安装并登录 Tailscale 客户端。
2. 在 Tailscale 管理控制台为当前节点开启 HTTPS 与 Funnel 权限。
3. 启动 `opencomputeruse.exe` 本地服务后，在「无域名扩展模式（Tailscale Funnel）」卡片点击开启并复制接入地址。

## 真实标签页插件 · 桥未连接

选择当前模式和浏览器，保存网站列表，注册 Native Host，加载 `extension` 文件夹，重启服务。桥未连接时无需输码。已有授权可复用，真实网页按钮每次都需确认。关闭标签页后重新绑定。

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## 伴行：原生 ACP（实验性）

打开本地模型连接并选择 ACP。OCU 只读查找合规的本机 CLI 或已知 Node 入口，不启动 Agent。单一候选可自动填路径，多候选请主动选择，未找到则手动浏览。检测到不代表已登录、已连接或已授权；仍需明确确认和连接测试。
