"""Synthetic ASGI tests for BA03/BA07: no real accounts, network or installed UI."""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, parse_qs, urlsplit

from starlette.testclient import TestClient
from open_computeruse.core import Controls
from open_computeruse.oauth import OAuthServer, OAuthEndpoints, MCP_SCOPE, _OAuthBodyDisconnected, _s256_challenge
from open_computeruse.server import create_app
from open_computeruse.state import LocalState

PUBLIC = "https://fixture.example.test/mcp"
REDIRECT = "https://client.example.test/cb"
ADMIN = {"Authorization": "Bearer fixture-admin"}
LOCAL = "http://127.0.0.1:49217"

class LocalConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = LocalState(Path(self.tmp.name)); self.state.initialize()
        self.controls = Controls(self.state); self.addCleanup(self.controls.shutdown)
        self.app = create_app(self.state, self.controls, port=49217, public_url=PUBLIC,
                              hub_local_token="fixture-admin", oauth_clients_path=Path(self.tmp.name)/"clients.json")
        self.client = TestClient(self.app, base_url=LOCAL, client=("127.0.0.1", 12345))
        self.client.__enter__(); self.addCleanup(self.client.__exit__, None, None, None)

    def register(self):
        res = self.client.post("/register", json={"client_name":"fixture-client", "redirect_uris":[REDIRECT]})
        self.assertEqual(res.status_code,201); return res.json()["client_id"]

    def authorize(self, client_id):
        return self.client.get("/authorize", params={"response_type":"code", "client_id":client_id,
            "redirect_uri":REDIRECT, "code_challenge":"A"*43, "code_challenge_method":"S256", "resource":PUBLIC})

    def pending(self):
        res = self.client.get("/_hub/admin/oauth-consent", headers=ADMIN)
        self.assertEqual(res.status_code,200); return res.json()["pending"]

    def decide(self, pending, action="approve", nonce=None):
        return self.client.post("/_hub/admin/oauth-consent",headers=ADMIN,json={
            "req_id":pending["req_id"],"nonce":nonce or pending["nonce"],"action":action})

    def submit(self, pending, code, action="approve", client=None):
        return (client or self.client).post("/authorize", data={"req_id":pending["req_id"],"action":action,
             "local_code":code}, follow_redirects=False)

    def test_local_proof_and_public_replay_are_fail_closed(self):
        cid = self.register()
        with patch("open_computeruse.oauth.secrets.randbelow",return_value=987654):
            page = self.authorize(cid)
        self.assertEqual(page.status_code,200)
        pending = self.pending(); self.assertIsNotNone(pending)
        self.assertEqual(pending["client_id"],cid); self.assertEqual(pending["redirect_uri"],REDIRECT)
        self.assertFalse(pending["approved"]); self.assertNotIn("local_code",pending)
        self.assertNotIn(pending["nonce"],page.text); self.assertNotIn("987654",page.text)
        self.assertEqual(self.submit(pending,"987654").status_code,403)
        self.assertEqual(self.client.get("/_hub/admin/oauth-consent").status_code,401)
        self.assertEqual(self.client.get("/_hub/admin/oauth-consent",headers={"Authorization":"Bearer wrong"}).status_code,401)
        self.assertEqual(self.client.get("/_hub/admin/oauth-consent",headers={**ADMIN,"X-Forwarded-For":"192.0.2.10"}).status_code,403)
        self.assertEqual(self.client.get("/_hub/admin/oauth-consent",headers={**ADMIN,"Origin":"https://evil.invalid"}).status_code,403)
        self.assertEqual(self.client.get("/_hub/admin/oauth-consent",headers={**ADMIN,"Host":"evil.invalid"}).status_code,421)
        self.assertEqual(self.decide(pending,nonce="x"*43).status_code,409)
        approved=self.decide(pending); self.assertEqual(approved.status_code,200)
        self.assertEqual(approved.json()["local_code"],"987654")
        self.assertEqual(self.decide(pending).status_code,409)
        other=TestClient(self.app,base_url=LOCAL,client=("192.0.2.9",12345))
        self.assertEqual(other.get("/_hub/admin/oauth-consent",headers=ADMIN).status_code,403)
        self.assertNotEqual(self.submit(pending,"987654",client=other).status_code,302)
        # Same actual socket peer, but switched to public route and canonical host.
        moved=self.client.post("/authorize",headers={"Host":"fixture.example.test", "X-Forwarded-For":"192.0.2.9"},
                               data={"req_id":pending["req_id"],"action":"approve","local_code":"987654"},follow_redirects=False)
        self.assertNotEqual(moved.status_code,302)
        good=self.submit(pending,"987654"); self.assertEqual(good.status_code,302)
        self.assertIn("code",parse_qs(urlsplit(good.headers["location"]).query))
        self.assertEqual(self.submit(pending,"987654").status_code,400)
        self.assertIsNone(self.pending())

    def test_single_pending_never_replaced_and_local_denial_revokes(self):
        first,second=self.register(),self.register()
        self.assertEqual(self.authorize(first).status_code,200)
        pending=self.pending()
        for _ in range(3): self.assertEqual(self.authorize(second).status_code,429)
        self.assertEqual(self.pending(),pending)
        self.assertEqual(self.decide(pending,action="deny").status_code,200)
        self.assertIsNone(self.pending())
        self.assertNotEqual(self.submit(pending,"000000").status_code,302)
        self.assertEqual(self.authorize(second).status_code,200)
        next_pending=self.pending(); self.assertNotEqual(next_pending["req_id"],pending["req_id"])
        self.assertEqual(self.decide(next_pending,nonce=pending["nonce"]).status_code,409)

    def test_guess_budget_not_reset_by_new_requests_or_clients(self):
        first,second=self.register(),self.register()
        for cid, count in ((first,3),(second,2)):
            self.assertEqual(self.authorize(cid).status_code,200)
            p=self.pending(); c=self.decide(p).json()["local_code"]
            wrong="000000" if c!="000000" else "111111"
            for _ in range(count): self.assertEqual(self.submit(p,wrong).status_code,400)
            if self.pending() is not None:
                self.assertEqual(self.submit(p,"",action="deny").status_code,302)
        self.assertEqual(self.authorize(first).status_code,429)
        self.assertEqual(self.authorize(second).status_code,429)
        self.assertIsNone(self.pending())

    def test_remote_guard_and_issuer_change_revoke_pending(self):
        cid=self.register(); self.assertEqual(self.authorize(cid).status_code,200)
        pending=self.pending(); server=self.app.oauth
        # This is the per-request live guard installed by BearerGate on public full access.
        allowed=[True]
        server._pending[pending["req_id"]].remote_guard=lambda:allowed[0]
        self.assertEqual(self.decide(pending).status_code,200)
        allowed[0]=False
        self.assertIsNone(self.pending())
        self.assertNotEqual(self.submit(pending,"000000").status_code,302)
        self.assertEqual(self.authorize(cid).status_code,200)
        fresh=self.pending()
        server.update_endpoints(OAuthEndpoints.from_public_url("https://different.example.test/mcp"))
        self.assertIsNone(self.pending())
        self.assertEqual(self.decide(fresh).status_code,409)

    def test_emergency_stop_rejects_existing_code_pending_refresh_and_bearer(self):
        cid=self.register(); server=self.app.oauth
        existing=json.loads(server._issue_token_pair(cid,MCP_SCOPE,PUBLIC,"fixture-family").body)
        self.assertEqual(self.authorize(cid).status_code,200)
        p=self.pending();code=self.decide(p).json()["local_code"]
        redirect=self.submit(p,code);auth_code=parse_qs(urlsplit(redirect.headers["location"]).query)["code"][0]
        self.assertEqual(self.authorize(cid).status_code,200)
        still=self.pending();still_code=self.decide(still).json()["local_code"]
        self.controls.stop()
        self.assertIsNone(self.pending())
        self.assertEqual(self.submit(still,still_code).status_code,403)
        self.assertEqual(self.authorize(cid).status_code,403)
        self.assertEqual(self.client.post("/token",data={"grant_type":"authorization_code","code":auth_code,
                         "redirect_uri":REDIRECT,"client_id":cid,"code_verifier":"A"*43}).status_code,403)
        self.assertEqual(self.client.post("/token",data={"grant_type":"refresh_token","refresh_token":existing["refresh_token"],"client_id":cid}).status_code,403)
        self.assertIsNone(server.authenticate_bearer(("Bearer "+existing["access_token"]).encode()))
        self.assertEqual(server._issue_token_pair(cid,MCP_SCOPE,PUBLIC,"new-family").status_code,403)
        # Safe mode does not erase the pre-existing token on disk; explicit local restart may restore it.
        self.assertIn(existing["refresh_token"], server._refresh_tokens)

    def test_concurrent_post_consumes_once(self):
        from concurrent.futures import ThreadPoolExecutor
        cid=self.register();self.assertEqual(self.authorize(cid).status_code,200)
        p=self.pending();code=self.decide(p).json()["local_code"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda _: self.submit(p,code).status_code, range(2)))
        self.assertEqual(sorted(statuses),[302,400])
        self.assertIsNone(self.pending())


class FullRemoteConsentTests(unittest.TestCase):
    def test_switch_off_then_on_cannot_restore_pending_and_close_during_lookup(self):
        from open_computeruse.full_access import FullAccess
        from open_computeruse.full_access_tokens import FullAccessTokenStore
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);state=LocalState(base/"state");state.initialize()
            controls=Controls(state,full_access=FullAccess.issue());controls.hotkey_registered=True
            store=FullAccessTokenStore(base/"tokens",use_os_keychain=False,clock=lambda:1700000000.0);store.ensure_tokens()
            store.set_remote_switch(True,auto_close_hours=8)
            cimd="https://client.example.com/meta.json"
            def lookup(url):
                store.set_remote_switch(False)
                return {"client_id":url,"redirect_uris":[REDIRECT],"client_name":"fixture"}
            app=create_app(state,controls,port=49218,public_url=PUBLIC,hub_local_token="fixture-admin",
                 full_access_tokens=store,oauth_clients_path=base/"clients.json",oauth_cimd_fetcher=lookup)
            try:
                with TestClient(app,base_url="http://127.0.0.1:49218",client=("127.0.0.1",12345)) as client:
                    public={"Host":"fixture.example.test","X-Forwarded-For":"192.0.2.10"}
                    verifier="a"*43
                    def start(cid):
                        return client.get("/authorize",headers=public,params={"client_id":cid,"response_type":"code",
                            "redirect_uri":REDIRECT,"code_challenge":_s256_challenge(verifier),"code_challenge_method":"S256","resource":PUBLIC})
                    r=client.post("/register",headers=public,json={"redirect_uris":[REDIRECT]})
                    self.assertEqual(r.status_code,201); cid=r.json()["client_id"]
                    self.assertEqual(start(cid).status_code,200)
                    p=client.get("/_hub/admin/oauth-consent",headers=ADMIN).json()["pending"]
                    self.assertIn("public_tunnel",p["source"])
                    approved=client.post("/_hub/admin/oauth-consent",headers=ADMIN,json={"req_id":p["req_id"],"nonce":p["nonce"],"action":"approve"})
                    self.assertEqual(approved.status_code,200);code=approved.json()["local_code"]
                    store.set_remote_switch(False); store.set_remote_switch(True,auto_close_hours=8)
                    self.assertIsNone(client.get("/_hub/admin/oauth-consent",headers=ADMIN).json()["pending"])
                    denied=client.post("/authorize",headers=public,data={"req_id":p["req_id"],"action":"approve","local_code":code},follow_redirects=False)
                    self.assertNotEqual(denied.status_code,302)
                    # Already-issued authorization codes also retain the original switch epoch.
                    self.assertEqual(start(cid).status_code,200)
                    p2=client.get("/_hub/admin/oauth-consent",headers=ADMIN).json()["pending"]
                    decision=client.post("/_hub/admin/oauth-consent",headers=ADMIN,json={"req_id":p2["req_id"],"nonce":p2["nonce"],"action":"approve"})
                    self.assertEqual(decision.status_code,200)
                    done=client.post("/authorize",headers=public,data={"req_id":p2["req_id"],"action":"approve","local_code":decision.json()["local_code"]},follow_redirects=False)
                    self.assertEqual(done.status_code,302)
                    issued=parse_qs(urlsplit(done.headers["location"]).query)["code"][0]
                    epoch=store.status()["remote_generation"]
                    store.set_remote_switch(False); store.set_remote_switch(True,auto_close_hours=8)
                    self.assertNotEqual(store.status()["remote_generation"],epoch)
                    exchange=client.post("/token",data={"grant_type":"authorization_code","code":issued,"client_id":cid,
                        "code_verifier":verifier,"redirect_uri":REDIRECT,"resource":PUBLIC})
                    self.assertEqual(exchange.status_code,400)
                    self.assertEqual(exchange.json()["error"],"invalid_grant")
                    # The mocked CIMD resolution closes the switch inside the request.
                    self.assertEqual(start(cimd).status_code,403)
                    self.assertIsNone(client.get("/_hub/admin/oauth-consent",headers=ADMIN).json()["pending"])
            finally: controls.shutdown()


class TerminalTests(unittest.TestCase):
    def test_cli_does_not_access_runtime_without_tty_or_without_explicit_decision(self):
        from open_computeruse.__main__ import oauth_consent_terminal
        from unittest.mock import MagicMock
        with patch("sys.stdin.isatty",return_value=False), patch("open_computeruse.__main__.read_hub_runtime") as read, patch("builtins.print"):
            self.assertEqual(oauth_consent_terminal(),2);read.assert_not_called()
        pending={"req_id":"r"*32,"nonce":"n"*43,"client_name":"fixture","client_id":"cid","redirect_uri":REDIRECT,
                 "issuer":PUBLIC,"resource":PUBLIC,"source":"actual peer","access_mode":"safe","approved":False}
        def response(payload):
            obj=MagicMock(status=200);obj.read.return_value=json.dumps(payload).encode();return obj
        with patch("sys.stdin.isatty",return_value=True),patch("sys.stdout.isatty",return_value=True), \
             patch("open_computeruse.__main__.read_hub_runtime",return_value={"host":"127.0.0.1","port":49217,"local_token":"fixture"}), \
             patch("http.client.HTTPConnection") as http,patch("builtins.input",return_value=""),patch("builtins.print") as out:
            conn=http.return_value;conn.getresponse.return_value=response({"pending":pending})
            self.assertEqual(oauth_consent_terminal(),2);self.assertEqual(conn.request.call_count,1)
            self.assertNotIn(pending["nonce"],repr(out.call_args_list))
        with patch("sys.stdin.isatty",return_value=True),patch("sys.stdout.isatty",return_value=True), \
             patch("open_computeruse.__main__.read_hub_runtime",return_value={"host":"127.0.0.1","port":49217,"local_token":"fixture"}), \
             patch("http.client.HTTPConnection") as http,patch("builtins.input",return_value="APPROVE"),patch("builtins.print") as out:
            conn=http.return_value;conn.getresponse.side_effect=[response({"pending":pending}),response({"ok":True,"local_code":"123456"})]
            self.assertEqual(oauth_consent_terminal(),0);self.assertEqual(conn.request.call_count,2)
            command=json.loads(conn.request.call_args.kwargs["body"])
            self.assertEqual(command,{"req_id":pending["req_id"],"nonce":pending["nonce"],"action":"approve"})
            self.assertNotIn(pending["nonce"],repr(out.call_args_list));self.assertIn("123456",repr(out.call_args_list))


class BodyTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_partial_body_each_post_path_returns_no_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            server=OAuthServer(OAuthEndpoints.from_public_url(PUBLIC),persist_tokens=False,persist_access_tokens=False,
                               clients_path=Path(tmp)/"clients.json")
            for path in ("/authorize","/register","/token"):
                count=0; sent=[]
                async def receive():
                    nonlocal count
                    count+=1
                    if count==1:return {"type":"http.request","body":b"abc","more_body":True}
                    if count==2:return {"type":"http.disconnect"}
                    self.fail("receive called again after disconnect")
                async def send(message): sent.append(message)
                scope={"type":"http","method":"POST","path":path,"headers":[],"client":("127.0.0.1",5)}
                self.assertTrue(await server.handle_http(scope,receive,send))
                self.assertEqual(count,2);self.assertEqual(sent,[])

    async def test_absolute_timeout_size_fragments_and_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            server=OAuthServer(OAuthEndpoints.from_public_url(PUBLIC),persist_tokens=False,persist_access_tokens=False,
                               clients_path=Path(tmp)/"clients.json")
            async def stall(): await asyncio.sleep(10)
            with patch("open_computeruse.oauth.OAUTH_BODY_TIMEOUT_SECONDS",0.01):
                started=time.monotonic()
                with self.assertRaisesRegex(ValueError,"timed out"): await server._read_body(stall)
                self.assertLess(time.monotonic()-started,1)
            async def oversized(): return {"type":"http.request","body":b"1234"}
            with self.assertRaisesRegex(ValueError,"too large"): await server._read_body(oversized,limit=3)
            async def endless(): return {"type":"http.request","body":b"","more_body":True}
            with patch("open_computeruse.oauth.OAUTH_MAX_BODY_FRAMES",4):
                with self.assertRaisesRegex(ValueError,"fragments"): await server._read_body(endless)
            task=asyncio.create_task(server._read_body(stall)); await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task

