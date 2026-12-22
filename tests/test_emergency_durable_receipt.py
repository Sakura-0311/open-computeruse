"""Emergency receipt tests: synthetic state and ASGI only, no live service."""
import asyncio
import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from starlette.applications import Starlette
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore, TokenStorageError, RemoteSwitchConflict
from open_computeruse.oauth import OAuthServer, OAuthEndpoints, OAuthClient, MCP_SCOPE, _write_oauth_private_bytes
from open_computeruse.server import BearerGate
from open_computeruse.state import LocalState


def fake_controls(store=None):
    c = Controls.__new__(Controls)
    c.stopped = threading.Event()
    c.cancelled = SimpleNamespace(global_event=threading.Event())
    c._control_changed = threading.Condition()
    c.full_access_tokens = store
    c._emergency_stop_listeners = []
    c._emergency_durable_listeners = {}
    c._emergency_durable_results = {}
    c._emergency_finish_lock = threading.Lock()
    c._emergency_cleanup_started = c._emergency_cleanup_ok = False
    c.tab_bridge = c.shell = c.browser = c.loop = None
    c.desktop = SimpleNamespace(authorizations=SimpleNamespace(
        lock=threading.RLock(), task_grants={"fixture":1}, grants={"fixture":1}))
    c.hub = SimpleNamespace(set_emergency_stopped=Mock())
    c._confirm_worker_job_cleanup = Mock(return_value=True)
    c.tailscale_funnel = SimpleNamespace(stop=Mock())
    c.set_active_public_url = Mock()
    c.dispatcher = SimpleNamespace(stop_all=Mock(return_value=0))
    c.worker = SimpleNamespace(submit=Mock())
    c.state = SimpleNamespace(audit=Mock())
    return c


class DurableReceiptTests(unittest.TestCase):
    def test_remote_failure_cannot_reopen_local_and_duplicate_retries_only_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory), use_os_keychain=False)
            tokens = store.ensure_tokens()
            store.set_remote_switch(True, auto_close_hours=1)
            c = fake_controls(store)
            oauth = Mock()
            c.add_emergency_durable_listener("oauth_revoke", oauth)
            c.add_emergency_durable_listener("remote_close", store.emergency_close)
            with patch.object(store, "_write_meta", side_effect=OSError("fixture disk failure")):
                receipt = c.stop()
            self.assertTrue(receipt["local_stopped"])
            self.assertTrue(c.cancelled.global_event.is_set())
            self.assertEqual(receipt["durable_outcomes"], {"oauth_revoke":"confirmed","remote_close":"failed"})
            self.assertFalse(receipt["ok"])
            self.assertFalse(receipt["restart_safe"])
            self.assertTrue(receipt["retry_stop_before_restart"])
            self.assertEqual(store.is_remote_allowed(), (False,"remote_access_disabled"))
            with self.assertRaises(RemoteSwitchConflict): store.set_remote_switch(True,auto_close_hours=1)
            self.assertTrue(FullAccessTokenStore(Path(directory),use_os_keychain=False).is_remote_allowed()[0])
            self.assertTrue(c.stop()["ok"])
            oauth.assert_called_once()
            c._confirm_worker_job_cleanup.assert_called_once()
            reopened = FullAccessTokenStore(Path(directory),use_os_keychain=False)
            self.assertFalse(reopened.is_remote_allowed()[0])
            self.assertEqual(reopened.get_token("local_http"),tokens["local_http"])
            self.assertEqual(reopened.get_token("public_tunnel"),tokens["public_tunnel"])
            self.assertTrue(c.stop()["ok"])

    def test_remote_write_ack_without_actual_disk_change_not_confirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            store=FullAccessTokenStore(Path(directory),use_os_keychain=False)
            store.ensure_tokens();store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(store);c.add_emergency_durable_listener("remote_close",store.emergency_close)
            with patch.object(store,"_write_meta",return_value=None):
                self.assertFalse(c.stop()["restart_safe"])
            self.assertTrue(FullAccessTokenStore(Path(directory),use_os_keychain=False).is_remote_allowed()[0])
            self.assertTrue(c.stop()["restart_safe"])

    def test_remote_lock_failure_local_veto_immediate_and_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FullAccessTokenStore(Path(directory),use_os_keychain=False)
            store.ensure_tokens();store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(store);c.add_emergency_durable_listener("remote_close",store.emergency_close)
            ready, release = threading.Event(), threading.Event()
            def holder():
                with store._lock:
                    ready.set();release.wait(3)
            t=threading.Thread(target=holder);t.start()
            try:
                self.assertTrue(ready.wait(2))
                c.latch_stop()
                self.assertTrue(c.stopped.is_set() and c.cancelled.global_event.is_set())
                self.assertFalse(store.is_remote_allowed()[0])
                self.assertEqual(c.stop()["durable_outcomes"]["remote_close"],"failed")
            finally:
                release.set();t.join()
            self.assertTrue(c.stop()["ok"])

    def test_duplicate_while_writer_running_reports_pending(self):
        c=fake_controls()
        entered,release=threading.Event(),threading.Event()
        def blocked():
            entered.set()
            if not release.wait(3):raise RuntimeError("fixture timed out")
        c.add_emergency_durable_listener("oauth_revoke",blocked)
        results=[]
        t=threading.Thread(target=lambda:results.append(c.stop()));t.start()
        try:
            self.assertTrue(entered.wait(2))
            r=c.stop()
            self.assertTrue(r["local_stopped"]);self.assertFalse(r["ok"])
            self.assertEqual(r["durable_outcomes"]["oauth_revoke"],"pending")
        finally:
            release.set();t.join()
        self.assertTrue(results[0]["ok"])


class OAuthDurableTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.state=LocalState(self.root)
        self.url="https://fixture.invalid/mcp"
    def make(self,mode="full"):
        return OAuthServer(OAuthEndpoints.from_public_url(self.url),state=self.state,access_mode=mode,
            clients_path=self.root/"clients.json",access_tokens_path=self.root/"access.json",
            refresh_tokens_path=self.root/(mode+".dpapi"),cimd_fetcher=lambda _:None)
    def issue(self,server,name):
        with server._lock:
            server._clients[name]=OAuthClient(name,("http://127.0.0.1:9999/cb",),"Fixture",issuer=server.endpoints.issuer)
            self.assertTrue(server._save_persisted_clients_locked())
        response=server._issue_token_pair(name,MCP_SCOPE,self.url,"family-"+name)
        self.assertEqual(response.status_code,200)
        return json.loads(response.body)
    def bearer(self,pair):
        return ("Bearer "+pair["access_token"]).encode()
    def assert_revoked(self,server,pair,name):
        self.assertIsNone(server.authenticate_bearer(self.bearer(pair)))
        self.assertEqual(server._exchange_refresh_token({"refresh_token":pair["refresh_token"],"client_id":name}).status_code,400)

    def test_marker_rejects_stale_disk_restore_and_keeps_safe_and_new_tokens(self):
        old=self.make();pair=self.issue(old,"old")
        safe=self.make("safe");safe_pair=self.issue(safe,"safe")
        access_before=(self.root/"access.json").read_bytes()
        refresh_before=(self.root/"full.dpapi").read_bytes()
        stale=self.make()
        old.revoke_all_sessions()
        self.assertIsNone(stale.authenticate_bearer(self.bearer(pair)))
        # Simulate a stale writer resurrecting the old bytes after completed revocation.
        _write_oauth_private_bytes(self.root/"access.json",access_before)
        _write_oauth_private_bytes(self.root/"full.dpapi",refresh_before)
        restarted=self.make();self.assert_revoked(restarted,pair,"old")
        self.assertIsNotNone(self.make("safe").authenticate_bearer(self.bearer(safe_pair)))
        new_pair=self.issue(restarted,"new")
        self.assertIsNotNone(self.make().authenticate_bearer(self.bearer(new_pair)))
        old.revoke_all_sessions()  # Retry must not advance newer generation or destroy its credentials.
        fresh=self.make()
        self.assertIsNotNone(fresh.authenticate_bearer(self.bearer(new_pair)))
        self.assertEqual(fresh._exchange_refresh_token({"refresh_token":new_pair["refresh_token"],"client_id":"new"}).status_code,200)

    def test_legacy_records_without_epoch_are_not_resurrected_after_stop(self):
        from open_computeruse.state import dpapi
        old=self.make();pair=self.issue(old,"old")
        access=self.root/"access.json";refresh=self.root/"full.dpapi"
        access_doc=json.loads(access.read_bytes());refresh_rows=json.loads(dpapi(refresh.read_bytes(),protect=False))
        for row in access_doc["tokens"]+refresh_rows:
            row.pop("emergency_epoch",None)
        _write_oauth_private_bytes(access,json.dumps(access_doc).encode())
        _write_oauth_private_bytes(refresh,dpapi(json.dumps(refresh_rows).encode(),protect=True))
        legacy_access,legacy_refresh=access.read_bytes(),refresh.read_bytes()
        upgraded=self.make()
        self.assertIsNotNone(upgraded.authenticate_bearer(self.bearer(pair)))
        self.assertIn(pair["refresh_token"],upgraded._refresh_tokens)
        upgraded.revoke_all_sessions()
        _write_oauth_private_bytes(access,legacy_access);_write_oauth_private_bytes(refresh,legacy_refresh)
        self.assert_revoked(self.make(),pair,"old")

    def test_malformed_marker_fails_closed_and_cannot_silently_clear(self):
        old=self.make();pair=self.issue(old,"old")
        _write_oauth_private_bytes(old._emergency_veto_path,b"not valid")
        self.assertIsNone(old.authenticate_bearer(self.bearer(pair)))
        new=self.make()
        self.assertIsNone(new.authenticate_bearer(self.bearer(pair)))
        with self.assertRaises(OSError):new.revoke_all_sessions()
        self.assertEqual(old._emergency_veto_path.read_bytes(),b"not valid")

    def test_oauth_marker_lock_contention_fails_receipt_then_retry(self):
        from open_computeruse.oauth import _DCR_STORE_LOCK
        old=self.make();pair=self.issue(old,"old")
        c=fake_controls();c.add_emergency_durable_listener("oauth_revoke",old.revoke_all_sessions)
        with _DCR_STORE_LOCK:
            receipt=c.stop()
        self.assertFalse(receipt["restart_safe"])
        self.assertIsNone(old.authenticate_bearer(self.bearer(pair)))
        self.assertTrue(c.stop()["restart_safe"])
        self.assert_revoked(self.make(),pair,"old")

    def test_marker_or_cleanup_failure_never_reports_durable_success(self):
        for failing_name in ("access.json.full-stop.json","access.json","full.dpapi"):
            with self.subTest(failing=failing_name):
                old=self.make();pair=self.issue(old,"old")
                c=fake_controls();c.add_emergency_durable_listener("oauth_revoke",old.revoke_all_sessions)
                remote=Mock();c.add_emergency_durable_listener("remote_close",remote)
                def fail_one(path,data):
                    if path.name==failing_name: raise OSError("synthetic write failure")
                    return _write_oauth_private_bytes(path,data)
                with patch("open_computeruse.oauth._write_oauth_private_bytes",side_effect=fail_one):
                    receipt=c.stop()
                self.assertFalse(receipt["ok"])
                self.assertEqual(receipt["durable_outcomes"],{"oauth_revoke":"failed","remote_close":"confirmed"})
                self.assertIsNone(old.authenticate_bearer(self.bearer(pair)))
                if failing_name!="access.json.full-stop.json":
                    self.assert_revoked(self.make(),pair,"old")  # marker confirmed, despite cleanup failure
                else:
                    # Total marker-write failure cannot claim durable restart
                    # protection: old disk records still exist. Operator sees
                    # the explicit do-not-restart receipt and must retry.
                    self.assertFalse(receipt["restart_safe"])
                    self.assertTrue(receipt["retry_stop_before_restart"])
                    self.assertIsNotNone(self.make().authenticate_bearer(self.bearer(pair)))
                self.assertTrue(c.stop()["ok"]);remote.assert_called_once()
                self.assert_revoked(self.make(),pair,"old")


class DisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_http_wait_does_not_cancel_stop_and_duplicate_gets_receipt(self):
        c=fake_controls();entered,release,finished=threading.Event(),threading.Event(),threading.Event()
        def durable():
            entered.set();release.wait(3);finished.set()
        c.add_emergency_durable_listener("oauth_revoke",durable)
        gate=BearerGate(Starlette(),Starlette(),"fixture",["localhost:1234"],[],lambda *_:None,
            hub_local_token="fixture-admin",admin_emergency_stop_handler=c.stop,admin_emergency_latch_handler=c.latch_stop)
        scope={"type":"http","method":"POST","path":"/_hub/admin/emergency-stop","client":("127.0.0.1",10),
               "headers":[(b"host",b"localhost:1234"),(b"authorization",b"Bearer fixture-admin")]}
        sent=[]
        async def receive():return {"type":"http.disconnect"}
        async def send(message):sent.append(message)
        task=asyncio.create_task(gate(scope,receive,send))
        try:
            for _ in range(100):
                if entered.is_set():break
                await asyncio.sleep(0.01)
            self.assertTrue(c.stopped.is_set() and entered.is_set())
            await gate(scope,receive,send)
            self.assertEqual(sent[0]["status"],503)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        finally:release.set()
        self.assertTrue(await asyncio.to_thread(finished.wait,2))
        # Stop may still be finishing the receipt; retry only pending/failed.
        for _ in range(100):
            if c.emergency_stop_receipt()["ok"]:break
            await asyncio.sleep(0.01)
        sent.clear();await gate(scope,receive,send)
        self.assertEqual(sent[0]["status"],200)


    async def test_latch_rejects_public_scoped_legacy_oauth_before_storage_confirms(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=FullAccessTokenStore(root,use_os_keychain=False)
            tokens=store.ensure_tokens();store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(store);active=FullAccess.issue()
            oauth=OAuthServer(OAuthEndpoints.from_public_url("https://fixture.invalid/mcp"),
                state=LocalState(root),access_mode="full",clients_path=root/"clients.json",
                access_tokens_path=root/"access.json",refresh_tokens_path=root/"full.dpapi",
                stop_check=c.stopped.is_set)
            with oauth._lock:
                oauth._clients["fixture"]=OAuthClient("fixture",("http://127.0.0.1:9999/cb",),"Fixture",issuer=oauth.endpoints.issuer)
                self.assertTrue(oauth._save_persisted_clients_locked())
            pair=json.loads(oauth._issue_token_pair("fixture",MCP_SCOPE,oauth.endpoints.resource,"fixture-family").body)
            c.latch_stop()
            async def should_not_dispatch(*args):raise AssertionError("remote work dispatched after stop")
            gate=BearerGate(Starlette(),Starlette(),"fixture",["localhost:1234"],[],lambda *_:None,
                full_access=active,full_access_tokens=store,oauth=oauth)
            gate.app=gate.google_app=should_not_dispatch
            for credential in (tokens["public_tunnel"],active.local_credential(),pair["access_token"]):
                sent=[]
                async def receive():return {"type":"http.request","body":b"{}"}
                async def send(message):sent.append(message)
                await gate({"type":"http","method":"POST","path":"/mcp","client":("127.0.0.1",10),
                    "headers":[(b"host",b"localhost:1234"),(b"x-forwarded-for",b"192.0.2.1"),
                        (b"authorization",("Bearer "+credential).encode()),(b"accept",b"application/json, text/event-stream")]},
                    receive,send)
                self.assertEqual(sent[0]["status"],403)
            # A newly constructed store before durable close still sees old disk
            # state, demonstrating precisely why the receipt warns not to restart.
            self.assertTrue(FullAccessTokenStore(root,use_os_keychain=False).is_remote_allowed()[0])
