"""Windows DPAPI scope-store regression tests using synthetic isolated state only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
import sys
import unittest
from unittest.mock import patch

from open_computeruse.scope_store import Scope, ScopeStore


@unittest.skipUnless(os.name == "nt", "Real DPAPI requires Windows")
class ScopePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="ocu-scope-unit-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ScopeStore(self.root)
        self.scope = Scope(str(Path(sys.executable).resolve()), "a" * 64,
                           "observe", "L1", "synthetic-fixture", "foreground")

    def approve(self, scope=None, session="s", duration="30d", store=None):
        return (store or self.store).resolve(
            scope or self.scope, session, lambda _: duration, lambda: None, "fixture")

    def test_disabled_default_and_disable_revokes_effect(self):
        with self.assertRaises(PermissionError):
            self.approve()
        self.store.manage("enable")
        grant = self.approve()
        self.store.manage("disable")
        self.assertFalse(self.store.valid(grant))
        with self.assertRaises(PermissionError):
            self.approve()

    def test_exact_scope_and_new_store_instance(self):
        self.store.manage("enable")
        grant = self.approve()
        self.assertEqual(grant["expires"] - grant["created"], 30 * 86400)
        new = ScopeStore(self.root)
        def unexpected(_):
            self.fail("Exact persistent scope should not prompt again")
        actual = new.resolve(self.scope, "other", unexpected, lambda: None, "fixture")
        self.assertEqual(actual["id"], grant["id"])
        for field, value in (("path", str(self.root / "other.exe")), ("sha256", "b" * 64),
                             ("action", "click"), ("risk", "L2"),
                             ("source", "different-fixture"), ("boundary", "background")):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                self.approve(scope=replace(self.scope, **{field: value}), duration=None)

    def test_exact_expiry_boundary(self):
        self.store.manage("enable")
        grant = self.approve()
        with patch("open_computeruse.scope_store.time.time", return_value=grant["expires"]):
            self.assertFalse(self.store.valid(grant))
            with self.assertRaises(PermissionError):
                self.approve(duration=None)

    def test_l3_never_persists(self):
        self.store.manage("enable")
        high = replace(self.scope, action="click", risk="L3")
        for duration in ("session", "7d", "30d", "forever"):
            with self.subTest(duration=duration), self.assertRaises(PermissionError):
                self.approve(scope=high, duration=duration)
        self.assertEqual(self.approve(scope=high, duration="once")["duration"], "once")
        self.assertEqual(self.store.manage()["grants"], [])

    def test_revoke_clear_and_concurrent_revision(self):
        self.store.manage("enable")
        grant = self.approve()
        self.store.manage("revoke", grant["id"])
        self.assertFalse(self.store.valid(grant))
        with self.assertRaises(PermissionError):
            self.approve(duration=None)
        def clear_during_prompt(_):
            self.store.manage("clear")
            return "30d"
        with self.assertRaises(PermissionError):
            self.store.resolve(self.scope, "s", clear_during_prompt, lambda: None, "fixture")
        self.assertEqual(self.store.manage()["grants"], [])

    def test_session_cache_isolated_and_closed(self):
        self.store.manage("enable")
        grant = self.approve(session="a", duration="session")
        self.assertEqual(self.approve(session="a", duration=None)["id"], grant["id"])
        with self.assertRaises(PermissionError):
            self.approve(session="b", duration=None)
        self.store.end_session("a")
        with self.assertRaises(PermissionError):
            self.approve(session="a", duration=None)
        self.assertEqual(self.store.manage()["grants"], [])

    def test_unidentified_nonce_approval_is_once_only(self):
        self.store.manage("enable")
        untrusted = replace(self.scope, source="MCP HTTP unidentified synthetic-nonce")
        self.assertFalse(untrusted.reusable)
        for duration in ("session", "7d", "30d", "forever"):
            with self.subTest(duration=duration), self.assertRaises(PermissionError):
                self.approve(scope=untrusted, duration=duration)
        receipt = self.approve(scope=untrusted, duration="once")
        self.assertTrue(self.store.valid(receipt))
        self.assertEqual(self.store.manage()["grants"], [])
        self.assertEqual(self.store.sessions, {})
        with self.assertRaises(PermissionError):
            self.approve(scope=untrusted, duration=None)

    def test_named_verified_generation_can_still_remember(self):
        self.store.manage("enable")
        verified = replace(self.scope, source="MCP named-client verified-generation")
        stdio = replace(self.scope, source="MCP stdio process-nonce")
        self.assertFalse(stdio.reusable)
        with self.assertRaises(PermissionError):
            self.approve(scope=stdio, duration="30d")
        self.assertTrue(verified.reusable)
        grant = self.approve(scope=verified, duration="30d")
        self.assertEqual(self.approve(scope=verified, duration=None)["id"], grant["id"])
        self.assertEqual(len(self.store.manage()["grants"]), 1)
