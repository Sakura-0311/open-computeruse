# 多接口（Multi-Interface）升级说明

本文件记录 v4.6.0 多接口改动相对旧单实例行为的**升级影响**，供升级后排障与验收对照。仅覆盖多接口范围，不涉及伴行/Sidekick。

## 1. 连接验证缓存升级后失效一次（预期）

`LocalAgentConnector.TestConnection.cs` 的 `ComputeConfigFingerprintForTransport` 现在把实例 `KindSlug` 纳入配置指纹原材料（见 `raw += "\n" + (env.KindSlug ?? "") + "\n" + (env.Profile ?? "") + ...`）。

- 影响：升级后首次打开控制台，已有实例的 `ConfigFingerprint` 与旧缓存不一致，**已保存的“连接已验证”状态会失效一次**，需要重新触发一次连接探测。
- 这是一次性迁移成本，不是回归；重新验证后即稳定。
- 实例身份指纹（`Profile.Fingerprint`，64 位 hex）公式**未改动**，批准矩阵、别名、矩阵边均不受影响。

## 2. Safe Mode 下 HTTP 派生凭据全面拒绝（有意行为变更）

`TryGetInstanceHttpToken` 仅在父 token 带 `gcu-fal.` 前缀（Full Access Local HTTP）时才派生 `in1` 实例凭据；否则返回 `SafeModeIn1HttpError`。

- 影响：**单实例默认 Codex/Cursor 等**在 Safe Mode 下写 HTTP 同样被拒绝（旧版可能放行）。这是有意收紧：Safe Mode 写出的派生 HTTP 凭据后端必然 401，拒绝可避免写出无效配置。
- 前端 9 语种提示已去掉“多实例”限定措辞，单实例用户也能看到正确指引：改用 Stdio，或开启 Full Access Local HTTP。
- Stdio 传输不受影响。

## 3. Antigravity stdio 旧节点徽章自愈

`server.py` 对 AG stdio 的 `_interop_identity` 现返回 `instance-stdio:antigravity:<fp>`，`interop.py` 序列化脱敏为 `antigravity`。

- 影响：升级前已写入协调库的 AG stdio 旧节点，其徽章/类型在**下一次心跳**后自动刷新为新口径；无需手工迁移。
- 长期离线、不再心跳的旧节点保持旧徽章直至被 stale 清理，属预期残留。
- 指纹公式（`cred_mat`）两路（stdio/HTTP）均未改动，矩阵边与批准不丢。

## 4. 局部清空关系按钮需先有选择

`CollaborationView.MultiInterface.cs` 的 `MatrixClearSubsetButton` 现在在未选择类型筛选、也未选定主/对两个实例时**禁用**（提示 `mi.clear_subset_need_selection`），避免空选择 silently 退化为全局清空。

## 5. 移除实例记录会清理其私有 secret 文件

`RemoveInstanceRecord` 现在在删除登记记录的同时，best-effort 删除该实例的 OCU 私有 secret 文件（仅 `claude-code`，受硬链接/reparse/属性守卫保护）。**用户数据目录与用户文件永不触碰**。孤儿 secret（记录已不在但文件残留）也会一并清理。

## 6. Dsh 强制单默认实例

`SingleDefaultOnly` 类型（Dsh）现在只产出默认根候选，不再生成重复默认 Id 的第二个描述符；非默认候选与 unbound 候选被跳过。

## 7. Claude 默认实例不覆写 CLAUDE_CONFIG_DIR

`ClaudeCliEnvironment` 对默认实例返回 null（对齐方案 §6.1：默认实例使用真实默认 home），仅非默认实例重定向 `CLAUDE_CONFIG_DIR`。

## 8. Shell 实例资产黑名单加固（只增检测）

`full_access_shell.py` 新增对以下绕过的归一化检测：嵌套 `powershell -EncodedCommand/-enc` 解码、`-join`（二元/一元）、`[string]::Concat/::Join`、`-f` 格式化、8.3 短名（`OPENCO~1`/`AGENT-~1`）。

- 已知保守取舍（沿用第一轮）：命令文本中**字面**出现 `agent-secrets` 等字样（如 git 分支名、grep 文档、echo）仍会被拦；非 OCU 目录下 `agent-se*` 这类前缀≥7 的通配仍会被拦。这是静态文本黑名单的固有保守性。
- 固有限制（无法静态根除）：任意代码求值（如 `Invoke-Expression` 执行下载脚本、.NET 反射构造路径）不在静态归一化覆盖范围内，由运行期 Job/令牌门与路径级边界兜底。

## 9. Continue/Cline/Roo Code 特征文件补全

注册表为这三类补充了通用特征（Continue: `config.json`/`config.yaml`/`.continuerc.json`；Cline/Roo Code: `settings` 目录），避免未写入 OCU 专属文件的合法目录被手动登记误拒。