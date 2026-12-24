# Large-frame thumbnail memory experiment

Base: `88406856b3306369f327cc02bbbd14f14c4ebd96`. Local branch: `poc/large-frame-thumbnail`.
This is an **opt-in experimental POC**, not a merge or production rollout. No network, screen capture, real HWND, services, user credentials or unverified DLLs were used. All fixtures are generated in memory.

## Design and rollback

- Only `encode_capture_auto` on a resizing static PNG of at least 4,000,000 source pixels is eligible. Default OFF; exact environment value `OCU_LARGE_FRAME_THUMBNAIL=1` opts in. Missing, `0`, or other values stay on the legacy path. Non-resizing and explicit-format encoding do not change. Animated PNG keeps the legacy copy path.
- The opted-in path decodes with `source.load()` outside `capture_phase("transport_resize")`, matching the original decode-before-resize timing boundary. It calls Pillow's original `thumbnail((max_edge, max_edge), LANCZOS)` with implicit reducing_gap=2.0 and exact aspect rounding.
- Both WebP and PNG are still produced and compared, with strict less-than selection and PNG on ties. No dense classifier, probabilistic output shortcut, new lossy option or native encoder.
- Original mode and transparency are captured before thumbnail. The indexed PNG fallback is unchanged: only when both candidates exceed the original size, RGB/L without transparency, and nearest-sampled image has no more than 256 colors. On this fallback, the experimental branch closes the resized source and reopens the original unchanged PNG bytes for nearest sampling.
- Roll back by removing the experimental environment setting or using the preserved integration baseline. This branch contains no ROI changes and no Gemini patch import.

## Correctness (Pillow 13.0.0)

Test runner: existing QA virtual environment (unittest, no new dependencies).

- `test_large_frame_thumbnail.py`: 8/8 test groups passed. 630 mode/size/edge/quality combinations compared against an independent frozen algorithm oracle with the experimental switch both OFF and ON (1,260 comparisons), including RGB/RGBA/L/LA/P/1/I;16, transparency and extreme aspect ratios. Additional exact comparisons cover real >=4M frames, threshold/default behavior, APNG, alpha detail and PNG metadata, error class/message (only nondeterministic BytesIO address normalized), indexed nearest-sampling output, and the known dense shortcut format/size regression.
- Proven opt-in actually avoids the PNG full-frame copy at 4M and 4K; below threshold or default/unknown setting, it uses the legacy copy.
- `test_image_encoding.py`: 7/7 passed.
- `test_capture_profile.py`: 7/7 passed (mock capture only). The new test separately asserts real PNG decode is outside the resize timing region and both codec timing keys are still emitted.
- First attempt with the system Python could not import the legacy test fixture because numpy was absent; reran with the preexisting QA interpreter. An intermediate malformed-data test failed only because exception strings embedded different in-memory object addresses; normalization fixed the test, not the production behavior.

## Benchmarks

Run: `python -B scripts/bench_large_frame_thumbnail.py --reps 7 --memory-reps 2` from this checkout. Warmed A/B, interleaved order, 7 deterministic calls per arm, identical full output bytes/SHA on every call. Synthetic PNG input level 3, transport quality 80, max edge 1280. Data: [raw JSON](large-frame-thumbnail-benchmark.json). p50 timings in ms:

| Fixture | Default wall | Opt-in wall | Default resize | Opt-in resize | Output |
| --- | ---: | ---: | ---: | ---: | --- |
| 1920×1080 flat | 72.83 | 78.03 | 31.20 | 32.93 | 7,363 B PNG |
| 1920×1080 text | 135.75 | 142.60 | 27.08 | 28.96 | 1,065 B PNG |
| 1920×1080 dense | 153.58 | 153.01 | 26.53 | 26.82 | 513,268 B WebP |
| 3840×2160 text | 188.80 | 172.92 | 71.39 | 70.33 | 41,354 B PNG |
| 3840×2160 dense | 194.58 | 187.56 | 69.25 | 72.42 | 275,527 B PNG |
| 1281×720 flat | 68.55 | 65.08 | 15.09 | 14.52 | 431 B PNG |

Only the 4K rows enter the experimental code. Variation in the other rows is measurement noise (same code path), not a claimed regression or improvement. Even the 4K speed result is not stable across runs: an earlier full-code run gave text 191.23→189.53 ms and dense 197.36→204.35 ms; later corrected-run results above give text -8.4% and dense -3.6%. Thus **no reliable wall-time speedup is asserted**.

### Actual Windows memory

Independent fresh interpreter processes, two calls per arm, using Windows `Get-Process` PeakWorkingSet64. Fixture input is supplied by pipe and the interpreter self-reports its PID, avoiding erroneous measurement of the venv launcher. Peak includes interpreter/library overhead; this is cumulative process peak, not Python tracemalloc, not current resident memory and not production RSS. The prior launcher-PID result (4.227 MiB on every arm) was invalid and is not used.

| Fixture | Default peak (MiB) | Opt-in peak (MiB) |
| --- | --- | --- |
| 1080p text | 51.812 / 52.605 | 52.434 / 52.668 |
| 4K dense | 105.000 / 105.000 | 73.297 / 73.434 |

4K dense reduced peak working set by about 31.6 MiB (~30%). 1080p uses the unchanged path and shows no meaningful memory difference.

### Preserved preliminary evidence (before the threshold and phase-preserving final branch)

In-memory exact-source comparison, no source edits at that point, 7 interleaved samples (wall p50):

- 1080p flat 70.73→69.98 ms; text 129.70→130.53; dense 148.76→151.99.
- 4K text 190.11→175.33 ms; dense 213.69→192.22 ms.
- 1281×720 flat 66.23→65.67 ms.
- Fresh processes with explicit source.load before resize timing: 4K dense peaks 99.47/99.52→67.61/67.83 MiB (~31.8 MiB saved); 1080p text 45.53/45.43→45.52/45.35 MiB.
- Earlier 630 in-place-only byte/exception parity cases and 1,372 independent ROI parity cases passed, but the ROI work adds no value over the integrated conservative crop-first implementation and is not incorporated.

These preliminary timings used the unguarded in-memory variant and are **not** the released POC performance. The final branch confirms the large-frame memory objective, not consistent speedup.

## Decision

GO for isolated, default-off experimental branch only. Keep the existing integration unchanged; consider opt-in testing under actual safe capture workload later, with explicit user authorization where required. No real capture or full application lifecycle verification is claimed here.
