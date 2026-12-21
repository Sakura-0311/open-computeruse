import secrets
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
        self.assertEqual(agents.handle("inbox", dict(code=code))["instruction"], "Hello")
        frame = SimpleNamespace(busy=False, view={"controls": []}, snapshot="one", candidate=None,
                                collected=False, interrupted=lambda: False, response={"state": "observed"})
        connection = agents.lookup(code)
        self.assertTrue(connection.bind(frame, "Hello"))
        self.assertEqual(agents.handle("collect", other)["state"], "pending")
        self.assertEqual(agents.handle("collect", owner)["snapshot"], "one")
        self.assertNotIn("controls", agents.handle("collect", owner))
        proposal = dict(snapshot="one", candidate='{"element_ref":"x"}')
        self.assertEqual(agents.handle("propose", dict(**other, **proposal))["state"], "expired")
        self.assertEqual(agents.handle("propose", dict(**owner, **proposal))["state"], "submitted")
        self.assertEqual(agents.handle("propose", dict(**owner, **proposal))["state"], "rejected")
        connection.complete(frame)
        self.assertEqual(agents.handle("receipt", dict(**owner, snapshot="one"))["state"], "observed")
        self.assertIsNone(connection.frame)
