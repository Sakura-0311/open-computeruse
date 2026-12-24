"""Temporary synthetic files only: final epoch commit boundary and recovery cleanup."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
import pytest
from open_computeruse import full_access_files as f
from open_computeruse.desktop_auth import RemoteEpochRevoked
from open_computeruse.remote_commit import commit_capability

pytestmark=pytest.mark.skipif(os.name!="nt",reason="Windows native handle fixture")


@pytest.mark.parametrize("operation",["mkdir","move","write-new","write-existing","delete"])
@pytest.mark.parametrize("denied",[False,True])
@pytest.mark.parametrize("source",["explicit","captured"])
def test_final_native_file_commit_and_staging_cleanup(tmp_path,operation,denied,source):
    files=f.FullAccessFiles([str(tmp_path)],())
    target=tmp_path/"file.txt"; destination=tmp_path/"moved.txt"
    if operation in {"move","write-existing","delete"}:target.write_text("before",encoding="utf-8")
    if operation=="mkdir":target=tmp_path/"folder"
    active=False; entries=[]; marked=set(); closes=[]; native_open=f._open; native_mark=f._mark_deleted
    @contextmanager
    def guard():
        nonlocal active
        entries.append(operation)
        if denied:raise RemoteEpochRevoked("synthetic stale admission")
        active=True
        try:yield
        finally:active=False
    def check():assert not active
    def confirm(*_):assert not active;return True
    @contextmanager
    def open_spy(path,*args,**kwargs):
        handle=None
        with native_open(path,*args,**kwargs) as row:
            handle=row[0]
            yield row
        if handle in marked:
            # Delete disposition is committed by this handle close.
            assert active
            closes.append(handle)
    def mark_spy(handle):
        if active:marked.add(handle)
        return native_mark(handle)
    original_move=f._move_file; original_rename=f._rename
    def move_spy(*args):assert active;return original_move(*args)
    def rename_spy(*args):assert active;return original_rename(*args)
    token=commit_capability.set((guard,check)) if source=="captured" else None
    try:
        opts={"commit_guard":guard} if source=="explicit" else {}
        actual="write" if operation.startswith("write") else operation
        with patch.object(f,"_open",open_spy),patch.object(f,"_mark_deleted",mark_spy),patch.object(f,"_move_file",move_spy),patch.object(f,"_rename",rename_spy):
            if denied:
                with pytest.raises(RemoteEpochRevoked):files.run(actual,str(target),str(destination) if actual=="move" else None,"after" if actual=="write" else None,check,confirm,**opts)
            else:
                files.run(actual,str(target),str(destination) if actual=="move" else None,"after" if actual=="write" else None,check,confirm,**opts)
        assert entries==[operation] and not list(tmp_path.glob(".gemini-write-*"))
        if denied:
            assert not destination.exists()
            if operation in {"mkdir","write-new"}:assert not target.exists()
            else:assert target.read_text(encoding="utf-8")=="before"
        elif operation=="delete":assert not target.exists() and len(closes)==1
        elif operation=="mkdir":assert target.is_dir()
        elif operation=="move":assert not target.exists() and destination.read_text(encoding="utf-8")=="before"
        else:assert target.read_text(encoding="utf-8")=="after"
    finally:
        if token is not None:commit_capability.reset(token)


@pytest.mark.parametrize("existed",[False,True])
@pytest.mark.parametrize("denied",[False,True])
def test_manual_rollback_commit_uses_guard_through_handle_close(tmp_path,existed,denied):
    import base64
    from open_computeruse.gemini_subagent import GeminiSubagentManager
    root=tmp_path/"data";root.mkdir();journal_dir=tmp_path/"journals";journal_dir.mkdir()
    files=f.FullAccessFiles([str(root)],());target=root/"fixture.txt";target.write_bytes(b"after")
    run_id="gsub-123456789abc"; journal=journal_dir/f"{run_id}.json"
    journal.write_text(json.dumps({"run_id":run_id,"owner":"fixture","rolled_back":False,"files":[{
        "path":str(target),"existed":existed,"before_b64":base64.b64encode(b"before").decode() if existed else None,
        "before_sha256":sha256(b"before").hexdigest() if existed else None,"after_sha256":sha256(b"after").hexdigest()}]}),encoding="utf-8")
    manager=GeminiSubagentManager.__new__(GeminiSubagentManager);manager._controls=SimpleNamespace(full_access=True,full_files=files)
    manager._rollback_dir=journal_dir;manager._emergency_stopped=False;manager._lock=threading.RLock();manager._runs={};manager._audit=Mock()
    active=False; commits=[]; marks=set(); closes=[]; native_open=f._open;native_mark=f._mark_deleted;native_replace=os.replace
    @contextmanager
    def guard():
        nonlocal active
        commits.append(1)
        if denied:raise RemoteEpochRevoked("synthetic stale admission")
        active=True
        try:yield
        finally:active=False
    @contextmanager
    def open_spy(path,*args,**kw):
        with native_open(path,*args,**kw) as row:
            handle=row[0];yield row
        if handle in marks:assert active;closes.append(handle)
    def mark_spy(handle):assert active;marks.add(handle);return native_mark(handle)
    def replace_spy(*args):assert active;return native_replace(*args)
    token=commit_capability.set((guard,lambda:None))
    try:
        with patch.object(f,"_open",open_spy),patch.object(f,"_mark_deleted",mark_spy),patch("open_computeruse.gemini_subagent.os.replace",replace_spy):
            if denied:
                with pytest.raises(RemoteEpochRevoked):manager.rollback(run_id,owner="fixture",verify_owner=lambda:None)
            else:assert manager.rollback(run_id,owner="fixture",verify_owner=lambda:None)["ok"]
        assert commits==[1] and not list(root.glob("*.gsub-rb-*"))
        if denied:assert target.read_bytes()==b"after" and not json.loads(journal.read_text())['rolled_back']
        elif existed:assert target.read_bytes()==b"before"
        else:assert not target.exists() and len(closes)==1
    finally:commit_capability.reset(token)


@pytest.mark.parametrize("operation",["mkdir","move","write","delete"])
def test_switch_while_final_guard_waits_never_commits(tmp_path,operation):
    files=f.FullAccessFiles([str(tmp_path)],());target=tmp_path/"fixture.txt"; destination=tmp_path/"moved.txt"
    if operation!="mkdir":target.write_text("before",encoding="utf-8")
    lock=threading.RLock(); may_switch=threading.Event(); writer_locked=threading.Event(); guard_waiting=threading.Event(); current=["G1"]
    def switch():
        assert may_switch.wait(3)
        with lock:
            writer_locked.set()
            assert guard_waiting.wait(3)
            current[0]="G2"
    writer=threading.Thread(target=switch);writer.start()
    def check():assert current[0]=="G1"
    @contextmanager
    def guard():
        may_switch.set(); assert writer_locked.wait(3)
        # Verify a real lock is contended, then permit only the writer to
        # transition before the waiting guard can enter its commit window.
        assert not lock.acquire(blocking=False)
        guard_waiting.set()
        with lock:
            if current[0]!="G1":raise RemoteEpochRevoked("synthetic prior epoch")
            yield
    try:
        with pytest.raises(RemoteEpochRevoked):files.run(operation,str(target),str(destination) if operation=="move" else None,"after" if operation=="write" else None,check,lambda *_:True,commit_guard=guard)
    finally:may_switch.set();guard_waiting.set();writer.join(3)
    assert not destination.exists() and not list(tmp_path.glob(".gemini-write-*"))
    if operation=="mkdir":assert not target.exists()
    else:assert target.read_text(encoding="utf-8")=="before"


def test_controls_filesystem_captures_principal_in_commit_callback():
    from contextlib import nullcontext
    from open_computeruse.core import Controls
    from open_computeruse.desktop_auth import ClientScope
    ctl=Controls.__new__(Controls);old=ClientScope("full-access-public_tunnel","synthetic","fixture","G1")
    ctl.desktop=SimpleNamespace(transport=old,require_scope=Mock(),scopes=SimpleNamespace(enabled=False))
    ctl.full_access=True;ctl.full_files=SimpleNamespace(roots=["fixture"],run=Mock())
    ctl.remote_epoch_commit_guard=Mock(return_value=nullcontext())
    def run(*args,**kwargs):
        ctl.desktop.transport=ClientScope("full-access-public_tunnel","synthetic","fixture","G2")
        with kwargs["commit_guard"]():pass
        return {"fixture":True}
    ctl.full_files.run.side_effect=run
    assert ctl.filesystem("task","mkdir","fixture",None,None)=={"fixture":True}
    ctl.remote_epoch_commit_guard.assert_called_once_with(old)
