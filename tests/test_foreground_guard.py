from threading import Event
from unittest import TestCase
from unittest.mock import patch

from open_computeruse.foreground_guard import (
    InputTarget, Takeover, input_target, physical_dpi_context, pointer_at,
)
from open_computeruse.input_devices import (
    ActionRejected, _guarded_batches, _releases_for, drag_events, send_input, text_events,
)


class TestGuard:
    healthy = True

    def __init__(self):
        self.interrupted = Event()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


class ForegroundGuardTests(TestCase):
    def test_physical_motion_and_escape_but_not_injected_input(self):
        takeover = Takeover(0, 0)
        takeover.mouse(500, 500, injected=True)
        takeover.mouse(525, 500, injected=False)
        takeover.escape(injected=True)
        self.assertFalse(takeover.interrupted.is_set())
        takeover.mouse(530, 500, injected=False)
        self.assertTrue(takeover.interrupted.is_set())
        takeover = Takeover(0, 0)
        takeover.escape(injected=False)
        self.assertTrue(takeover.interrupted.is_set())

    def test_interrupted_drag_releases_button_without_sending_more_motion(self):
        guard = TestGuard()
        events = drag_events([(i * 10, 30) for i in range(12)], [0, 0, 200, 100])
        recorded = []

        def inject(batch):
            recorded.append(batch)
            guard.interrupted.set()
            return len(batch)

        token = input_target.set(InputTarget((0, 0, 200, 100), lambda: None, "drag"))
        try:
            with patch("open_computeruse.input_devices.ForegroundGuard", return_value=guard), \
                    patch("open_computeruse.input_devices.user32.GetAsyncKeyState", return_value=0), \
                    patch("open_computeruse.input_devices._inject", side_effect=inject):
                with self.assertRaises(ActionRejected) as stopped:
                    send_input(events)
            self.assertEqual(stopped.exception.code, "user_takeover")
            self.assertTrue(stopped.exception.outcome_unknown)
            first, releases = recorded
            self.assertEqual(len(first), 4)
            self.assertEqual(len(releases), 1)
            self.assertEqual(releases[0].data.mouse.flags, _releases_for(first)[0].data.mouse.flags)
        finally:
            input_target.reset(token)

    def test_focus_loss_before_dispatch_sends_no_input(self):
        def lost_focus():
            raise ActionRejected("Foreground changed.", code="foreground_changed")

        token = input_target.set(InputTarget((0, 0, 10, 10), lost_focus, "text"))
        try:
            with patch("open_computeruse.input_devices.ForegroundGuard", return_value=TestGuard()), \
                    patch("open_computeruse.input_devices.user32.GetAsyncKeyState", return_value=0), \
                    patch("open_computeruse.input_devices._inject") as inject:
                with self.assertRaises(ActionRejected) as stopped:
                    send_input(text_events("fixture"))
            self.assertEqual(stopped.exception.code, "foreground_changed")
            inject.assert_not_called()
        finally:
            input_target.reset(token)

    def test_text_chunks_keep_surrogate_pairs_intact(self):
        events = text_events("1234567😀abc")
        chunks = _guarded_batches(events, "text")
        self.assertEqual([len(chunk) for chunk in chunks], [18, 6])
        self.assertEqual([event for chunk in chunks for event in chunk], events)

    def test_physical_dpi_context_enters_pmv2_and_restores_on_exit_and_error(self):
        import ctypes.wintypes as wt

        pmv2 = wt.HANDLE(-4).value
        calls = []

        def fake_dpi(ctx):
            val = getattr(ctx, "value", ctx)
            calls.append(val)
            return "PREV_CTX" if val == pmv2 else None

        with patch("open_computeruse.foreground_guard._dpi", side_effect=fake_dpi):
            with physical_dpi_context():
                self.assertEqual(calls, [pmv2])
            self.assertEqual(calls, [pmv2, "PREV_CTX"])

        calls.clear()
        with patch("open_computeruse.foreground_guard._dpi", side_effect=fake_dpi):
            with self.assertRaises(RuntimeError):
                with physical_dpi_context():
                    self.assertEqual(calls, [pmv2])
                    raise RuntimeError("boom")
            self.assertEqual(calls, [pmv2, "PREV_CTX"])

    def test_physical_dpi_context_noop_when_dpi_api_unavailable(self):
        with patch("open_computeruse.foreground_guard._dpi", None):
            with physical_dpi_context():
                pass

    def test_pointer_at_reads_cursor_inside_physical_dpi_context(self):
        import ctypes.wintypes as wt

        pmv2 = wt.HANDLE(-4).value
        events = []

        def fake_dpi(ctx):
            val = getattr(ctx, "value", ctx)
            events.append(("dpi", val))
            return "PREV_CTX" if val == pmv2 else None

        def fake_cursor(point_ptr):
            events.append(("cursor",))
            point_ptr._obj.x = 529
            point_ptr._obj.y = 262
            return 1

        with patch("open_computeruse.foreground_guard._dpi", side_effect=fake_dpi), \
                patch("open_computeruse.foreground_guard._cursor", side_effect=fake_cursor):
            self.assertTrue(pointer_at(529, 262))
            self.assertFalse(pointer_at(661, 328))

        self.assertEqual(
            events[:3],
            [("dpi", pmv2), ("cursor",), ("dpi", "PREV_CTX")],
        )
        self.assertEqual(
            events[3:],
            [("dpi", pmv2), ("cursor",), ("dpi", "PREV_CTX")],
        )
