# Delegated CLI and Gemini recovery / 委托任务恢复

## Ownership

Dispatch status, logs and cancellation are visible only to the credential/session that created the run. Existing database rows without an owner are deliberately not exposed by MCP. A credential rotation, OAuth revocation or full-access instance restart may invalidate the previous run owner. Local users can inspect the previous full-access instance's state directory directly; do not try to bypass the owner check by reusing an agent ID.

Gemini account IDs are queue labels, not separate credential profiles. The API route uses the shared process GEMINI_API_KEY; the CLI route uses the official CLI's current login and passes the selected model. The complete normalized request must fit the native approval envelope (1024 characters total); additional model-generated edits require another approval.

## Local manual recovery

Close the affected OCU instance and any worker using the files before restoring. Find the prior full-access instance's state directory (the local runtime information identifies its state_dir); its subagent-rollbacks directory contains gsub-<run-id>.json. Treat these snapshots as private: they contain the original file contents encoded as Base64. Do not upload or paste them into chat.

If an original run owner still exists, the MCP rollback operation requires a fresh formal local approval and rechecks the current authorizing credential on each target. If that owner has been revoked or the instance has ended, MCP intentionally cannot perform recovery using the old journal. There is no cross-instance automatic recovery.

For manual recovery, inspect each journal entry locally. Confirm the full path is inside the originally authorized data root (no symlink, junction or hard link). Do not overwrite a file modified since the recorded update. Compare the current SHA-256 to after_sha256; restore only when it matches. For an originally existing file, decode before_b64, verify before_sha256, then restore and verify the hash again. For an originally new file, remove it only after the after_sha256 comparison. If a file already matches before_sha256, leave it untouched. If a path is missing unexpectedly or its current checksum differs from both recorded hashes, stop and resolve the conflict manually. Keep the journal until every entry is independently verified. Do not edit the owner or mark a recovery complete merely to bypass MCP authorization.

## 中文说明

账户 ID 只是串行队列标签，并不是多账号切换。旧实例或已撤销的令牌拥有的任务不会在新身份的 MCP 中解锁。请关闭 OCU，找到旧实例状态目录内的 subagent-rollbacks/gsub-*.json，本机人工核对原授权目录、文件路径、before_sha256 / after_sha256 后再逐项恢复。快照含私密原始内容，不应上传；当前内容与记录不一致时不要覆盖。跨实例自动恢复未实现。
