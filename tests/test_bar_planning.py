from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from open_computeruse.agent_planning import LocalPlanners
from open_computeruse.bar_approval import BarApproval
from open_computeruse.desktop import Desktop, control_approval_scope
from open_computeruse.desktop_auth import AuthorizationPolicy
from open_computeruse.foreground_guard import current_step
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

    @skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_remember_is_bound_to_the_binary_planner_policy_and_user(self):
        with TemporaryDirectory() as folder:
            file = Path(folder) / "test.dpapi"
            def grant(planner="a", binary="version1", revision="r"):
                approval = BarApproval(planner, file)
                approval.bind(("app.exe", binary), AuthorizationPolicy(), revision)
                return approval
            self.assertFalse(grant().allows())
            grant().remember()
            self.assertTrue(grant().allows())
            self.assertNotIn(grant().identity.encode(), file.read_bytes())
            self.assertFalse(grant(binary="version2").allows())
            self.assertFalse(grant(planner="b").allows())
            self.assertFalse(grant(revision="r2").allows())
            file.write_bytes(b"corrupt")
            self.assertFalse(grant().allows())
            file.unlink()
            self.assertFalse(grant().allows())

    def test_sensitive_click_and_coordinates_still_request_approval(self):
        desktop = Mock()
        desktop._grant.return_value.bundled_actions = set()
        step = SimpleNamespace(by_ref=True, approval=Mock())
        step.approval.allows.return_value = True
        token = current_step.set(step)
        try:
            def check(label):
                Desktop._approve_window_action(desktop, "lease", "click", {"title": "test"}, "Click", label,
                                               high_risk_scope=control_approval_scope(label))
            check("Increment")
            desktop.approve.assert_not_called()
            check("删除")
            self.assertEqual(desktop.approve.call_args.kwargs["risk"], "L3")
            step.by_ref = False
            check("Increment")
            self.assertEqual(desktop.approve.call_count, 2)
        finally:
            current_step.reset(token)
