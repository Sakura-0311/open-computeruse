"""Offline remote-generation revocation, using only synthetic credential stores."""
import asyncio
import json
from unittest.mock import patch
import pytest
from starlette.applications import Starlette
from starlette.responses import Response
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.oauth import OAuthServer, OAuthEndpoints, OAuthClient, MCP_SCOPE
from open_computeruse.core import Controls
from open_computeruse.desktop_auth import DesktopAuthorizationError
from open_computeruse.server import BearerGate, _CLIENT_STATE_KEY


@pytest.fixture
def fixture(tmp_path):
    activation=FullAccess.issue()
    store=FullAccessTokenStore(tmp_path,use_os_keychain=False)
    tokens=store.ensure_tokens()
    store.set_remote_switch(True,auto_close_hours=1)
    oauth=OAuthServer(OAuthEndpoints.from_public_url("https://fixture.invalid/mcp"),access_mode="full",persist_tokens=False,persist_access_tokens=False,clients_path=tmp_path/"clients.json",access_tokens_path=tmp_path/"access.json")
    oauth._clients["synthetic-client"]=OAuthClient("synthetic-client",("http://127.0.0.1:9999/cb",),"Fixture",issuer=oauth.endpoints.issuer)
    oauth_token=json.loads(oauth._issue_token_pair("synthetic-client",MCP_SCOPE,oauth.endpoints.resource,"family-fixture").body)["access_token"]
    ctl=Controls.__new__(Controls)
    ctl.full_access=activation; ctl.full_access_tokens=store; ctl.full_access_oauth=oauth
    return activation,store,oauth,ctl,{"scoped":tokens["public_tunnel"],"legacy":activation.local_credential(),"oauth":oauth_token,"local":tokens["local_http"]}


def principal(fixture, kind):
    activation,store,oauth,ctl,tokens=fixture
    presented=f"Bearer {tokens[kind]}".encode()
    epoch=store.admit_remote_epoch()[0]
    if kind in {"scoped","local"}:
        return store.authenticate(presented,"public_tunnel" if kind=="scoped" else "local_http",instance=activation.instance)[0]
    if kind=="legacy": return activation.public_principal(epoch)
    return oauth.full_access_principal(oauth.authenticate_bearer(presented),instance=activation.instance,request_scope="public_tunnel",remote_epoch=epoch)


def toggle(fixture):
    store=fixture[1]
    old=store.admit_remote_epoch()[0]
    # Separate instance simulates a console writer and proves on-disk visibility.
    writer=FullAccessTokenStore(store.state_dir,use_os_keychain=False)
    writer.set_remote_switch(False,auto_close_hours=1)
    assert store.admit_remote_epoch()[0] is None
    writer.set_remote_switch(True,auto_close_hours=1)
    assert store.admit_remote_epoch()[0] != old


@pytest.mark.parametrize("kind",["scoped","legacy","oauth"])
def test_old_principal_rejected_and_new_credential_unchanged(fixture,kind):
    old=principal(fixture,kind); local=principal(fixture,"local"); ctl=fixture[3]
    ctl.verify_client(old); ctl.verify_client(local)
    toggle(fixture)
    with pytest.raises(DesktopAuthorizationError): ctl.verify_client(old)
    new=principal(fixture,kind)
    assert new.generation==old.generation and new.remote_epoch!=old.remote_epoch and new!=old
    ctl.verify_client(new); ctl.verify_client(local)
    assert principal(fixture,"local")==local
    from dataclasses import replace
    with pytest.raises(DesktopAuthorizationError): ctl.verify_client(replace(new,remote_epoch=None))
    assert not fixture[1].validate_remote_epoch(old.remote_epoch)[0]


@pytest.mark.parametrize("kind",["scoped","legacy","oauth"])
@pytest.mark.parametrize("wait",["body","duplicate"])
def test_old_admission_body_and_duplicate_wait_never_dispatch(fixture,kind,wait):
    activation,store,oauth,ctl,tokens=fixture
    async def scenario():
        gate=BearerGate(Starlette(),Starlette(),"synthetic",["localhost:1234"],[],lambda *_:None,full_access=activation,full_access_tokens=store,oauth=oauth)
        dispatches=[]
        async def app(scope,receive,send):
            dispatches.append(scope["state"][_CLIENT_STATE_KEY]); await Response(status_code=204)(scope,receive,send)
        gate.app=gate.google_app=app
        old=principal(fixture,kind); sid="a"*32; gate.client_sessions[sid]=old
        def scope(session=sid):
            headers=[(b"host",b"localhost:1234"),(b"authorization",f"Bearer {tokens[kind]}".encode()),(b"accept",b"application/json, text/event-stream"),(b"x-forwarded-for",b"192.0.2.1")]
            if session: headers.append((b"mcp-session-id",session.encode()))
            return {"type":"http","method":"POST","path":"/mcp","headers":headers,"client":("127.0.0.1",1234)}
        arrived=asyncio.Event(); release=asyncio.Event(); sent=[]
        async def send(msg):sent.append(msg)
        body={"type":"http.request","body":b'{"jsonrpc":"2.0","id":23,"method":"tools/list"}'}
        async def receive():
            arrived.set()
            if wait=="body": await release.wait()
            return body
        lock=asyncio.Lock()
        if wait=="duplicate":
            await lock.acquire(); gate._id_locks[(sid,"23")]=lock
        task=asyncio.create_task(gate._http(scope(),receive,send))
        await asyncio.wait_for(arrived.wait(),3)
        if wait=="duplicate":
            async def wait_locked():
                while not getattr(lock,"_waiters",None): await asyncio.sleep(0)
            await asyncio.wait_for(wait_locked(),3)
        try: toggle(fixture)
        finally:
            release.set()
            if lock.locked():lock.release()
        await asyncio.wait_for(task,3)
        assert sent[0]["status"]==403 and not dispatches
        async def invoke(session):
            sent.clear(); await gate._http(scope(session),receive,send); return sent[0]["status"]
        assert await invoke(sid)==404 and not dispatches  # old SDK session cannot reconnect
        assert await invoke(None)==204 and len(dispatches)==1
        assert dispatches[0]==principal(fixture,kind) and dispatches[0]!=old
        assert await invoke(sid)==404 and len(dispatches)==1
    asyncio.run(scenario())


def test_scoped_authentication_does_not_rebind_expected_epoch(fixture):
    activation,store,_,_,tokens=fixture
    old=store.admit_remote_epoch()[0]; toggle(fixture)
    result,error=store.authenticate(f"Bearer {tokens['scoped']}".encode(),"public_tunnel",instance=activation.instance,expected_remote_epoch=old)
    assert result is None and error=="remote_access_epoch_changed"


@pytest.mark.parametrize("kind",["scoped","legacy","oauth"])
@pytest.mark.parametrize("stage",["queue","approval","dispatched"])
def test_worker_and_approval_epoch_revocation(fixture,kind,stage,tmp_path):
    import threading
    from unittest.mock import Mock, PropertyMock
    from desktop_smoke import FixtureObserver, use_fixture_observer
    from open_computeruse.core import ExecutionError, ExecutionReceipt
    from open_computeruse.state import LocalState
    from open_computeruse.scope_store import ScopeStore
    from open_computeruse.desktop_auth import AuthorizationPolicy
    activation,store,oauth,_,_=fixture
    state_dir=tmp_path/"control-state"; state_dir.mkdir()
    state=LocalState(state_dir,startup_config={"tool_profile":"gemini_v1_full","data_roots":[]})
    ctl=Controls(state,full_access=activation,coordination_db_path=state_dir/"coord.db")
    ctl.full_access_tokens=store; ctl.full_access_oauth=oauth
    ctl.hotkey_registered=True; use_fixture_observer(ctl,FixtureObserver())
    # No external process or actual approval/input is exercised.
    ctl.tailscale_funnel.stop=Mock()
    old=principal(fixture,kind); local=principal(fixture,"local")
    ctl.desktop.authorizations.issue_session("fixture-task",old,ctl.desktop.authorizations.policy())
    ctl.desktop.authorizations.issue_session("local-task",local,ctl.desktop.authorizations.policy())
    ctl.desktop.transport=old; old_source=ctl.desktop._source(); old_cache_key=ctl.desktop._scope_session_key("fixture-task")
    ctl.desktop.transport=local; local_source=ctl.desktop._source()
    ctl.desktop.transport=None
    entered=threading.Event(); release=threading.Event(); commits=[]; receipt=ExecutionReceipt(outcome="not_executed")
    def hold():
        entered.set(); assert release.wait(5)
    def prompt(*args,**kwargs):
        hold()
        assert ctl.desktop._approval_interrupted()
        return True
    def action():
        if stage=="approval":
            ctl.desktop.approve("Fixture", "Fixture", "Synthetic",risk="L3",require_confirmation=True)
        ctl.desktop.require_running()
        commits.append(1)
        if stage=="dispatched":hold()
        return {"ok":True}
    async def scenario():
        if stage=="queue": ctl.worker.submit(hold); assert await asyncio.to_thread(entered.wait,3)
        task=asyncio.create_task(ctl.run("fixture_action","L2",action,transport=old,connector_tool=receipt))
        if stage=="queue":
            async def queued():
                while not ctl._working: await asyncio.sleep(0)
            await asyncio.wait_for(queued(),3)
        else: assert await asyncio.to_thread(entered.wait,3)
        try:toggle(fixture)
        finally:release.set()
        with pytest.raises(ExecutionError) as error: await asyncio.wait_for(task,5)
        assert len(commits)==(1 if stage=="dispatched" else 0)
        assert receipt.outcome==("not_executed" if stage=="queue" else "unknown")
        if stage!="queue":assert "action_outcome_unknown" in str(error.value)
        new=principal(fixture,kind); ctl.verify_client(new); ctl.verify_client(local)
        with pytest.raises(DesktopAuthorizationError): ctl.desktop.authorizations.valid_session("fixture-task",new)
        ctl.desktop.authorizations.valid_session("local-task",local)
        ctl.desktop.transport=new; assert ctl.desktop._source()==old_source
        assert ctl.desktop._scope_session_key("fixture-task")!=old_cache_key
        ctl.desktop.transport=local; assert ctl.desktop._source()==local_source
        ctl.desktop.transport=None
        fresh=await ctl.run("fixture_action","L2",lambda:{"ok":True},transport=new)
        assert fresh=={"ok":True} and len(commits)==(1 if stage=="dispatched" else 0)
    try:
        with patch.object(ScopeStore,"enabled",new_callable=PropertyMock,return_value=False), patch("open_computeruse.desktop.confirm",side_effect=prompt):
            asyncio.run(scenario())
    finally:
        release.set(); ctl.shutdown()


@pytest.mark.parametrize("kind",["scoped","legacy","oauth"])
def test_saved_approvals_and_profile_identity_preserved_but_pending_and_session_do_not_cross(fixture,kind,tmp_path):
    import sys
    from dataclasses import replace
    from contextlib import contextmanager
    from copy import deepcopy
    from types import SimpleNamespace
    from open_computeruse.scope_auth import ScopedActions
    from open_computeruse.scope_store import ScopeStore, Scope
    from open_computeruse.core import _persistent_browser_profile_key
    ctl=fixture[3]; old=principal(fixture,kind)
    obj=ScopedActions(); obj.transport=old
    source=obj._source(); old_key=obj._scope_session_key("same-session")
    profile_key=_persistent_browser_profile_key(old,["example.invalid"])
    scopes=ScopeStore(tmp_path/"approval-fixture")
    # Synthetic in-memory backing store (matches this module's offline synthetic-store design
    # and test_remote_epoch_scope_commit.py): test grant-reuse logic without requiring Windows DPAPI.
    scopes.folder.mkdir(parents=True, exist_ok=True)
    persisted={"enabled":False,"revision":"","grants":[],"allow_remembered_launch":False,"allow_trusted_sidekick":False,"console_revoke_pending":False}
    store_lock=scopes._lock
    @contextmanager
    def synthetic_transaction():
        with store_lock:
            yield deepcopy(persisted)
    def synthetic_save(state):
        with store_lock:
            persisted.clear(); persisted.update(deepcopy(state))
    scopes._transaction=synthetic_transaction; scopes._save=synthetic_save; scopes._read=lambda: deepcopy(persisted)
    scopes.manage("enable")
    scope=Scope(sys.executable,"a"*64,"observe","L1",source,"fixture")
    persistent=scopes.resolve(scope,old_key,lambda _:"30d",lambda:ctl.verify_client(old),"fixture")
    session_scope=replace(scope,boundary="session")
    ephemeral=scopes.resolve(session_scope,old_key,lambda _:"session",lambda:ctl.verify_client(old),"fixture")
    toggle(fixture); new=principal(fixture,kind); obj.transport=new
    assert obj._source()==source
    assert _persistent_browser_profile_key(new,["example.invalid"])==profile_key
    new_key=obj._scope_session_key("same-session"); assert new_key!=old_key
    with pytest.raises(DesktopAuthorizationError):
        scopes.resolve(scope,old_key,lambda _:None,lambda:ctl.verify_client(old),"fixture")
    reused=scopes.resolve(scope,new_key,lambda _:pytest.fail("persistent grant must be retained"),lambda:ctl.verify_client(new),"fixture")
    assert reused["id"]==persistent["id"]
    with pytest.raises(PermissionError):
        scopes.resolve(session_scope,new_key,lambda _:None,lambda:ctl.verify_client(new),"fixture")
    scopes.end_session("same-session"); assert not scopes.sessions
    pending=replace(scope,boundary="pending")
    transactions=0; original=scopes._transaction
    @contextmanager
    def second_transaction_after_toggle():
        nonlocal transactions
        transactions+=1
        if transactions==2: toggle(fixture)
        with original() as state: yield state
    with patch.object(scopes,"_transaction",second_transaction_after_toggle), pytest.raises(DesktopAuthorizationError):
        scopes.resolve(pending,new_key,lambda _:"30d",lambda:ctl.verify_client(new),"fixture")
    assert [g["id"] for g in scopes.manage()["grants"]]==[persistent["id"]]


def test_emergency_veto_does_not_wait_on_store_for_remote_epoch(fixture):
    import threading
    from unittest.mock import patch
    activation,store,_,_,tokens=fixture
    old=principal(fixture,"scoped")
    # Simulate the existing immediate local Stop latch, not a persisted write.
    store._emergency_closed.set()
    with patch.object(store,"_locked_store",side_effect=AssertionError("remote veto must not wait for store")):
        assert store.admit_remote_epoch()[0] is None
        assert not store.validate_remote_epoch(old.remote_epoch)[0]
        assert not store.validate_principal(old,instance=activation.instance)
        assert store.authenticate(f"Bearer {tokens['scoped']}".encode(),"public_tunnel",instance=activation.instance)[0] is None


@pytest.mark.parametrize("kind",["scoped","legacy","oauth"])
def test_real_sdk_remote_emergency_receipt_only_for_current_admission(fixture,kind,tmp_path):
    from unittest.mock import Mock
    from starlette.testclient import TestClient
    from desktop_smoke import FixtureObserver, use_fixture_observer
    from open_computeruse.state import LocalState
    from open_computeruse.server import create_app
    activation,store,_,_,tokens=fixture
    root=tmp_path/"emergency-control"; root.mkdir()
    state=LocalState(root,startup_config={"tool_profile":"gemini_v1_full","data_roots":[]})
    ctl=Controls(state,full_access=activation,coordination_db_path=root/"coord.db")
    ctl.hotkey_registered=True; use_fixture_observer(ctl,FixtureObserver())
    ctl.tailscale_funnel.stop=Mock(); ctl.dispatcher.stop_all=Mock(return_value=0)
    app=create_app(state,ctl,port=48179,hub_local_token="synthetic-admin",full_access_tokens=store,public_url="https://fixture.invalid/mcp",oauth_clients_path=root/"clients.json",oauth_access_tokens_path=root/"oauth.json")
    if kind=="oauth":
        oauth=app.oauth
        oauth._clients["synthetic-client"]=OAuthClient("synthetic-client",("http://127.0.0.1:9999/cb",),"Fixture",issuer=oauth.endpoints.issuer)
        token=json.loads(oauth._issue_token_pair("synthetic-client",MCP_SCOPE,oauth.endpoints.resource,"fixture-family").body)["access_token"]
    else:token=tokens[kind]
    try:
        with TestClient(app,base_url="http://127.0.0.1:48179",client=("127.0.0.1",43210)) as client:
            def start():
                headers={"Authorization":f"Bearer {token}","Accept":"application/json, text/event-stream","X-Forwarded-For":"192.0.2.1"}
                r=client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","clientInfo":{"name":"fixture","version":"1"},"capabilities":{}}})
                assert r.status_code==200
                headers["Mcp-Session-Id"]=r.headers["mcp-session-id"];headers["Mcp-Protocol-Version"]="2025-11-25"
                assert client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","method":"notifications/initialized"}).status_code==202
                return headers
            def stop(headers):
                return client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"emergency_stop","arguments":{}}})
            old=start(); old_principal=app.client_sessions[old["Mcp-Session-Id"]]; toggle(fixture)
            assert stop(old).status_code==404 and not ctl.stopped.is_set()
            # Simulates an already admitted request delayed before the latch.
            with pytest.raises(DesktopAuthorizationError): ctl.latch_remote_stop(old_principal)
            assert not ctl.stopped.is_set()
            new=start(); result=stop(new)
            assert result.status_code==200
            body=next((x[5:] for x in result.text.splitlines() if x.startswith("data:")),result.text)
            rpc=json.loads(body)["result"]
            assert not rpc.get("isError")
            receipt=rpc.get("structuredContent") or json.loads(rpc["content"][0]["text"])
            assert receipt["stopped"] and receipt["local_stopped"] and receipt["durable_confirmed"]
            assert receipt["durable_outcomes"]["remote_close"]=="confirmed"
            assert "coordination" not in receipt and not store.is_remote_allowed()[0]
            assert stop(new).status_code==403
    finally:ctl.shutdown()
