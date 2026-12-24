"""Synthetic isolated Windows DPAPI control-console preauthorization tests."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from open_computeruse.console_pregrants import MAX_BYTES, ConsolePregrants
from open_computeruse.scope_store import Scope, ScopeStore
from open_computeruse.state import dpapi


@unittest.skipUnless(os.name == "nt", "Real Windows DPAPI test")
class ConsolePregrantTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ocu-console-pregrant-unit-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = ScopeStore(self.root)
        self.path = self.root / "console-pregrants.dpapi"
        self.now = int(time.time()) - 10
        self.scope = Scope(str(Path(sys.executable).resolve()), "a" * 64, "click", "L2",
                           "MCP synthetic verified nonce", "foreground")
        self.rule = dict(id="a" * 32, action="click", source="sidekick", max_risk="L2",
                         duration="30d", created=self.now, expires=self.now + 30 * 86400)

    def write_store(self, *rules, revision="b" * 32, raw=None):
        plain = raw if raw is not None else json.dumps(dict(version=1, revision=revision, rules=list(rules))).encode()
        self.path.write_bytes(dpapi(plain, protect=True))

    def resolve(self, scope=None, source="sidekick", action=None, prompt=None, store=None, check=None):
        return (store or self.store).resolve(scope or self.scope, "fixture", prompt or Mock(return_value="once"),
                                            check or Mock(), "fixture operation", console_source=source,
                                            console_action=action)

    def test_default_off_and_exact_persisted_rule_with_audit(self):
        self.write_store(self.rule)
        prompt = Mock(return_value="once")
        with self.assertRaises(PermissionError):
            self.resolve(prompt=prompt)
        prompt.assert_not_called()
        self.store.manage("enable")
        check = Mock()
        receipt = self.resolve(prompt=prompt, check=check)
        check.assert_called_once()
        prompt.assert_not_called()
        self.assertEqual(receipt["duration"], "console_pregrant")
        self.assertEqual(receipt["id"], self.rule["id"])
        self.assertEqual(receipt["console_revision"], "b" * 32)
        self.assertEqual(receipt["console_action"], "click")
        self.assertEqual(receipt["console_source"], "sidekick")
        self.assertTrue(self.store.valid(receipt))
        self.assertTrue(ScopeStore(self.root).valid(receipt))
        next_receipt = self.resolve(store=ScopeStore(self.root), prompt=prompt)
        self.assertEqual(next_receipt["id"], receipt["id"])
        self.assertEqual(self.store.manage()["grants"], [])
        audit = json.loads(self.store.audit.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(audit["operation"], "fixture operation")
        self.assertEqual(audit["path"], self.scope.path)
        self.assertEqual(audit["sha256"], self.scope.sha256)
        self.assertEqual(audit["source"], self.scope.source)
        self.assertEqual(audit["console_source"], "sidekick")
        self.assertEqual(audit["console_action"], "click")
        self.assertEqual(audit["console_max_risk"], "L2")

    def test_absent_unknown_mismatch_and_high_requires_explicit_rule(self):
        self.store.manage("enable")
        for source in (None, "unknown", "MCP HTTP unidentified", "local_stdio"):
            prompt = Mock(return_value="once")
            self.assertEqual(self.resolve(source=source, prompt=prompt)["duration"], "once")
            prompt.assert_called_once()
        self.write_store(self.rule)
        high = replace(self.scope, risk="L3")
        for scope, source in ((self.scope, "local_stdio"), (replace(self.scope, action="input"), "sidekick"),
                              (high, "sidekick")):
            prompt = Mock(return_value="once")
            self.assertEqual(self.resolve(scope, source=source, prompt=prompt)["duration"], "once")
            prompt.assert_called_once()
        self.write_store(dict(self.rule, max_risk="L3", duration="forever", expires=None))
        prompt = Mock(return_value="once")
        self.assertEqual(self.resolve(high, prompt=prompt)["duration"], "console_pregrant")
        prompt.assert_not_called()
        # Reusable legacy L3 still cannot be persisted by the native prompt.
        with self.assertRaises(PermissionError):
            self.resolve(high, source=None, prompt=Mock(return_value="forever"))

    def test_alias_separates_specific_actions_and_preserves_legacy(self):
        self.store.manage("enable")
        broad = replace(self.scope, action="file_write", risk="L3")
        self.write_store(dict(self.rule, action="file_write", max_risk="L3"))
        for control_action in ("file_delete", "browser_download", "invalid"):
            self.assertEqual(self.resolve(broad, action=control_action)["duration"], "once")
        self.write_store(dict(self.rule, action="file_delete", max_risk="L3"))
        receipt = self.resolve(broad, action="file_delete")
        self.assertEqual(receipt["console_action"], "file_delete")
        self.assertEqual(receipt["scope"]["action"], "file_write")
        self.assertTrue(self.store.valid(receipt))
        self.assertEqual(self.resolve(broad, action="browser_download")["duration"], "once")
        self.assertEqual(self.resolve(replace(self.scope, action="observe"), action="file_delete")["duration"], "once")
        self.assertFalse(self.store.valid(dict(receipt, console_action=None)))
        # The alias must not change the existing native/remembered fallback.
        old = replace(broad, risk="L2")
        persistent = self.resolve(old, source=None, prompt=Mock(return_value="30d"))
        self.assertEqual(self.resolve(old, action="browser_download")["id"], persistent["id"])
        clip = replace(self.scope, action="clipboard", risk="L3")
        self.write_store(dict(self.rule, action="clipboard_write", max_risk="L3"))
        self.assertEqual(self.resolve(clip, action="clipboard_read")["duration"], "once")
        self.assertEqual(self.resolve(clip, action="clipboard_write")["duration"], "console_pregrant")

    def test_browser_legacy_aliases_require_exact_l3(self):
        self.store.manage("enable")
        for legacy, explicit in (("file_write", "click"), ("file_write", "input"), ("click", "input")):
            self.write_store(dict(self.rule, action=explicit, max_risk="L3"))
            for risk in ("L1", "L2"):
                scope = replace(self.scope, action=legacy, risk=risk)
                self.assertEqual(self.resolve(scope, action=explicit)["duration"], "once")
            high = replace(self.scope, action=legacy, risk="L3")
            receipt = self.resolve(high, action=explicit)
            self.assertEqual(receipt["duration"], "console_pregrant")
            self.assertTrue(self.store.valid(receipt))
            self.assertFalse(self.store.valid(dict(receipt, scope=dict(receipt["scope"], risk="L2"))))

    def test_missing_file_has_no_lock_or_directory_side_effect(self):
        absent = self.root / "missing-dir"
        self.assertIsNone(ConsolePregrants(absent).read(time.time()))
        self.assertFalse(absent.exists())
        self.store.manage("enable")
        self.assertEqual(self.resolve()["duration"], "once")
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root / "console-pregrants.lock").exists())

    def test_ancestor_reparse_attribute_rejected_before_lock(self):
        import stat
        from types import SimpleNamespace
        ancestor = self.root / "configured-parent"
        folder = ancestor / "nested-state"
        folder.mkdir(parents=True)
        self.write_store(self.rule)
        target = folder / "console-pregrants.dpapi"
        target.write_bytes(self.path.read_bytes())
        original = target.read_bytes()
        real_lstat = Path.lstat
        def fake_lstat(path, *args, **kwargs):
            if path == ancestor:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return real_lstat(path, *args, **kwargs)
        with patch.object(Path, "lstat", fake_lstat):
            self.assertIsNone(ConsolePregrants(folder).read(time.time()))
            with self.assertRaises(OSError):
                ConsolePregrants(folder).clear()
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse((folder / "console-pregrants.lock").exists())

    def test_reparse_ancestor_is_never_read_or_cleared(self):
        parent = self.root / "real-parent"
        target = parent / "nested-state"
        target.mkdir(parents=True)
        expected = target / "console-pregrants.dpapi"
        self.write_store(self.rule)
        expected.write_bytes(self.path.read_bytes())
        link = self.root / "redirected-parent"
        try:
            os.symlink(parent, link, target_is_directory=True)
        except OSError as exc:
            self.skipTest("Directory symlink creation unavailable: " + str(exc))
        original = expected.read_bytes()
        try:
            redirected = ConsolePregrants(link / "nested-state")
            self.assertIsNone(redirected.read(time.time()))
            with self.assertRaises(OSError):
                redirected.clear()
            self.assertEqual(expected.read_bytes(), original)
            self.assertFalse((target / "console-pregrants.lock").exists())
        finally:
            link.rmdir()

    def test_expiry_revoke_revision_and_tampered_rule(self):
        self.store.manage("enable")
        self.write_store(self.rule)
        receipt = self.resolve()
        with patch("open_computeruse.scope_store.time.time", return_value=self.rule["expires"]):
            self.assertFalse(self.store.valid(receipt))
            self.assertEqual(self.resolve()["duration"], "once")
        self.write_store(dict(self.rule, max_risk="L3"))  # even same revision and ID is not same rule
        self.assertFalse(self.store.valid(receipt))
        self.write_store(self.rule, revision="c" * 32)
        self.assertFalse(self.store.valid(receipt))
        receipt = self.resolve()
        self.write_store(revision="d" * 32)
        self.assertFalse(self.store.valid(receipt))
        self.assertEqual(self.resolve()["duration"], "once")

    def test_malformed_dpapi_and_schema_fail_closed_to_prompt(self):
        self.store.manage("enable")
        self.write_store(self.rule)
        receipt = self.resolve()
        for malformed in (dict(self.rule, extra=True), dict(self.rule, expires=None), dict(self.rule, created=True),
                          dict(self.rule, source="unidentified"), dict(self.rule, action="unknown"),
                          dict(self.rule, max_risk="L4"), dict(self.rule, expires=self.rule["expires"] + 1),
                          dict(self.rule, duration="forever"), dict(self.rule, created=self.now + 1000),
                          dict(self.rule, id="A" * 32), dict(self.rule, max_risk=[])):
            self.write_store(malformed)
            self.assertFalse(self.store.valid(receipt))
            self.assertEqual(self.resolve()["duration"], "once")
        for raw in (b'{"version":1,"version":1,"revision":"' + b'b' * 32 + b'","rules":[]}',
                    b'{"version":NaN}', b'[' * 10000, b'x' * (MAX_BYTES + 1), b'\xff'):
            self.write_store(raw=raw)
            self.assertFalse(self.store.valid(receipt))
            self.assertEqual(self.resolve()["duration"], "once")
        self.write_store(self.rule, self.rule)
        self.assertEqual(self.resolve()["duration"], "once")
        self.path.write_bytes(b"not dpapi")
        self.assertFalse(self.store.valid(receipt))
        self.assertEqual(self.resolve()["duration"], "once")

    def test_clear_disable_and_failed_clear_do_not_resurrect(self):
        for operation in ("clear", "disable"):
            self.store.manage("enable")
            self.write_store(self.rule)
            grant = self.resolve()
            self.store.manage(operation)
            self.assertFalse(self.store.valid(grant))
            self.store.manage("enable")
            self.assertEqual(self.resolve()["duration"], "once")
            self.assertEqual(ConsolePregrants(self.root).read(time.time())["rules"], [])
        self.write_store(self.rule)
        grant = self.resolve()
        with patch.object(self.store.console_pregrants, "clear", side_effect=OSError("fixture clear blocked")):
            with self.assertRaises(OSError):
                self.store.manage("clear")
            self.assertTrue(self.store.manage()["console_revoke_pending"])
            self.assertFalse(self.store.valid(grant))
            self.assertEqual(self.resolve()["duration"], "once")
            with self.assertRaises(OSError):
                self.store.manage("enable")
        self.store.manage("enable")
        self.assertFalse(self.store.manage()["console_revoke_pending"])
        self.assertEqual(self.resolve()["duration"], "once")

    def test_corrupt_file_revocation_only(self):
        self.store.manage("enable")
        self.path.write_bytes(b"corrupt old file")
        self.store.manage("clear")
        self.assertEqual(ConsolePregrants(self.root).read(time.time())["rules"], [])
        self.assertEqual(self.resolve()["duration"], "once")


if __name__ == "__main__":
    unittest.main()
