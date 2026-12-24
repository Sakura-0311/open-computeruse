"""Unit guards for the synthetic-only import microbenchmark."""
from importlib.util import spec_from_file_location, module_from_spec
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

spec=spec_from_file_location("import_benchmark", Path(__file__).resolve().parents[1]/"scripts/bench_readonly_worker_import.py")
b=module_from_spec(spec); spec.loader.exec_module(b)

class BenchmarkGuards(TestCase):
    def test_unknown_request_is_rejected_before_import(self):
        for payload in (b"foreground_click\n", b"{\"hwnd\":1}\n", b"", b"RUN extra\n"):
            with self.subTest(payload=payload), patch.object(b.sys,"stdin",SimpleNamespace(buffer=BytesIO(payload))):
                self.assertEqual(b.child(),2)
    def test_repetition_bound_and_nearest_rank(self):
        for n in (0,21,-1):
            with self.assertRaises(ValueError): b.run(n)
        self.assertEqual(b.summary(list(range(1,13))),{"n":12,"p50_ms":6.5,"p95_ms":12})
