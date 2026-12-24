from threading import Event
from types import SimpleNamespace
import unittest

from open_computeruse.batch_control import BatchStep, run_batch
from open_computeruse.input_devices import ActionRejected


class FakeDesktop:
    def __init__(self):
        self.stopped = Event()
        self.window = {"title": "Fixture", "rect": (0, 0, 100, 100)}
        self.invalidated = False
        self.writes = 0

    def _grant(self, lease):
        return SimpleNamespace(background=True)

    def current(self, lease):
        return self.window

    def _background_window(self, lease, title):
        return self.window

    def _same_geometry(self, before, after):
        return None

    def invalidate_observations(self):
        self.invalidated = True


class BatchStopReceiptTests(unittest.TestCase):
    def setUp(self):
        self.desktop = FakeDesktop()

    def run_steps(self, *actions):
        # Background-only test steps avoid acquiring any OS input hooks.
        steps = [BatchStep("fixture_write", action, background_only=True) for action in actions]
        return run_batch(self.desktop, "fixture-lease", steps, wait_mode="fixed")

    def write(self, lease):
        self.desktop.writes += 1
        return {}

    def test_stop_after_write_return_does_not_report_it_as_not_executed(self):
        def write_then_stop(lease):
            result = self.write(lease)
            self.desktop.stopped.set()
            return result

        receipt = self.run_steps(self.write, write_then_stop, self.write)
        self.assertEqual(self.desktop.writes, 2)
        self.assertEqual(receipt["completed_steps"], [{"index": 0, "action": "fixture_write"}])
        self.assertEqual(receipt["failed_index"], 1)
        self.assertEqual(receipt["stopped_at_index"], 1)
        self.assertEqual(receipt["stop_reason"], "emergency_stop")
        self.assertEqual(receipt["failure"]["outcome"], "unknown")
        self.assertTrue(self.desktop.invalidated)

    def test_stop_before_action_reports_not_executed(self):
        self.desktop.stopped.set()
        receipt = self.run_steps(self.write)
        self.assertEqual(self.desktop.writes, 0)
        self.assertEqual(receipt["completed_steps"], [])
        self.assertEqual(receipt["stop_reason"], "emergency_stop")
        self.assertEqual(receipt["failure"]["outcome"], "not_executed")

    def test_preserves_explicit_unknown_if_action_raises_without_returning(self):
        def write_then_raise(lease):
            self.write(lease)
            self.desktop.stopped.set()
            raise ActionRejected("Input may have been delivered before stop.",
                                 code="emergency_stop", outcome_unknown=True)

        receipt = self.run_steps(write_then_raise, self.write)
        self.assertEqual(self.desktop.writes, 1)
        self.assertEqual(receipt["completed_steps"], [])
        self.assertEqual(receipt["stop_reason"], "emergency_stop")
        self.assertEqual(receipt["failure"]["outcome"], "unknown")
