# 3.5 候选验收记录（Windows，2026-12-21）

此文记录开发候选，不是 Release、发版审批或生产部署结论。A/B 分提交；语音、Guide、多步执行均未开启。保留原本机证据（仓库同级 ocu-qa/phase1），不提交测试授权库、屏幕样本或运行时凭据。

## A. 改名清理

| 项 | 结论 | 证据 |
|---|---|---|
| Python 包名与兼容 shim | 通过 | 提交 76587cc；旧 import 指向新模块并发出 DeprecationWarning，旧 CLI --help 正常（upgrade.txt） |
| 旧快捷方式升级 | 通过 | 隔离 .lnk 改名后目标和参数核对；新产物只用 Open Computer Use.exe（links.txt） |
| 旧名与状态目录 | 通过源码检查 | 旧 exe/目录常量只用于兼容迁移、升级器定位与 shim；保留原目录备份 |
| 语言包 | 通过 | 9个运行时 JSON 各569键，键集合、重复键和占位符数完全一致 |
| A 全量测试 | 通过 | 494 passed，240 subtests，1个需要macOS的用例跳过（A2.log） |

## B. 悬浮栏 POC 与本地 Agent

| 真机或自动化实测 | 结论 | 证据 |
|---|---|---|
| WPF→本机模拟规划服务→真实 UI 单步→后观察 | 通过 | bar5.log：887×450 目标截图，无悬浮栏色块；观察1489 / 规划441 / 执行515 / 复核832 ms。无实际付费规划调用。 |
| 未配置密钥、截图排除、DPAPI 往返 | 通过 | bar5.log |
| 双客户端前台锁、窗口焦点/尺寸变化、旧候选 | 通过 | live6.log：双向锁竞争，旧候选拒绝，失去焦点后不执行 |
| 真人点击、普通键、滚轮接管 | 通过 | human.log：三项真实输入事件进入暂停，旧快照拒绝 |
| 长拖拽 Stop 与释放 | 通过 | live6.log：Stop 20 ms 回执，记录 down/drag/up，无保持输入及后续动作 |
| 崩溃恢复不重放 | 通过 | crash1.log：增量后回执前强制结束隔离 Hub；旧快照过期，增量只有1次 |
| 本地 Agent 两种发起方式 | 通过 | agent1.log：真正 stdio 客户端，双方向各一次点击，另一客户端/重复提交拒绝 |
| 混合 DPI 坐标与负坐标 | 合成坐标通过；双屏真机未验 | display.txt：单屏1920×1080、120 DPI（125%）；已有100%/150%负坐标自动化用例，缺物理混合双屏 |
| 语音、Guide、批量执行 | 本阶段不做 | 不将单步通过误报为多步可用 |

本机分段时延仅为对应测试，不代表外部模型或总体 P50/P95。另由 agent1.log 记录本地 Agent 方向分别 1857/636/605/678 ms 与 1120/498/514/830 ms。

## 3.5 授权模型修正

| 项 | 结论 | 证据 |
|---|---|---|
| 观察 L1 与点击 L2 分离、默认30天 | 两次真实用户确认通过 | scope-user.log，计数器1 |
| 进程重启复用 | 通过 | scope-restart.log，计数器2；console1/2.txt 均读取两条授权 |
| Windows 整机重启复用 | 通过 | scope-after-reboot-dot.log，uptime 从约341806秒变为302秒；原两授权无重新批准，计数器2→3 |
| 跨客户端回执、原请求 pending、同一请求不重放 | 通过 | scope-user.log、scope-restart.log、scope-after-reboot-dot.log |
| 高风险发送 | 通过隔离夹具真实弹窗 | 两次模拟 Send 按钮均弹真实确认，没有持久选项；均拒绝，未发送消息 |
| 单条撤销和全清 | 通过 | 同一租约撤销后重新确认；清空后观察需重新确认；拒绝后没有额外点击 |
| 应用路径、哈希、动作、风险、来源、边界与期限变更 | 隔离 DPAPI 自动化通过 | tests/test_scope_store_persistence.py；另以两个真实测试EXE实测路径及SHA-256不同，隔离模拟授权库确认第二份需要新授权（未启动GUI） |
| 不同真实应用的首次观察 | 待人工批准后跑真机 | tests/manual/scope_identity_live.py，使用两份独立夹具不同哈希，首次观察只对第一份，第二份拒绝，不触及生产 |
| 审计依据 | 通过 | scope-after-reboot-dot.log 中原记录复用前后一致；运行时只保留测试记录，随后依计划清空隔离授权 |
| 连接、风险与 UI 文案 | 保守新增防护 | tests/test_risk_locale_labels.py 覆盖9种语言明确删除、发送、命令及系统设置标签；不能推断任意自定义按钮全部副作用 |

整机复验日志 SHA-256：33577C1C174541E71DC46DC9B7439CE27CAA14C42DEE791E412D7CE50B1E3901。

## 构建与回归

- WPF 候选本地编译 924160 B，SHA-256 CD38DF45C0B08061CFD50B3CC5079E39F5162E1709D5DE4478BB4D04BF6FD9E9（独立 QA 输出，不覆盖运行中的控制台）。旧有两个 C# 编译告警，无编译错误。
- 旧 Codex scope-first.log：504 passed，249 subtests，1 macOS skip。
- 本轮首次全仓 dot-final-tests.log：510 passed，259 subtests，1 macOS skip；加入6项授权库隔离单测后成功。最终多语言风险识别补丁后复扫 dot-final-tests-r2.log：514 passed，299 subtests，1 macOS skip（171.12秒），无测试失败。XML SHA-256 7a746626d747f5a90891b14555a50cd3694458dcbfbfd729bc39b5bf77d3502b。
- A/B候选仅在本地开发分支提交，不推送发版、未改现有下载链接及生产系统配置。正式发布须用户确认。

候选说明见 [skydive-v3.5-preview.md](skydive-v3.5-preview.md)。

## 10:33 UI 视觉收口（按用户要求暂不做真人确认）

- 原生弹窗：加粗标题和风险条、倒计时、可滚动/复制的完整详情，底部明确选择期限及拒绝按钮；L3 无期限选项。拒绝仍为默认按钮，30 天仍为低中风险默认，永久需主动选择。主题只处理视觉，高对比模式回退系统原生样式。
- WPF 授权管理页：开关状态与已保存范围总数、动作/L1/L2/期限标签、过期明确提示、应用身份/边界与来源、可复制路径、折叠校验信息、清空的二次确认。悬浮栏状态按等待/执行/未知/停用着色，原文字与操作流程不变。
- 9个语言包各574个键，键集合与占位符一致。
- 自动化测试最终 518 passed，303 subtests passed，1 macOS skip（166.70秒）；原有 TestGuard 收集告警保持不变。日志 dot-ui-tests.log。
- 隐藏原生模拟窗口离屏渲染 L2 712×657、L3 712×602；实际控件在客户区之内，详情文字完整、30 天默认及无高风险期限选项均通过。WPF 780×700 双示例卡片 RenderTargetBitmap，未显示窗口、未读取真实授权库。预览是实际控件合成内容，不是实际用户审批。
- 本地 WPF 新候选 929792 字节，SHA-256 0E5EE351179F978DB9086C8A0BFD8AD42F8B943A1468F1741C02BB385A857F9A。源码仓库内的候选 EXE 已同步，未启动或替换其他安装目录。
- 仍需用户晚些实测新弹窗批准/拒绝、不同应用弹窗、100%/150% 混合双屏；无需为了这一轮盲目重跑已通过的整机重启。未推送、未发版。


## Follow-up live identity acceptance (2026-12-21, 12:16 Beijing)

The human explicitly approved the first isolated L1 observe request with 30-day duration in the updated native dialog. The independently compiled second StepFixture has the same executable name, different exact path and SHA-256; it triggered a new approval, was denied by the fixture, and did not inherit the first grant. The test confirmed one grant only before cleanup, no first/second event files, no click, and cleared/disabled isolated grant state in its finally block. Exit 0. QA log SHA256 1fd5956c2709d0607e76b7ac1bdd24b2042645e559ee1dca8b95a700f97212c5. No production credential or authorization changes. The actual physical display remains single-monitor; mixed-DPI dual-monitor acceptance is not claimed.
