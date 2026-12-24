"""Synthetic commit-boundary tests; deliberately no real credential material or services."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import threading
from unittest.mock import patch
import pytest
from open_computeruse.core import Controls
from open_computeruse.desktop_auth import ClientScope, RemoteEpochRevoked
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.scope_store import Scope, ScopeStore


@pytest.fixture
def fixture(tmp_path):
    source=ScopeStore(tmp_path)
    persisted={"enabled":True,"revision":"r","grants":[],"allow_remembered_launch":False,"console_revoke_pending":False}
    @contextmanager
    def transaction(): yield deepcopy(persisted)
    def save(state): persisted.update(deepcopy(state))
    source._transaction=transaction; source._save=save
    scope=Scope(str(tmp_path/"fixture.exe"),"a"*64,"observe","L1","synthetic-origin")
    token=FullAccessTokenStore.__new__(FullAccessTokenStore)
    token._emergency_closed=threading.Event(); lock=threading.RLock(); epoch=["G1"]
    @contextmanager
    def store_lock():
        with lock: yield
    token._locked_store=store_lock
    token.validate_remote_epoch=lambda expected: (expected==epoch[0], "")
    ctl=Controls.__new__(Controls); ctl.full_access_tokens=token; ctl.stopped=threading.Event()
    principal=ClientScope("full-access-public_tunnel","synthetic", "fixture", "G1")
    def check():
        if epoch[0]!=principal.remote_epoch: raise RemoteEpochRevoked("stale synthetic principal")
    def guard(): return ctl.remote_epoch_commit_guard(principal)
    return source,persisted,scope,token,lock,epoch,check,guard


def test_approval_commits_before_switch_or_denied_after_switch(fixture):
    src,state,scope,token,lock,epoch,check,guard=fixture
    writer_started=threading.Event(); writer_finished=threading.Event(); start=threading.Event()
    def toggle():
        assert start.wait(3)
        writer_started.set()
        with lock: epoch[0]="G2"
        writer_finished.set()
    t=threading.Thread(target=toggle);t.start()
    real_save=src._save
    def save(candidate):
        start.set(); assert writer_started.wait(3)
        assert epoch[0]=="G1" and not writer_finished.is_set()
        real_save(candidate)
    try:
        with patch.object(src,"_save",save):
            grant=src.resolve(scope,"s",lambda _:"30d",check,"fixture",commit_guard=guard)
    finally:
        start.set(); t.join(3)
    assert writer_finished.is_set() and epoch[0]=="G2"
    assert state["grants"][0]["id"]==grant["id"]
    # A previously committed grant may still be used by a genuinely new
    # admission, but the old principal cannot use or append one.
    with pytest.raises(RemoteEpochRevoked):src.resolve(scope,"s",lambda _:None,check,"fixture",commit_guard=guard)
    new=src.resolve(scope,"new",lambda _:pytest.fail("existing rule lost"),lambda:None,"fixture")
    assert new["id"]==grant["id"]


def test_toggle_after_check_before_guard_denies_persistence(fixture):
    src,state,scope,_,lock,epoch,check,guard=fixture
    @contextmanager
    def stale_guard():
        with lock:epoch[0]="G2"
        with guard():yield
    with pytest.raises(RemoteEpochRevoked):
        src.resolve(scope,"s",lambda _:"30d",check,"fixture",commit_guard=stale_guard)
    assert state["grants"]==[] and not src.audit.exists()


@pytest.mark.parametrize("duration",["30d","session"])
def test_audit_failure_does_not_publish_new_grant_or_session(fixture,duration):
    src,state,scope,*_,check,guard=fixture
    class FailedAudit:
        def open(self,*a,**kw):raise OSError("synthetic audit failure")
    src.audit=FailedAudit()
    with pytest.raises(OSError):src.resolve(scope,"s",lambda _:duration,check,"fixture",commit_guard=guard)
    assert state["grants"]==[] and src.sessions=={}


def test_persistence_failure_audit_is_not_success(fixture):
    import json
    src,state,scope,*_,check,guard=fixture
    with patch.object(src,"_save",side_effect=OSError("synthetic atomic save failure")), pytest.raises(OSError):
        src.resolve(scope,"s",lambda _:"30d",check,"fixture",commit_guard=guard)
    assert state["grants"]==[]
    record=json.loads(src.audit.read_text(encoding="utf-8"))
    assert record["persistence"]=="attempted" and record["phase"]=="decision_before_commit" and "success" not in record


def test_scope_action_guard_captures_original_principal(tmp_path):
    from unittest.mock import Mock
    from open_computeruse.scope_auth import ScopedActions
    action=ScopedActions(); original=ClientScope("full-access-public_tunnel","synthetic","fixture","G1")
    action._request=threading.local(); action.start_request("fixture"); action.transport=original; action.require_running=Mock(); action.scopes=Mock(); action.scopes.resolve.return_value={"fixture":True}
    action.remote_epoch_commit_guard=Mock(); action._console_source=Mock(return_value=None)
    result=action._authorize_scope("observe","Fixture","Fixture","Synthetic",session="task",application=(str(tmp_path/"fixture.exe"),"a"*64),risk="L1")
    assert result=={"fixture":True}
    guard=action.scopes.resolve.call_args.kwargs["commit_guard"]
    action.transport=ClientScope("full-access-public_tunnel","synthetic","fixture","G2")
    guard(); action.remote_epoch_commit_guard.assert_called_once_with(original)
