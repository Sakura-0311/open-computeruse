"""Tests for v4.6.3 persistent wake queue, trigger rules, coalescing, non-focus-stealing
web tab wake, Meta Muse scheduled-poll-only handling, and real heartbeat presence.
"""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.oauth import MCP_SCOPE, _s256_challenge
from open_computeruse.room_bus import RoomBus, close_all_room_buses, get_room_bus
from open_computeruse.room_wake import compute_presence, get_room_wake_hub
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
from open_computeruse.web_member_profiles import (
    canonical_remote_member_key,
    get_web_member_wake_enabled,
    set_web_mcp_members_enabled,
    set_web_member_wake_enabled,
)
from open_computeruse.web_member_wake import (
    WAKE_PROMPT_TEXT,
    WebWakeWorker,
    _cdp_runtime_evaluate,
    attempt_web_member_wake,
    build_web_wake_js,
)

ADMIN_TOKEN = "wake-v463-admin-token"
AH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
PUBLIC_URL = "https://wake-fixture.example.test/mcp"
PUBLIC_HDRS = {"Host": "wake-fixture.example.test", "X-Forwarded-For": "203.0.113.42"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_bus(tmp_path: Path, name: str = "interop.db", *, clock=None, enable_web_mcp: bool = True) -> RoomBus:
    state = LocalState(tmp_path / "state")
    if enable_web_mcp:
        set_web_mcp_members_enabled(True, state)
    return RoomBus(state=state, db_path=tmp_path / name, start_daemon=False, clock=clock)


def _register_web_principal(bus: RoomBus, cid: str, platform: str, alias: str) -> str:
    mk = canonical_remote_member_key(cid)
    fp = f"fp_{cid.replace('-', '_')}"
    now = time.time()
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_remote_principals ("
            "principal_key, oauth_client_id, node_fp, client_name, alias, platform, status, bound_by, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, 'active', 'local_user', ?, ?)",
            (mk, cid, fp, alias, alias, platform, now, now),
        )
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings ("
            "node_fp, member_key, member_kind, oauth_client_id, ingress_scope, bound_at, last_seen_at"
            ") VALUES (?, ?, 'remote', ?, 'remote', ?, ?)",
            (fp, mk, cid, now, now),
        )
    return mk


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path: Path, monkeypatch):
    sdir = tmp_path / "state"
    sdir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(sdir))


def _create_remote_room(bus: RoomBus, title: str = "唤醒测试群") -> str:
    from open_computeruse.interop import AgentInteropBus

    ib = AgentInteropBus(db_path=bus.db_path)
    try:
        ib.get_config()
    finally:
        ib.close()
    with bus._tx() as conn:
        conn.execute("UPDATE interop_config SET allow_remote_interop=1 WHERE id=1")
    r = bus.http_create_room({"title": title, "allow_remote_members": True})
    rid = r["room_id"]
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
    return rid


def test_wake_triggers_broadcast_ignored_and_coalescing(tmp_path: Path):
    bus = _make_bus(tmp_path)
    try:
        rid = _create_remote_room(bus)
        gem_mk = _register_web_principal(bus, "gem-wake-1", "gemini_web", "Gemini 网页")
        claude_mk = _register_web_principal(bus, "cla-wake-1", "claude_web", "Claude 网页")
        muse_mk = _register_web_principal(bus, "muse-wake-1", "meta_muse", "Muse 云端")

        # Activate all three directly in room via local_user invite
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=gem_mk, alias="Gemini 网页")
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=claude_mk, alias="Claude 网页")
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=muse_mk, alias="Muse 云端")

        # Muse must NEVER be enqueued into DOM wake queue (Req 4)
        assert bus.list_wake_queue(member_key=muse_mk) == []
        # Gemini & Claude each have 1 'invited' row
        gq = bus.list_wake_queue(member_key=gem_mk)
        cq = bus.list_wake_queue(member_key=claude_mk)
        assert len(gq) == 1 and gq[0]["trigger_reason"] == "invited" and gq[0]["trigger_count"] == 1
        assert len(cq) == 1 and cq[0]["trigger_reason"] == "invited"

        # Inline @mention + targeted message coalesce into the existing pending row for Gemini (Req 1 + 5)
        bus.send(_local_user_sender=True, room_id=rid, text="你好 @Gemini 网页 看下这个", msg_type="chat", client_msg_id="m-1")
        bus.send(
            _local_user_sender=True,
            room_id=rid,
            text="定向给你的任务",
            msg_type="chat",
            visibility="targeted",
            target_member_keys=[gem_mk],
            client_msg_id="m-2",
        )
        gq_after = bus.list_wake_queue(member_key=gem_mk)
        assert len(gq_after) == 1
        assert gq_after[0]["trigger_reason"] == "targeted"
        assert gq_after[0]["trigger_count"] == 3

        # Clear Claude's invite row via sync -> completed
        bus.sync(member_key=claude_mk, room_id=rid, limit=20, include_context=False)
        assert bus.list_wake_queue(member_key=claude_mk)[0]["status"] == "completed"

        # Plain broadcast must NOT wake Claude (Req 1)
        bus.send(_local_user_sender=True, room_id=rid, text="普通群广播，不打扰网页成员", msg_type="chat", client_msg_id="b-1")
        cq_after = bus.list_wake_queue(member_key=claude_mk)
        assert len(cq_after) == 1 and cq_after[0]["status"] == "completed"
        assert bus.pending_web_wake_count() == 1  # only Gemini

        # Explicit mentions param triggers Claude
        bus.send(
            _local_user_sender=True,
            room_id=rid,
            text="请你来看一眼",
            msg_type="chat",
            mentions=[claude_mk],
            client_msg_id="m-3",
        )
        cq_m = bus.list_wake_queue(member_key=claude_mk)
        assert len(cq_m) == 2 and cq_m[0]["status"] == "pending" and cq_m[0]["trigger_reason"] == "mentioned"
    finally:
        bus.close()


def test_wake_persistence_across_restart_and_stale_recovery(tmp_path: Path):
    db_file = tmp_path / "persist.db"
    state = LocalState(tmp_path / "state")
    set_web_mcp_members_enabled(True, state)
    bus1 = RoomBus(state=state, db_path=db_file, start_daemon=False)
    rid = _create_remote_room(bus1)
    gem_mk = _register_web_principal(bus1, "gem-persist", "gemini_web", "Gemini 持久")
    bus1.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=gem_mk, alias="Gemini 持久")
    bus1.send(
        _local_user_sender=True,
        room_id=rid,
        text="重启前 @Gemini 持久 消息",
        msg_type="chat",
        client_msg_id="pre-restart-1",
    )
    assert bus1.pending_web_wake_count() == 1
    bus1.close()

    # Reopen fresh bus on same SQLite DB -> simulates full OCU restart (Req 5)
    bus2 = RoomBus(state=state, db_path=db_file, start_daemon=False)
    called: list[tuple[str, str]] = []

    def fake_wake(platform: str, *, tab_bridge=None, prompt_text=WAKE_PROMPT_TEXT, cdp_urls=None):
        called.append((platform, prompt_text))
        return {"ok": True, "channel": "fake"}

    worker = WebWakeWorker(bus2, state=state, controls=None, wake_fn=fake_wake, poll_interval_s=0.5)
    try:
        assert bus2.pending_web_wake_count() == 1
        worker.start()
        deadline = time.monotonic() + 3.0
        while not called and time.monotonic() < deadline:
            time.sleep(0.05)
        assert called == [("gemini_web", "同步群聊")]
        assert bus2.pending_web_wake_count() == 0

        # Simulate stuck dispatched row left by a crash -> recovered after stale_dispatch_s
        now = time.time()
        with bus2._tx() as conn:
            conn.execute(
                "INSERT INTO room_wake_queue (member_key, room_id, platform, member_kind, trigger_reason, "
                "message_id, message_seq, trigger_count, status, attempt_count, last_error, created_at, updated_at, next_attempt_at, dispatched_at) "
                "VALUES (?, ?, 'gemini_web', 'remote', 'mentioned', 'm', 9, 1, 'dispatched', 1, '', ?, ?, ?, ?)",
                (gem_mk, rid, now - 100, now - 100, now - 100, now - 100),
            )
        reclaimed = bus2.claim_due_web_wakes(limit=5, now=now, stale_dispatch_s=45.0)
        assert len(reclaimed) == 1 and reclaimed[0]["attempt_count"] == 2
    finally:
        worker.stop()
        bus2.close()


def test_web_wake_toggle_and_silent_offline_fallback(tmp_path: Path):
    bus = _make_bus(tmp_path)
    state = LocalState(tmp_path / "state")
    try:
        # Default ON (Req 3)
        assert get_web_member_wake_enabled(state) is True
        rid = _create_remote_room(bus)
        gem_mk = _register_web_principal(bus, "gem-toggle", "gemini_web", "Gemini 开关")
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=gem_mk, alias="Gemini 开关")
        bus.send(_local_user_sender=True, room_id=rid, text="@Gemini 开关 离线留言", msg_type="chat", client_msg_id="t-1")

        calls: list[str] = []

        def failing_wake(platform: str, **kwargs):
            calls.append(platform)
            return {"ok": False, "status": "offline_queued", "reason": "no_tab"}

        # Toggle OFF -> worker does NOT attempt wake, message stays offline
        set_web_member_wake_enabled(False, state)
        assert get_web_member_wake_enabled(state) is False
        worker = WebWakeWorker(bus, state=state, controls=None, wake_fn=failing_wake)
        assert worker.process_once() == []
        assert calls == []

        # Toggle ON -> wake fails silently, row is deferred then dropped after 3 attempts, message preserved
        set_web_member_wake_enabled(True, state)
        assert get_web_member_wake_enabled(state) is True
        base_t = time.time() + 10.0
        r1 = worker.process_once(now=base_t)
        assert len(r1) == 1 and r1[0]["outcome"] == "deferred"
        r2 = worker.process_once(now=base_t + 35.0)
        assert len(r2) == 1 and r2[0]["outcome"] == "deferred"
        r3 = worker.process_once(now=base_t + 70.0)
        assert len(r3) == 1 and r3[0]["outcome"] == "dropped"
        assert len(calls) == 3

        # Offline message is completely intact and readable via sync
        synced = bus.sync(member_key=gem_mk, room_id=rid, limit=20, include_context=False)
        assert any("@Gemini 开关 离线留言" in (m.get("text") or "") for m in (synced.get("messages") or []))

        # Muse dispatcher always returns muse_poll_only without touching browser
        mres = attempt_web_member_wake("meta_muse")
        assert mres["ok"] is False and mres["status"] == "muse_poll_only"
    finally:
        bus.close()


def test_web_wake_js_safety_and_cdp_loopback_ws():
    js_g = build_web_wake_js("gemini_web", "同步群聊")
    js_c = build_web_wake_js("claude_web", "同步群聊")
    assert "user_typing" in js_g and "model_busy" in js_g and "同步群聊" in js_g
    assert "window.focus" not in js_g
    assert "ProseMirror" in js_c and "window.focus" not in js_c

    # Reject non-loopback CDP WS
    assert _cdp_runtime_evaluate("ws://example.com:9222/devtools/page/1", "1")["reason"] == "cdp_non_loopback"

    # Minimal loopback WebSocket mock verifying Runtime.evaluate executes with zero focus-steal commands
    received_methods: list[str] = []
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def _ws_server():
        conn, _ = srv.accept()
        with conn:
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(4096)
            key = ""
            for line in req.decode("latin1").split("\r\n"):
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            accept = base64.b64encode(
                hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
            ).decode("ascii")
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
            )
            # Read masked client frame
            h = conn.recv(2)
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", conn.recv(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", conn.recv(8))[0]
            mask = conn.recv(4)
            payload = bytearray()
            while len(payload) < ln:
                payload.extend(conn.recv(ln - len(payload)))
            text = bytes(b ^ mask[i % 4] for i, b in enumerate(payload)).decode("utf-8")
            msg = json.loads(text)
            received_methods.append(msg["method"])
            reply = json.dumps({"id": msg["id"], "result": {"result": {"value": {"ok": True, "via": "button"}}}}).encode("utf-8")
            frame = bytearray([0x81])
            if len(reply) < 126:
                frame.append(len(reply))
            else:
                frame.append(126)
                frame.extend(struct.pack("!H", len(reply)))
            conn.sendall(bytes(frame) + reply)

    th = threading.Thread(target=_ws_server, daemon=True)
    th.start()
    try:
        res = _cdp_runtime_evaluate(f"ws://127.0.0.1:{port}/devtools/page/1", js_g, timeout_s=3.0)
        th.join(timeout=2.0)
    finally:
        srv.close()
    assert res == {"ok": True, "via": "button"}
    assert received_methods == ["Runtime.evaluate"]


def test_real_heartbeat_presence_and_local_watch_wake(tmp_path: Path):
    bus = _make_bus(tmp_path)
    hub = get_room_wake_hub(bus)
    try:
        rid = _create_remote_room(bus, "本机心跳群")
        prof = "b" * 64
        ag_mk = f"inst:antigravity:{prof}"
        ag_fp = bus.predict_http_node_fp("antigravity", prof) or "fp_ag_heartbeat_test_01"
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=ag_mk, alias="反重力心跳")

        # Register node row & call heartbeat (simulates calling ANY non-room MCP tool)
        with bus._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO interop_nodes (fingerprint, display_name, client_type, status, auth_scope_summary, ingress_scope, last_seen, created_at) "
                "VALUES (?, '反重力心跳', 'antigravity', 'online', ?, 'local', ?, ?)",
                (ag_fp, f"antigravity:{prof}", time.time() - 500, time.time() - 500),
            )
            conn.execute(
                "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, oauth_client_id, bound_at, last_seen_at) "
                "VALUES (?, ?, 'instance', '', ?, ?)",
                (ag_fp, ag_mk, time.time() - 500, time.time() - 500),
            )
        # Before heartbeat -> offline (in tmp_path DB, host process check is disabled)
        m_before = bus.manage(_local_user_actor=True, action="members", room_id=rid)["members"]
        ag_before = [m for m in m_before if m["member_key"] == ag_mk][0]
        assert ag_before["presence_state"] == "offline"

        bus.touch_local_caller_heartbeat(node_fp=ag_fp, now=time.time())
        m_after = bus.manage(_local_user_actor=True, action="members", room_id=rid)["members"]
        ag_after = [m for m in m_after if m["member_key"] == ag_mk][0]
        assert ag_after["presence_state"] == "online"

        # Existing _effective_presence 40s/90s contract untouched
        now = time.time()
        assert compute_presence({"last_seen_at": now - 40, "last_wait_seen_at": 0, "busy_until": None}, now) == "online"
        assert compute_presence({"last_seen_at": now - 90, "last_wait_seen_at": 0, "busy_until": None}, now) == "idle"
        assert compute_presence({"last_seen_at": now - 91, "last_wait_seen_at": 0, "busy_until": None}, now) == "offline"

        # Local watch loop agent_wait wakes in ms
        pre = bus.sync(member_key=ag_mk, room_id=rid, limit=50, include_context=False)
        if pre.get("next_cursor"):
            bus.sync(member_key=ag_mk, room_id=rid, acks={rid: int(pre["next_cursor"])}, limit=50, include_context=False)
        out = {}

        def _wait():
            out["res"] = hub.wait(member_key=ag_mk, room_id=rid, wait_s=5.0)

        th = threading.Thread(target=_wait, daemon=True)
        t0 = time.monotonic()
        th.start()
        time.sleep(0.1)
        bus.send(_local_user_sender=True, room_id=rid, text="@反重力心跳 唤醒", msg_type="chat", client_msg_id="lw-1")
        th.join(timeout=3.0)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert not th.is_alive()
        assert out["res"]["reason"] == "message"
        assert elapsed_ms < 1500.0
    finally:
        hub.close()
        bus.close()


def test_admin_wake_settings_and_queue_endpoints(tmp_path: Path):
    state = LocalState(tmp_path / "state")
    state.initialize()
    ctl = Controls(state, coordination_db_path=tmp_path / "coord.db")
    port = _free_port()
    app = create_app(
        state,
        ctl,
        port=port,
        public_url=PUBLIC_URL,
        hub_local_token=ADMIN_TOKEN,
    )
    try:
        with TestClient(app) as client:
            hdrs = {**AH, "Host": f"127.0.0.1:{port}"}
            r0 = client.get("/_hub/admin/web-mcp/settings", headers=hdrs)
            assert r0.status_code == 200
            d0 = r0.json()
            assert d0["web_member_wake_enabled"] is True
            assert d0["web_mcp_members_enabled"] is False

            r1 = client.post("/_hub/admin/web-mcp/settings", headers=hdrs, json={"web_member_wake_enabled": False})
            assert r1.status_code == 200 and r1.json()["web_member_wake_enabled"] is False
            assert r1.json()["web_mcp_members_enabled"] is False

            r2 = client.post("/_hub/admin/web-mcp/settings", headers=hdrs, json={"web_mcp_members_enabled": True})
            assert r2.status_code == 200
            assert r2.json()["web_mcp_members_enabled"] is True
            # Updating members toggle must NOT clobber wake toggle!
            assert r2.json()["web_member_wake_enabled"] is False

            rq = client.get("/_hub/admin/web-mcp/wake-queue", headers=hdrs)
            assert rq.status_code == 200 and rq.json()["ok"] is True and rq.json()["enabled"] is False
    finally:
        close_all_room_buses()


def test_quota_salt_anchored_to_db_and_orphan_pools_pruned(tmp_path: Path):
    from open_computeruse.quota_monitor import QuotaMonitor, compute_pool_key, upsert_pool_tx

    db_file = tmp_path / "shared" / "interop.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    st_safe = LocalState(tmp_path / "safe_state")
    st_full = LocalState(tmp_path / "full_state")
    bus_safe = RoomBus(state=st_safe, db_path=db_file, start_daemon=False)
    bus_full = RoomBus(state=st_full, db_path=db_file, start_daemon=False)
    try:
        qm_safe = QuotaMonitor(bus_safe)
        qm_full = QuotaMonitor(bus_full)
        assert qm_safe._salt() == qm_full._salt()
        pk_live = compute_pool_key(qm_safe._salt(), "antigravity", str(tmp_path / "home"))
        pk_orphan = "qpool_deadbeef00000000dead"
        now = time.time()
        with bus_safe._tx() as conn:
            upsert_pool_tx(conn, pool_key=pk_live, kind="antigravity", identity_basis="home_dir_assumed", now=now)
            upsert_pool_tx(conn, pool_key=pk_orphan, kind="antigravity", identity_basis="home_dir_assumed", now=now - 3600)
            conn.execute(
                "INSERT OR REPLACE INTO instance_quota ("
                "member_key, kind, pool_key, home_path_resolved, home_source, collector_kind, capability, collect_status, updated_at"
                ") VALUES (?, 'antigravity', ?, ?, 'default', 'ag_ls', 'direct_when_observed', 'ok', ?)",
                ("inst:antigravity:" + "c" * 64, pk_live, str(tmp_path / "home"), now),
            )
            conn.execute(
                "INSERT OR REPLACE INTO quota_windows (pool_key, window_key, remaining_pct, source, confidence, observed_at, sampled_at) "
                "VALUES (?, 'gemini:5h', 50.0, 'direct_local_rpc', 'high', ?, ?)",
                (pk_orphan, now - 3600, now - 3600),
            )
        ov = qm_safe.quota_overview(now=now)
        pool_keys = [p["pool_key"] for p in ov["pools"]]
        assert pk_live in pool_keys
        assert pk_orphan not in pool_keys
    finally:
        bus_safe.close()
        bus_full.close()


def test_http_list_rooms_unread_excludes_local_user_and_system(tmp_path: Path):
    bus = _make_bus(tmp_path)
    try:
        rid = _create_remote_room(bus, "未读角标测试")
        gem_mk = _register_web_principal(bus, "gem-unread", "gemini_web", "Gemini 未读")
        bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=gem_mk, alias="Gemini 未读")

        # Local user sending a message must NOT count as unread for local user
        bus.send(_local_user_sender=True, room_id=rid, text="我发的消息", msg_type="chat", client_msg_id="u-1")
        r1 = [r for r in bus.http_list_rooms()["rooms"] if r["room_id"] == rid][0]
        assert r1["unread_for_user"] == 0

        # Agent replies -> unread increments accurately
        bus.send(member_key=gem_mk, room_id=rid, text="回复1", msg_type="chat", client_msg_id="a-1")
        bus.send(member_key=gem_mk, room_id=rid, text="回复2", msg_type="chat", client_msg_id="a-2")
        r2 = [r for r in bus.http_list_rooms()["rooms"] if r["room_id"] == rid][0]
        assert r2["unread_for_user"] == 2

        # Mark read clears unread back to 0
        bus.http_mark_read({"room_id": rid, "up_to_seq": r2["last_seq"]})
        r3 = [r for r in bus.http_list_rooms()["rooms"] if r["room_id"] == rid][0]
        assert r3["unread_for_user"] == 0
    finally:
        bus.close()
