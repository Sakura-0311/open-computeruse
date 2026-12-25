"""Emergency receipt tests: synthetic state and ASGI only, no live service."""
import asyncio
from contextlib import ExitStack
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from starlette.applications import Starlette
from open_computeruse import __main__ as launcher, approval
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore, TokenStorageError, RemoteSwitchConflict
from open_computeruse.oauth import OAuthServer, OAuthEndpoints, OAuthClient, MCP_SCOPE, _write_oauth_private_bytes
from open_computeruse.server import BearerGate, _admin_emergency_stop_receipt, _mcp_emergency_stop_receipt, _REMOTE_STOP_RECEIPT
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
    c._emergency_expected_durable = set()
    c._emergency_released = c._emergency_canceled = 0
    c._emergency_finish_lock = threading.Lock()
    c._emergency_cleanup_started = c._emergency_cleanup_ok = False
    c.tab_bridge = c.shell = c.browser = c.loop = None
    c.desktop = SimpleNamespace(authorizations=SimpleNamespace(
        lock=threading.RLock(), task_grants={"fixture":1}, grants={"fixture":1}))
    c.hub = SimpleNamespace(set_emergency_stopped=Mock(return_value=0),summary=Mock(return_value={"lock_count":0}))
    c.tunnel_extension_status=Mock(return_value={})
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

    def test_expected_unregistered_listener_never_confirms_and_late_registration_retries(self):
        c=fake_controls()
        c.expect_emergency_durable("oauth_revoke");c.expect_emergency_durable("remote_close")
        receipt=c.stop()
        self.assertFalse(receipt["durable_confirmed"])
        self.assertEqual(receipt["durable_outcomes"],{"oauth_revoke":"pending","remote_close":"pending"})
        first,second=Mock(),Mock()
        c.add_emergency_durable_listener("oauth_revoke",first)
        self.assertFalse(c.emergency_stop_receipt()["durable_confirmed"])
        c.add_emergency_durable_listener("remote_close",second)
        self.assertTrue(c.emergency_stop_receipt()["durable_confirmed"])
        first.assert_called_once();second.assert_called_once()

    def test_duplicate_while_writer_running_reports_pending(self):
        c=fake_controls()
        c.hub.set_emergency_stopped.return_value=3
        c.dispatcher.stop_all.return_value=2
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
        self.assertEqual((results[0]["released"],results[0]["canceled"]),(3,2))
        c.stop()
        c.hub.set_emergency_stopped.assert_called_once()
        c.dispatcher.stop_all.assert_called_once()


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

    def test_cleanup_file_not_found_after_initial_read_is_failure(self):
        from open_computeruse.oauth import read_private_bytes
        for filename in ("access.json","full.dpapi"):
            for operation in ("write","readback"):
                with self.subTest(file=filename,operation=operation):
                    old=self.make();self.issue(old,"old")
                    c=fake_controls();c.add_emergency_durable_listener("oauth_revoke",old.revoke_all_sessions)
                    reads=0
                    def read(path):
                        nonlocal reads
                        if path.name==filename:
                            reads+=1
                            if reads==2 and operation=="readback":raise FileNotFoundError("fixture vanished")
                        return read_private_bytes(path)
                    def write(path,data):
                        if path.name==filename and operation=="write":raise FileNotFoundError("fixture write vanished")
                        return _write_oauth_private_bytes(path,data)
                    with patch("open_computeruse.oauth._write_oauth_private_bytes",side_effect=write),patch("open_computeruse.oauth.read_private_bytes",side_effect=read):
                        receipt=c.stop()
                    self.assertFalse(receipt["durable_confirmed"])
                    self.assertTrue(c.stop()["durable_confirmed"])

    def test_initially_missing_oauth_stores_are_valid_empty(self):
        old=self.make()
        self.assertFalse((self.root/"access.json").exists())
        self.assertFalse((self.root/"full.dpapi").exists())
        old.revoke_all_sessions()
        self.assertTrue(old._emergency_veto_path.is_file())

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


class StartupAndLauncherTests(unittest.TestCase):
    def test_hotkey_callback_inside_start_has_both_handlers_and_never_listens(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root=Path(directory)
            store=FullAccessTokenStore(root,use_os_keychain=False)
            store.ensure_tokens();store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(store);c._emergency_expected_durable={"oauth_revoke"};c.shutdown=Mock()
            oauth=Mock()
            def create(*args,**kwargs):
                c.add_emergency_durable_listener("oauth_revoke",oauth)
                c.add_emergency_durable_listener("remote_close",store.emergency_close)
                return object()
            def hotkey_factory(callback,**kwargs):
                def start():
                    self.assertEqual(set(c._emergency_durable_listeners),{"oauth_revoke","remote_close"})
                    callback()  # deterministic Esc before start() returns to launcher
                    return True
                return SimpleNamespace(start=start,close=Mock(return_value=True),accepted_stop=True,label="fixture")
            patches={"operator_token_accepted":True,"unelevated_operator":True,"confirm":True,
                     "WindowsObserver":SimpleNamespace(is_interactive=lambda:True,local_control_console=lambda:400),
                     "load_settings":{"data_roots":[]},"get_app_state_dir":root,"default_state_dir":root,
                     "default_user_data_dir":root,"make_state_directory":root,"Controls":c,
                     "apply_tab_settings":None,"default_hub_runtime_path":root/"runtime.json",
                     "clear_hub_runtime":None}
            for name,value in patches.items():stack.enter_context(patch.object(launcher,name,return_value=value))
            stack.enter_context(patch.object(launcher.sys.stdin,"isatty",return_value=True))
            stack.enter_context(patch.object(launcher.sys.stdout,"isatty",return_value=True))
            stack.enter_context(patch("open_computeruse.full_access_tokens.FullAccessTokenStore",return_value=store))
            stack.enter_context(patch.object(launcher,"create_app",side_effect=create))
            stack.enter_context(patch.object(launcher,"StopHotkey",side_effect=hotkey_factory))
            listen=stack.enter_context(patch.object(launcher,"listen"))
            dialog=stack.enter_context(patch.object(launcher,"show_full_access_credential"))
            with patch.object(store,"ensure_tokens",wraps=store.ensure_tokens) as issue:
                with self.assertRaisesRegex(ValueError,"cancelled before listening"):
                    launcher.serve_full_access(None)
                issue.assert_not_called()
            listen.assert_not_called();dialog.assert_not_called();oauth.assert_called_once()
            self.assertTrue(c.emergency_stop_receipt()["durable_confirmed"])
            self.assertFalse(FullAccessTokenStore(root,use_os_keychain=False).is_remote_allowed()[0])

    def test_launcher_stop_retry_and_eof_stays_stopped_until_confirmed(self):
        for pipe in ("STOP\nSTOP\n",""):
            with self.subTest(pipe=pipe):
                c=fake_controls()
                retry=Mock(side_effect=[OSError("fixture failure"),None])
                c.add_emergency_durable_listener("remote_close",retry)
                server=SimpleNamespace(should_exit=False)
                def wait(_):
                    self.assertTrue(c.stopped.is_set());self.assertFalse(server.should_exit)
                with patch.object(launcher.sys,"stdin",io.StringIO(pipe)),patch.object(launcher.sys,"stderr",io.StringIO()) as err,patch.object(launcher.time,"sleep",side_effect=wait):
                    launcher.watch_launcher_input(server,c)
                    self.assertIn("Do not restart",err.getvalue())
                self.assertTrue(server.should_exit);self.assertTrue(c.emergency_stop_receipt()["durable_confirmed"])
                self.assertEqual(retry.call_count,2)

    def test_audit_failure_cannot_suppress_hotkey_warning(self):
        c=fake_controls();c.add_emergency_durable_listener("oauth_revoke",Mock(side_effect=OSError("fixture")))
        state=SimpleNamespace(audit=Mock(side_effect=OSError("audit fixture")))
        with patch.object(launcher.sys,"stderr",io.StringIO()) as err:
            receipt=launcher.record_local_emergency_stop(c,state)
            self.assertIn("Do not restart",err.getvalue());self.assertIn("audit write failed",err.getvalue())
        self.assertFalse(receipt["audit_confirmed"]);self.assertFalse(receipt["restart_safe"])


    def test_shutdown_wait_is_bounded_and_warns_if_still_unconfirmed(self):
        c=fake_controls();entered,release=threading.Event(),threading.Event()
        def blocked():
            entered.set();release.wait(3)
        c.add_emergency_durable_listener("oauth_revoke",blocked)
        try:
            with patch.object(launcher.sys,"stderr",io.StringIO()) as err:
                started=time.monotonic()
                self.assertFalse(launcher._confirm_stopped_before_shutdown(c,timeout=.05))
                self.assertLess(time.monotonic()-started,.5)
                self.assertTrue(entered.is_set())
                self.assertIn("Do not restart",err.getvalue())
        finally:
            release.set()
        self.assertTrue(launcher._confirm_stopped_before_shutdown(c,timeout=1))

    def test_no_signing_if_latch_arrives_during_in_memory_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=FullAccessTokenStore(root,use_os_keychain=False)
            from open_computeruse.full_access_tokens import _issue_raw_token
            def issue(scope):
                token=_issue_raw_token(scope);store.latch_emergency_close();return token
            with patch("open_computeruse.full_access_tokens._issue_raw_token",side_effect=issue):
                with self.assertRaises(TokenStorageError):store.ensure_tokens()
            self.assertFalse(store.secrets_path.exists());self.assertFalse(store.meta_path.exists())
            store.emergency_close()
            self.assertIsNone(FullAccessTokenStore(root,use_os_keychain=False).get_token("local_http"))


class PublicReceiptStructureTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_admin_wrapper_concurrent_retry_no_duplicate_mutation(self):
        c=fake_controls();c.hub.set_emergency_stopped.return_value=1;c.dispatcher.stop_all.return_value=2
        entered,release=threading.Event(),threading.Event()
        def durable():
            entered.set();release.wait(3)
        c.add_emergency_durable_listener("oauth_revoke",durable)
        state=SimpleNamespace(audit=Mock(side_effect=OSError("fixture audit")))
        gate=BearerGate(Starlette(),Starlette(),"fixture",["localhost:1234"],[],lambda *_:None,
            hub_local_token="fixture-admin",admin_emergency_stop_handler=lambda:_admin_emergency_stop_receipt(c,state),
            admin_emergency_latch_handler=c.latch_stop)
        scope={"type":"http","method":"POST","path":"/_hub/admin/emergency-stop","client":("127.0.0.1",10),
               "headers":[(b"host",b"localhost:1234"),(b"authorization",b"Bearer fixture-admin")]}
        async def call():
            sent=[]
            async def receive():return {"type":"http.disconnect"}
            async def send(message):sent.append(message)
            await gate(scope,receive,send)
            return sent[0]["status"],json.loads(sent[1]["body"])
        task=asyncio.create_task(call())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,2))
            code,receipt=await call()
            self.assertEqual(code,503);self.assertFalse(receipt["durable_confirmed"])
            self.assertFalse(receipt["audit_confirmed"])
        finally:release.set()
        await task
        code,receipt=await call()
        self.assertEqual(code,503);self.assertTrue(receipt["durable_confirmed"])
        self.assertFalse(receipt["audit_confirmed"])
        self.assertEqual((receipt["released"],receipt["canceled"]),(1,2))
        c.hub.set_emergency_stopped.assert_called_once();c.dispatcher.stop_all.assert_called_once()

    async def test_mcp_structured_failure_survives_audit_and_summary_errors(self):
        c=fake_controls();c.add_emergency_durable_listener("oauth_revoke",Mock(side_effect=OSError("fixture")))
        state=SimpleNamespace(audit=Mock(side_effect=OSError("audit fixture")))
        result=await _mcp_emergency_stop_receipt(c,state,Mock(side_effect=OSError("summary fixture")))
        self.assertTrue(result["stopped"]);self.assertFalse(result["ok"])
        self.assertFalse(result["restart_safe"]);self.assertFalse(result["audit_confirmed"])
        self.assertIsNone(result["coordination"])


    async def test_duplicate_pending_does_not_wait_on_real_state_audit_lock_or_hub(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);state=LocalState(root)
            store=FullAccessTokenStore(root,use_os_keychain=False,audit_fn=state.audit)
            store.ensure_tokens();store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(store);c.add_emergency_durable_listener("remote_close",store.emergency_close)
            entered=threading.Event()
            def audit(*args,**kwargs):
                entered.set()
                return state.audit(*args,**kwargs)
            store._audit_fn=audit
            gate=BearerGate(Starlette(),Starlette(),"fixture",["localhost:1234"],[],lambda *_:None,
                hub_local_token="fixture-admin",admin_emergency_stop_handler=lambda:_admin_emergency_stop_receipt(c,state),
                admin_emergency_latch_handler=c.latch_stop)
            scope={"type":"http","method":"POST","path":"/_hub/admin/emergency-stop","client":("127.0.0.1",10),
                   "headers":[(b"host",b"localhost:1234"),(b"authorization",b"Bearer fixture-admin")]}
            async def call():
                sent=[]
                async def receive():return {"type":"http.disconnect"}
                async def send(message):sent.append(message)
                await gate(scope,receive,send)
                return sent[0]["status"],json.loads(sent[1]["body"])
            state.audit_lock.acquire()
            first=asyncio.create_task(call())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,2))
                code,receipt=await asyncio.wait_for(call(),.3)
                self.assertEqual(code,503);self.assertTrue(receipt["in_progress"])
                self.assertFalse(receipt["audit_confirmed"]);self.assertTrue(receipt["audit_deferred"])
                self.assertIsNone(receipt["coordination"])
                c.hub.summary.assert_not_called()
                summary=Mock(side_effect=AssertionError("pending must not read hub"))
                mcp=await asyncio.wait_for(_mcp_emergency_stop_receipt(c,state,summary),.3)
                self.assertTrue(mcp["in_progress"]);self.assertTrue(mcp["audit_deferred"])
                summary.assert_not_called()
            finally:state.audit_lock.release()
            code,receipt=await first
            self.assertEqual(code,200);self.assertTrue(receipt["audit_confirmed"]);self.assertTrue(receipt["durable_confirmed"])


class CombinedRemoteStopReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def test_remote_pending_receipt_does_not_wait_for_real_audit_or_summary(self):
        # Dispatch/admission validity is separately exercised by the real SDK
        # remote-epoch test. This isolates the combined pending receipt path.
        with tempfile.TemporaryDirectory() as directory:
            state = LocalState(Path(directory))
            principal = object()
            controls = SimpleNamespace(latch_remote_stop=Mock(), latch_stop=Mock(),
                stop=Mock(return_value={"local_stopped": True, "ok": False, "in_progress": True}))
            summary = Mock(side_effect=AssertionError("remote receipt must not read coordination"))
            marker = {"authorized": False}; token = _REMOTE_STOP_RECEIPT.set(marker)
            state.audit_lock.acquire()
            try:
                result = await asyncio.wait_for(_mcp_emergency_stop_receipt(controls, state, summary,
                    remote_principal=principal), .3)
            finally:
                state.audit_lock.release(); _REMOTE_STOP_RECEIPT.reset(token)
            self.assertTrue(marker["authorized"])
            self.assertTrue(result["in_progress"] and result["audit_deferred"])
            self.assertFalse(result["audit_confirmed"])
            self.assertNotIn("coordination", result)
            summary.assert_not_called(); controls.latch_remote_stop.assert_called_once_with(principal)
            controls.latch_stop.assert_not_called()

    async def test_rejected_remote_latch_never_marks_receipt_or_calls_stop(self):
        principal = object(); controls = SimpleNamespace(latch_remote_stop=Mock(side_effect=ValueError("stale fixture")),
            latch_stop=Mock(), stop=Mock())
        state = SimpleNamespace(audit=Mock()); summary = Mock()
        marker = {"authorized": False}; token = _REMOTE_STOP_RECEIPT.set(marker)
        try:
            with self.assertRaises(ValueError):
                await _mcp_emergency_stop_receipt(controls,state,summary,remote_principal=principal)
        finally: _REMOTE_STOP_RECEIPT.reset(token)
        self.assertFalse(marker["authorized"]); controls.stop.assert_not_called(); controls.latch_stop.assert_not_called()
        state.audit.assert_not_called(); summary.assert_not_called()


class HotkeyShutdownBoundaryTests(unittest.TestCase):
    def test_admission_barrier_accepts_only_before_close_and_records_before_callback(self):
        entered,release=threading.Event(),threading.Event()
        calls=[]
        def callback():
            entered.set();release.wait(3);calls.append("completed")
        hotkey=approval.StopHotkey(callback)
        thread=threading.Thread(target=hotkey._dispatch_stop)
        hotkey._thread=thread
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(hotkey.accepted_stop)
            original_join=thread.join
            with patch("open_computeruse.approval.ctypes.WinDLL",return_value=Mock()),patch.object(thread,"join",side_effect=lambda timeout:original_join(.01)) as join:
                self.assertFalse(hotkey.close())
                join.assert_called_once_with(2)
                hotkey._dispatch_stop()  # closing admission rejects a late dequeued message
            self.assertEqual(calls,[])
        finally:
            release.set();thread.join()
        self.assertTrue(hotkey.close())
        self.assertEqual(calls,["completed"])

    def test_accepted_callback_suspended_before_latch_gets_shutdown_confirmation(self):
        c=fake_controls();entered,release=threading.Event(),threading.Event()
        callback_completed=[]
        def callback():
            entered.set();release.wait(3);c.stop();callback_completed.append(True)
        def durable():release.set()
        c.add_emergency_durable_listener("oauth_revoke",durable)
        hotkey=approval.StopHotkey(callback);thread=threading.Thread(target=hotkey._dispatch_stop);hotkey._thread=thread
        c.hotkey_registered=True
        thread.start()
        try:
            self.assertTrue(entered.wait(2));self.assertFalse(c.stopped.is_set());self.assertTrue(hotkey.accepted_stop)
            original_join=thread.join
            with patch("open_computeruse.approval.ctypes.WinDLL",return_value=Mock()),patch.object(thread,"join",side_effect=lambda timeout:original_join(.05)):
                self.assertTrue(launcher._close_full_access_hotkey(c,hotkey))
        finally:
            release.set();thread.join()
        self.assertTrue(c.emergency_stop_receipt()["durable_confirmed"])
        self.assertEqual(callback_completed,[True]);c.dispatcher.stop_all.assert_called_once()

    def test_unjoined_hotkey_reports_explicit_unconfirmed_failure(self):
        c=fake_controls();c.hotkey_registered=True
        hotkey=SimpleNamespace(close=Mock(return_value=False),accepted_stop=False)
        with patch.object(launcher,"_confirm_stopped_before_shutdown",return_value=False) as confirm,patch.object(launcher.sys,"stderr",io.StringIO()) as err:
            self.assertFalse(launcher._close_full_access_hotkey(c,hotkey))
            self.assertIn("did not finish",err.getvalue());self.assertIn("Do not restart",err.getvalue())
        self.assertTrue(c.stopped.is_set());self.assertEqual(hotkey.close.call_count,2);confirm.assert_called_once_with(c)

    def _serve_fixture(self, late_stop=False, fail=False, registered=True):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root=Path(directory)
            state_store=FullAccessTokenStore(root,use_os_keychain=False)
            state_store.ensure_tokens();state_store.set_remote_switch(True,auto_close_hours=1)
            c=fake_controls(state_store);c._emergency_expected_durable={"oauth_revoke"};c.shutdown=Mock()
            oauth=Mock(side_effect=OSError("fixture disk failure") if fail else None)
            def create(*args,**kwargs):
                c.add_emergency_durable_listener("oauth_revoke",oauth)
                c.add_emergency_durable_listener("remote_close",state_store.emergency_close)
                return object()
            holder={}
            def hotkey_factory(callback,**kwargs):
                h=approval.StopHotkey(callback,**kwargs)
                h.start=Mock(return_value=registered)
                holder["hotkey"]=h
                return h
            def clear(*args,**kwargs):
                if late_stop:
                    holder["hotkey"]._dispatch_stop()
            patches={"operator_token_accepted":True,"unelevated_operator":True,"confirm":True,
                     "WindowsObserver":SimpleNamespace(is_interactive=lambda:True,local_control_console=lambda:400),
                     "load_settings":{"data_roots":[]},"get_app_state_dir":root,"default_state_dir":root,
                     "default_user_data_dir":root,"make_state_directory":root,"Controls":c,
                     "apply_tab_settings":None,"default_hub_runtime_path":root/"runtime.json",
                     "show_full_access_credential":True,"write_hub_runtime":None}
            for name,value in patches.items():stack.enter_context(patch.object(launcher,name,return_value=value))
            stack.enter_context(patch.object(launcher.sys.stdin,"isatty",return_value=True))
            stack.enter_context(patch.object(launcher.sys.stdout,"isatty",return_value=True))
            stack.enter_context(patch("open_computeruse.full_access_tokens.FullAccessTokenStore",return_value=state_store))
            stack.enter_context(patch.object(launcher,"create_app",side_effect=create))
            stack.enter_context(patch.object(launcher,"StopHotkey",side_effect=hotkey_factory))
            stack.enter_context(patch.object(launcher,"clear_hub_runtime",side_effect=clear))
            stack.enter_context(patch.object(launcher.uvicorn,"Server"))
            listen=stack.enter_context(patch.object(launcher,"listen",new_callable=MagicMock))
            # Fake a bounded timeout only for the intentionally persistent failure.
            if fail:
                stack.enter_context(patch.object(launcher,"_confirm_stopped_before_shutdown",side_effect=lambda controls: launcher._warn_unconfirmed_emergency_stop() or False))
            err=stack.enter_context(patch.object(launcher.sys,"stderr",io.StringIO()))
            c.hub.db_path=root/"coordination.db"
            c.warm_capture=Mock();c.warm_ocr=Mock()
            c.state=SimpleNamespace(audit=Mock())
            # Runtime info must never inspect actual environment or network in this fixture.
            stack.enter_context(patch.object(launcher,"build_hub_runtime_info",return_value={}))
            result=launcher.serve_full_access(None)
            if not registered:
                self.assertEqual(result,launcher.EMERGENCY_HOTKEY_UNAVAILABLE_EXIT);listen.assert_not_called()
            elif late_stop and fail:
                self.assertEqual(result,launcher.EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT)
                self.assertIn("Do not restart",err.getvalue());self.assertFalse(c.emergency_stop_receipt()["restart_safe"])
            elif late_stop:
                self.assertEqual(result,0);self.assertTrue(c.emergency_stop_receipt()["durable_confirmed"])
                self.assertTrue(holder["hotkey"].accepted_stop);oauth.assert_called_once()
                self.assertFalse(FullAccessTokenStore(root,use_os_keychain=False).is_remote_allowed()[0])
            else:
                self.assertEqual(result,0);self.assertFalse(c.stopped.is_set());oauth.assert_not_called()
                self.assertTrue(FullAccessTokenStore(root,use_os_keychain=False).is_remote_allowed()[0])
            c.shutdown.assert_called_once()

    def test_real_launcher_late_esc_in_runtime_cleanup_confirms_instead_of_skipping(self):
        self._serve_fixture(late_stop=True)

    def test_real_launcher_late_esc_unconfirmed_is_not_success_exit(self):
        self._serve_fixture(late_stop=True,fail=True)

    def test_real_launcher_normal_exit_no_emergency_and_registration_failure(self):
        self._serve_fixture()
        self._serve_fixture(registered=False)

    def test_interop_emergency_stop_failure_downgrades_receipt_and_retries(self):
        c = fake_controls()
        c.interop = SimpleNamespace(
            latch_emergency_stop=Mock(),
            on_emergency_stop=Mock(side_effect=OSError("sqlite locked")),
        )
        first = c.stop()
        self.assertTrue(first["local_stopped"])
        self.assertFalse(first["interop_stop_confirmed"])
        self.assertEqual(first["interop_stop_error"], "interop_emergency_stop_failed:OSError")
        self.assertFalse(first["durable_confirmed"])
        self.assertFalse(first["restart_safe"])
        self.assertTrue(first["retry_stop_before_restart"])
        self.assertFalse(first["ok"])
        self.assertEqual(set(first["durable_outcomes"].keys()), {"oauth_revoke", "remote_close"})

        # Subsequent stop retries interop persistence and confirms cleanly.
        c.interop.on_emergency_stop.side_effect = None
        c.interop.on_emergency_stop.return_value = {"voided": 0, "broken": 0, "chains": 0}
        second = c.stop()
        self.assertTrue(second["interop_stop_confirmed"])
        self.assertIsNone(second["interop_stop_error"])
        self.assertTrue(second["durable_confirmed"])
        self.assertTrue(second["restart_safe"])
        self.assertFalse(second["retry_stop_before_restart"])
        self.assertTrue(second["ok"])
        self.assertEqual(c.interop.on_emergency_stop.call_count, 2)
