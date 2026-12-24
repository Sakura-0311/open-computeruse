# 3.5 候选开发记录：文本悬浮栏与按范围授权

**v3.5.0（Windows，悬浮栏为单步 POC）。** 正式下载链接继续指向已经发布的 3.4.0。此阶段不做语音、Guide 绘图、多步自动执行，也不声称复刻 Skydive 的私有实现。

## 使用方式（Windows）

1. 启动 Open Computer Use 控制台的安全日常模式本地 HTTP 服务。进入「本地 Agent 连接」里的文本悬浮栏。
2. 在悬浮栏设置选择 OpenAI 兼容的规划提供方、自填模型和密钥，或选择本地 Agent。密钥由当前 Windows 用户 DPAPI 加密，切换地址需重新填；没配置时不会假装执行。
3. 设置明示指令、控件摘要将发送到哪个提供方；默认不额外发送截图。只有主动开启截图选项才发送目标窗口截图并允许坐标降级。截图排除失败时不执行。关闭配置可停止使用外部规划。
4. 输入指令，选择目标窗口，松开键鼠，点「执行一步」。OCU 观察、允许模型提一个候选、在本地校验授权、执行一个动作，再复核。暂停保留指令并要求新观察；停止使旧候选失效。结果未知时先检查窗口，不重试。
5. 本地 Agent 作为 planner：在现有 Python 环境启动 MCP stdio 子进程：python -m open_computeruse.text_agent。调用 connect_bar，输入返回的配对码；悬浮栏主动发起时 Agent 调 wait_for_step / propose_step。Agent 主动发起时先 request_step，用户在悬浮栏选择目标并点执行，Agent 才能获取获准观察。propose_step 只能提交当前 snapshot 的单个候选。Agent 不持有 OCU 执行器或 Hub 凭据。

## 长期授权（默认关闭）

在控制台的桌面授权设置或悬浮栏设置进入授权管理页。启用后，应用身份（绝对路径 + SHA-256）以及动作类别、风险等级、发起来源和前台/后台或文件边界共同构成范围。观察和点击分别授权；文件读写、输入、命令、拖拽等类别分开。授权不会转移到别的应用、文件挂载边界、客户端身份或不同风险级别。保留原有目录、窗口租约与本地急停限制。

首次未命中既有范围的 MCP 请求返回 pending，Agent 用 get_status(approval_id=...) 轮询同一请求；**不重复提交原动作**。用户选择仅本次、本次会话、7天、30天或永久；默认30天，永久不是默认。只有可复用低中风险范围可以记住。命令、删除、拖拽、明确的发送/提交/系统设置等高风险操作不享受长期授权，仍须独立确认。对未知/未命名坐标控件采取保守确认。不能仅凭 UI 文案保证识别所有外部副作用，部署时仍应限制可控应用及目录。

持久授权记录由 Windows DPAPI 保存，应用路径/哈希变化、授权过期或用户撤销后重审。控制台可查看应用、动作、风险、期限、创建/最近使用时间和来源，可单条撤销或一键清空。急停停任务、不清持久授权；关闭开关恢复原有权限方案，长期范围暂不生效。授权库和审计日志均在用户状态目录，不应作为发布附件。

## 架构审计

| 边界 | 实现 / 限制 |
|---|---|
| 执行域唯一 | desktop/TextBar.cs、TextPlanner.cs 和 text_agent.py 只做前端/规划；text_step.py 通过 Controls.run / Desktop 执行，不另立输入注入器。 |
| 观察引用 | desktop.py 生成短 element_ref 并绑定 observation、窗口、语义信息和最长20秒寿命。text_step.py 校验窗口身份、焦点、矩形和监视器变化，失效时不执行；坐标只映射当前观察帧。 |
| 锁 | coordination.py 中 foreground_input 锁统一仲裁，step 通过 deliver_foreground 核对持有者。Stop/Pause 不等待新的正常动作排队；失去锁不重试。 |
| 接管 | foreground_guard.py 的低级非注入鼠标按键/滚轮与键盘事件触发接管；长拖拽由 input_devices.py 取消并释放按住的输入。受信任的本机授权模态另行处理，不能用模型输出替代用户批准。 |
| 风险与授权 | desktop_auth.py、approval.py、risk.py、scope_auth.py、scope_store.py 在执行域内校验。pending_approval.py 保留原请求，回执绑定客户端，一次消费；服务重启丢失旧回执时不重放。 |
| 本地 Agent | agent_planning.py 的配对、一次性观察、一次提交与回执；两种发起方向共享相同的授权与单步闭环。 |
| DPI / 截图 | WPF 自身排除于截图，映射使用实际窗口坐标；真实单屏与 100%/150% 合成负坐标用例不能当成物理混合双屏验收。 |

## Preview usage (English)

Run the console's safe local HTTP service, open the text bar under Local Agent connections, and select a planner in Settings. API keys are protected with Windows DPAPI; the destination and optional screenshot transmission are shown explicitly. Without a configured planner, actions are disabled. Each request observes, proposes one action, checks the local authorization, executes once and checks the result. Pause retains the instruction; Stop invalidates the step. Never replay an unknown outcome.

To pair a local agent, use python -m open_computeruse.text_agent as a stdio MCP server. Obtain a pairing code with connect_bar. The user chooses the target window in the bar; wait_for_step returns one authorized observation; propose_step submits one candidate. An agent can also request a step with request_step, but the user must accept it in the bar before observation. No second desktop executor is launched.

Optional saved grants are **off by default**. A grant is bound to the application path and SHA-256, action category, risk, source and relevant boundary. First-use approval offers once, session, 7 days, 30 days (default), or forever; high-risk operations are per-action only. When MCP returns pending, poll get_status with the approval_id; do not submit the original operation again. The grant manager supports review and revocation. This feature is a single-step POC in v3.5.0; real mixed-DPI dual-monitor testing remains outstanding.

完整验收与待验证边界：[skydive-v3.5-validation.md](skydive-v3.5-validation.md)。

界面收口：授权框顶部区分风险、计时及请求详情，管理页以风险、期限/过期状态和可撤销项目展示范围，并可以展开校验详情。悬浮栏状态区用文字和颜色共同表示阶段。视觉变化不改变批准/拒绝判定、默认期限或执行域。
