"""Local Sidekick trust tests, isolated DPAPI/observer fixtures only."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from open_computeruse import approval
from open_computeruse.desktop import Desktop
from open_computeruse.foreground_guard import current_step
from open_computeruse.input_devices import ActionRejected
from open_computeruse.scope_store import Scope, ScopeStore
from open_computeruse.target_identity import PinnedTarget


@unittest.skipUnless(os.name == "nt", "DPAPI requires Windows")
class LocalSidekickTrustTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ocu-local-trust-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = ScopeStore(self.root)
        self.application = (str(Path(sys.executable).resolve()), "a"*64)
        self.window = dict(hwnd=9, pid=8, thread_id=7, process_started=6,
                           class_name="TestWindow", process="fixture.exe", title="Fixture", rect=[0, 0, 100, 100])
        self.observer = Mock()
        self.observer.foreground_window.return_value = self.window
        self.observer.window_info.return_value = self.window
        self.observer.focused_element.return_value = dict(
            self.control(), pid=self.window["pid"], focused=True, editable=False, multiline=False)
        self.observer.inspect_ui.return_value = {"elements": [dict(self.control(), pid=self.window["pid"])], "truncated": False}
        self.observer.inspect_state.return_value = self.observer.inspect_ui.return_value
        with patch("open_computeruse.desktop.ScopeStore", return_value=self.store):
            self.desktop = Desktop(self.observer, Event(), Event(), self.root/"policy.json")
        self.desktop._window_app = Mock(return_value=self.application)
        self.desktop._approve_application = Mock(return_value="once")
        self.desktop.approve = Mock()
        self.desktop.transport = "bar:"+"b"*32
        self.desktop.session_key = self.desktop.transport
        self.desktop.agent_id = self.desktop.transport
        target = PinnedTarget.parse(PinnedTarget.wire_from_window(self.window), self.window["hwnd"])
        self.step = SimpleNamespace(desktop=self.desktop, owner=self.desktop.transport,
                                    planner_id="local", target_identity=target, check=Mock(),
                                    observation_grant=None)
        self.scope = Scope(*self.application, "observe", "L1", "Text bar local", "foreground")

    def enable(self):
        with patch.object(approval, "confirm", return_value=True) as confirm:
            state = self.store.manage("enable_trusted_sidekick")
            self.assertTrue(state["allow_trusted_sidekick"])
            self.assertEqual(confirm.call_args.args[-1], "L3")
            self.assertTrue(confirm.call_args.args[2])

    def test_default_denial_persistence_and_revocation(self):
        self.assertFalse(self.store.trusted_sidekick_enabled)
        with patch.object(approval, "confirm", return_value=False):
            with self.assertRaises(PermissionError):
                self.store.manage("enable_trusted_sidekick")
        with self.assertRaises(PermissionError):
            self.store.resolve_trusted_sidekick(self.scope, "fixture")
        self.enable()
        new = ScopeStore(self.root)
        self.assertTrue(new.trusted_sidekick_enabled)
        self.assertFalse(new.enabled)
        grant = new.resolve_trusted_sidekick(self.scope, "fixture")
        self.assertTrue(self.store.valid(grant))
        self.assertEqual(json.loads(new.audit.read_text(encoding="utf-8"))["duration"], "trusted_sidekick")
        self.store.manage("disable_trusted_sidekick")
        self.assertFalse(new.valid(grant))
        self.enable()
        self.assertFalse(new.valid(grant))
        self.store.manage("clear")
        self.assertFalse(new.trusted_sidekick_enabled)

    def test_scope_storage_rejects_high_risk_background_and_mcp(self):
        self.enable()
        from dataclasses import replace
        for scope in (replace(self.scope, risk="L3"), replace(self.scope, boundary="background"),
                      replace(self.scope, source="MCP HTTP abc"), replace(self.scope, action="command"),
                      replace(self.scope, action="launch"), replace(self.scope, action="drag")):
            with self.subTest(scope=scope), self.assertRaises(PermissionError):
                self.store.resolve_trusted_sidekick(scope, "fixture")

    def test_scope_consent_race(self):
        def decline_concurrently(*args):
            self.store.manage("disable_trusted_sidekick")
            return True
        with patch.object(approval, "confirm", side_effect=decline_concurrently):
            with self.assertRaises(PermissionError):
                self.store.manage("enable_trusted_sidekick")
        self.assertFalse(self.store.trusted_sidekick_enabled)

    def test_local_step_select_click_next_step_no_prompt_and_revocation(self):
        self.enable()
        for idx in range(2):
            self.desktop.start_request("text_bar_observe")
            self.step.observation_grant = None
            token = current_step.set(self.step)
            try:
                result = self.desktop.select(expected_window=self.window)
                lease = result["lease"]
                self.assertTrue(self.desktop._grant(lease).trusted_sidekick)
                self.desktop.start_request("text_bar_execute")
                self.approve_pointer(lease, [self.control()])
                self.desktop.approve.assert_not_called()
                self.desktop._approve_application.assert_not_called()
                self.desktop._approve_window_action(lease, "click", self.window, "delete", "Delete",
                                                     high_risk_scope="destructive_delete")
                self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                self.desktop.approve.reset_mock()
                if idx == 0:
                    self.desktop.authorizations.close_transport(self.step.owner)
                    self.desktop.transport = self.step.owner = "bar:"+"c"*32
                    self.desktop.agent_id = self.step.owner
                else:
                    self.store.manage("disable_trusted_sidekick")
                    with self.assertRaises(ActionRejected):
                        self.desktop._grant(lease)
            finally:
                current_step.reset(token)

    def test_full_session_policy_does_not_bundle_trusted_step(self):
        self.enable()
        (self.root/"policy.json").write_text(json.dumps(dict(mode="session", minutes=120, revision="test",
                                                             permission_mode="full")), encoding="utf-8")
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            result = self.desktop.select(expected_window=self.window)
            self.assertEqual(result["bundled_actions"], [])
            self.assertEqual(result["task_actions"], [])
            self.assertEqual(self.desktop._grant(result["lease"]).bundled_actions, frozenset())
            self.desktop._approve_application.assert_not_called()
            self.desktop.approve.assert_not_called()
        finally:
            current_step.reset(token)

    def test_scoped_global_approval_still_prompts_l3(self):
        self.enable()
        self.store.manage("enable")
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            result = self.desktop.select(expected_window=self.window)
            self.desktop._authorize_scope = Mock()
            self.desktop.start_request("text_bar_execute")
            self.approve_pointer(result["lease"], [self.control()])
            self.desktop._authorize_scope.assert_not_called()
            self.desktop._approve_window_action(result["lease"], "click", self.window, "delete", "Delete",
                                                 high_risk_scope="destructive_delete")
            self.assertEqual(self.desktop._authorize_scope.call_args.kwargs["risk"], "L3")
        finally:
            current_step.reset(token)

    @staticmethod
    def control(**changes):
        return dict(dict(name="Test button", automation_id="TestButton", control_type="Button",
                         enabled=True, offscreen=False, password=False, runtime_id=[9, 1], rect=[1, 1, 11, 11]),
                    **changes)

    def approve_pointer(self, lease, path, expected=None):
        grant = self.desktop._grant(lease)
        saved = {"image": b"frame", "rect": self.window["rect"]}
        self.observer.screenshot.return_value = (b"frame", {"rect": self.window["rect"]})
        with (patch.object(self.desktop, "_observation", return_value=(grant, saved)),
              patch.object(self.desktop, "_same_target", return_value=self.window),
              patch("open_computeruse.desktop.point_pixels", return_value=b"sample")):
            self.desktop._approve_pointer(lease, self.window, "fixture", [(5, 5)], "click",
                                          "Click", "Fixture click", target_path=path, expected_control=expected)

    def test_ordinary_click_context_only_auto_approved_with_known_live_control(self):
        normal = self.control()
        self.assertIsNone(self.desktop._trusted_pointer_risk(self.window, [normal], None))
        for name in ("Show details", "View details", "Help", "Test button"):
            self.assertIsNone(self.desktop._trusted_pointer_risk(self.window, [dict(normal, name=name)], None))
        for window, path in ((self.window, None), (self.window, []),
                             (self.window, [dict(normal, name="")]),
                             (self.window, [dict(normal, enabled=False)]),
                             (self.window, [dict(normal, runtime_id=[])]),
                             (dict(self.window, title="Bank payment"), [normal]),
                             (dict(self.window, process="chrome.exe", title="Product Details"),
                              [dict(normal, name="Buy now", automation_id="BuyNow")]),
                             (dict(self.window, title="Preferences"), [dict(normal, name="OK", automation_id="ok")]),
                             (dict(self.window, title="Preferences"), [dict(normal, name="Continue", automation_id="continue")]),
                             (self.window, [dict(normal, automation_id="BuyNow")]),
                             (self.window, [dict(normal, name="Open", control_type="Hyperlink")]),
                             (self.window, [dict(normal, name="Continue", runtime_id=[99]), normal]),
                             (self.window, [normal, dict(normal, name="parent")])):
            with self.subTest(window=window, path=path):
                self.assertEqual(self.desktop._trusted_pointer_risk(window, path, None), "sensitive_actions")
        self.assertEqual(self.desktop._trusted_pointer_risk(self.window, [normal], "destructive_delete"),
                         "destructive_delete")
        self.assertEqual(self.desktop._trusted_pointer_risk(self.window, [dict(normal, name="Delete")], None),
                         "destructive_delete")

    def test_pointer_and_element_reference_cannot_auto_authorize_ambiguous_controls(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            self.desktop.start_request("text_bar_execute")
            normal = self.control(name="Show details")
            buy = self.control(name="Buy now", automation_id="BuyNow")
            self.approve_pointer(lease, [normal])
            self.desktop.approve.assert_not_called()
            self.assertEqual(self.desktop._request.receipts[-1]["scope"]["action"], "click")
            # Physical coordinate previously slipped through. Explicit element
            # reference uses the same gate; mismatch with visible leaf is L3.
            for path, selected in (([buy], None), ([buy], buy),
                                   ([normal], dict(normal, runtime_id=[9, 2])),
                                   ([buy, normal], normal)):
                self.desktop.start_request("text_bar_execute")
                self.approve_pointer(lease, path, selected)
                self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                self.assertEqual(self.desktop.approve.call_args.kwargs["scope"], "sensitive_actions")
                self.assertEqual(self.desktop._request.receipts, [])
                self.desktop.approve.reset_mock()
            self.desktop.start_request("text_bar_execute")
            self.desktop._approve_window_action(lease, "click", self.window, "unverified", "Show details")
            self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
        finally:
            current_step.reset(token)

    def test_native_notepad_tab_shortcut_records_checked_receipt_and_revoke(self):
        self.enable()
        self.window["process"] = "notepad.exe"
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            self.desktop.start_request("text_bar_execute")
            tab = self.control(name="draft.txt", automation_id="Tab1", control_type="TabItem", native=True)
            self.observer.elements_at_point.return_value = [tab]
            # Stop at the exact dispatch boundary, no actual UI actions.
            with (patch.object(self.desktop, "_same_target", return_value=self.window),
                  patch.object(self.desktop, "_check_point"),
                  patch.object(self.desktop, "_require_foreground_input_lock"),
                  patch.object(self.desktop, "_auto_app", return_value=True),
                  patch("open_computeruse.desktop.request_background", return_value=tab) as request,
                  patch("open_computeruse.desktop.ForegroundGuard", side_effect=RuntimeError("fixture prevents delivery"))):
                with self.assertRaisesRegex(RuntimeError, "fixture prevents delivery"):
                    self.desktop.click_element(lease, None, None, runtime_id=tab["runtime_id"])
            request.assert_called_once()
            self.desktop.approve.assert_not_called()
            self.assertEqual(self.desktop._request.receipts[-1]["scope"]["action"], "click")
            self.assertTrue(self.store.valid(self.desktop._request.receipts[-1]))
            self.store.manage("disable_trusted_sidekick")
            with self.assertRaises(ActionRejected):
                self.desktop.require_running()
        finally:
            current_step.reset(token)

    def test_sensitive_window_requires_individual_observation_and_no_action_bundle(self):
        for process, title in (("chrome.exe", "Bank payment"), ("chrome.exe", "Checkout"),
                               ("WeChat.exe", "Conversation"), ("outlook.exe", "Home"), ("slack.exe", "Workspace"),
                               ("fixture.exe", "Preferences"), ("fixture.exe", "Credit card"),
                               ("fixture.exe", "😀"*128)):
            with self.subTest(process=process, title=title):
                self.enable()
                self.window.update(process=process, title=title)
                self.step.target_identity = PinnedTarget.parse(PinnedTarget.wire_from_window(self.window), self.window["hwnd"])
                self.desktop.start_request("text_bar_observe")
                token = current_step.set(self.step)
                try:
                    result = self.desktop.select(expected_window=self.window)
                    lease = result["lease"]
                    self.assertFalse(self.desktop._grant(lease).trusted_sidekick)
                    self.assertEqual(result["task_actions"], [])
                    self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                    self.desktop.approve.reset_mock()
                    for capability, details in (("type_text", "test"), ("scroll", "1"),
                                                ("navigation_keys", "tab"), ("window_state", "minimize")):
                        self.desktop.start_request("text_bar_execute")
                        self.desktop._approve_window_action(lease, capability, self.window, capability, details)
                        self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                        self.assertEqual(self.desktop._request.receipts, [])
                        self.desktop.approve.reset_mock()
                    self.desktop.authorizations.close_transport(self.step.owner)
                    import secrets
                    self.desktop.transport = self.step.owner = "bar:" + secrets.token_hex(16)
                    self.desktop.agent_id = self.step.owner
                    self.step.observation_grant = None
                finally:
                    current_step.reset(token)

    def test_sensitive_or_unknown_focus_requires_action_approval_and_observation_recheck(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            normal = dict(self.control(name="Search", automation_id="SearchField", control_type="Edit"),
                          pid=self.window["pid"], focused=True, editable=True, multiline=False)
            self.observer.focused_element.return_value = normal
            for capability, details in (("type_text", "fixture"), ("scroll", "1"), ("navigation_keys", "tab"),
                                        ("window_state", "minimize")):
                self.desktop.start_request("text_bar_execute")
                self.desktop._approve_window_action(lease, capability, self.window, capability, details, trusted_scroll_checked=True)
                self.desktop.approve.assert_not_called()
                self.assertTrue(self.desktop._request.receipts)
            for focus in (None, dict(normal, name="Credit card number"), dict(normal, automation_id="EmailRecipient"),
                          dict(normal, password=True), dict(normal, pid=999), dict(normal, name="😀"*128)):
                self.observer.focused_element.return_value = focus
                for capability, details in (("type_text", "fixture"), ("scroll", "1"),
                                            ("navigation_keys", "tab"), ("window_state", "minimize")):
                    self.desktop.start_request("text_bar_execute")
                    self.desktop._approve_window_action(lease, capability, self.window, capability, details)
                    self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                    self.assertEqual(self.desktop._request.receipts, [])
                    self.desktop.approve.reset_mock()
                with self.assertRaises(ActionRejected):
                    self.desktop._require_trusted_observe_context(lease, self.window)
            self.desktop.start_request("text_bar_execute")
            self.observer.focused_element.return_value = dict(normal, name="Generic field")
            self.desktop._approve_window_action(lease, "type_text", self.window, "type", "fixture")
            self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
        finally:
            current_step.reset(token)

    def test_scroll_checks_actual_wheel_target_and_not_only_keyboard_focus(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            self.observer.focused_element.return_value = dict(self.control(name="Search", automation_id="SearchField", control_type="Edit"),
                          pid=self.window["pid"], focused=True, editable=True)
            good = dict(self.control(name="Results", automation_id="Results", control_type="List"), pid=self.window["pid"])
            for path in ([dict(good, name="Credit card number", automation_id="CreditCardNumber", control_type="Spinner")],
                         [dict(good, control_type="Slider")], [dict(good, control_type="ComboBox")], [], [good]):
                self.desktop.start_request("text_bar_execute")
                self.desktop.approve.reset_mock()
                self.observer.elements_at_point.return_value = path
                with (patch.object(self.desktop,"_require_foreground_input_lock"), patch.object(self.desktop,"_check_point"),
                      patch.object(self.desktop,"_mouse") as mouse):
                    self.assertTrue(self.desktop.scroll(lease, 1)["delivered"])
                    self.observer.elements_at_point.assert_called_with(self.window["hwnd"],50,50)
                    self.assertEqual(mouse.call_args.args[2:4], (50,50))
                    if path == [good]:
                        self.desktop.approve.assert_not_called()
                        self.assertTrue(self.desktop._request.receipts)
                        verify = mouse.call_args.kwargs["confirm_point"]
                        self.assertTrue(verify())
                        self.observer.elements_at_point.return_value = [dict(good, control_type="Spinner")]
                        self.assertFalse(verify())
                    else:
                        self.assertEqual(self.desktop.approve.call_args.kwargs["risk"], "L3")
                        self.assertFalse(self.desktop._request.receipts)
        finally:
            current_step.reset(token)

    def test_visible_nonfocused_sensitive_tree_denies_observe_before_and_after_capture(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            normal = self.observer.inspect_ui.return_value
            bad = {"elements": normal["elements"] + [dict(self.control(name="Credit card number", automation_id="CreditCardNumber", control_type="Edit"), pid=self.window["pid"])], "truncated": False}
            for tree in (bad, {**normal, "truncated": True}):
                self.observer.inspect_ui.return_value = tree
                self.observer.screenshot.reset_mock()
                with self.assertRaises(ActionRejected): self.desktop.screenshot(lease)
                self.observer.screenshot.assert_not_called()
            self.observer.inspect_ui.return_value = normal
            self.observer.inspect_state.return_value = bad
            with self.assertRaises(ActionRejected): self.desktop.inspect_state(lease)
            self.observer.inspect_state.return_value = normal
            self.assertEqual(self.desktop.inspect_state(lease)["elements"], normal["elements"])
            self.observer.inspect_ui.side_effect = [normal, bad]
            self.observer.screenshot.return_value = (b"private frame", {"rect": self.window["rect"]})
            with self.assertRaises(ActionRejected): self.desktop.screenshot(lease)
            self.assertIsNone(self.desktop._grant(lease).observation)
        finally:
            current_step.reset(token)

    def test_returned_focus_outside_truncated_tree_is_separately_checked(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            normal = self.observer.inspect_ui.return_value
            focus = self.observer.focused_element.return_value
            for returned_focus in (dict(focus, name="Credit card number", automation_id="CreditCardNumber", control_type="Edit"),
                                   dict(focus, password=True), dict(focus, pid=999), None):
                # Independent complete pre/post inspection and actual live focus
                # remain ordinary. Only the sampled state focus was unsafe.
                self.observer.inspect_state.return_value = {**normal, "truncated": True,
                                                             "focused_element": returned_focus}
                with self.assertRaises(ActionRejected):
                    self.desktop.inspect_state(lease)
            self.observer.inspect_state.return_value = {**normal, "truncated": True, "focused_element": focus}
            self.assertEqual(self.desktop.inspect_state(lease)["focused_element"], focus)
        finally:
            current_step.reset(token)

    def test_title_transition_to_sensitive_blocks_existing_automatic_receipt(self):
        self.enable()
        self.desktop.start_request("text_bar_observe")
        token = current_step.set(self.step)
        try:
            lease = self.desktop.select(expected_window=self.window)["lease"]
            self.observer.window_info.return_value = dict(self.window, title="Checkout")
            with self.assertRaises(ActionRejected):
                self.desktop._grant(lease)
        finally:
            current_step.reset(token)

    def test_exact_nested_passive_label_or_icon_allowed_only_inside_expected_button(self):
        normal = self.control(name="Show details")
        label = self.control(name="Show details", control_type="Text", runtime_id=[9,2], passive_descendant=True)
        icon = self.control(name="Info", control_type="Image", runtime_id=[9,3], passive_descendant=True)
        self.assertIsNone(self.desktop._trusted_pointer_risk(self.window, [label, icon, normal], None,
                                                           expected_control=normal))
        for path, expected in (([label,normal],None), ([dict(label,passive_descendant=False),normal],normal),
                               ([dict(icon,control_type="Button"),normal],normal),
                               ([dict(label,name="Credit card number"),normal],normal),
                               ([dict(label,password=True),normal],normal),
                               ([label,normal,dict(normal)],normal)):
            with self.subTest(path=path):
                self.assertEqual(self.desktop._trusted_pointer_risk(self.window,path,None,expected_control=expected),
                                 "sensitive_actions")

    def test_passive_provider_proof_rejects_independent_pattern_and_unknown_metadata(self):
        from open_computeruse.windows import _passive_hit_descendant
        from open_computeruse.semantic_policy import foreground_hit_signature
        label = self.control(control_type="Text", name="Help")
        uia = SimpleNamespace()
        names = ("Invoke", "Toggle", "ExpandCollapse", "SelectionItem", "Value", "RangeValue", "Scroll",
                 "Transform", "Dock", "Window", "LegacyIAccessible")
        for i, name in enumerate(names):
            setattr(uia, "UIA_Is" + name + "PatternAvailablePropertyId", i+1)
        provider = Mock(CurrentIsKeyboardFocusable=False, CurrentHasKeyboardFocus=False)
        provider.GetCurrentPropertyValue.return_value = False
        self.assertTrue(_passive_hit_descendant(provider, label, uia))
        provider.GetCurrentPropertyValue.side_effect = lambda prop: prop == uia.UIA_IsInvokePatternAvailablePropertyId
        self.assertFalse(_passive_hit_descendant(provider, label, uia))
        provider.GetCurrentPropertyValue.side_effect = None
        provider.CurrentIsKeyboardFocusable = True
        self.assertFalse(_passive_hit_descendant(provider, label, uia))
        provider.CurrentIsKeyboardFocusable = False
        del uia.UIA_IsTogglePatternAvailablePropertyId
        self.assertFalse(_passive_hit_descendant(provider, label, uia))
        self.assertNotEqual(foreground_hit_signature([dict(label, passive_descendant=True)]),
                            foreground_hit_signature([dict(label, passive_descendant=False)]))

    def test_profile_does_not_skip_mcp_application_gate(self):
        self.enable()
        self.desktop.start_request("MCP tool")
        result = self.desktop.select(expected_window=self.window)
        self.assertFalse(self.desktop._grant(result["lease"]).trusted_sidekick)
        self.desktop._approve_application.assert_called_once()

    def test_mismatched_owner_or_target_never_enters_profile(self):
        self.enable()
        token = current_step.set(self.step)
        try:
            self.desktop.transport = "different-remote-transport"
            self.assertFalse(self.desktop._local_pinned_sidekick(self.window, False))
            self.desktop.transport = self.step.owner
            self.assertFalse(self.desktop._local_pinned_sidekick(self.window, True))
            self.assertFalse(self.desktop._local_pinned_sidekick(dict(self.window,pid=100), False))
        finally:
            current_step.reset(token)


class LocalSidekickTrustUiContract(unittest.TestCase):
    def test_nine_locales_and_existing_guide_choice(self):
        from open_computeruse.approval_locale import TEXT, trusted_sidekick_text
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual(len(TEXT), 9)
        for locale in TEXT:
            values = json.loads((repo/"desktop"/"locales"/(locale+".json")).read_text(encoding="utf-8"))
            with self.subTest(locale=locale):
                action, target, detail = trusted_sidekick_text(locale)
                self.assertEqual(action, values["grants.trusted_sidekick"])
                self.assertEqual(detail, values["grants.trusted_sidekick_help"])
                self.assertTrue(target and values["sidekick.guide_trusted_sidekick_hint"])
        page = (repo/"desktop/SidekickPage.cs").read_text(encoding="utf-8")
        window = (repo/"desktop/GrantsWindow.cs").read_text(encoding="utf-8")
        self.assertIn("TrustedSidekickRequested", page)
        self.assertIn("next.GuideAutoExecuteLowRisk = true", page)
        self.assertIn("next.GuideAutoExecuteLowRisk = false", page)
        self.assertIn("trustedSidekick.IsChecked = confirmedTrustedSidekick ?? false", window)
        self.assertIn("RenderEntries(actual)", window)
        self.assertIn("RenderTrustedSidekick(data)", window)
