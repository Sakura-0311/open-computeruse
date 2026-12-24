# Anti P3 image hot-path follow-up (synthetic POC)

Base: `c179d9b3278558540e7a32b1536b7cf9eb01fc62`.
Branch: `poc/anti-image-hot-path` in an isolated local clone.
No actual window, desktop, service, credential, account, or network was accessed. No WindowsCapture native module or experimental PNG DLL was loaded. Only synthetic arrays and mocked HWND callbacks.

## P3-1: reachability and proposed minimal change

The default Windows paths `capture_worker._encode_wgc_image` and `WindowsObserver._screenshot_native` both resize to max edge 1536 **before** PNG capture transport. The captured PNG is therefore at most 2,359,296 pixels; the earlier 4,000,000-pixel experimental threshold cannot be reached on this default Windows pipeline. It remains default OFF and unchanged. Its 4K memory evidence applies to large PNG inputs when such inputs reach transport, not to the normal Windows WGC path.

A different copy occurs *before* the 1536 resize and is reachable at normal window sizes: WindowsCapture supplies a zero-copy CPU-mapped NumPy uint8 view. Its installed Python wrapper takes row pitch from the owned mapped frame, reshapes the buffer, strips row padding and presents (height,width,4) logical pixels while invoking the callback. The former OCU code always called `frame.frame_buffer.tobytes()` and then Pillow `Image.frombytes("RGB", ..., "raw", "BGRX")`.

The isolated patch replaces only this call with `_wgc_bgrx_image`. It uses a scoped memoryview if the buffer is unsigned bytes, exactly the expected logical size/shape and C-contiguous. The same synchronous Pillow frombytes raw decoder allocates an independent RGB raster. Installed Pillow 13.0.0 explicitly documents frombytes as a copy and implements it via a newly allocated image and synchronous decoder call. The view is released before returning, and repeated-frame tests mutate the source after conversion to confirm the earlier image never changes. This is **not** zero-copy RGB, or frombuffer sharing native memory; it removes only the redundant intermediary BGRX bytes allocation.

Padded rows, reversed/noncontiguous arrays, incompatible formats/shapes and compatibility errors take the original tobytes path and propagate that decoder's error if it fails. No access to ndarray.base, raw pointers or row padding. No new crop order, resampling or codec policy. No MemoryError suppression.

Unchanged: the 40M size gate, requested HWND, cursor/secondary-window flags, client geometry clamp and crop, control.stop() finally, blank detection, original/captured dimensions, 1536 thumbnail, PNG format, foreground and pre/post protected-field checks, target identity, cancellation/worker lifecycle, OCR/ROI observation identity, and transport auto-format logic. The source diff is one helper plus one call site; no other production files changed.

We did not bypass the lossless captured PNG/IPC boundary. That PNG is consumed by observation, OCR and ROI and is distinct from the outbound transport encoding; replacing it with raw buffers would increase IPC data size and require an independently verified protocol redesign.

## Correctness

Pillow 13.0.0, existing QA interpreter, NumPy synthetic arrays.
- `test_wgc_bgrx_buffer.py` 6/6: exact BGRX→RGB ordering, repeated writeable/read-only buffers, no borrowed raster lifetime, padded/reversed/Fortran arrays, 1D byte buffers, incompatible array/buffer shape and format, injected TypeError/BufferError/ValueError fallback, legacy error equivalence, mock callback stop exactly once, exact PNG crop and 1536 resize, blank/geometry/dimension fail closed.
- `test_capture_profile.py` 7/7: mock capture, profile separation and request/input bounds, target geometry, cancellation.
- `test_background_profile.py` 5/5: pre/post protection, failure after capture never emits image, fallback protection, cancellation/commit semantics.

All 18 groups passed. No hardware capture, native mapping lifecycle observation or physical-window performance measurement is claimed. Independently review/verify dedicated no-account synthetic HWND after the production gate permits; do not use a user's current desktop.

## Directional synthetic timing

Reproduce: `python -B scripts/bench_wgc_bgrx_buffer.py --reps 3`.
See [raw JSON](anti-image-hot-path-benchmark.json). Each arm warmed once, interleaved A/B, only three samples. Baseline decoder frozen from the exact parent; optimized invokes actual helper. Mock WindowsCapture calls real `_wgc_frame`; actual Pillow PNG pre-resize and transport auto encode follow. Exact capture PNG bytes/sizes and exact transport output bytes/format each repetition. No real WGC acquisition, IPC, password checks or full user-facing latency measured.

| Synthetic input | captured size | conversion p50 legacy→opt (ms) | mock capture p50 (ms) | mock capture+transport p50 (ms) |
|---|---|---:|---:|---:|
|1920×1080 packed|1536×864|11.23→6.09|110.14→111.66|280.80→276.06|
|1921×1080, 60 padded bytes/row|1536×864|7.08→7.88|188.77→203.05|412.16→420.94|
|3840×2160 packed|1536×864|32.44→20.19|190.90→165.28|322.64→298.76|

The padded input uses the exact legacy bytes path; its differences are sample variation, not proof of regression. Packed conversion removes one temporary allocation of 8.29 MB at 1080p or 33.18 MB at 4K, by pixel-count accounting (not a measured working-set peak). An earlier lightweight three-sample isolated conversion test gave 6.89→4.84 ms at 1080p and 36.32→21.82 ms at 4K; it used a flat fixture rather than the final dense tiled fixture. This is directional evidence only, no stable latency/speedup claims, especially while independent release gates ran.

## P3-2: actual strict native validation cost (without executing native DLL)

The prototype already validates fixed artifact hash/architecture, Windows path and locked handles, PNG signature/length/chunks/CRC/IHDR, exact bounded inflate scanlines, filter range, Pillow verify and full pixel equality. It has no reviewed hash and cannot safely load a native artifact. These checks stay intact, and the flag remains default OFF.

Measured current `native_png._validate_png` on synthetic 1536×864 PNGs produced by the default Pillow codec. This isolates **validator cost**, not native encoder latency or native end-to-end throughput. Three warmed samples:

| Input | Pillow PNG encoding p50 | Full strict validator p50 |
|---|---:|---:|
| flat | 10.76 ms | 13.10 ms |
| dense | 25.47 ms | 17.73 ms |

Preliminary measurements: flat 7.62/13.48 ms, dense 23.40/15.38 ms. Strict validation is substantial and must be included in any future native A/B. Bare Rust encoding timings are insufficient to justify enabling it. No native change recommended, no validation removal or disabled check. A future proposal requires the reviewed artifact and packaging/ABI/security gates, strict validation included, identical pixels and measured real-path total benefit.

## Recommendation

GO for isolated small production-code candidate and independent review; no publication or integration performed. Real Windows WGC remains unverified for this change. Keep original 4M opt-in threshold and native default off. No need to change the transport or ROI paths; do not treat preliminary timings as release performance claims.

Any future read-only UIA worker lifecycle experiment is a separate concern: only dedicated read-only request types, fresh identity and per-request validation, bounded jobs/lifetime, cancel/timeout retirement before reuse, apartment-owned object disposal on the worker, and no action, secret or non-read-only sharing. Not implemented here.
