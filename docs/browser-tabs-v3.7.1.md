# Chrome and Edge on Windows · v3.7.1

1. Load the unpacked `extension` folder in Chrome or Edge using Developer mode.
2. In the console, choose Full Access and the matching browser. Save and enable 1–32 trusted HTTPS origins such as `https://example.com`. Omit paths and wildcards.
3. Register the Native Host, restart the service for this mode and refresh diagnostics. Check `tool_profile`, `real_tab_allowed_origins` and Native Host registration separately. If you change modes, check registration again.
4. With the intended tab in front, start binding in a stateful MCP session. Wait for the connected indicator before entering the one-time code. Review each button action locally. Complete sign-in and sensitive forms yourself.

The extension reconnects after a host interruption. Take a new snapshot after a same-origin reload. Closing the tab or leaving the approved origin requires a new binding.

## Windows 设置

1. 在 Chrome 或 Edge 扩展管理页开启开发者模式，加载解压后的 `extension` 目录。
2. 控制台切到完全访问，选择对应浏览器。填写 1 至 32 个可信 HTTPS 来源，例如 `https://example.com`，不要加路径或通配符，然后点「保存并启用」。
3. 点「注册 Native Host」，重启当前模式的服务，刷新诊断。分别检查工具配置、站点列表和宿主注册。切换模式后重新检查注册状态。
4. 在支持有状态会话的 MCP 客户端发起前台标签页绑定。桥接成功后再输入一次性码。网页按钮点击逐次确认，登录和敏感表单由用户处理。

宿主中断后插件会自动重连。同源刷新后请重新获取快照。关页或离开授权站点后需重新绑定。

## Validation / 验收范围

Windows tests used isolated profiles in installed Chrome and Edge with a local HTTPS test page. Checks covered missing prerequisites, pairing, snapshot, a 3.5-second reload, Native Host termination and recovery, tab closure, rebinding and denial of a page action. No personal browser profile or live account was used.

Windows 真机使用独立临时配置和本地测试页，覆盖三项缺失诊断、配对、快照、慢刷新、宿主中断恢复、关页重绑和拒绝点击。未使用个人浏览器配置或真实账号。
