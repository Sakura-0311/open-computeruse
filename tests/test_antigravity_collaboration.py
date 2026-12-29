"""Three isolated folders, three principals, one local collaboration bus."""

from hashlib import sha256
import json

import pytest
from starlette.testclient import TestClient

from open_computeruse import antigravity
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import InteropError, scan_secret_morphology
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


@pytest.fixture
def profiles(tmp_path):
    records = tmp_path / "antigravity-profiles"
    records.mkdir()
    keys = []
    for n in range(1, 4):
        home = tmp_path / f"acc{n}" / "home"
        (home / ".gemini").mkdir(parents=True)
        fp = sha256(str(home).upper().encode()).hexdigest()
        keys.append(fp)
        (records / f"{fp}.json").write_text(json.dumps({
            "home": str(home), "alias": "", "display_name": f"Antigravity acc{n}",
        }), encoding="utf-8")
    return keys


def test_stdio_bindings_come_from_the_launcher(profiles):
    envs = [{"OCU_AG_PROFILE": fp, "OCU_AG_CREDENTIAL": "b" * 64} for fp in profiles]
    keys = [antigravity.stdio_binding(env)[1] for env in envs]
    assert len(set(keys)) == 3
    assert antigravity.stdio_binding(envs[0])[1] == keys[0]
    assert antigravity.stdio_binding(dict(envs[0], OCU_AG_CREDENTIAL="a" * 64))[1] != keys[0]
    assert antigravity.stdio_binding({}) is None
    with pytest.raises(ValueError):
        antigravity.stdio_binding({"OCU_AG_PROFILE": profiles[0]})


def test_profile_credentials_scope_rotation_and_revocation(tmp_path, profiles):
    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]
    tokens = [antigravity.local_credential(parent, fp) for fp in profiles]
    assert all(parent not in token and "ocu_credential" in scan_secret_morphology(token) for token in tokens)
    headers = [("Bearer " + token).encode("ascii") for token in tokens]
    clients = [store.authenticate(h, "local_http", instance="test")[0] for h in headers]
    assert [c.antigravity_profile for c in clients] == profiles
    assert len(set(clients)) == len({c.generation for c in clients}) == 3
    assert all(store.validate_principal(c, instance="test") for c in clients)
    forged = headers[0].replace(profiles[0].encode(), profiles[1].encode())
    assert store.authenticate(forged, "local_http") == (None, "scoped_token_inactive")
    store.set_remote_switch(True, auto_close_hours=1)
    assert store.authenticate(headers[0], "public_tunnel")[0] is None
    store.rotate("local_http")
    assert all(not store.validate_principal(c, instance="test") for c in clients)
    assert all(store.authenticate(h, "local_http")[0] is None for h in headers)
    fresh = antigravity.local_credential(store.get_token("local_http"), profiles[0])
    assert fresh not in tokens
    store.revoke("local_http")
    assert store.authenticate(("Bearer " + fresh).encode(), "local_http")[0] is None


def test_three_profile_mcp_sessions_and_one_way_approval(tmp_path, profiles):
    state = LocalState(tmp_path, startup_config={"tool_profile": "gemini_v1_full", "data_roots": []})
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    try:
        store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
        parent = store.ensure_tokens()["local_http"]
        app = create_app(state, ctl, port=48176, hub_local_token="synthetic-admin", full_access_tokens=store,
                         public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
                         oauth_access_tokens_path=tmp_path / "oauth.json")
        with TestClient(app, base_url="http://127.0.0.1:48176", client=("127.0.0.1", 43210)) as http:
            def start(profile, issuer=parent):
                headers = {"Authorization": "Bearer " + antigravity.local_credential(issuer, profile),
                           "Accept": "application/json, text/event-stream"}
                response = http.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                               "clientInfo": {"name": "fixture", "version": "1"}},
                })
                assert response.status_code == 200
                headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
                headers["Mcp-Protocol-Version"] = "2025-11-25"
                assert http.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "method": "notifications/initialized",
                }).status_code == 202
                return headers

            sequence = 1

            def call(headers, tool="agent_list", error=None, **args):
                nonlocal sequence
                sequence += 1
                response = http.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": sequence, "method": "tools/call",
                    "params": {"name": tool, "arguments": args},
                })
                assert response.status_code == 200
                body = response.text
                if body.startswith(("event:", "data:")):
                    body = next(x[5:] for x in body.splitlines() if x.startswith("data:"))
                result = json.loads(body)["result"]
                if error:
                    assert result.get("isError") and error in result["content"][0]["text"]
                    return
                assert not result.get("isError"), result
                return result.get("structuredContent") or json.loads(result["content"][0]["text"])

            a, b, c = map(start, profiles)
            listing = [call(h, display_name="same") for h in (a, b, c)]
            fa, fb, fc = [item["self_fingerprint"] for item in listing]
            assert len({fa, fb, fc}) == 3
            assert all(item["peers"] == [] for item in listing)
            before = ctl.interop.admin_snapshot()
            assert before["matrix"] == [] and not before["delegate_tier_enabled"]
            assert {n["display_name"] for n in before["nodes"]} == {f"Antigravity acc{i}" for i in (1, 2, 3)}
            assert all(fp not in json.dumps(before) for fp in profiles)
            cross = {**a, "Mcp-Session-Id": b["Mcp-Session-Id"]}
            assert http.post("/mcp", headers=cross, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/list",
            }).status_code == 404
            ctl.interop.set_matrix_entry(fa, fb, "message", risk_acknowledged=True)
            with pytest.raises(InteropError, match=r"可委派操作|Delegation is locked"):
                ctl.interop.set_matrix_entry(fa, fc, "delegate", risk_acknowledged=True)
            for source, target in ((a, fc), (c, fb), (b, fa)):
                call(source, "agent_send", error="MATRIX_NOT_APPROVED", to_fp=target, text="blocked")
            call(c, "agent_send", error="IDENTITY_SPOOF_REJECTED", from_agent=fa, to_fp=fb, text="blocked")
            sent = call(a, "agent_send", to_fp=fb, text="profile one to two")
            assert call(c)["inbox"] == []
            assert [m["id"] for m in call(b)["inbox"]] == [sent["message_id"]]
            metadata = tmp_path / "antigravity-profiles" / (profiles[0] + ".json")
            metadata.write_text(json.dumps({"alias": "Renamed"}), encoding="utf-8")
            nodes = {n["fingerprint"]: n for n in ctl.interop.admin_snapshot()["nodes"]}
            assert nodes[fa]["display_name"] == "Renamed"
            assert call(start(profiles[0]))["self_fingerprint"] == fa
            store.rotate("local_http")
            rotated = call(start(profiles[0], store.get_token("local_http")))
            assert rotated["self_fingerprint"] not in {fa, fb, fc} and rotated["peers"] == []
    finally:
        ctl.shutdown()
