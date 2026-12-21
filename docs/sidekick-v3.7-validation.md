# 3.7 候选验收记录（伴行模式功能页 + 三项补强，Windows，2026-12-21）

此文记录 `v3.7.0` 候选版本（分支 `feature/v3.7.0-sidekick`，基于 `v3.6.0` / `c24cfd0`）。当前 `pyproject.toml` 版本号仍保持 `3.6.0`，**已完成真实 `default` 桌面验收与全量本地回归门禁（`564 passed, 0 failed`），未升版、未推送、未打标签、未发版，等待用户确认后再进入正式发版。**

QA 产物保留在仓库同级 `ocu-qa/v370/`，不提交到仓库。

- 桌面程序：`Open Computer Use.exe`（`1,198,080` 字节，SHA-256 `199D40DC62CE12650E029EC2C2EEA2C0CD3017CC79A01D3156B91093CB3DB2A3`）
- `default` 桌面验收报告：`ocu-qa/v370/v370-acceptance.json`（`1,728` 字节，SHA-256 `C819A450D1725866B0F4D5472AEF31A12C623C7180F12225F6BE9D501AD3E650`）
- `default` 桌面全量回归 XML：`ocu-qa/v370/v370-full-gate.xml`（`81,903` 字节，SHA-256 `4DB7A2F6E04D8715A992B68D7E2CA9F92531DA1B070E1DAD6E0DD21F50D8F6AD`）
- `default` 桌面门禁日志：`ocu-qa/v370/v370-default-gate.log`（`3,126` 字节，SHA-256 `419115819A2201E2FFF76A0312F36E20F9F09548F2654FCAC7E2878CC7CA82E3`）

## 分提交系列（`v3.6.0..HEAD`）

| 提交 | 内容 |
|---|---|
| `728d67d` | 新增伴行模式独立功能页与全项配置（含 9 语言与顶部状态栏） |
| `627abdb` | 新增伴行模式任务模板库，支持编辑新增并严格走授权确认门 |
| `c0db51c` | 新增定位失败自动放大局部区域重定位自救，仍失败停下明说不盲点 |
| `4a4e243` | 新增本机任务回放时间线与按天数自动清理，确保截图不外发 |
| `1619b3c` | 修复 125% DPI 下物理鼠标定位未切换线程 DPI 上下文导致点击偏移的问题 |

## 逐项验收结论与边界

> 执行环境说明：已通过本机 `cua-driver` 在真实 `default` 交互桌面执行验收脚本与全量回归门禁（`2026-12-21T15:15:37`–`15:19:30`，`ACC_EXIT=0`、`FULL_EXIT=0`）。当前机器仅连接 1 块物理显示器（`1920×1080` 物理像素，`125%` DPI），自动化验收过程无真人手部操作物理键鼠，规划模型连通性测试使用本机 OpenAI 兼容回环服务。**所有未在物理硬件或外部付费接口上执行的范围均如实标注，不伪报通过。**

### 核心验收项

| # | 验收项 | 结论 | 实测证据 / 边界说明 |
|---|---|---|---|
| 1 | 功能页每项改动即时生效且重启保留 | 通过（`default` 桌面 `SidekickProbe.exe`） | `settings_persistence_ok: true`、`legacy_migration_ok: true`（升级旧版配置不丢数据）；字幕位置从顶部切换到底部实时生效（`subtitle_top_y: 22` → `subtitle_bottom_y: 893`），`subtitle_ex_style_hex: "0x80800A8"`、`subtitle_capture_excluded: true`；Guide 颜色实时更新（`guide_custom_color_ok: true`、`guide_capture_excluded: true`） |
| 2 | 总开关关闭后四件套全停 | 通过（`default` 桌面 `SidekickProbe.exe`） | 关闭前 `suite_open_before: true`、`suite_hotkey_registered_before: true`；关闭后 `suite_closed_after: true`、`suite_hotkey_registered_after: false`（悬浮栏、字幕、语音热键、Guide 全部停下） |
| 3 | 模板一键跑通多步任务 | 通过（`default` 桌面真点击 `FixtureApp.exe`） | 连续执行 3 步（`计数 +1` × 2、`保存` × 1），真实终态 `{"count": 2, "saves": 1, "deletes": 0}`；L3 高风险操作仍被拦截（`high_risk_blocked: true`），模板跳过确认指令被拒绝（`template_bypass_rejected: true`） |
| 4 | 定位失败放大重定位成功一例、失败停下明说一例 | 通过（`default` 桌面真点击 + 零盲点校验） | 成功例：故意传入不存在的 `element_ref` 触发 `locate_failed` → `zoom_observe` 放大局部区域生成 `step_004_zoom.jpg` → 重新命中真实 `计数 +1` 按钮并点击，终态 `{"count": 3, "saves": 1, "deletes": 0}`。失败例：再次触发 `locate_failed` 与 `zoom_observe`（`pixels=False` 时 `zoom_jpeg` 不进外发载荷），终止后状态未变（`rescue_fail_zero_blind_clicks: true`） |
| 5 | 回放能看完整任务时间线 | 通过（`default` 桌面 `SidekickProbe.exe`） | `replay_steps_recorded: 4`（含放大重定位步骤）；UI 回放视图加载成功（`replay_view_loaded: true`、`replay_tasks_seen: 1`、`replay_shot_unlocked: true` 证明图片无文件句柄锁）；自动清理通过（`replay_prune_ok: true`）；敏感信息已脱敏（`replay_goal_redacted: true`、`replay_subtitle_redacted: true`）；`outbound_has_pixels_when_disabled: false` |
| 6 | 9 语言功能页文案齐全无缺键 | 通过 | `locales_ok: true`、`locales_count: 9`（与 `test_i18n_and_packaging.py` 全量校验一致：UTF-8 无 BOM、键名集合完全一致、占位符匹配、无空值） |

### 功能模块明细（A / B / C / D）

| 模块 | 覆盖内容 | 实测结论 / 说明 |
|---|---|---|
| A1 总开关与状态栏 | 伴行模式开/关、顶部状态栏可见、关时四件套全停 | `suite_open_before: true` → `suite_closed_after: true`、`suite_hotkey_registered_after: false` |
| A2 规划模型 | 供应商/端点/模型/API Key（DPAPI 加密不回显）、测试连接 | `planner_dpapi_encrypted: true`；`planner_test_connection_ok: true`（`连接成功（HTTP 200，35 ms）`，本机回环 OpenAI 兼容端点实测） |
| A3 语音 | 路线选择、本地模型大小与下载进度、自定义热键、喊停开关、语言模式 | 热键注册/注销已由探针实测；下载进度轮询与多语言喊停已由 `pytest` 单测覆盖 |
| A4 字幕 | 开关、字号、透明度、顶部/底部位置、常显/自动淡出、流式开关、实时预览 | `subtitle_top_y: 22`、`subtitle_bottom_y: 893`、`subtitle_capture_excluded: true`、`subtitle_ex_style_hex: "0x80800A8"` |
| A5 Guide 标注 | 开关、自定义颜色、低风险自动/确认模式 | `guide_custom_color_ok: true`、`guide_capture_excluded: true` |
| A6 多步与安全 | 最大步数、人工抢占暂停开关、高风险确认方式（`dialog` / `subtitle_bar`，不可关闭） | `confirm_cannot_disable_ok: true`；`inline_confirm` 拒绝 `"30d"`（`rejected_30d: true`）、接受 `"deny"`（`accepted_deny: true`、`result: "deny"`）；L3 删除按钮保持 `deletes: 0` |
| A7 记录 | 任务回放开关、保留天数、打开日志目录按钮 | `replay_prune_ok: true` |
| B 任务模板库 | 预置模板、编辑/新增、防绕过确认校验、一键执行 | `template_bypass_rejected: true`，真实 3 步多步模板终态 `{"count": 2, "saves": 1, "deletes": 0}` |
| C 定位失败自救 | 缺失/未找到时自动 `zoom_observe` 放大重定位一次，二轮失败停下不盲点 | 成功例 `count: 2 → 3`（`step_004_zoom.jpg`），失败例 `rescue_fail_zero_blind_clicks: true` |
| D 本机任务回放 | 仅存本机、无外发截图、敏感脱敏、按天数自动清理、WPF 时间线浏览 | `replay_steps_recorded: 4`、`replay_goal_redacted: true`、`replay_subtitle_redacted: true`、`outbound_has_pixels_when_disabled: false`、`replay_view_loaded: true`、`replay_shot_unlocked: true` |

## 验收期间发现并修复的真问题

- **125% DPI 下物理鼠标定位偏移（提交 `1619b3c`）**：首次在 `default` 桌面跑 `run_v370_acceptance.py` 时，虽然 `click_element` 返回 `observed`，`FixtureApp.exe` 却始终停在 `{"count": 0, "saves": 0, "deletes": 0}`。排查发现 `desktop.py` 的 `SetPhysicalCursorPos` 和 `foreground_guard.py` 的 `GetPhysicalCursorPos`（`pointer_at` 与 `ForegroundGuard.__init__`）在非 PerMonitorV2 线程上未切换线程 DPI 上下文，导致 `(529, 262)` 被虚拟化放大 1.25 倍落到 `(661, 328)`，同时 `pointer_at` 反向折算误报命中。新增 `physical_dpi_context()` 上下文管理器并在退出及异常时恢复原上下文后，真实点击一次全过，且补齐了 3 项单元测试。

## 回归测试与门禁结果

- **完整本机回归门禁（真实 `default` 桌面）**
  - 命令：`uv run --frozen --extra ocr --extra browser --extra capture --extra voice --with pytest --with pyyaml python -m pytest tests -q --tb=short --junitxml="C:\Users\27831\Documents\Google-Agent-Harness\ocu-qa\v370\v370-full-gate.xml"`
  - 结果：**`564 passed, 1 skipped, 1 warning, 405 subtests passed in 211.12s (0:03:31)`（`FULL_EXIT=0`）**。
  - 跳过项：`tests.test_macos_backend :: test_macos_live_vision_ocr_and_permissions_non_crashing`（`Real Apple Vision / TCC checks require macOS`）。
  - 告警项：`tests/test_foreground_guard.py:13` 的 `PytestCollectionWarning`（辅助桩类 `TestGuard` 含 `__init__`）。

## 仍需人工确认的物理边界（未代为伪造）

1. **物理双屏 / 混合 DPI**：当前仅 1 块显示器（`1920×1080 @ 125%`），多屏/负坐标副屏仅由几何逻辑覆盖。
2. **真人手部物理键鼠抢占**：自动化脚本未由真人手按物理键鼠复核暂停与恢复交互。
3. **外部云端规划模型 API 实连**：`planner_test_connection_ok` 基于本机 OpenAI 兼容回环服务实测，真实第三方云端 API 需由用户填入自己的 API Key 后确认。
4. **升版与发布门禁**：当前尚未修改版本号、尚未推送、未打标签、未发布 GitHub Release / PyPI / MCP Registry，等待用户确认验收结论。
