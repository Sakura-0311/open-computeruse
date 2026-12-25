"""Independent real SDK/synthetic local state epoch boundary regression."""
import asyncio
import json
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from desktop_smoke import FixtureObserver, use_fixture_observer
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.desktop_auth import RemoteEpochRevoked
from open_computeruse.remote_commit import commit_capability

@pytest.fixture
def setup(tmp_path):
    state = LocalState(tmp_path, startup_config={"tool_profile":"gemini_v1_full","data_roots":[]})
    activation = FullAccess.issue()
    ctl = Controls(state, full_access=activation, coordination_db_path=tmp_path/"coord.db")
    ctl.hotkey_registered = True
    use_fixture_observer(ctl, FixtureObserver())
    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    store.ensure_tokens()
    store.set_remote_switch(True, auto_close_hours=8)
    from hashlib import sha256
    from open_computeruse.interop import fingerprint_from_credential_material
    ctl.interop.set_swarm_enabled(True)
    ctl.interop.update_limits(allow_remote_interop=True)
    pub_tok = b"Bearer " + store.get_token("public_tunnel").encode("latin-1")
    pub_epoch = store.admit_remote_epoch()[0]
    pub_client, _ = store.authenticate(pub_tok, "public_tunnel", instance=activation.instance, expected_remote_epoch=pub_epoch)
    pub_fp = fingerprint_from_credential_material(f"client:{pub_client.label}:{pub_client.generation}:{sha256(pub_tok).hexdigest()}")
    ctl.interop.set_matrix_entry(pub_fp, "fp_fixture_peer", "message", risk_acknowledged=True)
    loc_tok = b"Bearer " + store.get_token("local_http").encode("latin-1")
    loc_client, _ = store.authenticate(loc_tok, "local_http", instance=activation.instance)
    loc_fp = fingerprint_from_credential_material(f"client:{loc_client.label}:{loc_client.generation}:{sha256(loc_tok).hexdigest()}")
    ctl.interop.set_matrix_entry(loc_fp, "fp_fixture_peer", "message", risk_acknowledged=True)
    app = create_app(state, ctl, port=48176, hub_local_token="synthetic-admin",
                     full_access_tokens=store, public_url="https://example.invalid/mcp",
                     oauth_clients_path=tmp_path/"clients.json", oauth_access_tokens_path=tmp_path/"oauth.json")
    try:
        yield ctl, store, app
    finally:
        ctl.shutdown()


def toggle(store):
    old = store.admit_remote_epoch()[0]
    writer = FullAccessTokenStore(store.state_dir, use_os_keychain=False)
    writer.set_remote_switch(False)
    writer.set_remote_switch(True, auto_close_hours=8)
    assert store.admit_remote_epoch()[0] != old


def start(http, store, public=True):
    headers = {"Authorization":"Bearer "+store.get_token("public_tunnel" if public else "local_http"),
               "Accept":"application/json, text/event-stream"}
    if public:
        headers["X-Forwarded-For"] = "192.0.2.1"
    result = http.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":1,"method":"initialize",
                  "params":{"protocolVersion":"2025-11-25","clientInfo":{"name":"fixture","version":"1"},"capabilities":{}}})
    assert result.status_code == 200, result.text
    headers["Mcp-Session-Id"] = result.headers["mcp-session-id"]
    headers["Mcp-Protocol-Version"] = "2025-11-25"
    assert http.post("/mcp",headers=headers,json={"jsonrpc":"2.0","method":"notifications/initialized"}).status_code == 202
    return headers


def call(http, headers, tool, args, ident):
    result = http.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":ident,"method":"tools/call",
                  "params":{"name":tool,"arguments":args}})
    assert result.status_code == 200, result.text
    raw = next(line[5:] for line in result.text.splitlines() if line.startswith("data:"))
    return json.loads(raw)


@pytest.mark.parametrize("kind", ["register","renew","release","create","delete","save","patch"])
def test_remote_mutation_waiting_before_worker_never_commits(setup, kind):
    ctl, store, app = setup
    with TestClient(app, base_url="http://127.0.0.1:48176", client=("127.0.0.1",43210)) as http:
        headers=start(http,store)
        def invoke(tool,args,ident=30):
            return call(http,headers,tool,args,ident)
        if kind != "register":
            assert not invoke("agent_register",{"action":"register","agent_id":"fixture-agent"},2)["result"]["isError"]
        if kind in ("renew","release"):
            assert not invoke("hub_lock",{"action":"acquire","resource":"clipboard","agent_id":"fixture-agent","ttl_s":30},3)["result"]["isError"]
        if kind in ("delete","patch"):
            ctl.playbooks.save(name="fixture", target="desktop", steps=[{"action":"click_text","text":"Fixture"}])
        targets = {
            "register":(ctl.hub.register_agent,"agent_register",{"action":"register","agent_id":"stale-agent"}),
            "renew":(ctl.hub.renew_lock,"hub_lock",{"action":"renew","resource":"clipboard","agent_id":"fixture-agent","ttl_s":300}),
            "release":(ctl.hub.release_lock,"hub_lock",{"action":"release","resource":"clipboard","agent_id":"fixture-agent"}),
            "create":(ctl.hub.create_task,"hub_task",{"action":"create","title":"stale-task","agent_id":"fixture-agent"}),
            "delete":(ctl.playbooks.delete,"playbook",{"action":"delete","name":"fixture"}),
            "save":(ctl.playbooks.save,"playbook",{"action":"save","name":"fixture","target":"desktop","steps_json":json.dumps([{"action":"click_text","text":"Fixture"}])}),
            "patch":(ctl.playbooks.patch_step,"playbook",{"action":"patch_step","name":"fixture","step_index":0,"step_json":json.dumps({"action":"click_text","text":"Stale"})}),
        }
        target, tool, args = targets[kind]
        original = asyncio.to_thread
        entered = []
        async def cross(fn,*a,**kw):
            if fn == target:
                toggle(store)
                entered.append(1)
            return await original(fn,*a,**kw)
        with patch("asyncio.to_thread",side_effect=cross):
            result = invoke(tool,args)
        assert entered == [1], result
        assert "error" in result or result["result"]["isError"], result
        if kind == "register":
            assert not any(a["agent_id"]=="stale-agent" for a in ctl.hub.summary()["online_agents"])
        elif kind in ("renew","release"):
            lock=ctl.hub.lock_status(resource="clipboard")["locks"]
            assert len(lock)==1 and lock[0]["expires_in_s"]<=30
        elif kind=="create":
            assert not any(t["title"]=="stale-task" for t in ctl.hub.list_tasks(viewer="fixture-agent")["tasks"])
        elif kind=="save":
            assert not (ctl.playbooks.root/"fixture.json").exists()
        else:
            assert ctl.playbooks.get("fixture")["steps"][0]["text"]=="Fixture"
        # New legitimate remote requests work; local credentials unaffected.
        fresh=start(http,store)
        assert not call(http,fresh,"agent_register",{"action":"register","agent_id":"fresh-agent"},31)["result"]["isError"]
        local=start(http,store,False)
        assert not call(http,local,"agent_register",{"action":"register","agent_id":"local-agent"},32)["result"]["isError"]


def test_remote_commit_guard_at_actual_hub_and_file_lock(setup):
    ctl, store, _ = setup
    old = store.authenticate(("Bearer "+store.get_token("public_tunnel")).encode(),"public_tunnel",instance=ctl.full_access.instance)[0]
    ctl.verify_client(old)
    token=commit_capability.set((lambda:ctl.remote_epoch_commit_guard(old),lambda:ctl.verify_client(old)))
    try:
        ctl.hub.register_agent(action="register",session_key="fixture",agent_id="fixture-agent")
        ctl.playbooks.save(name="fixture",target="desktop",steps=[{"action":"click_text","text":"Fixture"}])
        toggle(store)
        for op in (
            lambda:ctl.hub.send_mail(from_agent="fixture-agent",to_agent="other",subject="x",body="y"),
            lambda:ctl.hub.ack_mail(agent_id="fixture-agent",message_ids=["dummy"]),
            lambda:ctl.hub.try_acquire_lock(resource="clipboard",agent_id="fixture-agent",session_key="fixture"),
            lambda:ctl.hub.set_agent_swarm_paused(True,agent_id="fixture-agent",session_key="fixture"),
            lambda:ctl.playbooks.delete("fixture"),
        ):
            with pytest.raises(RemoteEpochRevoked):
                op()
        assert not ctl.hub.is_swarm_paused()
        assert ctl.hub.lock_status(resource="clipboard")["count"]==0
        assert ctl.hub.list_inbox(agent_id="other")==[]
        assert ctl.playbooks.get("fixture")["name"]=="fixture"
    finally:
        commit_capability.reset(token)


def test_gemini_queued_remote_revocation_never_calls_injected_backend(setup):
    ctl, store, _ = setup
    mgr = ctl.gemini_subagents
    calls = []
    mgr._executor = lambda run: calls.append(run.run_id) or {"output":"synthetic"}
    mgr.min_interval_s = 0
    old = store.authenticate(("Bearer "+store.get_token("public_tunnel")).encode(),"public_tunnel",instance=ctl.full_access.instance)[0]
    capability = (lambda:ctl.remote_epoch_commit_guard(old),lambda:ctl.verify_client(old))
    token = commit_capability.set(capability)
    try:
        with mgr._global_serial_lock:
            queued = mgr.enqueue(prompt="synthetic",backend="cli",account_id="fixture",owner="fixture",
                                 verify_owner=capability[1])
            assert queued["ok"]
            run_id = queued["run"]["run_id"]
            toggle(store)
            with pytest.raises(RemoteEpochRevoked):
                mgr.halt("fixture","stale")
            assert not mgr._accounts["fixture"].halted
            with pytest.raises(RemoteEpochRevoked):
                mgr.enqueue(prompt="stale",backend="cli",account_id="fixture",owner="fixture",
                            verify_owner=capability[1])
    finally:
        commit_capability.reset(token)
    result = mgr.wait(run_id,5,owner="fixture")
    assert not calls
    assert mgr._runs[run_id].status == "cancelled",result
    assert mgr.halt("fixture","local")["ok"]
    token = commit_capability.set(capability)
    try:
        with pytest.raises(RemoteEpochRevoked):
            mgr.resume("fixture")
        assert mgr._accounts["fixture"].halted
    finally:
        commit_capability.reset(token)
    fresh = store.authenticate(("Bearer "+store.get_token("public_tunnel")).encode(),"public_tunnel",instance=ctl.full_access.instance)[0]
    token = commit_capability.set((lambda:ctl.remote_epoch_commit_guard(fresh),lambda:ctl.verify_client(fresh)))
    try:
        assert mgr.resume("fixture")["ok"]
        assert not mgr._accounts["fixture"].halted
    finally:
        commit_capability.reset(token)


def test_stale_task_claim_and_update_do_not_change_state(setup):
    ctl, store, _ = setup
    hub=ctl.hub
    hub.register_agent(action="register",session_key="fixture",agent_id="fixture-agent")
    pending=hub.create_task(title="pending",created_by="fixture-agent")["task"]["task_id"]
    old=store.authenticate(("Bearer "+store.get_token("public_tunnel")).encode(),"public_tunnel",instance=ctl.full_access.instance)[0]
    token=commit_capability.set((lambda:ctl.remote_epoch_commit_guard(old),lambda:ctl.verify_client(old)))
    try:
        toggle(store)
        with pytest.raises(RemoteEpochRevoked):
            asyncio.run(hub.claim_task_async(task_id=pending,agent_id="fixture-agent",session_key="fixture"))
        with pytest.raises(RemoteEpochRevoked):
            hub.update_task(task_id=pending,agent_id="fixture-agent",status="canceled")
        with pytest.raises(RemoteEpochRevoked):
            hub.complete_task(task_id=pending,agent_id="fixture-agent",status="failed",auto_retry=True)
        assert hub.get_task(task_id=pending,viewer="fixture-agent")["task"]["status"]=="pending"
    finally:
        commit_capability.reset(token)
    assert asyncio.run(hub.claim_task_async(task_id=pending,agent_id="fixture-agent",session_key="fixture"))["claimed"]
