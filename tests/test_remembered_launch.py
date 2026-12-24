"""Synthetic DPAPI and native-prompt mocks, no real application launch."""
from dataclasses import replace
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from open_computeruse import approval
from open_computeruse.desktop_auth import ClientScope, DesktopAuthorizationError
from open_computeruse.scope_auth import ScopedActions
from open_computeruse.scope_store import Scope, ScopeStore

BOUNDARY = "typed-installed-launch:no-args"
LOCAL = "MCP full-access-local_http " + "a"*24

@unittest.skipUnless(os.name == "nt", "Windows DPAPI store")
class RememberedLaunchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ocu-launch-fixture")
        self.addCleanup(tmp.cleanup)
        self.store = ScopeStore(Path(tmp.name))
        self.scope = Scope(str(Path(sys.executable).resolve()), "b"*64, "launch", "L3", LOCAL, BOUNDARY)
        self.store.manage("enable")

    def resolve(self, scope=None, duration="30d", store=None):
        return (store or self.store).resolve(scope or self.scope, "session",
                                             lambda _: duration, lambda: None, "fixture")

    def enable(self):
        with patch.object(approval, "confirm", return_value=True) as confirm:
            state = self.store.manage("enable_remembered_launch")
            self.assertEqual(confirm.call_args.args[-1], "L3")
            self.assertTrue(state["allow_remembered_launch"])

    def test_disabled_and_denial_default_once(self):
        self.assertFalse(self.store.manage()["allow_remembered_launch"])
        for duration in ("session", "7d", "30d", "forever"):
            with self.assertRaises(PermissionError):
                self.resolve(duration=duration)
        with patch.object(approval, "confirm", return_value=False):
            with self.assertRaises(PermissionError):
                self.store.manage("enable_remembered_launch")
        self.assertFalse(self.store.manage()["allow_remembered_launch"])
        self.assertEqual(self.resolve(duration="once")["duration"], "once")

    def test_exact_launch_only_new_store_and_opt_out(self):
        self.enable()
        self.assertFalse(self.scope.reusable) # generic high-risk allowance unchanged
        receipt = self.resolve()
        self.assertEqual(self.resolve(duration=None, store=ScopeStore(self.store.folder))["id"], receipt["id"])
        for changed in (
            replace(self.scope, path=str(self.store.folder/"other.exe")),
            replace(self.scope, sha256="c"*64),
            replace(self.scope, source="MCP full-access-local_http "+"d"*24),
            replace(self.scope, source="MCP full-access-public_tunnel "+"a"*24),
            replace(self.scope, source="MCP full-access-oauth-local_http "+"a"*24),
            replace(self.scope, source="Text bar fixture"),
            replace(self.scope, boundary=""),
            replace(self.scope, action="command"), replace(self.scope, action="file_write"),
        ):
            with self.subTest(changed=changed), self.assertRaises(PermissionError):
                self.resolve(scope=changed, duration=None)
        self.store.manage("disable_remembered_launch")
        self.assertFalse(self.store.valid(receipt))
        self.assertEqual(self.store.manage()["grants"], [])
        self.enable()
        with self.assertRaises(PermissionError):
            self.resolve(duration=None)

    def test_disable_clear_and_revoke(self):
        self.enable()
        first = self.resolve()
        self.store.manage("revoke", first["id"])
        self.assertFalse(self.store.valid(first))
        second = self.resolve()
        self.store.manage("clear")
        self.assertFalse(self.store.valid(second))
        third = self.resolve()
        self.store.manage("disable")
        self.assertFalse(self.store.valid(third))
        self.store.manage("enable")
        self.assertFalse(self.store.manage()["allow_remembered_launch"])
        self.assertFalse(self.store.valid(third))

    def test_consent_revision_race(self):
        def confirm_and_disable(*args):
            self.store.manage("disable_remembered_launch")
            return True
        with patch.object(approval, "confirm", side_effect=confirm_and_disable):
            with self.assertRaises(PermissionError):
                self.store.manage("enable_remembered_launch")
        self.assertFalse(self.store.manage()["allow_remembered_launch"])

    def test_native_reusable_l3_defaults_to_once(self):
        # Mock the window before any live native dialog.
        with patch.object(approval, "_show_confirmation", return_value=approval._FIRST_DURATION) as show:
            self.assertEqual(approval.confirm_scope("fixture", "target", "details", "L3", None, True), "once")
            self.assertTrue(show.call_args.kwargs["default_once"])
            approval.confirm_scope("fixture", "target", "details", "L2", None, True)
            self.assertFalse(show.call_args.kwargs["default_once"])


class LaunchTransportTests(unittest.TestCase):
    def test_verified_local_transport_is_the_only_typed_marker(self):
        for label, instance, verify, expected in (
            ("full-access-local_http", "active", True, BOUNDARY),
            ("full-access-local_http", "other", True, ""),
            ("full-access-local_http", "active", False, ""),
            ("full-access-public_tunnel", "active", True, ""),
            ("full-access-oauth-local_http", "active", True, ""),
            ("full-access", "active", True, ""),
        ):
            with self.subTest(label=label, instance=instance, verify=verify):
                scoped = Mock()
                scoped.full_access.instance = "active"
                scoped._full_task.return_value.bundled_actions = {"app_launch"}
                scoped.transport = ClientScope(label, "generation", instance)
                if not verify:
                    scoped.verify_client = None
                ScopedActions._mcp_scope(scoped, "session", "app_launch", "action", "target", "details",
                                         None, ("C:/fixture.exe", "b"*64), BOUNDARY, True)
                self.assertEqual(scoped._authorize_scope.call_args.kwargs["boundary"], expected)
                self.assertEqual(scoped._authorize_scope.call_args.kwargs["risk"], "L3")
                if expected:
                    scoped.verify_client.assert_called_once_with(scoped.transport)

    def test_revoked_credential_does_not_reach_approval(self):
        scoped = Mock()
        scoped.full_access.instance = "active"
        scoped._full_task.return_value.bundled_actions = {"app_launch"}
        scoped.transport = ClientScope("full-access-local_http", "generation", "active")
        scoped.verify_client.side_effect = DesktopAuthorizationError("revoked")
        with self.assertRaises(DesktopAuthorizationError):
            ScopedActions._mcp_scope(scoped, "session", "app_launch", "action", "target", "details",
                                     None, ("C:/fixture.exe", "b"*64), BOUNDARY, True)
        scoped._authorize_scope.assert_not_called()
