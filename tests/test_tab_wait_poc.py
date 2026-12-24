"""Synthetic condition/legacy poll differential; no browser, host or user state."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch
import time

from open_computeruse.tab_bridge import PrivateTabBridge, decode
from open_computeruse.tab_leases import TabError
from tab_wait_poc import wait_poll

ORIGIN = "http://127.0.0.1:48091"
TITLE = "Gemini Tab Fixture " + "a" * 24
CONNECTION = "fixture-connection"


def fixture(bound=False, clock=time.monotonic):
    bridge = PrivateTabBridge(ORIGIN, TITLE)
    bridge.leases.clock = clock
    if not bound:
        return bridge, None
    pairing = bridge.leases.offer("task-a", "transport-a", "window-a", ORIGIN,
                                  clock() + 30, "mcp-a")
    bridge.message(CONNECTION, decode(
        ('{"v":1,"type":"claim","pairing":"' + pairing +
         '","tab":1,"origin":"' + ORIGIN + '","document":"doc-a"}').encode()))
    return bridge, bridge.leases.current(CONNECTION)


def queue_snapshot(bridge, lease):
    with bridge.changed:
        bridge.pending = {"lease": lease, "op": "snapshot", "args": {},
                          "id": "synthetic-request", "sent": False}
        bridge.changed.notify_all()


class TabWaitPocTests(TestCase):
    def test_protocol_unchanged_and_legacy_differential(self):
        for wire in (b'{"v":1,"type":"poll","wait_ms":60}',
                     b'{"v":1,"type":"poll_wait"}',
                     b'{"v":2,"type":"poll"}'):
            with self.assertRaises(TabError):
                decode(wire)
        old, a = fixture(True)
        new, b = fixture(True)
        queue_snapshot(old, a)
        queue_snapshot(new, b)
        poll = decode(b'{"v":1,"type":"poll"}')
        self.assertEqual(old.message(CONNECTION, poll),
                         wait_poll(new, CONNECTION, epoch=new.epoch, expected=b, timeout=0))
        self.assertEqual(old.message(CONNECTION, poll), {})
        self.assertIsNone(wait_poll(new, CONNECTION, epoch=new.epoch, expected=b, timeout=0))
        self.assertTrue(new.pending["sent"])
        self.assertEqual(old.pending["sent"], new.pending["sent"])

    def test_actual_rpc_publication_wakes_and_reply_remains_original(self):
        bridge, lease = fixture(True)
        entered = Event()
        with ThreadPoolExecutor(max_workers=2) as pool:
            poll = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch, expected=lease,
                               entered=entered.set)
            self.assertTrue(entered.wait(1))
            rpc = pool.submit(bridge.rpc, lease, "snapshot")
            task = poll.result(timeout=1)
            self.assertEqual(task["op"], "snapshot")
            result = {"title": TITLE, "document": lease.document, "elements": []}
            bridge.message(CONNECTION, {"v": 1, "type": "reply",
                                         "request": task["request"], "result": result})
            self.assertEqual(rpc.result(timeout=1), result)
        self.assertIsNone(bridge.pending)

    def test_idle_bind_publication_and_legacy_claim_remain_original(self):
        bridge, _ = fixture()
        entered = Event()
        with ThreadPoolExecutor(max_workers=2) as pool:
            poll = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch, entered=entered.set)
            self.assertTrue(entered.wait(1))
            binding = pool.submit(bridge.request_bind, "task-a", "transport-a", "window-a",
                                  ORIGIN, time.monotonic() + 20, "mcp-a")
            task = poll.result(timeout=1)
            self.assertEqual(task["op"], "bind")
            self.assertEqual(task["origin"], ORIGIN)
            # Knowing that a bind is pending is not a grant. A wrong pairing
            # must still fail at the original dispatcher.
            claim = {"v": 1, "type": "claim", "tab": 1, "origin": ORIGIN, "document": "doc-a"}
            with self.assertRaises(TabError):
                bridge.message(CONNECTION, {**claim, "pairing": "wrong"})
            reply = bridge.message(CONNECTION, {**claim, "pairing": task["pairing"]})
            self.assertEqual(binding.result(timeout=1), reply["lease"])
            lease = bridge.leases.owned(reply["lease"], "transport-a", "mcp-a")
            self.assertEqual(lease.document, "doc-a")
            with self.assertRaises(TabError):
                bridge.leases.owned(reply["lease"], "transport-b", "mcp-a")

    def test_no_task_returns_quiet_without_poll_dispatch(self):
        for bound in (False, True):
            bridge, expected = fixture(bound)
            with patch.object(bridge, "message", wraps=bridge.message) as dispatch:
                self.assertIsNone(wait_poll(bridge, CONNECTION, epoch=bridge.epoch, expected=expected, timeout=.01))
                dispatch.assert_not_called()

    def test_cancel_revoke_stop_disconnect_expiry_and_new_document_zero_dispatch(self):
        for trigger in ("cancel", "revoke", "stop", "close", "expiry", "document", "epoch", "policy"):
            with self.subTest(trigger=trigger):
                now = [100.0]
                bridge, lease = fixture(True, clock=lambda: now[0])
                cancel, entered = Event(), Event()
                with patch.object(bridge, "message", wraps=bridge.message) as dispatch:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        waiting = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch, expected=lease,
                                              cancelled=cancel.is_set, entered=entered.set)
                        self.assertTrue(entered.wait(1))
                        # Serialize cancellation and queued work using the
                        # same condition as the simulated final poll.
                        with bridge.changed:
                            if trigger == "cancel":
                                cancel.set()
                            elif trigger == "revoke":
                                bridge.leases.revoke(task=lease.task)
                            elif trigger == "stop":
                                bridge.leases.revoke(stop=True)
                            elif trigger == "close":
                                bridge.leases.disconnect(CONNECTION)
                                bridge.extension_closed()
                            elif trigger == "expiry":
                                now[0] += 31
                            elif trigger == "document":
                                bridge.leases.document_changed(CONNECTION, lease.tab, lease.origin)
                            elif trigger == "epoch":
                                bridge.epoch = "synthetic-replaced-epoch"
                            else:
                                bridge.require_enabled = lambda *_args, **_kwargs: (
                                    (_ for _ in ()).throw(TabError("tab_lease_revoked")))
                            queue_snapshot(bridge, lease)
                        with self.assertRaises(TabError):
                            waiting.result(timeout=1)
                    dispatch.assert_not_called()
                    self.assertFalse(bridge.pending["sent"])

    def test_idle_bind_cancel_or_expiry_cannot_dispatch(self):
        for trigger in ("cancel", "expiry", "revoke", "stop", "close"):
            with self.subTest(trigger=trigger):
                now = [100.0]
                bridge, _ = fixture(clock=lambda: now[0])
                entered, cancelled = Event(), Event()
                with patch.object(bridge, "message", wraps=bridge.message) as dispatch:
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        waiting = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch, timeout=.08,
                                              entered=entered.set, cancelled=cancelled.is_set)
                        self.assertTrue(entered.wait(1))
                        with bridge.changed:
                            pairing = bridge.leases.offer("task-a", "transport-a", "window-a",
                                                          ORIGIN, now[0] + 1, "mcp-a")
                            bridge.bind_request = {"id": "synthetic-bind", "pairing": pairing,
                                                   "origin": ORIGIN, "sent": False}
                            if trigger == "cancel":
                                cancelled.set()
                            elif trigger == "expiry":
                                now[0] += 2
                            elif trigger == "revoke":
                                bridge.leases.revoke(task="task-a")
                            elif trigger == "close":
                                bridge.extension_closed()
                            else:
                                bridge.leases.revoke(stop=True)
                            bridge.changed.notify_all()
                        if trigger in {"cancel", "stop", "close"}:
                            with self.assertRaises(TabError):
                                waiting.result(timeout=1)
                        else:
                            self.assertIsNone(waiting.result(timeout=1))
                    dispatch.assert_not_called()
                    self.assertFalse(bridge.bind_request["sent"])

    def test_idle_close_before_publication_retires_old_wait(self):
        bridge, _ = fixture()
        entered = Event()
        with patch.object(bridge, "message", wraps=bridge.message) as dispatch:
            with ThreadPoolExecutor(max_workers=2) as pool:
                old = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch,
                                  entered=entered.set)
                self.assertTrue(entered.wait(1))
                with bridge.changed:
                    bridge.extension_closed()
                    pairing = bridge.leases.offer("task-a", "transport-a", "window-a",
                                                   ORIGIN, time.monotonic() + 30, "mcp-a")
                    bridge.bind_request = {"id": "new-bind", "pairing": pairing,
                                           "origin": ORIGIN, "sent": False}
                    bridge.changed.notify_all()
                with self.assertRaises(TabError):
                    old.result(timeout=1)
                dispatch.assert_not_called()
                self.assertFalse(bridge.bind_request["sent"])
                result = wait_poll(bridge, "reconnected", epoch=bridge.epoch, timeout=0)
                self.assertEqual(result["request"], "new-bind")
                dispatch.assert_called_once()

    def test_revoke_and_stop_without_any_notification_use_existing_watchdog(self):
        for stop in (False, True):
            bridge, lease = fixture(True)
            entered = Event()
            with patch.object(bridge, "message", wraps=bridge.message) as dispatch:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    waiting = pool.submit(wait_poll, bridge, CONNECTION, epoch=bridge.epoch,
                                          expected=lease, entered=entered.set)
                    self.assertTrue(entered.wait(1))
                    # A direct lease revocation does not signal the bridge's
                    # Condition. The existing watchdog must still cancel.
                    bridge.leases.revoke(task=lease.task, stop=stop)
                    with self.assertRaises(TabError):
                        waiting.result(timeout=.25)
                dispatch.assert_not_called()
