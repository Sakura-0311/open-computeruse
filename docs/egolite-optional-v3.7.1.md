# EgoLite experimental option / EgoLite 实验选项（v3.7.1）

**Default: built-in browser; EgoLite is disabled.** The Windows console requires explicit local risk acknowledgement before enabling the experiment. If the supported installation is unavailable, the option is disabled and an official installation link is offered. OCU does not install EgoLite or migrate browser profiles.

The vendor runtime allows a local agent to call raw browser/CDP interfaces outside OCU. OCU does not control those external calls. For calls through OCU, normal authorization, per-action high-risk approval, lease validation and revocation remain enforced. No vendor address, credential or arbitrary script input is exposed through OCU.

**Experimental scope:** only the explicit `ocu://ego-probe` fixed offline synthetic test-page read. Ordinary network URLs, external-site metadata/content, arbitrary navigation, input and download are not supported. This is not a general browser backend. Disabling invalidates OCU access and old leases; interruption may leave a harmless synthetic test tab, which OCU never reclaims by name.

**Windows live QA:** with vendor EgoLite 0.6.5.39, the signed CLI completed an actual synthetic tab read through OCU Controls and returned a verified closed-Space receipt (not a general website read). The Windows host sends console results to stderr, not stdout. OCU validates exact independent read and structured closure receipts from a single stream, tied to the unique Space name and ID and owned p1, with no retained or foreign tabs; duplicate, mismatched or conflicting status is rejected. The successful run also verified default-off rejection, unsupported HTTPS/manual-route rejection, disabling revoking the live lease, stale lease rejection after re-enable, built-in browser restoration and temporary state cleanup. The QA harness uses a fixture desktop approval/observer and temporary OCU settings; the vendor process and receipts are real. This proof does not establish production website navigation or complete desktop approval acceptance. The option remains experimental, off by default.

默认使用内置隔离浏览器，EgoLite 关闭。开启实验选项需本地明确确认风险；未检测到受支持版本时置灰，提供官方安装链接，不自动下载或迁移数据。厂商运行时允许本机 Agent 在 OCU 之外直接调用原始 CDP，OCU 无法约束外部调用；OCU 内部路径仍保留授权、逐次高风险确认、租约检查和撤销，不向 Agent 暴露原始接口地址、凭据或任意脚本。

**实验范围：** 仅限明确指定的 `ocu://ego-probe` 固定离线合成测试页读取；不支持普通网址、真实网站元数据或内容读取、任意导航、输入和下载，**不是通用浏览器后端**。关闭后立即撤销 OCU 访问，旧租约不可复用。异常中断可能遗留无用户数据的合成测试标签页，不会按名称重新接管。

**Windows 真机验证：** 厂商 EgoLite 0.6.5.39 已通过 OCU Controls 的实际固定合成标签页读取及关闭凭证验证，但不是普通网站读取。定位到 Windows 厂商宿主将控制台结果输出到 stderr 而非 stdout。OCU 严格校验单一输出流、两条独立读取/结构化关闭凭证、同一唯一 Space 名称与 ID、唯一归属 p1 且无保留或外部标签，拒绝重复、身份不一致或冲突状态。真机验证也确认默认关闭拒绝、普通网址和手动读取路线拒绝、关闭后有效旧租约撤销、重新开启后旧租约仍拒绝、恢复内置浏览器及临时状态清理。验收使用临时 OCU 配置，桌面授权/观察器为隔离测试夹具，厂商进程和读取/关闭凭证真实。该证据不能证明生产网站导航或完整桌面授权验收；功能仍标注实验性，默认关闭。

Official installation / 官方安装: https://www.egolite.ai/document/en/docs/windows/quick-start

Official SDK references / 厂商接口依据：
- [Windows CLI guide](https://www.egolite.ai/document/en/docs/windows/ego-browser)
- [Page model: task.pages, TaskFinishReceipt](https://github.com/citrolabs/ego-lite/blob/2240a0a7920fd185bbd79394d5c7a804c9892349/package/ego-browser/src/page-model.ts)
- [Console buffering and hard-stop behavior](https://github.com/citrolabs/ego-lite/blob/2240a0a7920fd185bbd79394d5c7a804c9892349/package/ego-browser/src/output-sink.ts)
- [Round-status footer](https://github.com/citrolabs/ego-lite/blob/2240a0a7920fd185bbd79394d5c7a804c9892349/package/ego-browser/src/round-status.ts)
