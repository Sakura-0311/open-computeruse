# Chrome and Edge on Windows · v3.7.1

## Companion setup and live controls

The console detects the selected installed browser and prepares the bundled Native Host registration. It does not grant any site access or activate the companion. Stable Windows Chrome requires a Chrome Web Store signed extension for direct installation; Edge Add-ons is the corresponding normal distribution channel. This bundle contains unpacked extension source, not a verified signed store package. Therefore the console reports the manual installation fallback and exact bundled folder rather than claiming silent extension installation. No enterprise policy is changed. See [Chrome extension distribution](https://developer.chrome.com/docs/extensions/how-to/distribute/install-extensions) and [Microsoft Edge distribution](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-manage-extensions-webstore).

The master switch and full-access companion switch default off; existing TOML alone is not consent to enable them. Explicitly confirm the full-access companion switch and save exact site scopes for the selected mode. L3 actions use local one-time confirmation or deny-all, never automatic approval. Disabling the master/full switch or changing site scope invalidates active leases and pending snapshots without a service restart. Restart the selected service to enable a newly selected tool profile or expand its frozen site list. A click completed before a switch save is not rolled back; the final physical delivery and switch write are serialized so a click cannot be committed after the disable has been saved.

## 插件自动准备及实时控制

控制台检测所选浏览器并尝试准备 Native Host 注册；不会自动开启插件、完全访问或新增授权站点。当前发行包没有未经验证的商店签名安装包，不声称 Chrome / Edge Windows 稳定版可以静默安装解压插件。若尚未安装，请在浏览器开发者模式中载入控制台提示的随包目录；不修改浏览器企业策略。

总开关、完全访问插件开关默认关闭。完全访问插件需明确确认，各模式单独保存精确站点范围。L3 仅支持逐次本地确认或一律拒绝。关闭权限、清空或更改站点即时撤销租约及旧快照；新工具配置或扩大服务启动时冻结的站点范围需要重启对应服务。点击已在关闭保存之前完成的动作不能回滚，关闭保存与最后提交互斥，保证保存关闭后才到提交边界的旧点击不会执行。

1. Load the unpacked `extension` folder in Chrome or Edge using Developer mode.
2. In the console, choose Full Access and the matching browser. Save and enable 1–32 trusted HTTPS origins such as `https://example.com`. Omit paths and wildcards.
3. Register the Native Host, restart the service for this mode and refresh diagnostics. Check `tool_profile`, `real_tab_allowed_origins` and Native Host registration separately. If you change modes, check registration again.
4. With the intended authorized tab in front, open the extension popup and click Allow this site, approve the browser prompt, then start binding in a stateful MCP session. Wait for the connected indicator before entering the one-time code. Review each button action locally. Complete sign-in and sensitive forms yourself.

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

## Browser site permission / 浏览器网站权限

The extension no longer requests the mandatory tabs permission or blanket host access. On an approved site the user opens the extension popup, presses Allow this site and approves the browser permission prompt. The optional permission is scheme/hostname-scoped (Chrome match patterns do not distinguish ports); the native service still enforces the exact approved origin including port. A missing permission returns browser_site_permission_required without injecting scripts. A revocation clears the existing lease. Bridge connected means native connectivity only, not browser site consent. Prior blanket grant is removed on upgrade from extension 0.2.0; site permission must be requested again. A site grant in the browser is never equivalent to console approval or an L3 action approval. The console’s settings protection is an application boundary, not isolation against arbitrary programs or unrestricted same-user OS shell code.

扩展不再预申请浏览历史或全部网站权限。请在控制台已授权的网站打开扩展弹窗，点击允许此网站，并确认浏览器弹出的权限请求。浏览器按协议和主机授权，原生服务仍按含端口的精确源限制；缺少授权时不会注入脚本。撤回浏览器权限使现有约束失效，须重新绑定。桥接在线不代表网站已授权。旧版扩展 0.2.0 升级时移除原有全域授权。浏览器网站权限不能代替控制台站点授权和逐次 L3 确认。设置保护属于应用层边界，不是对任意同用户进程或不限权系统命令的隔离。

## Guided installation / 引导安装

The first explicit setup action requests opening a bundled local installation guide in the selected browser once per console session. Stable Chromium Windows does not reliably accept internal chrome://extensions/ or edge://extensions/ startup arguments; copy the displayed address, paste it into the browser address bar and press Enter. The console displays the bundled directory and a Copy folder button. Enable Developer mode, choose Load unpacked, select that directory, then refresh diagnostics. The console checks the exact extension ID in the browser last-used profile metadata (advisory only), separating not detected, disabled, different bundle/version, unknown and record detected. A record does not prove a running extension; the native bridge heartbeat remains the live verification. Another profile or a browser that has not flushed its settings may require manual checking. No browser policy or site permission is automatically changed.

首次主动配置会请求在选定浏览器打开随包本地安装指引页（每次控制台会话一次）；稳定版 Chromium Windows 不可靠地接受内部扩展管理页启动参数，请复制显示的扩展管理页地址，粘贴至浏览器地址栏并回车；控制台提供扩展目录和复制按钮。开启开发者模式、加载已解压扩展、选择目录后刷新检测。仅检测浏览器最近使用配置中的精确扩展 ID 安装记录，区别未检测到、禁用、目录或版本不同、未知与存在记录；只有原生桥接心跳才证明实时连接。其他配置或未保存的浏览器设置需手动确认。不会自动更改浏览器策略或授予网站权限。
