# 控制台长期预授权 / Console preauthorizations

3.9.0 introduces a user-created preauthorization card on **Settings → Authorization and Tokens → 长期授权**. It is disabled by default and does not turn on full access or remote access. The console is the place to make a permission decision before a task, without a second pop-up for an already authorized operation.

## How to use / 如何使用

1. Select the safe or full-access authorization store and explicitly enable scoped approvals if it is off. This changes only the selected store, not the live service mode or the remote-access master switch.
2. Choose the authenticated source role (Sidekick, local stdio, a named MCP client or an explicitly selected full-access route), action scopes, maximum risk level, and a duration (7 days, 30 days or permanent). Source roles cover the authenticated agents using that role, not a guarantee of a specific model identity. Unknown/unidentified clients do not receive preauthorization. Local stdio preauthorizations apply only to the direct connection using `--stdio --no-bridge`; the default shared hub (`--stdio`) continues to use normal approval. 本地 stdio 预授权仅适用于使用 `--stdio --no-bridge` 的独立直连；默认共享中心（`--stdio`）仍使用原审批流程。
3. For high risk (L3), review the warnings shown directly in the console, tick the separate risk acknowledgment, and save. No extra modal confirmation is needed when explicitly saving a preauthorization in the console. The rule is stored encrypted with Windows DPAPI in the selected local state's preauthorization store. Existing grants and independent approval controls remain separate.
4. Review expiry or revoke a rule. The actual operation must still pass the original target, scope, app identity, task, full-access/remote gating, stop and delivery checks. A matching rule avoids the pop-up; an unmatched action requests the usual approval. A previously explicit hard-denial scope or unavailable tool remains denied rather than granting a bypass.
5. Disabling scoped approvals or clearing grants invalidates preauthorization receipts. Expiry, revocation and changes are rechecked before delivery. A known stop/revocation does not erase an already-dispatched action; verify unknown results before retrying.

## Risk / 风险

High-risk permission is an explicit user choice, never the default. A broad Shell preauthorization can allow multiple shell commands in the selected eligible source's already activated full-access session. Shell runs outside an OS sandbox: it can access same-user data and network, may inherit administrator privileges, and `data_roots` only restricts filesystem tools. File deletion may be irreversible; sensitive and external operations may disclose or change data. The user's existing system/account controls and hard policy restrictions still apply. OCU does not auto-elevate, silently enable the remote master switch, change full-access mode, or bypass a blocked tool. Windows DPAPI protects storage at rest; an unrestricted same-user process with OS access is outside the application's sandbox guarantee. A true OS-level isolation boundary is separate.

未授权的动作仍按正常流程弹窗；只有与控制台已明确保存的来源、操作和风险相匹配且未过期的规则才会跳过重复确认。高危长期授权并不等于全部功能开放，也不自动启动完全访问、远程访问或管理员权限。

macOS Beta's native per-command L3 approval remains unimplemented; this Windows console preauthorization feature is not a macOS Shell capability claim.

## Acceptance

- No rule → existing approval prompt (or hard policy rejection); ordinary and high-risk matched examples → no additional prompt.
- Selected store/source/action/risk/expiry match, unknown sources fail closed, safe/full stores and remote boundaries isolated.
- Inline high-risk acknowledgment and explicit save, local DPAPI readback and restart persistence, stale/corrupt data safely rejected.
- Revoke/disable/clear/expiry invalidates an uncommitted receipt; dispatch, task ownership, protected data roots, batch high-risk restrictions, emergency stop and target identity still enforced.
- Tests use synthetic calls and isolated temporary state; no actual shell command, remote transfer, account, or user-file modification is required to demonstrate policy.