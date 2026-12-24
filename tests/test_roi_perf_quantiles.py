"""Pure statistics only; no optional performance benchmark or app access."""
import importlib.util
from pathlib import Path
from unittest import TestCase

spec=importlib.util.spec_from_file_location("roi_bench",Path(__file__).resolve().parents[1]/"scripts/bench_roi_dsl_synthetic.py")
bench=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class QuantileTests(TestCase):
    def test_nearest_rank_small_samples_and_count(self):
        self.assertEqual(bench._summarize(list(range(10,0,-1))),
                         {"median_ms":5.5,"p95_ms":10,"p99_ms":10})
        self.assertEqual(bench._summarize(list(range(1,51))),
                         {"median_ms":25.5,"p95_ms":48,"p99_ms":50})
        self.assertEqual(bench._summarize([7]),{"median_ms":7,"p95_ms":7,"p99_ms":7})
        with self.assertRaises(ValueError):
            bench._summarize([])
        result=bench._timings(lambda:None,10)
        self.assertEqual(result["samples"],10)
        self.assertGreaterEqual(result["wall"]["p99_ms"],result["wall"]["p95_ms"])
