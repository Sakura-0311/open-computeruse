# EgoLite experimental option / EgoLite 实验选项（v3.7.1）

**Default: built-in browser; EgoLite is disabled.** The Windows console requires explicit local risk acknowledgement before enabling the experiment. If the supported installation is unavailable, the option is disabled and an official installation link is offered. OCU does not install EgoLite or migrate browser profiles.

The vendor runtime allows a local agent to call raw browser/CDP interfaces outside OCU. OCU does not control those external calls. For calls through OCU, normal authorization, per-action high-risk approval, lease validation and revocation remain enforced. No vendor address, credential or arbitrary script input is exposed through OCU.

**Scope:** currently only the explicit `ocu://ego-probe` fixed offline synthetic test-page read; ordinary network URLs, external-site metadata/content, arbitrary navigation, input and download are not supported. This is not a general browser backend. The vendor runtime exited without verified read and close receipts in the current live QA; the probe must not be relied on for production. OCU closes its own synthetic resources when the verified runtime finishes; interruption may leave a harmless synthetic test tab, which OCU will not reclaim by name. Disabling immediately invalidates OCU access and old leases.

默认使用内置隔离浏览器，EgoLite 关闭。开启实验选项需本地明确确认风险；未检测到受支持版本时置灰，提供官方安装链接，不自动下载或迁移数据。厂商运行时允许本机 Agent 在 OCU 之外直接调用原始 CDP，OCU 无法约束外部调用；OCU 内部路径仍保留授权、逐次高风险确认、租约检查和撤销，不向 Agent 暴露原始接口地址、凭据或任意脚本。

当前仅支持明确指定的 `ocu://ego-probe` 固定离线合成测试页读取。不支持普通网址、真实网站元数据或内容读取、网页导航、输入、下载；**不是完整通用浏览器后端**。本次真实厂商运行未返回可验证的读取与关闭凭证，探针尚未验收，不应用于生产任务。运行完成仅清理自身测试资源，异常中断可能留下无敏感数据测试标签页，不按名称重新接管。关闭后立即撤销 OCU 访问，旧租约不可复用。

Official installation / 官方安装: https://www.egolite.ai/document/en/docs/windows/quick-start
