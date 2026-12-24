import secrets
from unittest.mock import patch
from types import SimpleNamespace
from unittest import TestCase

from open_computeruse.agent_planning import LocalPlanners
from open_computeruse.text_agent import create_server


class PlannerTests(TestCase):
    def test_stdio_has_no_desktop_executor(self):
        self.assertEqual(create_server().name, "ocu-text-agent")

    def test_only_the_paired_agent_can_receive_one_observation(self):
        agents = LocalPlanners()
        owner = dict(secret=secrets.token_hex(32))
        other = dict(secret=secrets.token_hex(32))
        connected = agents.handle("connect", owner)
        code = connected["code"]
        owner["generation"] = connected["generation"]
        other["generation"] = agents.handle("connect", other)["generation"]
        self.assertEqual(agents.handle("request", dict(**owner, instruction="Hello"))["state"], "queued")
        self.assertEqual(agents.handle("collect", owner)["state"], "pending")
        request = agents.handle("inbox", dict(code=code))
        self.assertEqual(request["instruction"], "Hello")
        frame = SimpleNamespace(busy=False, view={"controls": []}, snapshot="one", candidate=None,
                                collected=False, interrupted=lambda: False, response={"state": "observed"})
        connection = agents.lookup(code)
        self.assertTrue(connection.bind(frame, "Hello", request["request_id"]))
        self.assertEqual(agents.handle("collect", other)["state"], "pending")
        self.assertEqual(agents.handle("collect", owner)["snapshot"], "one")
        self.assertNotIn("controls", agents.handle("collect", owner))
        proposal = dict(snapshot="one", candidate='{"invoke_element_ref":"x"}')
        self.assertEqual(agents.handle("propose", dict(**other, **proposal))["state"], "expired")
        self.assertEqual(agents.handle("propose", dict(**owner, **proposal))["state"], "submitted")
        self.assertEqual(frame.candidate, proposal["candidate"])
        self.assertEqual(agents.handle("propose", dict(**owner, **proposal))["state"], "rejected")
        connection.complete(frame)
        self.assertEqual(agents.handle("receipt", dict(**owner, snapshot="one"))["state"], "observed")
        self.assertIsNone(connection.frame)

    def test_decline_and_accept_use_identity_not_text_and_preserve_replacements(self):
        agents = LocalPlanners()
        owner = dict(secret=secrets.token_hex(32))
        stranger = dict(secret=secrets.token_hex(32))
        with patch("open_computeruse.agent_planning.time.monotonic") as now:
            now.return_value = 100
            connected = agents.handle("connect", owner)
            code = connected["code"]
            owner["generation"] = connected["generation"]
            other_code = agents.handle("connect", stranger)["code"]
            self.assertEqual(agents.handle("request", dict(**owner, instruction="Same"))["state"], "queued")
            old = agents.handle("inbox", dict(code=code))
            now.return_value = 191
            self.assertEqual(agents.handle("request", dict(**owner, instruction="Same"))["state"], "queued")
            new = agents.handle("inbox", dict(code=code))
            self.assertEqual(old["instruction"], new["instruction"])
            self.assertNotEqual(old["request_id"], new["request_id"])
            self.assertEqual(agents.handle("decline", dict(code=code, request_id=old["request_id"]))["state"], "stale")
            self.assertEqual(agents.handle("decline", dict(code=other_code, request_id=new["request_id"]))["state"], "stale")
            self.assertEqual(agents.handle("decline", dict(code=code))["state"], "stale")
            self.assertFalse(agents.lookup(code).bind(SimpleNamespace(), "Same", old["request_id"]))
            self.assertEqual(agents.handle("inbox", dict(code=code)), new)
            self.assertTrue(agents.lookup(code).bind(frame := SimpleNamespace(response={"state": "observed"}), "Same", new["request_id"]))
            self.assertEqual(agents.handle("inbox", dict(code=code))["state"], "idle")
            agents.lookup(code).complete(frame)
            self.assertEqual(agents.handle("request", dict(**owner, instruction="Same"))["state"], "queued")
            token = agents.handle("inbox", dict(code=code))["request_id"]
            self.assertEqual(agents.handle("decline", dict(code=code, request_id=token)), {"state": "declined", "request_id": token})
            self.assertEqual(agents.handle("request", dict(**owner, instruction="Same"))["state"], "queued")
            replacement = agents.handle("inbox", dict(code=code))
            self.assertEqual(agents.handle("decline", dict(code=code, request_id=token)), {"state": "declined", "request_id": token})
            self.assertEqual(agents.handle("inbox", dict(code=code)), replacement)

    def test_revoke_and_ttl_cancel_frames_and_clear_receipts(self):
        from unittest.mock import Mock
        agents = LocalPlanners()
        secret = {"secret": secrets.token_hex(32)}
        with patch("open_computeruse.agent_planning.time.monotonic") as now:
            now.return_value = 100
            pairing = agents.handle("connect", secret)
            owner = {**secret, "generation": pairing["generation"]}
            code = pairing["code"]
            connection = agents.lookup(code)
            frame = SimpleNamespace(busy=False, view={"controls": []}, snapshot="first", candidate=None,
                                    collected=False, interrupted=lambda: False, response={"state": "observed"},
                                    cancel=Mock(), dispatched=False)
            self.assertTrue(connection.bind(frame, "First"))
            self.assertEqual(agents.handle("collect", owner)["snapshot"], "first")
            connection.complete(frame)
            self.assertEqual(agents.handle("receipt", {**owner, "snapshot": "first"})["state"], "observed")
            new_frame = SimpleNamespace(busy=False, view={"controls": []}, snapshot="second", candidate=None,
                                        collected=False, interrupted=lambda: False, response={"state": "observed"},
                                        cancel=Mock(), dispatched=True)
            self.assertTrue(connection.bind(new_frame, "Second"))
            self.assertEqual(agents.handle("receipt", {**owner, "snapshot": "first"})["state"], "expired")
            self.assertEqual(agents.handle("revoke", {"code": code}), {"state": "revoked", "unknown": True})
            new_frame.cancel.assert_called_once_with("disconnected")
            self.assertFalse(connection.valid_for(new_frame))
            self.assertIsNone(connection.result)
            connection.complete(new_frame)
            self.assertIsNone(connection.result)
            self.assertEqual(agents.handle("collect", owner)["state"], "unpaired")
            replacement = agents.handle("connect", secret)
            self.assertNotEqual(replacement["code"], code)
            self.assertNotEqual(replacement["generation"], owner["generation"])
            self.assertEqual(agents.handle("request", {**owner, "instruction": "late"})["state"], "unpaired")
            self.assertEqual(agents.handle("revoke", {"code": code})["state"], "unpaired")
            fresh_owner = {**secret, "generation": replacement["generation"]}
            fresh = agents.lookup(replacement["code"])
            waiting = SimpleNamespace(cancel=Mock(), dispatched=False)
            self.assertTrue(fresh.bind(waiting, "Third"))
            now.return_value = 3699.999
            self.assertTrue(fresh.valid_for(waiting))
            self.assertEqual(agents.handle("connect", secret), replacement)
            now.return_value = 3700
            self.assertFalse(fresh.valid_for(waiting))
            self.assertEqual(agents.handle("collect", fresh_owner)["state"], "unpaired")
            waiting.cancel.assert_called_once_with("disconnected")
            self.assertFalse(fresh.bind(SimpleNamespace(), "old"))

    def test_agent_disconnect_rejects_wrong_generation_and_ui_request_replay(self):
        agents = LocalPlanners()
        secret = {"secret": secrets.token_hex(32)}
        pairing = agents.handle("connect", secret)
        owner = {**secret, "generation": pairing["generation"]}
        code = pairing["code"]
        self.assertEqual(agents.handle("request", {**owner, "instruction": "One"})["state"], "queued")
        request = agents.handle("inbox", {"code": code})
        self.assertEqual(agents.handle("disconnect", {**owner,"generation":"wrong"})["state"], "unpaired")
        self.assertEqual(agents.handle("inbox", {"code": code}), request)
        self.assertEqual(agents.handle("disconnect", owner), {"state":"revoked","unknown":False})
        self.assertEqual(agents.handle("inbox", {"code": code})["state"], "unpaired")
        replacement = agents.handle("connect", secret)
        connection = agents.lookup(replacement["code"])
        self.assertFalse(connection.bind(SimpleNamespace(), "One", request["request_id"]))

    def test_revoke_releases_registry_and_planner_locks_before_delivery_barrier(self):
        import threading
        agents = LocalPlanners()
        secret = {"secret": secrets.token_hex(32)}
        pairing = agents.handle("connect", secret)
        connection = agents.lookup(pairing["code"])
        entered = threading.Event()
        cancel_entered = threading.Event()
        finished = threading.Event()
        gate = threading.RLock()
        results = []
        def cancel(_reason):
            cancel_entered.set()
            with gate:
                pass
        frame = SimpleNamespace(gate=gate,cancel=cancel,dispatched=True,response={"state":"observed"})
        self.assertTrue(connection.bind(frame, "fixture"))
        def worker():
            with gate:
                entered.set()
                if not cancel_entered.wait(2):
                    return
                # Retirement and other registry queries must never wait on
                # locks held by the revoker that is waiting for this gate.
                connection.complete(frame)
                self.assertIsNone(agents.lookup(pairing["code"]))
                finished.set()
        def revoke():
            results.append(agents.handle("revoke", {"code":pairing["code"]}))
        worker_thread=threading.Thread(target=worker,daemon=True)
        worker_thread.start(); self.assertTrue(entered.wait(2))
        revoker=threading.Thread(target=revoke,daemon=True); revoker.start()
        worker_thread.join(3); revoker.join(3)
        self.assertFalse(worker_thread.is_alive())
        self.assertFalse(revoker.is_alive())
        self.assertTrue(finished.is_set())
        self.assertEqual(results,[{"state":"revoked","unknown":True}])
        self.assertIsNone(connection.result)

    def test_explicit_generation_bound_renewal_preserves_live_code_only(self):
        agents=LocalPlanners(); initial={"secret":secrets.token_hex(32)}
        with patch("open_computeruse.agent_planning.time.monotonic") as now:
            now.return_value=100
            pairing=agents.handle("connect",initial)
            connection=agents.lookup(pairing["code"])
            self.assertEqual(connection.expires,3700)
            now.return_value=3600
            self.assertEqual(agents.handle("connect",initial),pairing)
            self.assertEqual(connection.expires,3700)
            self.assertEqual(agents.handle("connect",{**initial,"generation":"wrong"})["state"],"unpaired")
            self.assertEqual(connection.expires,3700)
            owner={**initial,"generation":pairing["generation"]}
            self.assertEqual(agents.handle("connect",owner),pairing)
            self.assertEqual(connection.expires,7200)
            now.return_value=7200
            self.assertEqual(agents.handle("connect",owner)["state"],"unpaired")
            fresh=agents.handle("connect",initial)
            self.assertNotEqual(fresh["code"],pairing["code"])
