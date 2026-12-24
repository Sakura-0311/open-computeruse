# Capture latency profile (4.0 prototype only)

Baseline `c134acc0716caaaf97650b51b27bb6140907d839`. No change to ordinary `capture_ms`, default tool responses, audit, capture data format or quality. An offline caller explicitly enters `with capture_profile() as profile:` and reads `profile.milliseconds()` afterwards; no global switch, no screen data, window names, titles, identifiers or credentials in timing output. The private capture helper sends a bounded map of known numeric nanosecond durations only for an explicitly profiled request. Missing or malformed optional numeric measurements are discarded; ordinary capture success/failure is independently enforced. The usual frame size / PNG size / HWND / DPI / backend / scope / target protection / geometry readback / cancellation checks remain. The legacy unused one-shot `request_capture()` route keeps its unchanged behavior; persistent `CaptureWorker.capture()` is the production sampling path.

## Fields (not additive: nested wall durations)

* `wgc_acquisition_ms`: before HWND-specific WGC construction until first frame callback entry (includes setup, provider startup and scheduling).
* `wgc_start_to_close_ms`: native `capture.start()` to return (includes callback conversion/crop/resize/PNG and session stop; excludes constructor).
* `bgrx_conversion_ms`: frame buffer copy plus BGRX-to-RGB conversion.
* `crop_ms`: create verified client-area crop; missing when no crop occurred.
* `capture_resize_ms`: capture-side LANCZOS thumbnail call, including no-op when already small.
* `capture_png_encode_ms`: PNG encoding, unchanged compression level 3.
* `pillow_acquisition_ms`: Pillow fallback acquisition only; not WGC.
* `worker_service_ms`: child `_capture` end-to-end, including pin/protection/geometry verification, excluding response serialization/write. Can overlap WGC and image phases.
* `worker_exchange_ms`: parent pipe-thread request write through response read, includes wait and worker computation. NOT a pure IPC time.
* `ipc_request_write_ms`: request framing/write/flush wall time; includes backpressure.
* `worker_reply_wait_ms`: length-word read wall time, includes child work, scheduling and first bytes. NOT pure IPC.
* `ipc_payload_read_ms`: subsequent exact-size payload read wall time; best direct transfer measurement with ordinary length-prefixed protocol, includes pipe backpressure/scheduling, not kernel-only CPU time. No custom second protocol and no unsynchronised cross-process timestamp subtraction.
* `transport_resize_ms`: transport-side LANCZOS thumbnail (may include lazy PNG decoding); `transport_png_encode_ms`, `transport_webp_encode_ms`, `transport_jpeg_encode_ms`: output format encoding; pass-through PNG has no encode metric.

## Current verified evidence

Synthetic WGC callback on another Python thread, 8×8 BGRX byte fixture, client crop, same output bytes with and without profiling; mocked private framed IPC checks each numeric stage and strips timing field before returning ordinary metadata; tests malformed/non-numeric/unknown/negative profile discard without affecting otherwise verified capture, disabled protocol shape, unchanged image bytes, separate aggregate timing. No real capture or connected application was opened. Synthetic timings are not real hardware evidence.

## Controlled follow-up (requires a dedicated synthetic window and user-approved test session)

1. Create a separate local test HWND depicting generated colored rectangles/text only, no account/browser content. Record baseline with unchanged 3.9 build and compare prototype 4.0 with identical geometry/DPI and nonprofiled output.
2. Capture same fixture at 640×360, 1280×720, 1920×1080, and mixed DPI if physical hardware supports it; benchmark warm and cold workers separately; record median/p95 for at least 20 requests, not cross-run screenshots. Test frame capture and client-only crop, including verified fallback on synthetic geometry mismatch.
3. Derive hotspot priorities from measured stages, not guesses. WGC acquisition/start-close currently recreates a fresh session per request; BGRX copy/conversion and PNG encode scale with pixels; LANCZOS cost rises with downsampling and can repeat for transport. Worker reply wait overlaps computation, so do not call it IPC or sum all fields. Inspect `worker_service_ms` against exchange and payload transfer; measure worker cold startup separately with orchestration stopwatch. Keep existing 8 MB, 40 million pixel, pinned HWND, readback, action/cancellation gates.
4. Compare profile-disabled versus enabled overhead; only optimize if identical bytes/scale/authorization and positive p95 gains. Run existing image encoding / protection and timeout regressions, and validate no screenshot/title/credential is stored before merging anything. Do not infer improvements from this prototype alone.


## Explicit controlled-HWND harness (implemented; real run still pending)

From the independent prototype checkout, with the existing OCU Python environment:

```powershell
$env:PYTHONPATH = 'src'
python -B scripts/bench_capture_profile_hwnd.py --samples 8   # PLAN ONLY; no HWND opened
python -B scripts/bench_capture_profile_hwnd.py --run-controlled-hwnd --samples 8   # only after approval and no concurrent benchmark/updater
```

The second command compiles an isolated C# WinForms synthetic fixture in a temporary directory, opens one borderless no-activation window per size, and validates a private stdout handshake (PID, HWND, dimensions), exact synthetic title nonce, process creation, executable path, ownerlessness, and geometry. It uses only the previously verified full window snapshot with the existing WGC frame-only worker (`wgc=True, client_only=False`); no foreground or screen fallback, no input injection. Child checks identity/protection/geometry again before and after capture. Parent rechecks after each capture and discards bytes after local in-memory PNG transport encoding at 1280 max edge. Invalid capture aborts, not retries against other HWND. No private screenshot, hash, title, token or path is printed; output only numeric dimensions, timing quantiles and status. Warm group prewarms and discards one sample; cold group starts a fresh private worker each sample; both report nearest-rank p50/p95 and per-metric sample count. A missing metric means the phase did not run (e.g. no crop for WGC frame-only, passthrough PNG). No activation or system DPI/permission configuration change; process-level DPI awareness only. For insufficient primary work area, report actual work-area dimensions and skip the requested fixture, never substitute a smaller size. All sizes skipped means inconclusive (exit 2), not a successful benchmark. Windows builds below 26100 likewise return inconclusive before creating a fixture: the benchmark requires explicit WGC secondary-window exclusion; production WGC behavior remains unchanged. EOF closes fixture, a 5-minute fixture watchdog covers orphaning, parent finally closes all workers/processes and deletes its temporary compiled program. Do not execute this command concurrently with user interaction or other timing runs. Static C# compilation and mocked pin/geometry/process/path gates pass; actual HWND test has not been run.
