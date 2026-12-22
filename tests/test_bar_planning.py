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
        code = agents.handle("connect", owner)["code"]
        agents.handle("connect", other)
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
            code = agents.handle("connect", owner)["code"]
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
