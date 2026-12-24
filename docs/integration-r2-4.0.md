# 4.0 integration R2 — isolated review candidate

**Not a release.** This candidate is based on 3.9 local gate-approved `f65e9113365aeac57b5bd973c8229c210292db09`. It is for independent review, not installation, publication or deployment. No Gemini R1/R2 implementation is included.

## Frozen provenance

Replayed the eleven reviewed commits from `69e2ea7..5afd377`, then the independently reviewed port probe and eleven UI/CAS corrections from `bfe403f..6453255`. The port probe `aa8a119` was absent from `5afd377`, so it was included exactly once. The earlier UI-read-refresh commits on the UI-perf branch are already represented by the integration series; they were not replayed twice. `git range-diff` for both ranges shows every original/replayed commit as `=` (11/11 and 12/12). Nine locale files auto-merged; no manual merge conflict or semantic conflict resolution was needed. Source freeze: `1210930a3429d119c90d46e1d9237cc4b1978b4e`. Neither source checkout nor the 3.9 worktree was modified.

| Reviewed original | Replayed commit |
|---|---|
| 1714cde | c1b9e11 |
| 59f50ba | 88aa66e |
| 478a7ba | f683fcf |
| 49069a0 | d941bf4 |
| bac3848 | 821c69c |
| ef796d5 | 8ba0b20 |
| f56f901 | ce1d128 |
| 88c966f | 9be1211 |
| 9b50b87 | 8d04ad5 |
| d020324 | f19262f |
| 5afd377 | ae03733 |
| aa8a119 | ce1ffac |
| 16a43dd | 599de1f |
| 95247b9 | 6785adb |
| 4c0e3e3 | 987e50a |
| d5989ab | 3784233 |
| 98d7743 | 3a07e87 |
| 8bedc21 | 4f2b5ca |
| c8cf849 | 1fb89ae |
| fa80c6f | 4728517 |
| 0bb26e3 | 3aa05ad |
| c7d5a55 | 553b3a2 |
| 6453255 | 1210930 |

## Isolated QA evidence

Full Windows WPF compile succeeded using the repository's desktop build script. Independent QA output `integration-r2-1210930/OCU-fixture.exe`, size 2,235,904 bytes, SHA-256 `15570c2a8f3e910f1461ed9c63726b27e0fa5613da89bd5a4139da1dd850ffa0`. The build emitted warnings (including existing fire-and-forget/obsolete WPF API warnings); no errors. This is a local compile fixture, not a release EXE, and is not committed. It was not launched as a real console.

Focused isolated suite **119 tests passed** (18.489 seconds): capture profiling/controlled-HWND harness static and mock tests, native PNG fake integration and validation, disposable background/UIA/WGC profiling, bounded ROI/quantile regressions, synthetic tab readiness and legacy protocol/lease/geometry tests, WPF dispatcher and lifecycle fixtures, design/route-picker contract, remote CAS and DPAPI lifecycle, fake macOS Keychain. Existing QA environment used isolated TEMP, APPDATA, LOCALAPPDATA, state and no hub-runtime endpoint. The WPF fixture recorded 73 dispatcher pulses, max one concurrent read, Ego cross-process CAS, 12 pulses under preference-lock contention, and 56 port fixture pulses. Logs are retained in the independent QA directory (`build.log`, `focused-regression.log`). No actual OCU app, browser, real Keychain, controlled HWND capture, service socket, live user credential state, or release operation was used for this run.

## Production boundaries still in force

- Pillow remains the default PNG encoder. Rust native PNG is source-only/experimental, not an official tested MSVC release artifact; no native DLL is included or claimed production-ready.
- UIA read-only worker/pool design and synthetic instrumentation evidence are not proof of a production worker pool. Controlled-HWND actual capture and WGC/real desktop performance remain separate verification gates.
- Tab readiness remains an in-process synthetic experiment. Legacy wire protocol and native host/extension transport are unchanged; no live negotiated wait transport is claimed implemented or verified.
- Remote CAS, credential recovery and Ego preference safeguards retain the limits documented in `ui-cas-poc-4.0.md`: supported same-version writer and mask/history checks are not cryptographic binding; older writers/direct edits, complete deletion, forced OS termination, and pre-existing pending-MCP/emergency-stop boundaries are not newly claimed solved. No new automatic remote authorization or control path is added.
- Real desktop interaction, hardware/OS matrix, native MSVC build, actual browser/Tab wire, and independent complete integrated review are still outstanding. Do not publish, install over an existing deployment, or label this a release.

## Post-integration limited UI correction

Independent integrated review found the Safe console could expose off while no configuration target existed. The correction gates mutation on a nonempty resolved path, prevents null-path errors from pinning a failed disable, and preserves off for a real target whose backend status is unknown. The Full Access designated app-data target retains its existing off availability, with nonempty path validation on click and no new synchronous migration in unknown rendering. A synthetic null-root/no-state-dir to ready-root fixture plus the WPF/UI/design suite passed 10/10 on the corrected source. This is a two-source-file limited change, not a new authorization path.

## Default-off large-frame thumbnail integration

After the limited Ego target correction `581ec35216d66a64db97f58b4eb70a688a2a8e08`, replayed the independently reviewed single POC `78827f33ef0853f7b5eb78523628b83632a68908` as `dec7e69b25c6485d60fb47567cfd693cdfaf3b8d`. `git range-diff` reports `=`; no merge conflict or source amendment. The change touches only `image_encoding.py`, its synthetic tests, benchmark script and benchmark documentation/data. Exact opt-in `OCU_LARGE_FRAME_THUMBNAIL=1` only for resizing static PNGs with at least 4,000,000 pixels. Default is unchanged/off; both WebP and PNG are encoded, the smaller wins with PNG on ties, and indexed fallback/explicit codecs/animated PNG remain unchanged.

Integrated targeted QA: **34/34 passed** in 10.842 seconds (large-frame 8, existing image encoding 7, capture profiling 7, native PNG 7, background profiling 5). Environment: Python 3.13.17 AMD64, Pillow 13.0.0, Windows 11 build 26300; opt-in flag unset at process start and overridden only by test fixtures. Independent QA logs `integration-r2-large-frame-dec7e69/environment.log` and `focused-regression-r2.log`. Initial run found only a missing repository-root import path for the existing synthetic `ocr_smoke` fixture; reran the identical suite with the path included and no code change. No actual capture, real service, network, native release artifact or user credential was used.

Prior reviewed synthetic 4K samples reduced process peak working set about 102→71 MiB in independent reproduction; original POC data has approximately 105→73 MiB. Full output bytes were identical. Wall-time speedup is not stable and is **not** asserted. No new benchmark was run during integration; the source benchmark's pipe-handshake reads still lack an independent per-message timeout, so treat it as an operator-run experiment rather than an unattended production harness. This does not affect runtime encoding. Actual safe-capture workload and broader hardware/runtime validation remain unverified. The candidate must undergo independent Antigravity source review before any 4.0 release, in addition to existing review/validation gates.
