"""Tests for Full Access long-lived DPAPI-encrypted scoped tokens and Remote Access Master Switch."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import uvicorn

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore, META_FILENAME, SECRETS_FILENAME, TokenStorageError
from open_computeruse.server import create_app, BearerGate
from open_computeruse.state import LocalState


class FullAccessTokenStoreTests(unittest.IsolatedAsyncioTestCase):
    def test_dpapi_storage_persistence_rotate_revoke_and_expiry(self):
        with TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            audits: list[tuple] = []
            now_box = [1_700_000_000.0]

            def clock():
                return now_box[0]

            def audit(tool, risk, outcome, duration_ms, *, detail=None, **kwargs):
                audits.append((tool, outcome, detail))

            store = FullAccessTokenStore(state_dir, audit_fn=audit, clock=clock, use_os_keychain=False)
            issued = store.ensure_tokens()
            local_tok = issued["local_http"]
            pub_tok = issued["public_tunnel"]
            self.assertTrue(local_tok.startswith("gcu-fal."))
            self.assertTrue(pub_tok.startswith("gcu-fap."))
            self.assertNotEqual(local_tok, pub_tok)

            # Encrypted secret file must NOT contain plaintext token prefixes on Windows.
            raw_secret = (state_dir / SECRETS_FILENAME).read_bytes()
            if os.name == "nt":
                self.assertNotIn(b"gcu-fal.", raw_secret)
                self.assertNotIn(b"gcu-fap.", raw_secret)
            meta_text = (state_dir / META_FILENAME).read_text(encoding="utf-8")
            self.assertNotIn(local_tok, meta_text)
            self.assertNotIn(pub_tok, meta_text)

            # Persist across reloads.
            reloaded = FullAccessTokenStore(state_dir, audit_fn=audit, clock=clock, use_os_keychain=False)
            self.assertEqual(reloaded.get_token("local_http"), local_tok)
            self.assertEqual(reloaded.get_token("public_tunnel"), pub_tok)

            # Scope isolation: local_http cannot auth public_tunnel and vice versa.
            c_local, _ = reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "local_http")
            self.assertIsNotNone(c_local)
            c_cross1, _ = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "local_http")
            self.assertIsNone(c_cross1)

            # Remote switch defaults OFF -> rejects even valid public token.
            c_pub_off, reason_off = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_pub_off)
            self.assertEqual(reason_off, "remote_access_disabled")

            # Turn ON with 1 hour auto-close -> accepts public token, rejects local token on public scope.
            reloaded.set_remote_switch(True, auto_close_hours=1.0)
            c_pub_on, reason_on = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNotNone(c_pub_on)
            self.assertIsNone(reason_on)
            c_cross2, _ = reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_cross2)

            # Auto-close expiry after 1 hour.
            now_box[0] += 3601.0
            c_exp, reason_exp = reloaded.authenticate(f"Bearer {pub_tok}".encode("ascii"), "public_tunnel")
            self.assertIsNone(c_exp)
            self.assertEqual(reason_exp, "remote_access_expired")
            self.assertFalse(reloaded.status()["remote_enabled"])

            # Rotate invalidates old token immediately.
            reloaded.rotate("local_http")
            new_local = reloaded.get_token("local_http")
            self.assertNotEqual(new_local, local_tok)
            self.assertIsNone(reloaded.authenticate(f"Bearer {local_tok}".encode("ascii"), "local_http")[0])
            self.assertIsNotNone(reloaded.authenticate(f"Bearer {new_local}".encode("ascii"), "local_http")[0])

            # Revoke invalidates token and does not auto-reissue on ensure_tokens.
            reloaded.revoke("local_http")
            self.assertIsNone(reloaded.get_token("local_http"))
            reloaded.ensure_tokens()
            self.assertIsNone(reloaded.get_token("local_http"))

            events = {e[0] for e in audits}
            self.assertIn("full_access_token_issue", events)
            self.assertIn("full_access_token_rotate", events)
            self.assertIn("full_access_token_revoke", events)
            self.assertIn("full_access_remote_switch", events)
            self.assertIn("full_access_remote_auto_closed", events)

    def test_recovery_veto_both_scoped_credentials_and_preexisting_principals(self):
        for damage in ("marker", "unknown-marker", "missing-meta", "corrupt-meta"):
            with self.subTest(damage=damage), TemporaryDirectory() as tmp:
                state = Path(tmp)
                store = FullAccessTokenStore(state, use_os_keychain=False)
                tokens = store.ensure_tokens()
                store.set_remote_switch(True, auto_close_hours=8)
                bearers = {scope: ("Bearer " + token).encode() for scope, token in tokens.items()}
                principals = {scope: store.authenticate(bearer, scope, instance="fixture")[0]
                              for scope, bearer in bearers.items()}
                self.assertTrue(all(principals.values()))
                if damage == "missing-meta":
                    store.meta_path.unlink()
                elif damage == "corrupt-meta":
                    store.meta_path.write_bytes(b"{invalid\xff")
                else:
                    raw = json.loads(store.meta_path.read_text(encoding="utf-8"))
                    raw["credential_recovery_required"] = True if damage == "marker" else "unknown"
                    store.meta_path.write_text(json.dumps(raw), encoding="utf-8")
                fresh = FullAccessTokenStore(state, use_os_keychain=False)
                for reader in (store, fresh):
                    snapshot = reader.status()
                    self.assertTrue(snapshot["credential_recovery_required"])
                    self.assertFalse(snapshot["remote_allowed"])
                    # Actual raw tokens may remain stored for explicit revocation;
                    # the status history is not an authorization decision.
                    self.assertTrue(all(snapshot["scopes"][scope]["active"] for scope in tokens))
                    for scope in tokens:
                        self.assertIsNone(reader.get_token(scope))
                        self.assertFalse(reader.validate_principal(principals[scope], instance="fixture"))
                        for ingress in tokens:
                            self.assertEqual(reader.authenticate(bearers[scope], ingress, instance="fixture"),
                                             (None, "token_storage_unavailable"))
                    self.assertEqual(reader.authenticate(b"Bearer unrelated-legacy-or-oauth", "local_http"), (None, None))
                    with self.assertRaises(TokenStorageError):
                        reader.ensure_tokens()
                # A separately started process sees the same veto, not a stale cache.
                check = '''
import json, sys
from pathlib import Path
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.desktop_auth import ClientScope
s = FullAccessTokenStore(Path(sys.argv[1]), use_os_keychain=False)
for scope, row in json.load(sys.stdin).items():
    p = ClientScope(row["label"], row["generation"], "fixture")
    assert s.get_token(scope) is None
    assert not s.validate_principal(p, instance="fixture")
    for ingress in ("local_http", "public_tunnel"):
        assert s.authenticate(("Bearer "+row["token"]).encode(), ingress)[1] == "token_storage_unavailable"
'''
                import sys
                data = {scope: {"label": principal.label, "generation": principal.generation,
                                "token": tokens[scope]} for scope, principal in principals.items()}
                child = subprocess.run([sys.executable, "-B", "-c", check, tmp], input=json.dumps(data),
                                       text=True, capture_output=True, timeout=10)
                self.assertEqual(child.returncode, 0, child.stderr)
                fresh.set_remote_switch(False)
                fresh.revoke("both")
                reopened = FullAccessTokenStore(state, use_os_keychain=False)
                self.assertTrue(reopened.status()["credential_recovery_required"])
                self.assertFalse(reopened.status()["remote_allowed"])
                self.assertTrue(all(not row["active"] for row in reopened.status()["scopes"].values()))
                with self.assertRaises(TokenStorageError):
                    reopened.ensure_tokens()

    async def test_recovery_scoped_http_no_fallback_and_pre_dispatch(self):
        from starlette.applications import Starlette
        from starlette.responses import Response
        from unittest.mock import MagicMock
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            store = FullAccessTokenStore(state, use_os_keychain=False)
            tokens = store.ensure_tokens()
            activation = FullAccess.issue()
            old = store.authenticate(("Bearer "+tokens["local_http"]).encode(), "local_http",
                                     instance=activation.instance)[0]
            gate = BearerGate(Starlette(), Starlette(), "synthetic", ["localhost:1234"], [],
                              lambda *_: None, full_access=activation, full_access_tokens=store)
            seen = []
            async def app(scope, receive, send):
                seen.append(scope)
                await Response(status_code=204)(scope, receive, send)
            gate.app = gate.google_app = app
            raw = json.loads(store.meta_path.read_text(encoding="utf-8"))
            raw["credential_recovery_required"] = True
            store.meta_path.write_text(json.dumps(raw), encoding="utf-8")
            oauth = MagicMock()
            oauth.handles_path.return_value = False
            oauth.authenticate_bearer.return_value = None
            gate.oauth = oauth
            base = [(b"host", b"localhost:1234"), (b"accept", b"application/json, text/event-stream")]
            sent = []
            async def send(message): sent.append(message)
            async def receive():
                return {"type": "http.request", "body": b'{"jsonrpc":"2.0","id":23,"method":"tools/list"}'}
            def request(token):
                return {"type": "http", "method": "POST", "path": "/mcp",
                        "headers": base + [(b"authorization", ("Bearer "+token).encode())],
                        "client": ("127.0.0.1", 1234)}
            with patch.object(FullAccess, "authenticate", wraps=activation.authenticate) as legacy:
                for token in tokens.values():
                    sent.clear()
                    await gate._http(request(token), receive, send)
                    self.assertEqual(sent[0]["status"], 503)
                legacy.assert_not_called()
                oauth.authenticate_bearer.assert_not_called()
                sent.clear()
                await gate._dispatch(app, old, None, None, request(tokens["local_http"]), receive, send)
                self.assertEqual(sent[0]["status"], 401)
                self.assertEqual(seen, [])
                sent.clear()
                await gate._http(request("independent-oauth-probe"), receive, send)
                oauth.authenticate_bearer.assert_called_once()
                legacy.assert_called_once()
            # A genuine independent local legacy activation remains valid.
            sent.clear()
            await gate._http(request(activation.local_credential()), receive, send)
            self.assertEqual(sent[0]["status"], 204)

    def test_remote_duration_confirmation_and_external_changes(self):
        with TemporaryDirectory() as tmp:
            now = [1_700_000_000.0]
            store = FullAccessTokenStore(Path(tmp), clock=lambda: now[0], use_os_keychain=False)
            store.ensure_tokens()
            second = FullAccessTokenStore(Path(tmp), clock=lambda: now[0], use_os_keychain=False)
            for hours in (168, 720):
                snap = second.set_remote_switch(True, auto_close_hours=hours)
                self.assertEqual(snap["remote_remaining_s"], hours * 3600)
                self.assertEqual(store.status()["auto_close_hours"], hours)
            with self.assertRaises(ValueError):
                second.set_remote_switch(True, auto_close_hours=0)
            self.assertEqual(store.status()["auto_close_hours"], 720)
            second.set_remote_switch(True, auto_close_hours=0, confirm_permanent=True)
            now[0] += 31 * 86400
            self.assertTrue(store.is_remote_allowed()[0])
            self.assertEqual(store.status()["auto_close_hours"], 0)
            self.assertTrue(store.status()["remote_permanent_confirmed"])
            second.set_remote_switch(False)
            store.record_usage("local_http", source="local", tool="test", force_flush=True)
            self.assertFalse(store.is_remote_allowed()[0])
            self.assertFalse(second.is_remote_allowed()[0])
            self.assertEqual(store.status()["auto_close_hours"], 0)
            meta = json.loads(store.meta_path.read_text("utf-8"))
            meta.update(remote_enabled=True, remote_expires_at=None, remote_permanent_confirmed=False)
            store.meta_path.write_text(json.dumps(meta), encoding="utf-8")
            self.assertFalse(store.is_remote_allowed()[0])
            for invalid in (-1, 721, float("nan"), float("inf"), True):
                with self.assertRaises(ValueError):
                    store.set_remote_switch(True, auto_close_hours=invalid)

    @unittest.skipUnless(os.name == "nt", "Windows desktop offline switch")
    def test_desktop_offline_remote_epoch_changes_and_persists(self):
        with TemporaryDirectory(prefix="ocu-remote-epoch-") as tmp:
            root=Path(tmp); state=root/"state"; state.mkdir()
            # A synthetic AppPaths and a nonexistent runtime metadata file
            # force the actual C# offline implementation without real state.
            source=root/"Probe.cs"
            source.write_text("""
using System;
using System.IO;
namespace OpenComputerUseDesktop {
 internal static class AppPaths {
   internal static string GetUserDataDir() { return Environment.GetEnvironmentVariable("OCU_TEST_STATE"); }
 }
 public static class Probe {
   public static void Main(string[] args) {
      FullAccessTokenClient.SetRemoteSwitch(args[0] == "on", double.Parse(args[1], System.Globalization.CultureInfo.InvariantCulture), args[1]=="0");
   }
 }
}
""",encoding="utf-8")
            csc=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            if not csc.exists():
                self.skipTest("Windows C# compiler missing")
            client=Path(__file__).resolve().parents[1]/"desktop/FullAccessTokenClient.cs"
            exe=root/"Probe.exe"
            compile_result=subprocess.run([str(csc),"/nologo","/target:exe","/r:System.Web.Extensions.dll","/r:System.Security.dll",f"/out:{exe}",str(source),str(client)],capture_output=True,timeout=30)
            self.assertEqual(compile_result.returncode,0,compile_result.stdout+compile_result.stderr)
            env=dict(os.environ,OCU_TEST_STATE=str(state),GEMINI_MCP_HUB_RUNTIME_PATH=str(root/"nonexistent.json"))
            epochs=[]
            for enabled,hours in (("on","168"),("off","168"),("on","720"),("off","720"),("on","0")):
                result=subprocess.run([str(exe),enabled,hours],env=env,capture_output=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                raw=json.loads((state/META_FILENAME).read_text("utf-8"))
                epoch=raw["remote_generation"]
                self.assertRegex(epoch,r"^[0-9a-f]{32}$")
                self.assertNotIn(epoch,epochs)
                epochs.append(epoch)
                self.assertIs(raw["remote_enabled"],enabled=="on")
                reopened=FullAccessTokenStore(state,use_os_keychain=False)
                self.assertIs(reopened.is_remote_allowed()[0],enabled=="on")
                self.assertEqual(reopened.status()["remote_generation"],epoch)
                self.assertEqual(reopened.status()["auto_close_hours"],float(hours))

    async def test_oauth_public_paths_use_remote_gate_before_handler(self):
        from types import SimpleNamespace
        from starlette.applications import Starlette
        from starlette.responses import Response
        paths = {"/register", "/authorize", "/token"}
        class OAuth:
            endpoints = SimpleNamespace(mcp_paths=frozenset({"/mcp"}), authorize_paths=frozenset({"/authorize"}), origin="https://mcp.example.com", public_mcp_url="https://mcp.example.com/mcp")
            def handles_path(self, path):
                return path in paths
            async def handle_http(self, scope, receive, send):
                await Response(status_code=204)(scope, receive, send)
        with TemporaryDirectory() as tmp:
            now = [1_700_000_000.0]
            store = FullAccessTokenStore(Path(tmp), clock=lambda: now[0], use_os_keychain=False)
            gate = BearerGate(Starlette(), Starlette(), "test-token", ["localhost:1234"], [], lambda *_: None, oauth=OAuth(), full_access_tokens=store)
            async def call(path, host, forwarded=False, peer="127.0.0.1"):
                sent = []
                async def send(message): sent.append(message)
                async def receive(): return {"type": "http.request", "body": b""}
                headers = [(b"host", host.encode())]
                if forwarded: headers.append((b"x-forwarded-for", b"203.0.113.9"))
                await gate._http({"type":"http", "method":"GET", "path":path, "headers":headers, "client":(peer, 123)}, receive, send)
                return sent[0]["status"]
            for path in paths:
                self.assertEqual(await call(path, "mcp.example.com"), 403)
                self.assertEqual(await call(path, "localhost:1234", True), 403)
                self.assertEqual(await call(path, "localhost:1234", peer="203.0.113.9"), 403)
                self.assertEqual(await call(path, "localhost:1234"), 204)
            store.set_remote_switch(True, auto_close_hours=1)
            for path in paths:
                self.assertEqual(await call(path, "mcp.example.com"), 204)
            now[0] += 3601
            for path in paths:
                self.assertEqual(await call(path, "mcp.example.com"), 403)
                self.assertEqual(await call(path, "localhost:1234"), 204)

    async def test_public_closure_during_auth_body_and_dispatch(self):
        from types import SimpleNamespace
        from starlette.applications import Starlette
        from starlette.responses import Response
        from unittest.mock import Mock
        class OAuth:
            endpoints = SimpleNamespace(mcp_paths=frozenset({"/mcp"}), authorize_paths=frozenset({"/authorize"}), origin="https://mcp.example.com", public_mcp_url="https://mcp.example.com/mcp")
            issued = 0
            def handles_path(self, path): return path == "/token"
            async def handle_http(self, scope, receive, send):
                await receive()
                self.issued += 1
                await Response(status_code=204)(scope, receive, send)
        with TemporaryDirectory() as tmp:
            store = FullAccessTokenStore(Path(tmp), use_os_keychain=False)
            store.ensure_tokens()
            oauth = OAuth()
            activation = SimpleNamespace(instance="synthetic-instance", authenticate=Mock(side_effect=AssertionError("legacy fallback used")))
            gate = BearerGate(Starlette(), Starlette(), "test-token", ["localhost:1234"], [], lambda *_: None, oauth=oauth, full_access=activation, full_access_tokens=store)
            scope = {"type":"http", "method":"POST", "path":"/mcp", "headers":[(b"host",b"localhost:1234"),(b"x-forwarded-for", b"203.0.113.9")], "client":("127.0.0.1",123)}
            sent = []
            async def send(message): sent.append(message)
            async def receive(): return {"type":"http.request","body":b"{}"}
            real_auth = store.authenticate
            def closing_auth(*args, **kwargs):
                store.set_remote_switch(False)
                return real_auth(*args, **kwargs)
            store.set_remote_switch(True, auto_close_hours=1)
            with patch.object(store, "authenticate", side_effect=closing_auth):
                await gate._http(scope, receive, send)
            self.assertEqual(sent[0]["status"], 403)
            activation.authenticate.assert_not_called()
            sent.clear()
            store.set_remote_switch(True, auto_close_hours=1)
            async def closing_receive():
                store.set_remote_switch(False)
                return await receive()
            await gate._http({**scope,"path":"/token"}, closing_receive, send)
            self.assertEqual(sent[0]["status"], 403)
            self.assertEqual(oauth.issued, 0)
            sent.clear()
            async def app(*args): raise AssertionError("dispatched after closure")
            await gate._dispatch(app, None, None, None, scope, receive, send)
            self.assertEqual(sent[0]["status"], 403)
            sent.clear()
            store.set_remote_switch(True, auto_close_hours=1)
            pub = store.get_token("public_tunnel")
            async def closing_wait(sc, headers, rx):
                store.set_remote_switch(False)
                return None, sc, rx, None
            with patch.object(gate, "_serialize_duplicate_id", side_effect=closing_wait):
                await gate._http({**scope,"headers":scope["headers"]+[(b"authorization",f"Bearer {pub}".encode()),(b"accept",b"application/json, text/event-stream")]}, receive, send)
            self.assertEqual(sent[0]["status"], 403)

    def test_secret_change_without_meta_write_revokes_cached_token(self):
        with TemporaryDirectory() as tmp:
            store = FullAccessTokenStore(Path(tmp), use_os_keychain=False)
            tokens = store.ensure_tokens()
            auth = f"Bearer {tokens['local_http']}".encode()
            self.assertIsNotNone(store.authenticate(auth, "local_http")[0])
            second = FullAccessTokenStore(Path(tmp), use_os_keychain=False)
            with patch.object(second, "_write_meta", side_effect=OSError("simulated write failure")):
                with self.assertRaises(OSError):
                    second.revoke("local_http")
            self.assertIsNone(store.authenticate(auth, "local_http")[0])

    def test_scoped_token_http_task_lifecycle_and_admin_status(self):
        from starlette.testclient import TestClient
        from desktop_smoke import FixtureObserver, use_fixture_observer
        class DisplayFixture(FixtureObserver):
            def screen_state(self, *, include_dpi=False):
                return {"interactive":True, "virtual_rect":[0,0,128,128], "displays":[{"device":"FIXTURE", "rect":[0,0,128,128], "work_rect":[0,0,128,128], "primary":True, "dpi_x":96, "dpi_y":96}]}
            def reject_protected_focus(self, hwnd): pass
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = LocalState(base, startup_config={"tool_profile":"gemini_v1_full", "data_roots":[]})
            activation = FullAccess.issue()
            ctl = Controls(state, full_access=activation, coordination_db_path=base/"coord.db")
            ctl.hotkey_registered = True
            use_fixture_observer(ctl, DisplayFixture())
            store = FullAccessTokenStore(base, use_os_keychain=False)
            tokens = store.ensure_tokens()
            store.set_remote_switch(True, auto_close_hours=8)
            app = create_app(state, ctl, port=48176, hub_local_token="synthetic-admin", full_access_tokens=store, public_url="https://example.invalid/mcp", oauth_clients_path=base/"clients.json", oauth_access_tokens_path=base/"oauth.json")
            try:
                with TestClient(app, base_url="http://127.0.0.1:48176", client=("127.0.0.1",43210)) as http:
                    admin = {"Authorization":"Bearer synthetic-admin"}
                    summary = http.get("/_hub/admin/status", headers=admin)
                    status = http.get("/_hub/admin/tokens/status", headers=admin)
                    self.assertEqual(status.status_code, 200)
                    self.assertEqual(status.json()["full_access_tokens"], summary.json()["full_access_tokens"])
                    self.assertEqual(http.post("/_hub/admin/tokens/status", headers=admin).status_code, 405)
                    self.assertEqual(http.get("/_hub/admin/tokens/status").status_code, 401)
                    self.assertEqual(http.get("/_hub/admin/tokens/status", headers={**admin,"X-Forwarded-For":"192.0.2.1"}).status_code,403)
                    for action in ("rotate", "revoke"):
                        with patch.object(store, action, side_effect=TokenStorageError()):
                            error = http.post("/_hub/admin/tokens/" + action, headers=admin, json={"scope": "local_http"})
                            self.assertEqual(error.status_code, 503)
                            self.assertEqual(error.json(), {"ok": False, "error": "token_storage_unavailable"})
                    for reason, code in (("token_storage_unavailable", 503), ("scoped_token_inactive", 401)):
                        with patch.object(store, "authenticate", return_value=(None, reason)), patch.object(FullAccess, "authenticate", side_effect=AssertionError("must not fall back")):
                            error = http.post("/mcp", headers={"Authorization": f"Bearer {tokens['local_http']}", "Accept": "application/json, text/event-stream"}, json={"jsonrpc":"2.0","id":1,"method":"tools/list"})
                            self.assertEqual(error.status_code, code)
                            self.assertEqual(error.json()["error"], reason)
                    with patch.object(store, "is_remote_allowed", side_effect=TokenStorageError()):
                        error = http.post("/mcp", headers={"Authorization": f"Bearer {tokens['public_tunnel']}", "X-Forwarded-For": "192.0.2.1", "Accept": "application/json, text/event-stream"}, json={"jsonrpc":"2.0","id":1,"method":"tools/list"})
                        self.assertEqual(error.status_code, 503)
                        self.assertEqual(error.json()["error"], "token_storage_unavailable")
                    def start(scope, token):
                        headers = {"Authorization":f"Bearer {token}","Accept":"application/json, text/event-stream", "X-Gemini-Bridge-Id":"shared-fixture-bridge"}
                        if scope == "public_tunnel": headers["X-Forwarded-For"] = "192.0.2.1"
                        response = http.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","clientInfo":{"name":"fixture","version":"1"},"capabilities":{}}})
                        self.assertEqual(response.status_code,200)
                        headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
                        headers["Mcp-Protocol-Version"] = "2025-11-25"
                        self.assertEqual(http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","method":"notifications/initialized"}).status_code,202)
                        return headers
                    seq = 2
                    def tool(headers, name, denied=False, **args):
                        nonlocal seq
                        seq += 1
                        response = http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":seq,"method":"tools/call","params":{"name":name,"arguments":args}})
                        self.assertEqual(response.status_code,200)
                        text = response.text
                        if text.startswith(("event:","data:")):
                            text = next(x[5:] for x in text.splitlines() if x.startswith("data:"))
                        result = json.loads(text)["result"]
                        self.assertEqual(bool(result.get("isError")),denied, result)
                        return result.get("structuredContent",{})
                    local = start("local_http",tokens["local_http"])
                    public = start("public_tunnel",tokens["public_tunnel"])
                    ltask = tool(local,"begin_desktop_session")["desktop_session"]
                    ptask = tool(public,"begin_desktop_session")["desktop_session"]
                    self.assertNotEqual(ltask,ptask)
                    aliases = [ctl._session_aliases[h["Mcp-Session-Id"]] for h in (local,public)]
                    self.assertNotEqual(*aliases)
                    self.assertTrue(all(a.startswith("client:full-access-") for a in aliases))
                    self.assertTrue(all("shared-fixture-bridge" not in a for a in aliases))
                    for headers, task, other in ((local,ltask,ptask),(public,ptask,ltask)):
                        tool(headers,"list_windows",denied=True,desktop_session=other)
                        win = tool(headers,"list_windows",desktop_session=task)["windows"][0]["window"]
                        lease = tool(headers,"select_window",window=win,desktop_session=task,focus=False)["lease"]
                        tool(headers,"get_screen_state",lease=lease)
                        self.assertEqual(tool(headers,"end_desktop_session",desktop_session=task)["revoked_windows"],1)
                        tool(headers,"get_screen_state",denied=True,lease=lease)
                    for scope, headers in (("local_http",local),("public_tunnel",public)):
                        task = tool(headers,"begin_desktop_session")["desktop_session"]
                        prior = store.authenticate(headers["Authorization"].encode(),scope,instance=activation.instance)[0]
                        self.assertTrue(store.validate_principal(prior,instance=activation.instance))
                        self.assertFalse(store.validate_principal(prior,instance=FullAccess.issue().instance))
                        self.assertEqual(http.post("/_hub/admin/tokens/rotate",headers=admin,json={"scope":scope}).status_code,200)
                        self.assertFalse(store.validate_principal(prior,instance=activation.instance))
                        self.assertEqual(http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":999,"method":"tools/list"}).status_code,401)
                        fresh = start(scope,store.get_token(scope))
                        tool(fresh,"list_windows",denied=True,desktop_session=task)
                        fresh_alias = ctl._session_aliases[fresh["Mcp-Session-Id"]]
                        self.assertNotIn(fresh_alias,aliases)
                        self.assertTrue(fresh_alias.startswith("client:full-access-"))
                        self.assertEqual(http.post("/_hub/admin/tokens/revoke",headers=admin,json={"scope":scope}).status_code,200)
                        self.assertEqual(http.post("/mcp",headers=fresh,json={"jsonrpc":"2.0","id":999,"method":"tools/list"}).status_code,401)
                    legacy = start("local_http",activation.local_credential())
                    task = tool(legacy,"begin_desktop_session")["desktop_session"]
                    tool(legacy,"end_desktop_session",desktop_session=task)
            finally:
                ctl.shutdown()

    async def test_scoped_token_revoked_while_real_duplicate_lock_waits(self):
        import asyncio
        from starlette.applications import Starlette
        from starlette.responses import Response
        with TemporaryDirectory() as tmp:
            store = FullAccessTokenStore(Path(tmp), use_os_keychain=False)
            active = FullAccess.issue()
            store.set_remote_switch(True,auto_close_hours=1)
            gate = BearerGate(Starlette(),Starlette(),"synthetic",["localhost:1234"],[],lambda *_: None,full_access=active,full_access_tokens=store)
            dispatches = []
            async def app(scope, receive, send):
                dispatches.append(scope)
                await Response(status_code=204)(scope, receive, send)
            gate.app = gate.google_app = app
            for domain, operation in (("local_http","rotate"),("local_http","revoke"),("public_tunnel","rotate"),("public_tunnel","revoke")):
                store.rotate(domain)
                token = store.get_token(domain)
                principal = store.authenticate(f"Bearer {token}".encode(),domain,instance=active.instance)[0]
                sid = "a"*32
                gate.client_sessions[sid] = principal
                headers = [(b"host",b"localhost:1234"),(b"authorization",f"Bearer {token}".encode()),(b"accept",b"application/json, text/event-stream"),(b"mcp-session-id",sid.encode())]
                if domain == "public_tunnel": headers.append((b"x-forwarded-for",b"192.0.2.1"))
                scope = {"type":"http","method":"POST","path":"/mcp","headers":headers,"client":("127.0.0.1",1234)}
                lock = asyncio.Lock()
                await lock.acquire()
                gate._id_locks[(sid,"23")] = lock
                sent = []
                async def send(msg): sent.append(msg)
                async def receive(): return {"type":"http.request","body":b'{"jsonrpc":"2.0","id":23,"method":"tools/list"}'}
                pending = asyncio.create_task(gate._http(scope,receive,send))
                try:
                    for _ in range(200):
                        if getattr(lock,"_waiters",None): break
                        await asyncio.sleep(0.01)
                    self.assertTrue(getattr(lock,"_waiters",None),"request did not reach actual duplicate-id wait")
                    # A different process can rotate/revoke on disk while this request waits.
                    writer = FullAccessTokenStore(Path(tmp),use_os_keychain=False)
                    getattr(writer,operation)(domain)
                finally:
                    lock.release()
                await asyncio.wait_for(pending,2)
                self.assertEqual(sent[0]["status"],401)
                self.assertEqual(dispatches,[])
                self.assertFalse(lock.locked())

    async def test_scoped_token_revoked_while_request_body_is_pending(self):
        import asyncio
        from starlette.applications import Starlette
        from starlette.responses import Response
        with TemporaryDirectory() as tmp:
            store = FullAccessTokenStore(Path(tmp), use_os_keychain=False)
            active = FullAccess.issue()
            store.set_remote_switch(True,auto_close_hours=1)
            gate = BearerGate(Starlette(),Starlette(),"synthetic",["localhost:1234"],[],lambda *_: None,full_access=active,full_access_tokens=store)
            dispatches = []
            async def app(scope, receive, send):
                dispatches.append(scope)
                await Response(status_code=204)(scope, receive, send)
            gate.app = gate.google_app = app
            for domain in ("local_http","public_tunnel"):
                store.rotate(domain)
                token = store.get_token(domain)
                headers = [(b"host",b"localhost:1234"),(b"authorization",f"Bearer {token}".encode()),(b"accept",b"application/json, text/event-stream")]
                if domain == "public_tunnel": headers.append((b"x-forwarded-for",b"192.0.2.1"))
                scope = {"type":"http","method":"POST","path":"/mcp","headers":headers,"client":("127.0.0.1",1234)}
                arrived, release = asyncio.Event(), asyncio.Event()
                sent = []
                async def send(msg): sent.append(msg)
                async def receive():
                    arrived.set()
                    await release.wait()
                    return {"type":"http.request","body":b'{"jsonrpc":"2.0","id":23,"method":"tools/list"}'}
                pending = asyncio.create_task(gate._http(scope,receive,send))
                await asyncio.wait_for(arrived.wait(),2)
                try:
                    writer = FullAccessTokenStore(Path(tmp),use_os_keychain=False)
                    writer.revoke(domain)
                finally:
                    release.set()
                await asyncio.wait_for(pending,2)
                self.assertEqual(sent[0]["status"],401)
                self.assertEqual(dispatches,[])

    def test_full_access_oauth_principal_tracks_real_token_and_source(self):
        from starlette.testclient import TestClient
        from desktop_smoke import FixtureObserver, use_fixture_observer
        from open_computeruse.desktop_auth import DesktopAuthorizationError
        from open_computeruse.oauth import MCP_SCOPE, OAuthClient
        with TemporaryDirectory() as tmp:
            base = Path(tmp)/"state"
            base.mkdir()
            state = LocalState(base, startup_config={"tool_profile":"gemini_v1_full", "data_roots":[]})
            activation = FullAccess.issue()
            ctl = Controls(state, full_access=activation, coordination_db_path=base/"coord.db")
            ctl.hotkey_registered = True
            use_fixture_observer(ctl, FixtureObserver())
            store = FullAccessTokenStore(base, use_os_keychain=False)
            store.ensure_tokens()
            store.set_remote_switch(True, auto_close_hours=8)
            app = create_app(state,ctl,port=48176,hub_local_token="synthetic-admin",full_access_tokens=store,public_url="https://example.invalid/mcp",oauth_clients_path=base/"clients.json",oauth_access_tokens_path=base/"oauth.json")
            oauth = app.oauth
            oauth._clients["synthetic-client"] = OAuthClient("synthetic-client", ("http://127.0.0.1:9999/cb",), "Fixture", issuer=oauth.endpoints.issuer)
            def issue(family):
                return json.loads(oauth._issue_token_pair("synthetic-client",MCP_SCOPE,oauth.endpoints.resource,family).body)["access_token"]
            token1,token2 = issue("family-1"),issue("family-2")
            record1 = oauth.authenticate_bearer(f"Bearer {token1}".encode())
            local = oauth.full_access_principal(record1,instance=activation.instance,request_scope="local_http")
            public = oauth.full_access_principal(record1,instance=activation.instance,request_scope="public_tunnel",remote_epoch=store.admit_remote_epoch()[0])
            other = oauth.full_access_principal(oauth.authenticate_bearer(f"Bearer {token2}".encode()),instance=activation.instance,request_scope="local_http")
            self.assertNotEqual(local,public)
            self.assertNotEqual(local,other)
            for item in (local,public,other):
                self.assertNotIn(token1,repr(item))
                self.assertNotIn(record1.token_hash,repr(item))
                ctl.verify_client(item)
            ctl.verify_client(activation.principal())
            ctl.verify_client(activation.public_principal(store.admit_remote_epoch()[0]))
            try:
                with TestClient(app,base_url="http://127.0.0.1:48176",client=("127.0.0.1",43210)) as http:
                    def start(token, public=False):
                        headers={"Authorization":f"Bearer {token}","Accept":"application/json, text/event-stream", "X-Gemini-Bridge-Id":"shared-fixture-bridge"}
                        if public: headers["X-Forwarded-For"] = "192.0.2.1"
                        res=http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","clientInfo":{"name":"fixture","version":"1"},"capabilities":{}}})
                        self.assertEqual(res.status_code,200)
                        headers["Mcp-Session-Id"]=res.headers["mcp-session-id"]
                        headers["Mcp-Protocol-Version"]="2025-11-25"
                        self.assertEqual(http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","method":"notifications/initialized"}).status_code,202)
                        return headers
                    lh,ph,oh=start(token1),start(token1,True),start(token2)
                    scoped_token=store.get_token("public_tunnel")
                    legacy_token=activation.local_credential()
                    scoped_old,legacy_old=start(scoped_token,True),start(legacy_token,True)
                    self.assertEqual(app.client_sessions[lh["Mcp-Session-Id"]],local)
                    self.assertEqual(app.client_sessions[ph["Mcp-Session-Id"]],public)
                    self.assertEqual(app.client_sessions[oh["Mcp-Session-Id"]],other)
                    def call(headers,method="list_windows",**args):
                        return http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":method,"arguments":args}})
                    r=call(ph,"begin_desktop_session")
                    self.assertEqual(r.status_code,200)
                    body=r.text
                    if body.startswith(("event:","data:")): body=next(x[5:] for x in body.splitlines() if x.startswith("data:"))
                    task=json.loads(body)["result"]["structuredContent"]["desktop_session"]
                    self.assertEqual(call(lh,"list_windows",desktop_session=task).status_code,200)
                    self.assertEqual(call(oh).status_code,200)
                    aliases=[ctl._session_aliases[h["Mcp-Session-Id"]] for h in (lh,ph,oh)]
                    self.assertEqual(len(set(aliases)),3)
                    self.assertTrue(all(a.startswith("client:full-access-oauth-") for a in aliases))
                    self.assertTrue(all("shared-fixture-bridge" not in a for a in aliases))
                    wrong=call({**lh,"X-Forwarded-For":"192.0.2.1"})
                    self.assertEqual(wrong.status_code,404)
                    # Simulate an already dispatched delegation verifying its caller at write time.
                    store.set_remote_switch(False)
                    with self.assertRaises(DesktopAuthorizationError): ctl.verify_client(public)
                    with self.assertRaises(DesktopAuthorizationError): ctl.verify_client(activation.public_principal())
                    ctl.verify_client(local)
                    ctl.verify_client(other)
                    self.assertEqual(call(ph).status_code,403)
                    store.set_remote_switch(True,auto_close_hours=8)
                    # Same installed scoped/legacy/OAuth credentials may start
                    # fresh SDK sessions only; old IDs never reconnect.
                    for old_headers in (ph,scoped_old,legacy_old):
                        self.assertEqual(call(old_headers).status_code,404)
                    new_headers=[start(token,True) for token in (token1,scoped_token,legacy_token)]
                    for new_session,old_session in zip(new_headers,(ph,scoped_old,legacy_old)):
                        new_id=new_session["Mcp-Session-Id"]; old_id=old_session["Mcp-Session-Id"]
                        self.assertNotEqual(new_id,old_id)
                        self.assertNotEqual(app.client_sessions[new_id],app.client_sessions[old_id])
                        result=call(new_session)
                        self.assertEqual(result.status_code,200)
                        raw=next((x[5:] for x in result.text.splitlines() if x.startswith("data:")),result.text)
                        self.assertFalse(json.loads(raw)["result"].get("isError",False))
                    self.assertEqual(call(lh).status_code,200)
                    with self.assertRaises(DesktopAuthorizationError):
                        ctl.desktop.authorizations.valid_session(task,app.client_sessions[new_headers[0]["Mcp-Session-Id"]])
                    with oauth._lock: oauth._revoke_family_locked("family-1")
                    for item in (local,public):
                        with self.assertRaises(DesktopAuthorizationError): ctl.verify_client(item)
                    ctl.verify_client(other)
                    self.assertEqual(call(lh).status_code,401)
                    self.assertEqual(call(ph).status_code,401)
                    oauth.revoke_all_sessions()
                    with self.assertRaises(DesktopAuthorizationError): ctl.verify_client(other)
                    self.assertEqual(call(oh).status_code,401)
                    ctl.verify_client(activation.principal())
            finally:
                ctl.shutdown()

    def test_bearer_gate_enforces_scopes_switch_audit_and_legacy_compat(self):
        def _req(port: int, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, str]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                hdrs = dict(headers or {})
                data = None
                if body is not None:
                    data = json.dumps(body).encode("utf-8")
                    hdrs["Content-Type"] = "application/json"
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                return resp.status, resp.read().decode("utf-8", errors="replace")
            finally:
                conn.close()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir()
            state = LocalState(state_dir, startup_config={
                "public_url": "https://mcp.example.com/p/mcp",
                "data_roots": [],
            })
            activation = FullAccess.issue()
            controls = Controls(state, full_access=activation, coordination_db_path=state_dir / "coord.db")
            controls.hotkey_registered = True
            token_store = FullAccessTokenStore(state_dir, audit_fn=state.audit, use_os_keychain=False)
            issued = token_store.ensure_tokens()
            local_tok = issued["local_http"]
            pub_tok = issued["public_tunnel"]
            legacy_tok = activation.local_credential()

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            port = sock.getsockname()[1]
            server = None
            t = None
            try:
                app = create_app(
                    state, controls, port=port,
                    hub_local_token="hub-admin-secret",
                    full_access_tokens=token_store,
                )
                server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
                t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                t.start()
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline and not server.started:
                    time.sleep(0.05)
                self.assertTrue(server.started, "uvicorn failed to start")

                call_body = {
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "get_status", "arguments": {}},
                }
                # 1. Local HTTP accepts local_http token, rejects public_tunnel token.
                st_cross, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_cross, 401)

                st_local, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_local, (401, 403))
                meta = token_store.status()["scopes"]["local_http"]
                self.assertEqual(meta["last_tool"], "get_status")
                self.assertIsNotNone(meta["last_used_at"])

                # 2. Forwarded/public request rejected with 403 while remote switch is OFF.
                st_pub_off, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_pub_off, 403)
                with patch("open_computeruse.tunnel_network.fallback_enabled", return_value=True):
                    st_fallback_off, fallback_off = _req(port, "POST",
                        "/_hub/admin/tunnel-extension/fallback-start", {}, {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_fallback_off, 403)
                self.assertEqual(json.loads(fallback_off)["error"], "remote-disabled")

                # 3. Enable remote switch via admin API -> public token allowed, local token still 401.
                st_sw, body_sw = _req(port, "POST", "/_hub/admin/tokens/remote-switch",
                                      {"enabled": True, "auto_close_hours": 8},
                                      {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_sw, 200)
                self.assertTrue(json.loads(body_sw)["full_access_tokens"]["remote_enabled"])

                st_pub_cross, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_pub_cross, 401)

                st_pub_on, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {pub_tok}",
                    "X-Forwarded-For": "203.0.113.9",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_pub_on, (401, 403))

                # 4. Legacy one-time credential still accepted for backward compatibility.
                st_legacy, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {legacy_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertNotIn(st_legacy, (401, 403))

                # 5. Rotate local token via admin API -> old token immediately returns 401.
                st_rot, _ = _req(port, "POST", "/_hub/admin/tokens/rotate",
                                 {"scope": "local_http"},
                                 {"Authorization": "Bearer hub-admin-secret"})
                self.assertEqual(st_rot, 200)
                st_old_local, _ = _req(port, "POST", "/mcp", call_body, {
                    "Authorization": f"Bearer {local_tok}",
                    "Accept": "application/json, text/event-stream",
                })
                self.assertEqual(st_old_local, 401)
            finally:
                if server is not None:
                    server.should_exit = True
                if t is not None:
                    t.join(timeout=5)
                sock.close()
                controls.shutdown()


if __name__ == "__main__":
    unittest.main()
