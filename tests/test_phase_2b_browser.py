import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, patch

from open_computeruse.browser import BrowserError, IsolatedBrowser
from open_computeruse.browser_executor import BrowserExecutors, IsolatedLease
from open_computeruse.browser_routing import BrowserRoutes
from open_computeruse.core import Controls
from open_computeruse.desktop import Desktop, ActionRejected
from open_computeruse.full_access import apply_tab_settings, load_settings
from open_computeruse.tab_settings import diagnose
from open_computeruse.recovery import recovery_text
from open_computeruse.tab_bridge import RealTabBridge
from open_computeruse.tab_leases import TabError


ORIGIN = "https://example.com"


def paired():
    bridge = RealTabBridge([ORIGIN], Path("unused"))
    key = bridge.leases.offer("task", "client", "window", ORIGIN, time.monotonic() + 60, "transport")
    lease = bridge.leases.claim(key, "connection", 17, ORIGIN, "first-document")
    return bridge, lease


def recovery(code):
    lines = recovery_text(code, "redacted", tool="browser_isolated_navigate").splitlines()
    return json.loads(next(line.removeprefix("Recovery: ") for line in lines if line.startswith("Recovery: ")))


class TabSetup(TestCase):
    def test_each_missing_prerequisite_is_reported_independently(self):
        config = dict(tool_profile="gemini_v1_real_tab", real_tab_allowed_origins=[ORIGIN])
        for field, label in (("tool_profile", "profile"), ("real_tab_allowed_origins", "origins"),
                             ("registration", "host")):
            state = diagnose({k: v for k, v in config.items() if k != field}, field != "registration")
            self.assertEqual([k for k in ("profile", "origins", "host") if not state[k]], [label])
        self.assertTrue(diagnose(config, True, "lean")["override"])

    def test_frozen_allowlist_is_required_even_in_full_access(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for origins in (None, (), ("https://*.example.com",), ("https://example.com/path",),
                            ("http://example.com",), ("https://example.com:444",), (ORIGIN,) * 33):
                with self.assertRaises(ValueError):
                    RealTabBridge(origins, root)
            self.assertEqual(RealTabBridge((ORIGIN,), root).origins, {ORIGIN})
            path = root / "tabs.toml"
            path.write_text('tool_profile = "gemini_v1_real_tab"', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_settings(path, root / "ordinary")
            path.write_text('data_roots = ["C:/"]', encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_tab_settings({}, path)

    def test_read_grants_are_bound_to_the_tab_origin(self):
        desktop = Mock()
        grant = Mock(application=("browser", "digest"))
        Controls._authorize_tab_read(Mock(desktop=desktop), "task", grant, ORIGIN)
        options = desktop._authorize_scope.call_args.kwargs
        self.assertEqual(options, dict(session="task", application=grant.application, risk="L1", boundary="Browser real_tab " + ORIGIN))

    def test_click_prompts_even_when_sensitive_scope_is_selected(self):
        bridge, lease = paired()
        with patch.object(bridge, "rpc", return_value={
            "title": "Sample", "elements": [{"element_ref": "e1", "role": "button", "name": "Save record"}]
        }):
            snap = bridge.snapshot(lease)
        controls = Mock()
        controls.tab_bridge = bridge
        desktop = controls.desktop
        desktop.transport = lease.transport
        desktop.scopes.enabled = False
        desktop.approval_settings.scope_only = True
        desktop._approval_lock = threading.Lock()
        desktop.approve.side_effect = lambda *a, **kw: Desktop.approve(desktop, *a, **kw)
        with patch("open_computeruse.desktop.confirm", return_value=False) as confirm:
            with self.assertRaises(ActionRejected):
                Controls.fixture_tab_action(controls, "click", snap["snapshot_id"], "e1")
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(confirm.call_args.args[3], "L3")
            self.assertIn("Save record", confirm.call_args.args[2])
            desktop.click_fixture_tab.assert_not_called()


class BrowserTracks(TestCase):
    def test_kind_and_owner_are_server_records(self):
        _, tab = paired()
        isolated, real = object(), object()
        executors = BrowserExecutors(isolated, real)
        self.assertIs(executors.resolve(tab, tab.token, "client"), real)
        self.assertIs(executors.resolve(IsolatedLease("old", "task", "client"), "old", "client"), isolated)
        self.assertIsNone(executors.resolve(tab, tab.token, "different"))
        self.assertIsNone(executors.resolve(tab, "isolated", "client"))

    def test_same_origin_preserves_lease_and_rejects_old_snapshot(self):
        bridge, lease = paired()
        with patch.object(bridge, "rpc", return_value={
            "title": "Sample", "elements": [{"element_ref": "e1", "role": "button", "name": "Expand"}]
        }):
            snapshot = bridge.snapshot(lease)
        bridge.message("connection", {"type": "document_lost", "tab": 17, "origin": ORIGIN})
        self.assertIsNone(bridge.leases.current().document)
        bridge.message("connection", {
            "type": "document_ready", "tab": 17, "origin": ORIGIN, "document": "new-document",
        })
        new = bridge.leases.current()
        self.assertEqual((new.token, new.tab, new.origin), (lease.token, lease.tab, lease.origin))
        self.assertGreater(new.generation, lease.generation)
        with self.assertRaisesRegex(TabError, "stale_observation"):
            bridge.check_snapshot(new, snapshot["snapshot_id"], "e1")
        hint = recovery_text("stale_observation", "stale", tool="browser_real_tab_click")
        self.assertIn('"next":"browser_real_tab_snapshot"', hint)

    def test_cross_origin_and_other_session_cannot_reuse_lease(self):
        bridge, lease = paired()
        with self.assertRaisesRegex(TabError, "tab_lease_revoked"):
            bridge.leases.owned(lease.token, "client", "other")
        with self.assertRaisesRegex(TabError, "tab_lease_revoked"):
            bridge.leases.document_changed("connection", 17, "https://other.example")
        with self.assertRaisesRegex(TabError, "tab_lease_revoked"):
            bridge.leases.current()

    def test_owned_native_dialog_pauses_until_explicit_fresh_snapshot(self):
        bridge, lease = paired()
        controls = Mock()
        controls.tab_bridge = bridge
        controls.desktop.transport = lease.transport
        controls.desktop._grant.return_value.window = {"hwnd": 22}
        controls.observer.foreground_window.return_value = {
            "hwnd": 33, "owner_hwnd": 22, "class_name": "#32770", "process": "chrome.exe",
        }
        waiting = Controls.real_tab_action(controls, "click", lease.token, "transport", "old", "e1")
        self.assertEqual(waiting["state"], "waiting_for_user")
        controls.fixture_tab_action.assert_not_called()
        controls.observer.foreground_window.return_value = {"hwnd": 22}
        self.assertEqual(Controls.real_tab_action(controls, "snapshot", lease.token, "transport")["state"],
                         "waiting_for_user")
        controls.fixture_tab_action.return_value = {"snapshot_id": "fresh"}
        self.assertEqual(Controls.real_tab_action(controls, "snapshot", lease.token, "transport", resume=True),
                         {"snapshot_id": "fresh"})
        self.assertIsNone(bridge.waiting_token)


class RoutesAndRecovery(TestCase):
    def test_routing_is_exact_and_frozen(self):
        routes = {"example.com": "research", "other.example": "real_tab"}
        policy = BrowserRoutes(routes, list(routes))
        routes["example.com"] = "changed"
        self.assertEqual(policy.get("https://example.com/doc"), "research")
        self.assertEqual(policy.get("https://other.example/doc"), "real_tab")
        for url in ("https://sub.example.com/doc", "https://example.com:444/", "http://example.com/",
                    "https://foo@example.com/"):
            self.assertIsNone(policy.get(url))
        with self.assertRaises(ValueError):
            BrowserRoutes({"example.com": "research"}, ["other.example"])
        with self.assertRaises(ValueError):
            RealTabBridge(["http://example.com"], Path("unused"))

    def test_structured_http_and_human_recovery(self):
        access = recovery("browser_http_403")
        self.assertEqual(access["http_status"], 403)
        self.assertNotIn("escalation_recommended", access)
        self.assertNotIn("escalation_recommended", recovery("browser_human_verification_required"))
        for code in ("browser_interactive_sign_in_required", "browser_client_certificate_required", "browser_real_tab_route"):
            result = recovery(code)
            self.assertEqual(result["escalation_recommended"], "real_chrome_tab")
            self.assertFalse(result["retryable"])

    def test_navigate_classifies_headers_without_echoing_their_contents(self):
        browser = Mock()
        browser._location.return_value = {"url": ORIGIN + "/"}
        for status, headers, code in (
            (403, {}, "browser_http_403"),
            (403, {"cf-mitigated": "challenge"}, "browser_human_verification_required"),
            (401, {"www-authenticate": "secret realm"}, "browser_interactive_sign_in_required"),
        ):
            with self.subTest(code=code):
                browser._page.goto.return_value = Mock(status=status, headers=headers)
                with self.assertRaises(BrowserError) as result:
                    IsolatedBrowser.navigate(browser, ORIGIN)
                self.assertEqual(result.exception.code, code)
                self.assertNotIn("secret realm", str(result.exception))
