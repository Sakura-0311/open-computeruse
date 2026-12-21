# 3.6 候选验收记录（Skydive 第二阶段，Windows，2026-12-21）

此文记录 `feature/v3.6.0-skydive-phase2` 本地候选分支（基于 `v3.5.0` / `7e91e1b`），**未改版本号、未推送、未打标签、未发版**。待用户审阅确认后再做发版提交与发布。

QA 产物保留在仓库同级 `ocu-qa/v360/`，不提交到仓库。

- 候选桌面程序：`Open Computer Use.exe`（`1,060,352` 字节，SHA-256 `0B0EE1DE12144080F976FC5526B78628CF3FA1A72696B2622B668F95638C05D3`）
- 回归报告：`ocu-qa/v360/full-regression.xml`（SHA-256 `17801B52B2775AEDF308FB541B6BBBAAE7CA7D9ED931C128624C214AD9943B01`）
- 验收数据：`ocu-qa/v360/v360-acceptance.json`（SHA-256 `11778C200EC8DB7E7FE85B4A53EAC2255B0B9BF0BC4CF06799F3299DFD947CA9`）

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

## 逐项验收结论与边界

> 环境说明：本机代理 shell 运行在隔离桌面（`thread_desktop: exebox-...`，`input_desktop: default`），且当前仅连接 1 块物理显示器。**所有需要 `default` 桌面输入队列 / `CopyFromScreen` 显示 DC / 物理混合双屏的项目均如实标注范围，不伪报通过。**

| # | 验收项 | 结论 | 实测证据 / 待补范围 |
|---|---|---|---|
| 1 | 语音一句话完成多步任务 | 核心链路已通；`default` 桌面真机点击待补 | 离线 SAPI 中文 WAV → `faster-whisper tiny` → 多步状态机/回环规划/证据记录通过；`exebox-*` 下无前景窗口点击队列，待用户在 `default` 桌面补跑 |
| 2 | 喊停立即停且字幕变「已停下」 | 通过 | 实测 `停止操作` 离线识别命中 `is_stop_phrase == True`（`9e34ab5`）；`TextSteps` Stop 屏障 `p50/p95 = 0.1/0.1 ms` 且旧 snapshot 立即返回 `stopped`；WPF `SubtitleOverlay.ShowStopped()` 显示 `已停下` |
| 3 | 中途提问字幕答对且任务不中断，纯问答零动作 | 通过 | `op="peek"` 不取前台输入锁、不打断活跃 `Step`；纯问答返回 `OCU-v360-Fixture` 标题与计数且零动作；敏感密码控件已从 `peek` 过滤 |
| 4 | 长回答字幕结论 + 悬浮栏详情、流式无卡顿 | 通过 | `LiveProbe.exe` 实测 18 分片流式更新，字幕仅保留两句核心结论并追加 `（详情在悬浮栏）`，完整三句内容写入详情回调；回环 SSE 首包 `p50 = 6.2 ms` |
| 5 | 人工抢占暂停 | 单测与逻辑通过；`default` 桌面真机输入待补 | `Takeover` 仅对非注入按键/点击/滚轮置位 `interrupted`；`TextBar` 收到 `paused` 显示 `你接管了，我停下` 并保留任务待用户点「继续任务」 |
| 6 | 高风险单独确认且字幕与确认框一致 | 通过 | `approval.py` 将确认框实际 `action`/`target`/`risk` 同步至 `Step.dialog(..., info)` 并在 `status` 中透出 `approval_prompt`；字幕生成中立文本（例：`第 2/3 步：高风险操作「删除文件」目标「草稿报告」，等你确认`），无诱导批准词，路径/令牌已过滤 |
| 7 | Guide 标注准确、联动、不进截图 | 样式/排除/移动失效通过；像素抓图待 `default` 桌面补跑 | `GuideOverlay` 实测 `IsCaptureExcluded == True`（`WDA_EXCLUDEFROMCAPTURE == 0x11`），扩展样式 `0x80800A8`，`MoveWindow` 后 `IsTargetMoved` 由 `False -> True`；`exebox-*` 无显示 DC，`CopyFromScreen` 诚实记为 `skipped_sandbox_exebox` |
| 8 | 字幕不挡点击、双屏在任务屏 | 样式/坐标矩阵通过；真实鼠标穿透与物理双屏待补 | `SubtitleOverlay` 实测居中顶置 `[704, 22, 1215, 123]`、扩展样式 `0x80800A8`（含 `WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`）与 `WDA_EXCLUDEFROMCAPTURE == 0x11`；100%/125%/150% 混合 DPI 及负坐标副屏（`[-1920, -340, 0, 740]`）C# 几何单测通过。物理双屏与真实点击穿透需在 `default` 桌面实测 |
| 9 | 本地识别断网可用 | 通过 | `tiny`（int8 CPU）模型预先下载至隔离目录后，强制 `HF_HUB_OFFLINE=1` 且阻断 `socket.create_connection`，N=10 次推理全部离线成功。注：默认 HF Xet 在本机网络卡住 0 字节，使用 `HF_HUB_DISABLE_XET=1` + `hf-mirror.com` 完成下载（85.9s） |
| 10 | 分段时延 p50/p95 | 已采集 | 见下表（全部为实测值，无硬编码占位） |
| E1 | 一键安装窗口闪退 + `install.log` + 查看日志按钮 | 通过 | `install.ps1` 增加 `-NoPause`、全流程日志与失败停住提示（UTF-8 BOM）；模拟 `uv` 失败退出码非零且写入 `.state/install.log`；控制台新增 `InstallLogButton` |
| E2 | MITNC-1.0 协议与 metadata | 通过 | `LICENSE` 采用 `the-shop/mitnc` 官方全文（版权改为 `Copyright (c) 2026 Sakura-0311`，保留上游 MIT 归属说明）；`uv build` wheel 元数据实测 `License-Expression: LicenseRef-MITNC-1.0`、`License-File: LICENSE` |
| E3 | Qoder 国内版去实验性 | 通过 | 检查本机 `E:\Qoder CN\resources\app.asar` 确认用户配置从 `.qoder-cn/settings.json` 加载顶层 `mcpServers`；隔离副本实测合并开启/关闭保留 `enabledPlugins` 与 `providers` 且移除实验性标注（关闭后按既有 JSON 编辑器语义保留空 `mcpServers: {}`） |

## 分段时延统计（本机实测，N=10）

| 阶段 | p50 (ms) | p95 (ms) | 说明 |
|---|---:|---:|---|
| `stt_ms`（本地 Whisper `tiny` int8 CPU，断网） | 540.8 | 1339.4 | 含首轮冷热混合样本（首轮 1959.2 ms，热态约 484–582 ms） |
| `guide_ms`（`GuideOverlay.ShowGuide` + Render） | 2.0 | 64.3 | 首轮 113.3 ms，后续 0.6–4.5 ms |
| `plan_ms`（回环 OpenAI 兼容规划服务） | 6.4 | 27.9 | 不含外部云端模型网络往返 |
| `sse_first_chunk_ms`（回环 SSE 首字） | 6.2 | 21.3 | 11 分片流式响应 |
| `sse_total_ms`（回环 SSE 完整流） | 115.2 | 128.6 | 模拟 10ms/分片 |
| `feedback_evidence_ms`（后观察证据比对） | 0.1 | 0.1 | 纯内存差异汇总，不含截图抓取 |
| `stop_ack_ms`（`TextSteps` Stop 屏障） | 0.1 | 0.1 | 非忙碌态立即失效并清理 |

> 完整 `observe_ms` / `execute_ms` / `CopyFromScreen` 抓图需在 `default` 交互桌面上补采；v3.5.0 同机参考基线为观察 1489 ms / 执行 515 ms / 复核 832 ms。

## 完整本地回归测试（发版门禁）

命令：
```powershell
$env:PYTHONPATH = "src;tests;."
uv run --frozen --extra ocr --extra browser --extra capture --extra voice --with pytest --with pyyaml python -m pytest tests -q --tb=short
```

结果（`exebox-*` 沙盒桌面下）：
- **544 passed, 330 subtests passed, 1 skipped (macOS), 3 failed**（耗时 219.65s）。
- 唯一 3 项失败均为既有 `tests/test_v15_phase24_policy.py::PromptFreeStartTests`，报错 `ActionRejected: The Windows input desktop is unavailable.`（`desktop_unavailable`），已核实原因仅为当前代理 shell 运行在 `exebox-*` 非 `default` 桌面。
- 所有新增及受影响的 v3.6.0 单测全部通过（`test_subtitle_and_filter.py` 12 passed / 20 subtests、`test_multistep_and_qa.py`、`test_guide_overlay.py`、`test_voice_stt.py`、`test_install_script.py`、`test_i18n_and_packaging.py`、`test_local_agent_connector.py`、`test_lazy_imports.py`、`test_text_step.py`）。

## 发版前用户本机复核命令（`default` 桌面）

在普通 Windows PowerShell 窗口（`default` 桌面）执行以下两行即可补齐最终 `default` 桌面门禁与抓图/点击穿透实测：

```powershell
cd "C:\Users\27831\Documents\Google-Agent-Harness\open-computeruse"
$env:PYTHONPATH = "src;tests;."; uv run --frozen --extra ocr --extra browser --extra capture --extra voice --with pytest --with pyyaml python -m pytest tests/test_v15_phase24_policy.py -q
$env:HF_HUB_OFFLINE = "1"; .\.venv\Scripts\python.exe "C:\Users\27831\Documents\Google-Agent-Harness\ocu-qa\v360\run_v360_acceptance.py"
```
