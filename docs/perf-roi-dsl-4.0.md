# 4.0 prototype: ROI and UIA/AX pure-computation seams

Base: `b4219b7` (3.9 candidate). This branch is a 4.0-only experiment, not a release change. The default correctness run is offline and synthetic; no actual display, COM, application, browser, account, agent, user-file, model or network is touched.

## Reproduce

From a clean checkout using its normal Python dependencies:

```
python scripts/bench_roi_dsl_synthetic.py
```

After concurrent release gates are idle, optionally run:

```
python scripts/bench_roi_dsl_synthetic.py --benchmark --samples 50
```

The benchmark times real `roi_diff.roi_changed`, its frozen b4219b7 oracle, `UIADeltaCache.encode` and `Controls._format_browser_dom_dsl`. Fixture construction is excluded; ROI pairs are warmed and alternated in reproducibly randomized order. It reports sample count, median, nearest-rank p95/p99 (ceil(p × n), 1-indexed) wall/CPU and runtime versions; UIA delta timing includes two transitions (changed/back), not one. Timings are observations, not a physical capture, COM, remote-browser or whole-product claim. Repeat on an idle machine, record total parent+worker RSS via an external process monitor, pin OS/Python/Pillow/CPU power settings, and compare against b4219b7. Do not run the benchmark during 3.9 release gates. No heavy timing results are claimed in this correctness-only phase.

## ROI candidate and correctness boundary

Pillow already implements conversion, PNG decoding and image arithmetic natively. `ROI crop -> L conversion` removes full-frame grayscale allocation and conversion only for a small (<=25% of frame pixels), integer, completely in-frame rectangle, with both images PNG and in supported documented modes RGB/RGBA/P/L/LA/1. Full PNG decoding is still required; this does not accelerate WGC/COM or capture IO. All other cases retain the old convert-both-then-crop sequence exactly, including 16-bit input, non-PNG, floats, out-of-bounds and large ROIs. A concrete palette image with index zero mapped to red disproves naive crop-first outside the frame: padding after grayscale is black, whereas padding before grayscale can be red-derived gray. The harness checks byte-exact grayscale pixels, booleans, inverse feedback, mixed formats, alpha/palette/tRNS, size mismatch, negative/degenerate/clipped rectangles, corrupt data error classes, exact strict `level > diff_threshold` and inclusive ratio threshold semantics. It exercises the real optimized function against the old independent algorithm, not against a duplicate of the optimization.

The candidate must show >=25% CPU p95 reduction and >=20% peak-RSS reduction in small-ROI tests, without regressions >5% for full-frame or unsupported-path control cases. Add full-frame/large ROI/no-change and high-entropy PNG controls before a release decision; heap and true worker capture measurements are not obtained from Python's timer. End-to-end improvement must be measured separately. If the performance benefit is not real or source/threshold behavior changes, retain the b4219b7 code. A pixel change never proves the intended user action succeeded, and no change never proves it failed; the existing observational fallback does not authorize retry. Do not modify target identity, source capture, password checks, coordinates, event delivery or feedback classification in this experiment.

## UIA and AX: pure FFI candidates only

| Priority | Existing pure function(s) | Candidate and interface boundary | Required parity/fallback |
|---|---|---|---|
| 1 | `uia_dsl._clean`, `_short_type`, `_should_keep`, `_state_or_val`, `_center_xy` | Stateless normalized node batch in/out. Keep Python lease/verification ownership, and never pass password values to native code. Python string type/falsey/Unicode-slice semantics must be explicit, including code points vs UTF-8 bytes, trim, pipe/newline/CR replacement, 80-character ellipsis, rect round-to-even / negative and invalid data. | Byte-for-byte field parity, redaction, output order; unsupported values use existing pure function. A native crash cannot grant a capability. |
| 2 | `UIADeltaCache.encode` normalization + `NormalizedUIANode.to_line` and ordered diff | Pure stateless map/diff over existing normalized nodes; Python owns `identity_to_ref`, `next_id`, lease and window scope, cache removal, initial full tree and reference identity. Never use calculated display refs as action identity. | Duplicate runtime IDs/order, fallback identities, ref reuse, remove/return, change/no-change, focus header, exact 70% reverse-bloat cutoff, full_tree, stale/switch/clear. Preserve stable ref numbering and do not broaden a lease. On incompatible ABI or pure failure use existing Python path before reading any returned refs. |
| 3 | `core.Controls._format_browser_dom_dsl` | Stateless list formatting, role map, interactive count and text summary/truncation after existing browser redaction. Preserve exact newline/Unicode/length semantics. | Sequential b refs are presentation-only; do not equate them with actual CDP `element_ref` identity. Never pass password values, do not bypass upstream text redaction. Preserve summary and unknown role handling. |

The synthetic golden tests cover mixed Chinese/emoji, pipes and newlines, Unicode truncation, tie-even coordinates, offscreen/container filtering, password field redaction and password-value changes, stable UIA refs, per-lease isolation, clear/switch, full/unchanged/changed/delete/add, exact 70% boundary, and AX output/summary. Before native work, expand malformed/nonfinite/tuple inputs, repeated identity collisions, 10k consecutive lease updates, returning removed IDs, and randomized cross-implementation differential cases. A candidate is eligible only with exact outputs/errors, CPU p95 >=30% lower and >=1ms absolute improvement on representative sizes, RSS >=15% lower, no >5% small-input regression, and no increase in wire size. Otherwise keep existing Python. Existing JSON/COM/Pillow native code means a Rust implementation is not automatically faster.

No FFI migration of `WindowsObserver`, COM apartment handling, `Controls.run`, CDP transport/node binding, browser leases/origins, password checks, scope grants, emergency stop or other authorization occurs here. Rust is justified only by measured performance/correctness; source-level guard count and all safety tests remain unchanged.
