# Antigravity correction integration, second candidate (unreleased)

Base `3e05ab955b0613f47beb8b33478c784496abea89` (stable first isolated integration remains unchanged). This candidate still uses source version 3.9.0 until independent version freeze. Do not install, deploy, push, tag, or publish. Final combined review, remaining file/delegation guard, full test gate, and user release decision are still outstanding.

## Second-batch provenance

| Reviewed original | Replayed |
|---|---|
| 94dead105507fa4c718cbda896f7ea8019080770 | 7c09c21 |
| 790d98987d6679e5c378ea85fe5190ab65886d3c | 76f489d |
| 76fe3b1d36fb25136593b01c70aec5f3f69b1604 | 809b784 |
| d7202daaa9c04f485ceb4beccfe77d77100e3b14 | 1dbde03 |
| ddd7470252f5cd20f0f3688a93de43a8fe928678 | 66d3cf1 |
| 4024e7746535c16fda8d0f987cd753499675e754 | 8962236 |
| combined receipt regression only | 639000c |
| 7c47a5cf1b1cc51ffdd37526bb68b2ad19ebc413 | 82ca501 |
| e044c50a06e02be8666e5f28a3d5fa0b727a99e9 | cdf6237 |

Shared `a3eb4af` guard patch is equivalent to `76fe3b1`; applied only once. `git range-diff` equality holds for first three epoch patches, `ddd7470`, and native recovery `e044c50`. `d7202da` had one manual conflict in `server.py`: preserve R3 `_mcp_emergency_stop_receipt` as the sole receipt helper, latch a current remote principal before setting the request-bound receipt marker, keep pending fast-path with no audit/coordination wait, catch audit/summary failure, and omit coordination from remote receipt. Local receipt and admin Stop safeguards remain unchanged. `4024e77` applied automatically; range-diff differs in context around this merged handler, not other intent. Recovery `7c47a5c` conflicted at `validate_principal`/`authenticate`; resolved by checking recovery veto first under the existing store lock and retaining all original epoch/wrong-ingress/current-generation checks. No blanket conflict-side acceptance. `e044c50` applied automatically.

## Focused combined validation

Source freeze before this documentation commit: `cdf6237d8ea1f9d8a9cb931a2a40ee16d99f70d7`. Isolated Windows QA: **137 passed, 2 native POSIX skipped, 49 subtests passed** (30.23 seconds). Included epoch admission/scope commit/coordination-playbook-mutation/queued Gemini fixture paths, Stop/launcher mock admission and persistence, local authorization storage, fake Keychain, recovery scoped bearer denial and prior CAS/server guards. Verified real SDK in-process stale G1 Stop rejected without latch, current G2 Stop minimal receipt only, subsequent request rejected; combined pending helper fast return while a real `LocalState` audit lock is held (remote admission separately exercised), rejected latch does not set receipt marker or invoke Stop. Existing R3 pending/local full-result and startup/exit26 regression fixtures passed. No running OCU or external service, actual user state, network, or real Gemini/Mac provider. Source-only version consistency 3.9.0 passed. QA logs `anti-combined-cdf6237/cross-regression.log` and `version.log` in independent QA directory.

## Boundaries

Remote G2 must use freshly admitted session identity and a **new Agent ID** where the existing durable coordination owner remains tied to an old identity; no automatic takeover/rebind is claimed. Gemini queued fixture dispatch and guarded mutation paths are not proof that real `FullAccessFiles.run` final file mutation is epoch-bound; that final guard remains under separate review and is not included in this freeze. Stop extreme all-storage-write failure cannot guarantee durable restart denial; do not overstate the documented limitation. Native Keychain tests are synthetic on Windows, not real macOS. Existing experimental features/defaults, factory boundaries and real platform requirements remain in prior review documents. Final independent whole-combined dual review, version bump and full gate are pending.

## Final-file guard delta (post second-batch freeze)

The remaining independently frozen delta `d042064552d4fd14f84a9b1eadff884a17d688ac` (parent `4024e774`) replayed as `b493f05dfc367a77ffe306b8caf110bf39e75d69`; `git range-diff` reports `=`, no manual merge conflict. It carries the actual verified native file-handle pin and short remote epoch commit guard through final mkdir/move/write/delete publishing, propagates the captured principal through `Controls.filesystem` and native FullAccessFiles calls, and treats staged cleanup separately from a blocked public commit. Independent integrated targeted regression: **58 passed, 14 subtests passed** (10.06 seconds), covering actual Windows native file handles on isolated temporary fixtures, denied/allowed final mutations, stale epoch waiting at final guard, rollback/staged-file cleanup, injected Gemini paths and coordination mutation guards. Source-only version 3.9.0 passed. QA logs `anti-combined-b493f05/file-focused.log` and `version.log`. No actual Gemini provider/network, live product, user file, or release was used. This delta addresses the earlier file-guard gap at source/fixture level only; final combined dual review, platform acceptance, full gate, version freeze and user release confirmation remain pending.
