"""Synthetic HTTP regression for scoped coordination identities."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from starlette.testclient import TestClient
from desktop_smoke import FixtureObserver, use_fixture_observer
from open_computeruse.coordination import CoordinationHub
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


class ScopedAgentOwnerTests(unittest.TestCase):
    def test_actual_scoped_coordination_owner_cannot_be_taken_over(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = LocalState(base, startup_config={"tool_profile": "gemini_v1_full", "data_roots": []})
            activation = FullAccess.issue()
            ctl = Controls(state, full_access=activation, coordination_db_path=base/"coord.db")
            ctl.hotkey_registered = True
            use_fixture_observer(ctl, FixtureObserver())
            store = FullAccessTokenStore(base, use_os_keychain=False)
            store.ensure_tokens()
            store.set_remote_switch(True, auto_close_hours=8)
            from hashlib import sha256
            from open_computeruse.interop import fingerprint_from_credential_material
            ctl.interop.set_swarm_enabled(True)
            ctl.interop.update_limits(allow_remote_interop=True)
            def _approve_client(tok_str, scope_name):
                raw = b"Bearer " + tok_str.encode("latin-1")
                if scope_name == "legacy":
                    cli = activation.authenticate(raw)
                else:
                    ep = store.admit_remote_epoch()[0] if scope_name == "public_tunnel" else None
                    cli, _ = store.authenticate(raw, scope_name, instance=activation.instance, expected_remote_epoch=ep)
                fp = fingerprint_from_credential_material(f"client:{cli.label}:{cli.generation}:{sha256(raw).hexdigest()}")
                ctl.interop.set_matrix_entry(fp, "fp_fixture_peer", "message", risk_acknowledged=True)
            _approve_client(store.get_token("local_http"), "local_http")
            _approve_client(store.get_token("public_tunnel"), "public_tunnel")
            _approve_client(activation.local_credential(), "legacy")
            app = create_app(state, ctl, port=48176, hub_local_token="synthetic-admin",
                             full_access_tokens=store, public_url="https://example.invalid/mcp",
                             oauth_clients_path=base/"clients.json",
                             oauth_access_tokens_path=base/"oauth.json")
            try:
                with TestClient(app, base_url="http://127.0.0.1:48176", client=("127.0.0.1",43210)) as http:
                    def start(domain, token=None):
                        headers = {"Authorization": "Bearer " + (token or store.get_token(domain)),
                                   "Accept": "application/json, text/event-stream",
                                   "X-Gemini-Bridge-Id": "shared-fixture-bridge"}
                        if domain == "public_tunnel":
                            headers["X-Forwarded-For"] = "192.0.2.5"
                        res = http.post("/mcp", headers=headers, json={"jsonrpc":"2.0", "id":1,
                            "method":"initialize", "params":{"protocolVersion":"2025-11-25",
                            "clientInfo":{"name":"fixture","version":"1"}, "capabilities":{}}})
                        self.assertEqual(res.status_code, 200, res.text)
                        headers["Mcp-Session-Id"] = res.headers["mcp-session-id"]
                        headers["Mcp-Protocol-Version"] = "2025-11-25"
                        self.assertEqual(http.post("/mcp", headers=headers, json={
                            "jsonrpc":"2.0","method":"notifications/initialized"}).status_code, 202)
                        return headers

                    seq = 2
                    def tool(headers, name, denied=False, **args):
                        nonlocal seq
                        seq += 1
                        res = http.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":seq,
                            "method":"tools/call", "params":{"name":name,"arguments":args}})
                        self.assertEqual(res.status_code, 200, res.text)
                        text = res.text
                        if text.startswith(("event:", "data:")):
                            text = next(x[5:] for x in text.splitlines() if x.startswith("data:"))
                        result = json.loads(text)["result"]
                        self.assertEqual(bool(result.get("isError")), denied, result)
                        return result.get("structuredContent", {})

                    local, public = start("local_http"), start("public_tunnel")
                    legacy = start("local_http", activation.local_credential())
                    aid = "fixture-local"
                    self.assertTrue(tool(local, "agent_register", action="register", agent_id=aid)["ok"])
                    self.assertTrue(tool(local, "hub_lock", action="acquire", resource="window:101", agent_id=aid)["ok"])
                    # Both domains present the same bridge header, but neither may steal
                    # a registered identity. The legacy activation may not steal it either.
                    for other in (public, legacy):
                        for action in ("heartbeat", "unregister", "register"):
                            tool(other, "agent_register", denied=True, action=action, agent_id=aid)
                        tool(other, "hub_lock", denied=True, action="release", resource="window:101", agent_id=aid)
                    same_generation = start("local_http")
                    self.assertTrue(tool(same_generation, "agent_register", action="heartbeat", agent_id=aid)["ok"])
                    self.assertTrue(tool(same_generation, "hub_lock", action="release", resource="window:101", agent_id=aid)["ok"])
                    store.rotate("local_http")
                    _approve_client(store.get_token("local_http"), "local_http")
                    fresh = start("local_http")
                    self.assertEqual(http.post("/mcp", headers=local, json={"jsonrpc":"2.0","id":999,
                        "method":"tools/list"}).status_code,401)
                    for action in ("heartbeat", "unregister", "register"):
                        tool(fresh, "agent_register", denied=True, action=action, agent_id=aid)
                    tool(fresh, "hub_lock", denied=True, action="acquire", resource="window:101", agent_id=aid)
                    self.assertTrue(tool(fresh, "agent_register", action="register", agent_id="fixture-renewed")["ok"])
                    self.assertTrue(tool(fresh, "agent_register", action="heartbeat", agent_id="fixture-renewed")["ok"])
            finally:
                ctl.shutdown()

    def test_owner_guard_preserves_legacy_and_same_scoped_owner(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            scopes=("client:full-access-local_http:g1", "client:full-access-public_tunnel:g1",
                    "client:full-access-local_http:g2", "bridge:existing-legacy")
            try:
                first=scopes[0]
                self.assertTrue(hub.register_agent(action="register",session_key=first,agent_id="protected")["ok"])
                for other in scopes[1:]:
                    with self.assertRaises(ValueError):
                        hub.resolve_agent_id(other,"protected")
                    with self.assertRaises(ValueError):
                        hub.bind_session_agent(other,"protected")
                    for action in ("register","heartbeat","unregister"):
                        with self.assertRaises(ValueError):
                            hub.register_agent(action=action,session_key=other,agent_id="protected")
                self.assertEqual(hub.resolve_agent_id(first,"protected"),"protected")
                self.assertTrue(hub.register_agent(action="heartbeat",session_key=first,agent_id="protected")["ok"])
                self.assertTrue(hub.register_agent(action="unregister",session_key=first,agent_id="protected")["ok"])
                # Existing legacy coordination continues when both caller and owner are legacy.
                self.assertTrue(hub.register_agent(action="register",session_key="bridge:existing-legacy",agent_id="legacy")["ok"])
                self.assertEqual(hub.resolve_agent_id("bridge:existing-legacy","legacy"),"legacy")
                self.assertTrue(hub.register_agent(action="heartbeat",session_key="bridge:existing-legacy",agent_id="legacy")["ok"])
                with self.assertRaises(ValueError):
                    hub.resolve_agent_id(first,"legacy")
                self.assertTrue(hub.register_agent(action="unregister",session_key="bridge:existing-legacy",agent_id="legacy")["ok"])
            finally:
                hub.close()
