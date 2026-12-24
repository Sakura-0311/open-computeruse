# 3.7.1 候选验收记录（原生自有域名模式，Windows，2026-12-21）

此文记录 `v3.7.1` 候选版本（分支 `feature/v3.7.1-custom-domain`，基于 `v3.7.0` / `c956388`）。当前 `pyproject.toml` 版本号仍保持 `3.7.0`，**已完成真实 `default` 桌面真机验收与全量本地回归门禁（`571 passed, 0 failed`），未升版、未推送、未打标签、未发版，等待用户确认后再正式发版。**

QA 产物保留在仓库同级 `ocu-qa/v371/`，不提交到仓库。

- 桌面程序：`Open Computer Use.exe`（`1,264,128` 字节，SHA-256 `EF1B6FE5F6894E3772572942341381B7B0964FE8FD95DBF563AC62FE30D3D87D`）
- `default` 桌面验收报告：`ocu-qa/v371/v371-acceptance.json`（`2,487` 字节，SHA-256 `F18D67C32C2D48CE20D6F1F4393AE325B666A2FCFCC2545B323CAC3D94DAFACB`）
- `default` 桌面真机验收日志：`ocu-qa/v371/v371-acc.log`（`4,402` 字节，SHA-256 `52E2DB1FF7CF9DE142FC8DCDEAF1176562A438DA24F8C891B31854CD5B8154DB`）
- `default` 桌面全量回归 XML：`ocu-qa/v371/v371-full-gate.xml`（`82,945` 字节，SHA-256 `00C93D23BB751566D15CA29C95DC12B2FA60A66786A69347458CC154E014B8DC`）
- `default` 桌面全量门禁日志：`ocu-qa/v371/v371-default-gate.log`（`3,434` 字节，SHA-256 `2CA852839367D5E6DADD5FFF03A852D32A031E24CC75D27AE8182DF83E8163A8`）

## 分提交系列（`v3.7.0..HEAD`）

| 提交 | 内容 |
|---|---|
| `dd0870c` | 新增自有域名配置、旧环境变量自动迁移与 5 类掉线报错分类后端支持 |
| `e51bb0e` | 控制台公网入口新增自有域名模式、三灯真实连通判定与 9 语言文案 |

## 逐项验收结论与边界

> 执行环境说明：已通过本机 `cua-driver` 在真实 `default` 交互桌面执行真机验收（`ACC_EXIT=0`）与全量回归门禁（`FULL_EXIT=0`）。为不依赖外部付费 Cloudflare 账号与域名，三灯变绿与断连报错通过本机实时启动的真实 `BearerGate` + 临时 TLS 边缘反代 + HTTP CONNECT/407/超时代理实测完成；本机网络开启了 TUN Fake-IP（将未知域名统一解析为 `198.18.0.114`），因此 DNS 项如实记录该环境现象并结合 `WebExceptionStatus.NameResolutionFailure` 分类与控制台渲染校验。

| # | 验收项 | 结论 | 实测证据 / 边界说明 |
|---|---|---|---|
| 1 | 控制台「自有域名」模式配置、持久化与 9 语言同步 | 通过（`default` 桌面 `CustomDomainProbe.exe`） | 在真实 WPF `DesktopView` 窗口中切换「自有域名」、输入 `https://ocu-test.example.com` 并点击保存，落盘至 `custom-domain.json`（规范化为 `https://ocu-test.example.com/mcp`）；9 种界面语言全部同步 32 个 `cd.*` 键（总 753 键，`locales_verified: 9`，UTF-8 无 BOM、`test_i18n_and_packaging.py` 全过）；已加入热更新 `$PreservedFiles` |
| 2 | 填测试域名验三灯变绿（本机服务、公网隧道、入口验证） | 通过（`default` 桌面真实 TLS 链路） | 通过本地 CONNECT 代理 → 本地 TLS 边缘（附带 `Host: ocu-test.example.com` 与 `CF-Connecting-IP: 203.0.113.10`）→ 真实运行中的 `BearerGate`，实测返回 `401 WWW-Authenticate: Bearer`（耗时 `42 ms`）。真实 WPF 顶部状态栏三盏指示灯与入口徽章全部变绿：`BarLocalDot = #FF1F6E47`（「运行中」）、`BarTunnelDot = #FF1F6E47`（「自有域名」）、`BarEntryDot = #FF1F6E47`（「公网入口已验证」）、`AddressEntryDot = #FF1F6E47` |
| 3 | 断开隧道验 5 类报错分类准确，控制台与日志都写人话原因 | 5 类全覆盖（DNS 项见环境注记） | 1) **后端未响应 (`backend-unresponsive`)**：断开模拟 Cloudflare Tunnel 返回 HTTP `530`，归类为 `backend-unresponsive`，控制台灯转红（`#FFB33232`）并显示人话原因；2) **证书问题 (`tls-failed`)**：不信任自签名证书时 Windows SChannel 实测抛出 `TLSV1_ALERT_UNKNOWN_CA`，归类为 `tls-failed`；3) **代理拦截 (`proxy-blocked`)**：实连本地 `407` 代理，归类为 `proxy-blocked`；4) **连接超时 (`connect-timeout`)**：实连本地阻塞代理超 `600 ms`，归类为 `connect-timeout`；5) **DNS 解析失败 (`dns-failed`)**：本机 TUN Fake-IP 将 `.invalid` 解析到 `198.18.0.114`，已如实记录并通过 `WebExceptionStatus.NameResolutionFailure` 实测归类为 `dns-failed` 且验证界面短标签为「DNS 失败」。上述 5 类人话诊断均已核实写入 `.state/ssh-v2/tunnel.log`（`tunnel_log_verified: true`） |
| 4 | 旧环境变量自动迁移到新模式，不丢用户现有设置 | 通过 | 隔离目录预先写入 `tunnel-recovery.json`（`auto_fallback: false`）并注入旧环境变量 `GEMINI_MCP_PUBLIC_URL=https://legacy-migrated.example.com/mcp`，自动迁移生成 `custom-domain.json`（`enabled: true`, `url: "https://legacy-migrated.example.com/mcp"`, `migrated_from_env: true`, `migrated_source: "GEMINI_MCP_PUBLIC_URL"`），原有 `tunnel-recovery.json` 保持不变，且后续不会覆盖用户手动修改的配置 |
| 5 | 安全不变（令牌校验、远程总开关、长期授权、管理口隔离） | 通过 | 实连真实 `BearerGate`：`Host: ocu-test.example.com` + `CF-Connecting-IP` 访问 `/mcp` 未带令牌返回 `401 + Bearer`；携带 `CF-Connecting-IP` 访问 `/_hub/admin/status` 返回 `403`；携带自有域名 `Host` 访问 `/_hub/admin/status` 返回 `421`；单测同时核实完全访问模式下远程访问总开关关闭时即便令牌正确仍返回 `403 remote_access_disabled`，且 `local_http` 令牌无法跨自有域名使用；`ScopeStore` 长期授权与确认门未做任何降级 |
| 6 | 全量本地回归门禁重跑（`default` 桌面） | 通过 | **`571 passed, 1 skipped (macOS), 1 warning (TestGuard), 414 subtests passed in 210.91s (0:03:30)`（`FULL_EXIT=0`）** |

## 仍需留意的环境边界（未代为伪造）

1. **真实外网 Cloudflare 边缘 + 网页版 Gemini 实连**：当前验收使用本机真实 TLS 边缘反代与 `BearerGate` 完整验证协议与三灯链路，外网实际 Cloudflare Tunnel + 网页版 Gemini 端到端连接待自有域名环境实测。
2. **本机 TUN Fake-IP 对无缓存 NXDOMAIN 的影响**：当前机器开启了 TUN Fake-IP（`198.18.0.0/15`），系统 DNS 不会返回原生 `NXDOMAIN`；`dns-failed` 的 `NameResolutionFailure` 归类、日志落盘与控制台 UI 展示均已验证。
