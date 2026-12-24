# Explicit credential recovery proposal (not implemented)

The current recovery veto remains fail-closed. Keep explicit remote OFF and per-scope revoke available even if credentials cannot be displayed. A repair must not be inferred from Refresh, Rotate, startup, credential export, or a missing file. Complete deletion may be indistinguishable from genuine first install in the current schema.

## Proposed transaction

1. Separate local-console recovery action, no automatic retry, no remote MCP or arbitrary Agent tool. Explain that all existing local HTTP/public tunnel client authorizations and pending remote requests will be invalidated, remote access forced OFF, and all agents need manual reconnection. Require explicit confirmation; declining performs no writes.
2. Define a versioned recovery intent and receipt shared by Python and C#, guarded by the existing cross-process lock and generation CAS. Before touching credentials durably publish recovery intent/veto, OFF, new unpredictable generation, reject both old token scopes at every validation/commit gate, invalidate caches and pending old-generation requests. Quiesce and verify all supported writers and running servers; old unsupported writers must block recovery. No acceptance of cached old credentials.
3. Revoke both old scopes, writing null secrets plus explicit both-scope revoked history. Use crash-safe staged files, atomic replace, durable flush and a common transaction identity verified on restart. Never put tokens in the intent or log, never copy plaintext elsewhere. On interruption, keep veto/OFF and permit only inspection, explicit close or revoke. Recovery is idempotent continuation of the same explicit intent, not a hidden reissue. A full deletion/rollback remains outside the current trust model; address with durable independent generation/tombstone if supported.
4. Verify both scopes inactive, exact transaction and generation, remote OFF, persisted DPAPI/Keychain readback and authorization rejection of previous tokens across a fresh process. Only then complete recovery with both scopes explicitly revoked, preserving the revoked history and the veto until supported runtime verification proves the old scopes unavailable. A separately reviewed commit may clear the repair marker only after these conditions; never clear veto on incomplete or failed repair.
5. No fresh tokens minted by recovery. After successful repair, explicit separate scoped Rotate produces new credentials only on fresh operator consent; no auto-enable remote access, no automatic sync into agent config, no restart auto-issue.

## Test/acceptance checklist

- Clean first issue is distinguished from partial, malformed, malformed UTF-8, wrong schema/history/mask, invalid DPAPI/Keychain, permission denied, corrupted/old-version marker and both missing after prior recovery.
- Capture exact failure at each durable-step boundary, restart every intermediate state; no old token passes local/public auth, no new token exists, remote OFF/commit-generation barriers survive; stale UI confirmations and old writers cannot overwrite the intent.
- Simultaneous recover/rotate/revoke/enable/disable from separate processes, lock timeout, disk full, denied writes, replace failure, storage failure, response loss/timeout, stale receipt, mismatched generation; no mutation replay on uncertain response, no optimistic success.
- Both states retain explicit close/revoke, block export and rotation until verified recovery; local manual approval only, cancel untouched; no more scope than selected, no recovery-triggered agent sync. Verify locale coverage, keyboard focus, UI freshness and user feedback.
- Separate Windows DPAPI and macOS Keychain isolated test fixtures, backend and WPF cross-version schema tests, service process restart/old-token rejection tests, supported upgrade/rollback behavior. No real credentials needed.

This proposal is a design gate, not an implemented recovery or authorization change. Keep current repair-required/unknown state, explicit close and individual confirmed revoke until an independent review approves the transaction and full tests.
