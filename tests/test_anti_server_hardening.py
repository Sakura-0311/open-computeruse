"""Synthetic-only checks for credential publishing and incomplete admin commands."""
import asyncio
import errno
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.responses import Response
from open_computeruse.full_access import FullAccess, _LOG_SCOPE
from open_computeruse.full_access_tokens import FullAccessTokenStore, TokenStorageError
from open_computeruse.oauth import _atomic_write_bytes, _write_oauth_private_bytes
from open_computeruse.private_files import create_private_bytes, read_private_bytes
from open_computeruse.server import BearerGate, _admin_token_action, _CLIENT_STATE_KEY
from open_computeruse.state import LocalState


class IncompleteAdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnected_commands_never_commit(self):
        calls = []
        async def custom(action, body):
            calls.append((action, body))
            return 200, {"ok": True}
        def public(url):
            calls.append(("public", url))
            return {"ok": True}
        gate = BearerGate(Starlette(), Starlette(), "fixture-mcp", ["localhost:1234"], [], lambda *_: None,
                          hub_local_token="fixture-admin", admin_custom_domain_handler=custom,
                          admin_public_url_handler=public)
        async def call(path, messages):
            sent = []
            messages = iter(messages)
            async def receive(): return next(messages)
            async def send(message): sent.append(message)
            await gate({"type": "http", "method": "POST", "path": "/_hub/admin/" + path,
                        "headers": [(b"host", b"localhost:1234"), (b"authorization", b"Bearer fixture-admin")],
                        "client": ("127.0.0.1", 10), "query_string": b""}, receive, send)
            return sent
        for route in ("custom-domain/disable", "custom-domain/configure", "custom-domain/probe", "public-url"):
            for partial in ([], [{"type": "http.request", "body": b"{}", "more_body": True}]):
                self.assertEqual(await call(route, partial + [{"type": "http.disconnect"}]), [])
                self.assertEqual(calls, [])
        # A complete empty object still expresses disable/clear on these routes.
        for route in ("custom-domain/disable", "public-url"):
            sent = await call(route, [{"type": "http.request", "body": b"{}", "more_body": False}])
            self.assertEqual(sent[0]["status"], 200)
        self.assertEqual(calls, [("disable", {}), ("public", None)])


class PrivateCredentialTests(unittest.TestCase):
    def test_atomic_writer_asks_for_0600_at_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic-token.json"
            actual = os.open
            calls = []
            def check(name, flags, mode=0o777, **kwargs):
                if Path(name).parent == path.parent or str(name).startswith(f".{path.name}."):
                    calls.append((flags, mode))
                return actual(name, flags, mode, **kwargs)
            with patch("open_computeruse.oauth.os.open", side_effect=check):
                _atomic_write_bytes(path, b'{"fixture":true}')
            self.assertEqual(path.read_bytes(), b'{"fixture":true}')
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][1], 0o600)
            self.assertTrue(calls[0][0] & os.O_EXCL)
            self.assertEqual(list(path.parent.iterdir()), [path])

    @unittest.skipIf(os.name == "nt", "requires native POSIX file permissions")
    def test_native_posix_create_no_replace_and_refuse_unsafe_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture"
            create_private_bytes(path, b"first")
            create_private_bytes(path, b"second")
            self.assertEqual(read_private_bytes(path), b"first")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            link = path.with_name("alias")
            link.symlink_to(path)
            with self.assertRaises(PermissionError): read_private_bytes(link)
            link.unlink()
            os.link(path, link)
            with self.assertRaises(PermissionError): read_private_bytes(path)
            link.unlink()
            path.chmod(0o644)
            with self.assertRaises(PermissionError): read_private_bytes(path)
            state = LocalState(Path(directory))
            token = state.provision_client_token("spark-web")
            self.assertEqual(state.client_token("spark-web"), token)
            state.client_token_path("spark-web").chmod(0o644)
            self.assertIsNone(state.client_token("spark-web"))
            with self.assertRaises(ValueError): state.provision_client_token("spark-web")
            with self.assertRaises(PermissionError): _write_oauth_private_bytes(path, b"replacement")
            self.assertEqual(path.read_bytes(), b"first")
            insecure = Path(directory) / "insecure"
            insecure.mkdir(mode=0o777)
            insecure.chmod(0o777)
            with self.assertRaises(PermissionError): create_private_bytes(insecure / "token", b"fixture")
            alias = Path(directory) / "parent-link"
            alias.symlink_to(insecure, target_is_directory=True)
            with self.assertRaises(PermissionError): create_private_bytes(alias / "token", b"fixture")


    @unittest.skipIf(os.name == "nt", "requires native POSIX file permissions")
    def test_native_posix_concurrent_provision_no_retry_error_no_reissue(self):
        for _ in range(20):
            with tempfile.TemporaryDirectory() as directory:
                state = LocalState(Path(directory))
                barrier = threading.Barrier(8)
                tokens, exceptions = [], []
                def provision():
                    barrier.wait()
                    try:
                        tokens.append(state.provision_client_token("spark-web"))
                    except Exception as exc:
                        exceptions.append(type(exc).__name__)
                threads = [threading.Thread(target=provision) for _ in range(8)]
                for worker in threads: worker.start()
                for worker in threads: worker.join()
                self.assertEqual(exceptions, [])
                self.assertEqual(len(tokens), 8)
                self.assertEqual(set(tokens), {state.client_token("spark-web")})
                self.assertEqual(state.client_token_path("spark-web").stat().st_mode & 0o777, 0o600)


class TokenLockTests(unittest.TestCase):
    def test_other_thread_lock_is_bounded_and_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            ready, release = threading.Event(), threading.Event()
            def hold():
                with store._lock:
                    ready.set()
                    release.wait(3)
            worker = threading.Thread(target=hold)
            worker.start()
            try:
                self.assertTrue(ready.wait(2))
                started = time.monotonic()
                with self.assertRaises(TokenStorageError): store.status()
                self.assertLess(time.monotonic() - started, 0.8)
            finally:
                release.set(); worker.join()
            self.assertFalse(store.status()["remote_allowed"])

    @unittest.skipUnless(os.name == "nt", "Windows byte-range lock simulation")
    def test_nonblocking_retries_and_busy_failure(self):
        import msvcrt
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            actual = msvcrt.locking
            operations = []
            def busy_then_success(fd, operation, size):
                operations.append(operation)
                if len(operations) <= 2: raise OSError(errno.EACCES, "synthetic busy")
                return actual(fd, operation, size)
            with patch("msvcrt.locking", side_effect=busy_then_success):
                self.assertFalse(store.status()["remote_allowed"])
            self.assertEqual(operations, [msvcrt.LK_NBLCK] * 3 + [msvcrt.LK_UNLCK])
            started = time.monotonic()
            with patch("msvcrt.locking", side_effect=OSError(errno.EACCES, "synthetic busy")):
                with self.assertRaises(TokenStorageError): store.status()
            self.assertLess(time.monotonic() - started, 0.8)
            self.assertFalse(store.status()["remote_allowed"])


class TokenThreadTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_status_does_not_stall_asgi_event_loop(self):
        ready, release = threading.Event(), threading.Event()
        def handler(action, body):
            ready.set()
            if not release.wait(3):
                raise RuntimeError("event loop stalled")
            return 200, {"ok": True}
        gate = BearerGate(Starlette(), Starlette(), "fixture-mcp", ["localhost:1234"], [], lambda *_: None,
                          hub_local_token="fixture-admin", admin_tokens_handler=handler)
        sent = []
        async def receive(): return {"type": "http.request", "body": b"", "more_body": False}
        async def send(message): sent.append(message)
        request = asyncio.create_task(gate({"type": "http", "method": "GET", "path": "/_hub/admin/tokens/status",
                   "headers": [(b"host", b"localhost:1234"), (b"authorization", b"Bearer fixture-admin")],
                   "client": ("127.0.0.1", 10), "query_string": b""}, receive, send))
        try:
            for _ in range(100):
                if ready.is_set(): break
                await asyncio.sleep(0.01)
            self.assertTrue(ready.is_set())
            self.assertFalse(request.done())
        finally:
            release.set()
        await request
        self.assertEqual(sent[0]["status"], 200)


    async def test_busy_store_returns_503_without_rotating_or_claiming_remote_off(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            tokens = store.ensure_tokens()
            before = store.set_remote_switch(True, auto_close_hours=1)
            stopped = []
            dispatched = []
            active = FullAccess.issue()
            async def app(scope, receive, send):
                dispatched.append(scope)
                await Response(status_code=204)(scope, receive, send)
            gate = BearerGate(app, app, "fixture-mcp", ["localhost:1234"], [], lambda *_: None,
                              hub_local_token="fixture-admin", full_access=active, full_access_tokens=store,
                              admin_tokens_handler=lambda action, body: _admin_token_action(store, action, body),
                              admin_emergency_stop_handler=lambda: stopped.append(True) or {"ok": True})
            async def call(path, method="POST", body=None, public=False):
                sent = []
                async def receive(): return {"type": "http.request", "body": json.dumps(body or {}).encode(), "more_body": False}
                async def send(message): sent.append(message)
                auth = tokens["public_tunnel"] if public else "fixture-admin"
                headers = [(b"host", b"localhost:1234"), (b"authorization", ("Bearer " + auth).encode())]
                if public: headers.extend([(b"x-forwarded-for", b"192.0.2.1"), (b"accept", b"application/json, text/event-stream")])
                await gate({"type": "http", "method": method, "path": path, "headers": headers,
                            "client": ("127.0.0.1", 10), "query_string": b""}, receive, send)
                return sent[0]["status"], sent[1].get("body", b"")
            ready, release = threading.Event(), threading.Event()
            def hold():
                with store._lock:
                    ready.set()
                    release.wait(4)
            worker = threading.Thread(target=hold)
            worker.start()
            try:
                self.assertTrue(ready.wait(2))
                status_task = asyncio.create_task(call("/_hub/admin/tokens/status", "GET"))
                await asyncio.sleep(0.02)
                self.assertEqual(await call("/_hub/admin/emergency-stop"), (200, b'{"ok":true}'))
                self.assertEqual(stopped, [True])
                self.assertEqual(await status_task, (503, b'{"error":"token_storage_unavailable"}'))
                for route, body in (("rotate", {"scope":"both"}), ("remote-switch", {"enabled":False})):
                    self.assertEqual(await call("/_hub/admin/tokens/" + route, body=body),
                                     (503, b'{"error":"token_storage_unavailable"}'))
                self.assertEqual(await call("/mcp", body={"id":1,"method":"tools/list"}, public=True),
                                 (503, b'{"error":"token_storage_unavailable"}'))
            finally:
                release.set(); worker.join()
            self.assertEqual(dispatched, [])
            self.assertEqual(store.ensure_tokens(), tokens)
            self.assertEqual(store.status()["remote_generation"], before["remote_generation"])
            self.assertTrue(store.status()["remote_allowed"])  # failed OFF did not claim durable success
            self.assertEqual((await call("/_hub/admin/tokens/remote-switch", body={"enabled":False}))[0], 200)
            self.assertFalse(store.status()["remote_allowed"])

    async def test_worker_auth_inherits_log_scope_and_exact_client_principal(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            credential = store.ensure_tokens()["local_http"]
            active = FullAccess.issue()
            auth = ("Bearer " + credential).encode()
            expected = store.authenticate(auth, "local_http", instance=active.instance)[0]
            contexts, principals = [], []
            real_auth = store.authenticate
            def traced(*args, **kwargs):
                contexts.append((_LOG_SCOPE.get(), threading.get_ident()))
                return real_auth(*args, **kwargs)
            async def app(scope, receive, send):
                principals.append(scope["state"][_CLIENT_STATE_KEY])
                await Response(status_code=204)(scope, receive, send)
            gate = BearerGate(app, app, "fixture-mcp", ["localhost:1234"], [], lambda *_: None,
                              full_access=active, full_access_tokens=store)
            sent = []
            async def receive(): return {"type": "http.request", "body": b'{"id":1,"method":"tools/list"}', "more_body":False}
            async def send(message): sent.append(message)
            with patch.object(store, "authenticate", side_effect=traced):
                await gate({"type":"http","method":"POST","path":"/mcp",
                            "headers":[(b"host",b"localhost:1234"),(b"authorization",auth),(b"accept",b"application/json, text/event-stream")],
                            "client":("127.0.0.1", 10), "query_string":b""},receive,send)
            self.assertEqual(sent[0]["status"], 204)
            self.assertEqual(principals, [expected])
            self.assertEqual(len(contexts),1)
            self.assertIs(contexts[0][0],active)
            self.assertNotEqual(contexts[0][1],threading.get_ident())
            self.assertIsNone(_LOG_SCOPE.get())
