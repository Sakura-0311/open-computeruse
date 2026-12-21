# 3.6 候选验收记录（Skydive 第二阶段，Windows，2026-12-21）

此文记录 `feature/v3.6.0-skydive-phase2` 本地候选分支（基于 `v3.5.0` / `7e91e1b`），**未改版本号、未推送、未打标签、未发版**。待用户审阅确认后再做发版提交与发布。

QA 产物保留在仓库同级 `ocu-qa/v360/`，不提交到仓库。

- 候选桌面程序：`Open Computer Use.exe`（`1,063,424` 字节，SHA-256 `F111358AFD90416283F50B58C80337B8D9600F582D2767AFEC31ACB5081D7868`）
- 全量回归报告（`exebox-*`，早于 `a531e47` / `efcfc14`）：`ocu-qa/v360/full-regression.xml`（`81,756` 字节，SHA-256 `17801B52B2775AEDF308FB541B6BBBAAE7CA7D9ED931C128624C214AD9943B01`）
- `default` 桌面验收数据：`ocu-qa/v360/v360-acceptance.json`（`3,569` 字节，SHA-256 `D19E1735E8E95BB2155140319B1C381648BCED962D71B438E2A6BE938495DE7B`）
- `default` 桌面门禁日志：`ocu-qa/v360/default-desktop-gate.log`（`33,148` 字节，SHA-256 `38EDFD18B8AEA68E09B27970AAE1969EAE888D907DB9CBE91C8E828279FBCFBA`）

## 分提交系列

| 提交 | 内容 |
|---|---|
| `4620921` | 新增屏幕顶部字幕层、敏感信息过滤与流式回答展示（C） |
| `9330f96` | 将悬浮栏扩展到多步任务闭环，支持纯问答、中途插问与证据化完成判定（B） |
| `d111aee` | 新增 Guide 视觉标注层，支持框选箭头预览、字幕联动与过期自动失效（D） |
| `8bd890c` | 悬浮栏新增语音输入，支持本地离线 Whisper 与云端识别、波形反馈和语音喊停（A） |
| `c9edfbf` | 修复一键安装窗口失败闪退，写入 `install.log` 并在控制台提供查看日志按钮（E1） |
| `a0169dd` | 将项目协议切换为 `MITNC-1.0`，保留上游 MIT 归属说明（E2） |
| `8d8e8c5` | 确认 Qoder 国内版配置加载路径为 `settings.json` 并移除实验性标注（E3） |
| `9e34ab5` | 补充常见中文停止口令匹配，提升本地离线语音喊停命中率（实测补丁） |
| `c461be4` | 记录 3.6.0 初始真机验收结果与分段时延数据 |
| `a531e47` | 补齐多语言停止口令归一化匹配，并让语音识别语言跟随界面语言（覆盖 10 种语言） |
| `efcfc14` | 修复 125% DPI 下 UIA 点选命中未切换物理坐标上下文的问题（`default` 桌面验收发现的真问题） |

## 逐项验收结论与边界

> 执行环境说明：已通过本机 `cua-driver` 在真实 `default` 交互桌面执行门禁测试与真机验收脚本（`POLICY_EXIT=0`、`ACC_EXIT=0`）。当前机器仅连接 1 块物理显示器（`\\.\DISPLAY1`，1920×1080 物理像素，120 DPI / 125%），且自动化验收过程无真人手部操作物理键鼠。**所有仅能靠单测/几何矩阵或代码级校验覆盖的范围均如实标注，不伪报通过。**

| # | 验收项 | 结论 | 实测证据 / 边界说明 |
|---|---|---|---|
| 1 | 语音一句话完成多步任务 | 通过（`default` 桌面真点击） | 离线 SAPI 中文 WAV → `faster-whisper tiny` → `FixtureApp.exe` 真实完成 3 步点击（`计数 +1` × 2、`保存` × 1），终态 `{"count": 2, "saves": 1, "deletes": 0}` |
| 2 | 喊停立即停且字幕变「已停下」 | 通过 | 实测 `停止操作` 离线识别命中 `is_stop_phrase == True`；10 种语言停止口令归一化匹配与近似词防误触发单测全过（`a531e47`）；`TextSteps` Stop 屏障 `p50/p95 = 1.1/3.0 ms` 且旧 snapshot 立即返回 `stopped`；WPF `SubtitleOverlay.ShowStopped()` 显示 `已停下`（`151.7 ms`） |
| 3 | 中途提问字幕答对且任务不中断，纯问答零动作 | 通过 | `op="peek"` 不取前台输入锁、不打断活跃任务；纯问答返回 `当前窗口标题是「OCU-v360-Fixture」，计数:0 保存:0 删除:0` 且零动作；第 1 步后插问准确返回 `计数:1 保存:0 删除:0` 并继续完成第 2/3 步 |
| 4 | 长回答字幕结论 + 悬浮栏详情、流式无卡顿 | 通过 | `LiveProbe.exe` 实测 18 分片流式更新，字幕仅保留两句核心结论并追加 `（详情在悬浮栏）`，完整三句内容写入详情回调；回环 SSE 11 分片首字 `p50 = 6.2 ms` |
| 5 | 人工抢占暂停 | 钩子健康 + 路径通过；物理手部输入未测 | `default` 桌面下 `ForegroundGuard` 真实挂载健康（`foreground_guard_healthy: true`）；注入事件被忽略（`takeover_injected_ignored: true`），非注入事件触发中断（`takeover_non_injected_triggers: true`）；**未在自动化中由真人手按物理键鼠** |
| 6 | 高风险单独确认且字幕与确认框一致 | 通过 | L3 `删除文件` 在已授 L1+L2 范围下仍被拦截（`deletes: 0`、`high_risk_reusable: false`、`high_risk_blocked: true`）；实时字幕 `第 1/1 步：高风险操作「点击 UI 控件（点击和滚动）」目标「[已隐藏路径]」，等你确认`，无诱导批准词且自动隐藏完整路径；独立模板测试 `第 2/3 步：高风险操作「删除文件」目标「草稿报告」，等你确认` |
| 7 | Guide 标注准确、联动、不进截图 | 通过（`default` 桌面真抓图） | `GuideOverlay` 实测 `capture_screen_status: "ok"`、`guide_capture_excluded: true`（`WDA_EXCLUDEFROMCAPTURE == 0x11`）、真实 `CopyFromScreen` 下 **`guide_leaked_pixels: 0`**；扩展样式 `0x80800A8`；`MoveWindow` 后 `guide_moved_before: false -> guide_moved_after: true` |
| 8 | 字幕不挡点击、双屏在任务屏 | 真点击穿透通过；物理双屏待人工确认 | `default` 桌面实测 `SubtitleOverlay` 居中顶置 `[704, 22, 1215, 123]`、扩展样式 `0x80800A8`（含 `WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`）、`WDA_EXCLUDEFROMCAPTURE == 0x11`；**真实鼠标点击 `[781, 90]`（位于字幕覆盖区域内）穿透至底层按钮，`subtitle_click_through_count: 1`**。100%/125%/150% 混合 DPI 及负坐标副屏（`[-1920, -340, 0, 740]`）由 C# 几何单测覆盖，物理双屏未接测 |
| 9 | 本地识别断网可用 | 通过 | `tiny`（int8 CPU）模型缓存后强制 `HF_HUB_OFFLINE=1` 且阻断 `socket.create_connection`，N=10 次推理全部离线成功。识别语言已改为跟随 `I18n.CurrentLocale`（不再硬编码中文） |
| 10 | 分段时延 p50/p95 | 已采集（`default` 桌面实测） | 见下表（全部为实测值，无硬编码占位） |
| E1 | 一键安装窗口闪退 + `install.log` + 查看日志按钮 | 通过 | `install.ps1` 增加 `-NoPause`、全流程日志与失败停住提示（UTF-8 BOM）；模拟 `uv` 失败退出码非零且写入 `.state/install.log`；控制台新增 `InstallLogButton` |
| E2 | MITNC-1.0 协议与 metadata | 通过 | `LICENSE` 采用 `the-shop/mitnc` 官方全文（版权改为 `Copyright (c) 2026 Sakura-0311`，保留上游 MIT 归属说明）；`uv build` wheel 元数据实测 `License-Expression: LicenseRef-MITNC-1.0`、`License-File: LICENSE` |
| E3 | Qoder 国内版去实验性 | 通过 | 检查本机 `E:\Qoder CN\resources\app.asar` 确认用户配置从 `.qoder-cn/settings.json` 加载顶层 `mcpServers`；隔离副本实测保留 `enabledPlugins` 与 `providers` 且已移除实验性标注（`qoder_cn.ok: true`） |

## 分段时延统计（`default` 桌面实测，N=10）

| 阶段 | p50 (ms) | p95 (ms) | 说明 |
|---|---:|---:|---|
| `stt_ms`（本地 Whisper `tiny` int8 CPU，断网） | 742.5 | 1735.4 | 含首轮冷样本 `2526.5 ms`，热态约 `602.7–768.4 ms` |
| `guide_ms`（`GuideOverlay.ShowGuide` + Render） | 2.2 | 29.8 | 首轮 `43.46 ms`，后续 `0.47–13.02 ms` |
| `observe_ms`（`TextSteps` 前观察） | 835.0 | 1350.8 | `default` 桌面真实 `FixtureApp.exe` |
| `plan_ms`（回环 OpenAI 兼容规划服务） | 22.4 | 28.1 | 不含外部云端模型网络往返 |
| `execute_ms`（真实点击执行） | 619.0 | 701.0 | `default` 桌面真实 `FixtureApp.exe` |
| `feedback_ms`（真实后观察复核） | 898.5 | 1055.0 | `default` 桌面真实 UIA 后观察 |
| `stop_ack_ms`（`TextSteps` Stop 屏障） | 1.1 | 3.0 | 立即失效并清理旧 snapshot |
| `subtitle_stop_ack_ms`（字幕切换「已停下」） | 151.7 | — | 单次 live 探针实测 |
| `sse_first_chunk_ms`（回环 SSE 首字，前轮） | 6.2 | 21.3 | 11 分片流式响应 |
| `sse_total_ms`（回环 SSE 完整流，前轮） | 115.2 | 128.6 | 模拟 10ms/分片 |

> 参考对比：v3.5.0 同机基线为观察 `1489 ms` / 执行 `515 ms` / 复核 `832 ms`；本轮 `default` 桌面实测观察 `835 ms` / 执行 `619 ms` / 复核 `898.5 ms`，量级一致。

## 回归测试与门禁结果

1. **`default` 桌面 `PromptFreeStartTests` 门禁（`tests/test_v15_phase24_policy.py`）**
   - 命令：`uv run --frozen --extra ocr --extra browser --extra capture --extra voice --with pytest --with pyyaml python -m pytest tests/test_v15_phase24_policy.py -q --tb=short`
   - 结果：**`6 passed in 0.92s`（`POLICY_EXIT=0`）**。此前在 `exebox-*` 下失败的 3 项已全部在真实 `default` 桌面通过。
2. **`efcfc14`（`windows.py` 125% DPI 修复）后定向回归**
   - 命令：`pytest tests/test_ui_tree.py tests/test_foreground_guard.py tests/test_text_step.py tests/test_subtitle_and_filter.py tests/test_multistep_and_qa.py tests/test_guide_overlay.py tests/test_voice_stt.py -q --tb=short`
   - 结果：**`32 passed, 121 subtests passed in 3.12s`**（1 条既有 `PytestCollectionWarning: TestGuard`）。
3. **此前全量回归（`exebox-*`，早于 `a531e47` / `efcfc14`）**
   - 结果：`544 passed, 330 subtests passed, 1 skipped (macOS), 3 failed`（耗时 219.65s），唯一 3 项失败即上述 `PromptFreeStartTests` 的 `desktop_unavailable`。

> 备注：`default-desktop-gate.log` 中 `run_v360_acceptance.py` 尾部有 `TextSteps.watch()` 的 `LeaseExpired` 未捕获警告，原因是验收脚本的 `LocalControls.run` 桩未像真实 `ControlService.run` 那样将 `LeaseExpired` 转译为 `ExecutionError`，不影响生产路径与断言结果（`ACC_EXIT=0`）。

## 仍需人工确认的物理边界（未代为伪造）

1. **物理双屏 / 混合 DPI**：当前仅 1 块显示器，待接副屏确认字幕和 Guide 标注落在任务屏。
2. **真人物理键鼠抢占**：已验证 `ForegroundGuard` 钩子健康及非注入事件触发逻辑，待真人手点鼠标/按键复核一次暂停与「继续任务」恢复体验。
