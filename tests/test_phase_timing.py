from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from open_computeruse.phase_timing import PhaseTiming, current_timing, timed
from open_computeruse.state import LocalState
from open_computeruse.text_step import Step, TextSteps, _phase_delta, _phase_totals
from types import SimpleNamespace
import asyncio


class PhaseTimingTests(TestCase):
    def test_nested_same_phase_counts_once_and_failed_phase_is_recorded(self):
        @timed("uia_ms")
        def read():
            raise RuntimeError("fixture")

        @timed("uia_ms")
        def inspect():
            read()

        timing = PhaseTiming()
        token = current_timing.set(timing)
        try:
            with patch("open_computeruse.phase_timing.perf_counter_ns", side_effect=[0, 2_000_000]):
                with self.assertRaises(RuntimeError):
                    inspect()
            self.assertEqual(timing.milliseconds(), {"uia_ms": 2.0})
            self.assertFalse(timing.active)
        finally:
            current_timing.reset(token)

    def test_concurrent_calls_have_private_phase_totals(self):
        @timed("capture_ms")
        def capture():
            return None

        def request(enabled):
            timing = PhaseTiming()
            token = current_timing.set(timing)
            try:
                if enabled:
                    capture()
                return set(timing.milliseconds())
            finally:
                current_timing.reset(token)

        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(list(workers.map(request, (True, False))), [{"capture_ms"}, set()])

    def test_sidekick_phase_deltas_only_record_known_numeric_counters(self):
        timing = PhaseTiming(durations_ns={"uia_ms": 2_000_000})
        token = current_timing.set(timing)
        try:
            before = _phase_totals()
            timing.durations_ns["uia_ms"] += 700_000
            timing.durations_ns["capture_ms"] = 1_200_000
            timing.durations_ns["untrusted_label"] = 9_000_000
            report = {}
            _phase_delta(report, "observe", before)
            self.assertEqual(report, {"observe_uia_ms": 0.7, "observe_capture_ms": 1.2})
            before = _phase_totals()
            timing.durations_ns["capture_ms"] += 2_000_000
            _phase_delta(report, "feedback", before)
            self.assertEqual(report["feedback_capture_ms"], 2.0)
            self.assertEqual(report["feedback_uia_ms"], 0)
        finally:
            current_timing.reset(token)

    def test_sidekick_wall_and_approval_are_not_mislabeled_and_unknown_stays_absent(self):
        step = Step(SimpleNamespace(desktop=None), False)
        with patch("open_computeruse.text_step.time.monotonic", side_effect=[10.0, 10.7, 12.0, 12.3, 14.0, 14.2]):
            step._start_stage("execute")
            step.ms["approval_wait_ms"] = 550
            step._finish_stage()
            self.assertEqual(step.ms["execute"], 700)
            self.assertEqual(step.ms["execute_approval_wait_ms"], 550)
            self.assertEqual(step.ms["execute_without_approval_ms"], 150)
            step._start_stage("execute")
            step.ms["approval_wait_ms"] = 650
            step._finish_stage()
            self.assertEqual(step.ms["execute"], 1000)
            self.assertEqual(step.ms["execute_approval_wait_ms"], 650)
            self.assertEqual(step.ms["execute_without_approval_ms"], 350)
            step._start_stage("observe")
            step._approval_started_at = 14.05
            step._finish_stage()
        self.assertEqual(step.ms["observe"], 200)
        self.assertNotIn("observe_without_approval_ms", step.ms)
        self.assertNotIn("observe_approval_wait_ms", step.ms)

    def test_known_numeric_timings_survive_stop_receipts_without_inventing_retirement(self):
        controls = SimpleNamespace(desktop=None)
        step = Step(controls, False)
        step.ms = {"observe": 120, "observe_uia_ms": 40, "plan": 400}
        unknown = TextSteps.retirement_receipt(step, "stop")
        self.assertEqual(unknown["state"], "unknown")
        self.assertTrue(unknown["unknown"])
        self.assertEqual(unknown["ms"], step.ms)
        step.finished.set()
        valid = TextSteps.retirement_receipt(step, "stop")
        self.assertEqual(valid["state"], "stopped")
        self.assertEqual(valid["ms"], step.ms)
        controller = TextSteps(controls)
        task = "a" * 32
        controller._remember(task, "finished", retired=True, timing=step.ms)
        repeated = asyncio.run(controller.handle({"op": "stop", "task": task}))
        self.assertEqual(repeated["state"], "stopped")
        self.assertEqual(repeated["ms"], step.ms)
        self.assertNotIn("retirement_ack_wall_ms", repeated["ms"])

    def test_audit_keeps_duration_and_omits_unused_phases(self):
        with TemporaryDirectory() as folder:
            state = LocalState(Path(folder))
            state.audit("observe_screen", "L0", "success", 12,
                        phases={"capture_ms": 4.2, "ignored": 1.0})
            entry, = state.recent_audit(1)
        self.assertEqual(entry["duration_ms"], 12)
        self.assertEqual(entry["capture_ms"], 4.2)
        self.assertNotIn("ocr_ms", entry)
        self.assertNotIn("ignored", entry)
