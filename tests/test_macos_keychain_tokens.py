"""Mac Keychain lifecycle and native API contracts, with no real Keychain access."""
from __future__ import annotations

import ctypes
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock

from open_computeruse import full_access_tokens as module
from open_computeruse.full_access_tokens import FullAccessTokenStore, TokenStorageError, KEYCHAIN_BINDING_FILENAME, KEYCHAIN_PENDING_FILENAME, SECRETS_FILENAME, META_FILENAME
from open_computeruse.macos_keychain import KeychainUnavailable, NativeKeychain


class FakeKeychain:
    def __init__(self):
        self.data = {}
        self.read_error = False
        self.write_error = False
        self.noop_write = False
        self.writes = 0

    def read(self, account):
        if self.read_error:
            raise KeychainUnavailable("keychain_unavailable")
        return self.data.get(account)

    def write(self, account, payload):
        self.writes += 1
        if self.write_error:
            raise KeychainUnavailable("keychain_unavailable")
        if not self.noop_write:
            self.data[account] = bytes(payload)


class MacOSTokenStorageTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeKeychain()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        for target, replacement in (("_native_keychain_enabled", lambda: True), ("_macos_keychain_read", self.fake.read), ("_macos_keychain_write", self.fake.write)):
            patcher = patch.object(module, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.audit = []

    def store(self, **kwargs):
        return FullAccessTokenStore(self.state, audit_fn=lambda *a, **k: self.audit.append((a,k)), **kwargs)

    def test_explicit_recovery_marker_blocks_native_issue_and_scoped_auth(self):
        a = self.store()
        tokens = a.ensure_tokens()
        a.set_remote_switch(True, auto_close_hours=8)
        principals = {scope: a.authenticate(("Bearer "+token).encode(), scope, instance="fixture")[0]
                      for scope, token in tokens.items()}
        raw = json.loads(a.meta_path.read_text(encoding="utf-8"))
        raw["credential_recovery_required"] = True
        a.meta_path.write_text(json.dumps(raw), encoding="utf-8")
        b = self.store()
        writes = self.fake.writes
        for store in (a, b):
            with self.assertRaises(TokenStorageError):
                store.ensure_tokens()
            self.assertFalse(store.status()["remote_allowed"])
            for scope, token in tokens.items():
                self.assertIsNone(store.get_token(scope))
                self.assertFalse(store.validate_principal(principals[scope], instance="fixture"))
                for ingress in tokens:
                    self.assertEqual(store.authenticate(("Bearer "+token).encode(), ingress),
                                     (None, "token_storage_unavailable"))
        self.assertEqual(self.fake.writes, writes)
        b.set_remote_switch(False)
        b.revoke("both")
        c = self.store()
        self.assertTrue(c.status()["credential_recovery_required"])
        with self.assertRaises(TokenStorageError):
            c.ensure_tokens()

    def test_recovery_veto_survives_missing_or_damaged_native_metadata(self):
        original_state = self.state
        for damage in ("missing", "bad-utf8", "bad-json", "unknown-marker", "bad-schema"):
            with self.subTest(damage=damage):
                self.state = original_state / damage
                a = self.store()
                tokens = a.ensure_tokens()
                a.set_remote_switch(True, auto_close_hours=1)
                principal = {scope: a.authenticate(("Bearer "+token).encode(), scope, instance="fixture")[0]
                             for scope, token in tokens.items()}
                raw = json.loads(a.meta_path.read_text(encoding="utf-8"))
                raw["credential_recovery_required"] = True
                a.meta_path.write_text(json.dumps(raw), encoding="utf-8")
                self.assertIsNone(a.get_token("local_http"))
                if damage == "missing":
                    a.meta_path.unlink()
                elif damage == "bad-utf8":
                    a.meta_path.write_bytes(b"{\xff}")
                elif damage == "bad-json":
                    a.meta_path.write_text("{damaged", encoding="utf-8")
                else:
                    raw["credential_recovery_required"] = "unknown" if damage == "unknown-marker" else False
                    if damage == "bad-schema":
                        raw["schema_version"] = 999
                    a.meta_path.write_text(json.dumps(raw), encoding="utf-8")
                b = self.store()
                for reader in (a, b):
                    self.assertTrue(reader.status()["credential_recovery_required"])
                    self.assertFalse(reader.status()["remote_allowed"])
                    with self.assertRaises(TokenStorageError):
                        reader.ensure_tokens()
                    for scope, token in tokens.items():
                        self.assertIsNone(reader.get_token(scope))
                        self.assertFalse(reader.validate_principal(principal[scope], instance="fixture"))
                        self.assertEqual(reader.authenticate(("Bearer "+token).encode(), scope),
                                         (None, "token_storage_unavailable"))
                # Exercise explicit close and direct revoke separately.
                if damage == "missing":
                    b.revoke("both")
                else:
                    b.set_remote_switch(False)
                    b.revoke("both")
                c = self.store()
                self.assertTrue(c.status()["credential_recovery_required"])
                self.assertFalse(c.status()["remote_allowed"])
                with self.assertRaises(TokenStorageError):
                    c.ensure_tokens()
                self.assertTrue(all(not row["active"] for row in c.status()["scopes"].values()))
        self.state = original_state

    def test_native_first_binding_locked_absence_and_interrupted_initialization(self):
        root = self.state
        self.state = root / "locked"
        self.fake.read_error = True
        a = self.store()
        with self.assertRaises(TokenStorageError):
            a.ensure_tokens()
        self.assertFalse(a.meta_path.exists())
        self.assertFalse(a._binding_path.exists())
        self.assertFalse(a._pending_path.exists())
        self.fake.read_error = False
        self.assertEqual(set(self.store().ensure_tokens()), {"local_http", "public_tunnel"})

        self.state = root / "meta-write"
        with patch.object(FullAccessTokenStore, "_write_meta", side_effect=OSError("fixture crash")):
            a = self.store()
            self.assertFalse(a.meta_path.exists())
            self.assertFalse(a._binding_path.exists())
        self.assertEqual(set(self.store().ensure_tokens()), {"local_http", "public_tunnel"})

        real_write = module._keychain_state_write
        for fail_at in (KEYCHAIN_PENDING_FILENAME, KEYCHAIN_BINDING_FILENAME):
            self.state = root / fail_at
            def fail(path, value):
                if path.name == fail_at:
                    raise OSError("fixture crash")
                return real_write(path, value)
            with patch.object(module, "_keychain_state_write", side_effect=fail):
                a = self.store()
            self.assertTrue(a.meta_path.exists())
            self.assertFalse(a._binding_path.exists())
            b = self.store()
            if fail_at == KEYCHAIN_PENDING_FILENAME:
                self.assertEqual(b.ensure_tokens(), {})
                self.assertEqual(b.status()["token_rotation_required"], ["local_http", "public_tunnel"])
            else:
                with self.assertRaises(TokenStorageError):
                    b.ensure_tokens()
        self.state = root / "complete-unissued"
        a = self.store()
        self.assertTrue(a.meta_path.exists())
        self.assertTrue(a._binding_path.exists())
        self.assertTrue(a._pending_path.exists())
        self.assertEqual(set(self.store().ensure_tokens()), {"local_http", "public_tunnel"})
        self.state = root

    def test_native_prior_scoped_item_cannot_become_first_issue_after_files_missing(self):
        a = self.store()
        old = a.ensure_tokens()
        for path in (a.meta_path, a._binding_path, a._pending_path):
            path.unlink()
        b = self.store()
        self.assertTrue(b.status()["credential_recovery_required"])
        with self.assertRaises(TokenStorageError):
            b.ensure_tokens()
        for scope, token in old.items():
            self.assertIsNone(b.get_token(scope))
            self.assertEqual(b.authenticate(("Bearer "+token).encode(), scope),
                             (None, "token_storage_unavailable"))
        self.assertTrue(self.store().status()["credential_recovery_required"])

    def test_fresh_issue_rotate_restart_domain_isolation_and_no_plaintext(self):
        a = self.store()
        first = a.ensure_tokens()
        self.assertEqual(set(first), {"local_http", "public_tunnel"})
        self.assertFalse((self.state / SECRETS_FILENAME).exists())
        for filename in (KEYCHAIN_BINDING_FILENAME, KEYCHAIN_PENDING_FILENAME, META_FILENAME):
            txt = (self.state / filename).read_text(encoding="utf-8")
            self.assertFalse(any(token in txt for token in first.values()))
        b = self.store()
        self.assertEqual(b.ensure_tokens(), first)
        b.set_remote_switch(True, auto_close_hours=1)
        b.rotate("local_http")
        current = a.get_token("local_http")
        self.assertTrue(current)
        self.assertNotEqual(current, first["local_http"])
        self.assertEqual(a.get_token("public_tunnel"), first["public_tunnel"])
        self.assertIsNone(a.authenticate(f"Bearer {first['local_http']}".encode(), "local_http")[0])
        self.assertIsNone(a.authenticate(f"Bearer {current}".encode(), "public_tunnel")[0])
        self.assertIsNotNone(a.authenticate(f"Bearer {first['public_tunnel']}".encode(), "public_tunnel")[0])
        self.assertEqual(self.store().get_token("local_http"), current)

    def test_keychain_write_failure_revoke_old_value_cannot_revive(self):
        a = self.store()
        first = a.ensure_tokens()
        b = self.store()
        a.set_remote_switch(True, auto_close_hours=1)
        stale = self.fake.data[a._keychain_account]
        self.fake.write_error = True
        with self.assertRaises(TokenStorageError):
            a.revoke("local_http")
        self.assertEqual(self.fake.data[a._keychain_account], stale)
        self.assertIsNone(b.get_token("local_http"))
        self.assertEqual(b.get_token("public_tunnel"), first["public_tunnel"])
        self.assertIn("local_http", b.status()["token_rotation_required"])
        # Explicitly simulate loss of ephemeral in-memory denial at restart.
        module._PROCESS_DENIED.pop(a.state_dir, None)
        self.fake.write_error = False
        restarted = self.store()
        self.assertNotIn("local_http", restarted.ensure_tokens())
        self.assertIsNone(restarted.authenticate(f"Bearer {first['local_http']}".encode(), "local_http")[0])
        self.assertFalse(any(args[0] == "full_access_token_revoke" and args[2] == "success" for args, _ in self.audit))
        restarted.revoke("local_http")
        self.assertIsNone(self.store().get_token("local_http"))
        self.assertEqual(self.store().get_token("public_tunnel"), first["public_tunnel"])

    def test_stale_readback_rotation_and_tampered_keychain_do_not_activate(self):
        a = self.store()
        first = a.ensure_tokens()
        old_payload = self.fake.data[a._keychain_account]
        self.fake.noop_write = True
        with self.assertRaises(TokenStorageError):
            a.rotate("public_tunnel")
        self.fake.noop_write = False
        module._PROCESS_DENIED.pop(a.state_dir, None)
        b = self.store()
        self.assertIsNone(b.get_token("public_tunnel"))
        self.assertEqual(b.get_token("local_http"), first["local_http"])
        b.rotate("public_tunnel")
        rotated = b.get_token("public_tunnel")
        self.assertNotEqual(rotated, first["public_tunnel"])
        self.fake.data[b._keychain_account] = old_payload
        self.assertIsNone(b.get_token("public_tunnel"))
        self.assertEqual(b.get_token("local_http"), first["local_http"])
        self.assertEqual(b.status()["token_storage_error"], "keychain_binding_mismatch")

    def test_keychain_locked_revoke_veto_persists_then_unlocked_scope_independent(self):
        a = self.store()
        first = a.ensure_tokens()
        self.fake.read_error = True
        self.assertIsNone(a.get_token("local_http"))
        self.assertIsNone(a.get_token("public_tunnel"))
        with self.assertRaises(TokenStorageError):
            a.revoke("public_tunnel")
        self.assertEqual(a.status()["token_storage_error"], "token_storage_unavailable")
        self.fake.read_error = False
        module._PROCESS_DENIED.pop(a.state_dir, None)
        b = self.store()
        self.assertIsNone(b.get_token("public_tunnel"))
        self.assertEqual(b.get_token("local_http"), first["local_http"])
        b.revoke("public_tunnel")
        self.assertIsNone(self.store().get_token("public_tunnel"))

    def test_legacy_fallback_and_keychain_never_autoaccepted_or_overwritten(self):
        old = {"local_http":"gcu-fal." + "a"*32, "public_tunnel":"gcu-fap." + "b"*32}
        fallback = json.dumps(old).encode()
        (self.state / SECRETS_FILENAME).write_bytes(fallback)
        self.fake.data["default"] = fallback
        a = self.store()
        self.assertEqual(a.ensure_tokens(), {})
        self.assertEqual(a.status()["token_rotation_required"], ["local_http", "public_tunnel"])
        self.assertEqual(self.fake.writes, 0)
        self.assertEqual((self.state / SECRETS_FILENAME).read_bytes(), fallback)
        self.assertEqual(self.fake.data["default"], fallback)
        a.rotate("local_http")
        new = a.get_token("local_http")
        self.assertTrue(new)
        self.assertNotEqual(new, old["local_http"])
        self.assertIsNone(a.get_token("public_tunnel"))
        self.assertEqual(self.fake.data["default"], fallback)
        self.assertEqual((self.state / SECRETS_FILENAME).read_bytes(), fallback)

    def test_interrupted_binding_and_pending_corruption_do_not_reissue(self):
        a = self.store()
        started = a.ensure_tokens()
        self.assertTrue(started)
        (self.state / KEYCHAIN_BINDING_FILENAME).unlink()
        b = self.store()
        self.assertIsNone(b.get_token("local_http"))
        with self.assertRaises(TokenStorageError):
            b.ensure_tokens()
        self.assertIsNone(b.authenticate(f"Bearer {started['local_http']}".encode(), "local_http")[0])

    def test_metadata_error_after_keychain_write_keeps_target_unusable(self):
        a = self.store()
        original = a.ensure_tokens()
        old_payload = self.fake.data[a._keychain_account]
        with patch.object(a, "_write_meta", side_effect=OSError("fixture failure")):
            with self.assertRaises(TokenStorageError):
                a.rotate("local_http")
        raw_after = self.fake.data[a._keychain_account]
        new_pending_token = json.loads(raw_after)["scopes"]["local_http"]["token"]
        self.assertNotEqual(raw_after, old_payload)
        module._PROCESS_DENIED.pop(a.state_dir, None)
        b = self.store()
        self.assertIsNone(b.get_token("local_http"))
        self.assertIsNone(b.authenticate(f"Bearer {new_pending_token}".encode(), "local_http")[0])
        self.assertEqual(b.get_token("public_tunnel"), original["public_tunnel"])
        self.fake.data[a._keychain_account] = old_payload
        self.assertIsNone(b.authenticate(f"Bearer {original['local_http']}".encode(), "local_http")[0])
        b.rotate("local_http")
        self.assertTrue(b.get_token("local_http"))

    def test_pending_write_failure_native_tombstone_invalidates_old_token(self):
        a = self.store()
        original = a.ensure_tokens()
        old_payload = self.fake.data[a._keychain_account]
        real_write = module._keychain_state_write
        def fail_pending(path, value):
            if path.name == KEYCHAIN_PENDING_FILENAME:
                raise OSError("fixture failure")
            return real_write(path, value)
        with patch.object(module, "_keychain_state_write", side_effect=fail_pending):
            with self.assertRaises(TokenStorageError):
                a.revoke("local_http")
        # The native item can go back to its stale pre-operation bytes; the
        # separately writable binding must still invalidate that generation.
        self.fake.data[a._keychain_account] = old_payload
        module._PROCESS_DENIED.pop(a.state_dir, None)
        b = self.store()
        self.assertIsNone(b.get_token("local_http"))
        self.assertIsNone(b.authenticate(f"Bearer {original['local_http']}".encode(), "local_http")[0])
        self.assertEqual(b.get_token("public_tunnel"), original["public_tunnel"])

    def test_binding_read_failure_revocation_tombstones_native_slot(self):
        a = self.store()
        old = a.ensure_tokens()
        old_payload = self.fake.data[a._keychain_account]
        real_read = module._keychain_state_read
        def fail_binding(path):
            if path.name == KEYCHAIN_BINDING_FILENAME:
                raise PermissionError("fixture")
            return real_read(path)
        with patch.object(module, "_keychain_state_read", side_effect=fail_binding):
            with self.assertRaises(TokenStorageError):
                a.revoke("public_tunnel")
        self.fake.data[a._keychain_account] = old_payload
        module._PROCESS_DENIED.pop(a.state_dir, None)
        b = self.store()
        self.assertIsNone(b.get_token("public_tunnel"))
        self.assertEqual(b.get_token("local_http"), old["local_http"])

    def test_parallel_store_instances_serialize_native_transactions(self):
        a = self.store(); original=a.ensure_tokens(); b=self.store()
        barrier=threading.Barrier(3); errors=[]
        def mutate(store, scope):
            try:
                barrier.wait(timeout=5)
                store.rotate(scope)
            except BaseException as exc:
                errors.append(exc)
        threads=[threading.Thread(target=mutate,args=(a,"local_http")),threading.Thread(target=mutate,args=(b,"public_tunnel"))]
        for t in threads:t.start()
        barrier.wait(timeout=5)
        for t in threads:t.join(5)
        self.assertFalse(errors)
        self.assertTrue(all(not t.is_alive() for t in threads))
        final=self.store()
        for scope in original:
            self.assertTrue(final.get_token(scope))
            self.assertNotEqual(final.get_token(scope), original[scope])


class NativeAPIContractTests(unittest.TestCase):
    def adapter(self):
        api=NativeKeychain.__new__(NativeKeychain)
        api.cf=MagicMock();api.sec=MagicMock()
        api.keys={name:i+1 for i,name in enumerate(("kSecClass","kSecClassGenericPassword","kSecAttrService","kSecAttrAccount","kSecValueData","kSecReturnData","kSecMatchLimit","kSecMatchLimitOne","kSecUseAuthenticationUI","kSecUseAuthenticationUIFail"))}
        api.true=100;api.key_callbacks=200;api.value_callbacks=300
        api.cf.CFDictionaryCreateMutable.return_value=101;api.cf.CFStringCreateWithBytes.return_value=102;api.cf.CFDataCreate.return_value=103
        return api

    def test_native_update_and_add_no_subprocess_and_releases_all_cf_refs(self):
        api=self.adapter();api.sec.SecItemUpdate.return_value=-25300;api.sec.SecItemAdd.return_value=0
        with patch("subprocess.run", side_effect=AssertionError("argv invoked")) as subprocess_run:
            api.write("service","account",b"synthetic-secret")
        subprocess_run.assert_not_called()
        api.sec.SecItemUpdate.assert_called_once();api.sec.SecItemAdd.assert_called_once()
        self.assertGreaterEqual(api.cf.CFRelease.call_count,8)
        self.assertIn((101,api.keys["kSecUseAuthenticationUI"],api.keys["kSecUseAuthenticationUIFail"]),[c.args for c in api.cf.CFDictionarySetValue.call_args_list])
        # Every failure remains an exception, not a missing item.
        api.sec.SecItemUpdate.return_value=-25308
        with self.assertRaises(KeychainUnavailable):api.write("svc","acc",b"fixture")

    def test_native_read_absent_distinct_from_locked_and_copies_data(self):
        api=self.adapter();api.sec.SecItemCopyMatching.return_value=-25300
        self.assertIsNone(api.read("svc","acc"))
        api.sec.SecItemCopyMatching.return_value=-25308
        with self.assertRaises(KeychainUnavailable):api.read("svc","acc")
        raw=ctypes.create_string_buffer(b"synthetic")
        def read(query, result):
            ctypes.cast(result,ctypes.POINTER(ctypes.c_void_p))[0]=ctypes.c_void_p(999)
            return 0
        api.sec.SecItemCopyMatching.side_effect=read
        api.cf.CFGetTypeID.return_value=10;api.cf.CFDataGetTypeID.return_value=10
        api.cf.CFDataGetLength.return_value=9;api.cf.CFDataGetBytePtr.return_value=ctypes.addressof(raw)
        self.assertEqual(api.read("svc","acc"),b"synthetic")
        self.assertTrue(any(getattr(c.args[0],"value",None)==999 for c in api.cf.CFRelease.call_args_list))
