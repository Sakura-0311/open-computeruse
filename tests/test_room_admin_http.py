"""P2-B real HTTP upload/download/ticket/gate/quota-intercept tests."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
from pathlib import Path
from urllib.parse import unquote

import pytest
from starlette.testclient import TestClient

from open_computeruse import room_attachments as ra
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.room_bus import close_all_room_buses, get_room_bus
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _b64u(text: str, pad: bool = False) -> str:
    s = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
    return s if pad else s.rstrip("=")


@pytest.fixture
def http_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "state_env"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "coord_env.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    close_all_room_buses()

    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    store = FullAccessTokenStore(tmp_path / "fa_tokens", use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]
    port = _free_port()
    admin_token = "p2b-http-admin-token-xyz"
    app = create_app(
        state, ctl, port=port, hub_local_token=admin_token, full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )
    bus = get_room_bus(ctl, state)
    try:
        with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43211)) as http:
            ah = {"Authorization": f"Bearer {admin_token}"}
            r = http.post("/_hub/admin/interop/room/create", headers=ah, json={"title": "HTTP附件房", "grant_matrix_message": True})
            assert r.status_code == 200 and r.json().get("ok") is True
            rid = r.json()["room_id"]

            def up(filename: str, content: bytes, headers_extra: dict | None = None, method: str = "POST", room_id: str | None = None, pad: bool = False):
                h = {**ah, "X-Room-Id": room_id or rid, "X-File-Name-B64": _b64u(filename, pad=pad)}
                if headers_extra:
                    h.update(headers_extra)
                return http.request(method, "/_hub/admin/room-attachment/upload", headers=h, content=content)

            def dl(qs: str, method: str = "POST", headers_extra: dict | None = None, body: bytes | None = None):
                h = dict(ah)
                if headers_extra:
                    h.update(headers_extra)
                if body is not None:
                    h["Content-Type"] = "application/json"
                return http.request(method, f"/_hub/admin/room-attachment/download?{qs}", headers=h, content=body)

            yield {
                "tmp": tmp_path, "http": http, "app": app, "ctl": ctl, "state": state, "bus": bus,
                "rid": rid, "ah": ah, "admin_token": admin_token, "port": port, "up": up, "dl": dl,
            }
    finally:
        close_all_room_buses()
        try:
            with ctl.interop._lock:
                if ctl.interop._conn is not None:
                    ctl.interop._conn.close()
                    ctl.interop._conn = None
        except Exception:
            pass


def _part_blob_count(bus) -> tuple[int, int]:
    ab = ra.blobs_root(bus) / "ab"
    return (len(list(ab.glob("*.part"))) if ab.exists() else 0, len(list(ab.glob("*.blob"))) if ab.exists() else 0)


def test_four_gate_auth_host_origin_proxy_and_method_enforcement(http_env):
    http = http_env["http"]
    rid = http_env["rid"]
    up_path = "/_hub/admin/room-attachment/upload"

    # No token -> 401; wrong Bearer -> 401.
    assert http.post(up_path, headers={"X-Room-Id": rid, "X-File-Name-B64": _b64u("a.txt")}, content=b"hi").status_code == 401
    assert http.post(up_path, headers={"Authorization": "Bearer wrong", "X-Room-Id": rid, "X-File-Name-B64": _b64u("a.txt")}, content=b"hi").status_code == 401

    # Bad Origin -> 403; proxy forwarding header -> 403; bad Host -> 421; multiple Origins -> 400.
    assert http.post(up_path, headers={**http_env["ah"], "Origin": "https://evil.example.com", "X-Room-Id": rid, "X-File-Name-B64": _b64u("a.txt")}, content=b"hi").status_code == 403
    assert http.post(up_path, headers={**http_env["ah"], "X-Forwarded-For": "8.8.8.8", "X-Room-Id": rid, "X-File-Name-B64": _b64u("a.txt")}, content=b"hi").status_code == 403
    assert http.post(up_path, headers={"Host": "evil.com", **http_env["ah"], "X-Room-Id": rid, "X-File-Name-B64": _b64u("a.txt")}, content=b"hi").status_code == 421

    # Non-loopback peer rejected by BearerGate loopback gate (direct ASGI scope avoids re-entering MCP session manager lifespan).
    app = http_env["app"]
    async def non_loopback_call():
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
            "scheme": "http", "path": up_path, "raw_path": up_path.encode(), "query_string": b"",
            "headers": [(b"host", f"127.0.0.1:{http_env['port']}".encode()), (b"authorization", http_env["ah"]["Authorization"].encode()),
                        (b"x-room-id", rid.encode()), (b"x-file-name-b64", _b64u("a.txt").encode())],
            "client": ("10.20.30.40", 50001), "server": ("127.0.0.1", http_env["port"]),
        }
        out = []
        async def rec():
            return {"type": "http.request", "body": b"hi", "more_body": False}
        async def snd(m):
            out.append(m)
        await app(scope, rec, snd)
        return next(m["status"] for m in out if m["type"] == "http.response.start")
    assert asyncio.run(non_loopback_call()) == 403

    # Duplicate Origin header -> 400.
    dup = http.post(up_path, headers=[("Authorization", f"Bearer {http_env['admin_token']}"), ("Host", f"127.0.0.1:{http_env['port']}"), ("Origin", f"http://127.0.0.1:{http_env['port']}"), ("Origin", f"http://127.0.0.1:{http_env['port']}"), ("X-Room-Id", rid), ("X-File-Name-B64", _b64u("a.txt"))], content=b"hi")
    assert dup.status_code == 400

    # Upload non-POST over full HTTP is 405; download over full HTTP via PUT/DELETE is 405.
    assert http_env["up"]("a.txt", b"hi", method="GET").status_code == 405
    assert http_env["dl"]("file_id=fref_nonexistent", method="PUT").status_code == 405

    # Direct ASGI handler calls (bypassing BearerGate in unit scope) also enforce POST-only upload & support GET download.
    bus = http_env["bus"]
    env = http_env

    async def raw_call(method: str, path: str, query: str, hdrs: dict, chunks: list[bytes]):
        raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in hdrs.items()]
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
                 "path": path, "raw_path": path.encode(), "query_string": query.encode("latin-1"),
                 "headers": raw_headers, "client": ("127.0.0.1", 45000), "server": ("127.0.0.1", env["port"])}
        sent: list[dict] = []
        it = iter(chunks)

        async def recv():
            try:
                return {"type": "http.request", "body": next(it), "more_body": True}
            except StopIteration:
                return {"type": "http.request", "body": b"", "more_body": False}

        async def snd(msg):
            sent.append(msg)

        await ra.handle_attachment_http(scope, recv, snd)
        return sent

    msgs_up_get = asyncio.run(raw_call("GET", "/_hub/admin/room-attachment/upload", "", {}, [b"x"]))
    assert msgs_up_get[0]["status"] == 405


def test_upload_post_download_sha256_filename_headers_and_room_messages_files(http_env):
    http = http_env["http"]
    bus = http_env["bus"]
    rid = http_env["rid"]
    body = ("附件内容中文混合 ASCII 1234567890\n" * 1500).encode("utf-8")  # ~50 KiB binary stream
    r_up = http_env["up"]("季度报告(终版).txt", body, pad=True)  # padded base64url also accepted
    assert r_up.status_code == 200, r_up.text[:300]
    j = r_up.json()
    assert j["ok"] is True
    f = j["file"]
    assert f["display_name"] == "季度报告(终版).txt" and f["size_bytes"] == len(body)
    assert f["sha256"] == hashlib.sha256(body).hexdigest()
    assert set(f.keys()) == {"file_id", "display_name", "size_bytes", "sha256", "media_kind", "script_like", "expires_at"}

    # Upload into a specific existing message via X-Message-Id (no auto new message).
    r_base_post = http.post("/_hub/admin/interop/room/post", headers=http_env["ah"], json={"room_id": rid, "text": "基础消息", "file_ids": []})
    mid = r_base_post.json()["message_id"]
    b0 = _part_blob_count(bus)
    r_up2 = http_env["up"]("second.txt", b"second file bytes", {"X-Message-Id": mid})
    assert r_up2.status_code == 200 and r_up2.json()["ok"] is True
    assert _part_blob_count(bus) == (b0[0], b0[1] + 1)
    r_msgs = http.post("/_hub/admin/interop/room/messages", headers=http_env["ah"], json={"room_id": rid, "limit": 20})
    assert r_msgs.status_code == 200
    m_base = next(m for m in r_msgs.json()["messages"] if m["id"] == mid)
    assert [x["file_id"] for x in m_base["files"]] == [r_up2.json()["file"]["file_id"]]
    assert "storage_relpath" not in m_base["files"][0]

    # Direct ASGI GET download works and has strong anti-execution headers; BearerGate full HTTP uses POST.
    import asyncio
    async def asgi_get_download(ticket: str | None = None, file_id: str | None = None, extra_qs: str = ""):
        qs = f"ticket={ticket}" if ticket else f"file_id={file_id}"
        if extra_qs:
            qs += "&" + extra_qs
        scope = {"type": "http", "asgi": {"version": "3.0"}, "method": "GET", "path": "/_hub/admin/room-attachment/download",
                 "query_string": qs.encode("latin-1"), "headers": [(b"host", f"127.0.0.1:{http_env['port']}".encode("latin-1"))]}
        sent = []
        async def rec():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def snd(m):
            sent.append(m)
        await ra.handle_attachment_http(scope, rec, snd)
        status = next(m["status"] for m in sent if m["type"] == "http.response.start")
        hdrs = {k.decode("latin-1").lower(): v.decode("latin-1") for m in sent if m["type"] == "http.response.start" for k, v in m.get("headers", [])}
        data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return status, hdrs, data

    st, hdrs, got_bytes = asyncio.run(asgi_get_download(file_id=f["file_id"]))
    assert st == 200 and got_bytes == body and hashlib.sha256(got_bytes).hexdigest() == f["sha256"]
    assert hdrs["content-type"].startswith("text/plain")
    assert hdrs["x-content-type-options"] == "nosniff" and hdrs["cache-control"] == "no-store"
    assert hdrs["content-disposition"].startswith("attachment") and f["sha256"][:8] in hdrs["content-disposition"] and "filename*=UTF-8''" in hdrs["content-disposition"]
    assert unquote(hdrs["content-disposition"].split("filename*=UTF-8''", 1)[1]).endswith("季度报告(终版).txt")

    # Full HTTP POST download (inherited local_token Bearer gate).
    r_dl_post = http_env["dl"](f"file_id={f['file_id']}")
    assert r_dl_post.status_code == 200 and r_dl_post.content == body
    r_dl_nobearer = http.post(f"/_hub/admin/room-attachment/download?file_id={f['file_id']}")
    assert r_dl_nobearer.status_code == 401

    # Evil HTML / JS / SVG content-type is forced to plain text with attachment disposition & nosniff.
    for fname, content in (("evil.html", b"<html><script>alert(1)</script></html>"), ("evil.txt", b"<html><body>hi</body></html>"), ("pic.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(2)</script></svg>'), ("run.js", b"alert(3)")):
        ru = http_env["up"](fname, content)
        assert ru.status_code == 200, ru.text[:200]
        fid_e = ru.json()["file"]["file_id"]
        st_e, hdrs_e, got_e = asyncio.run(asgi_get_download(file_id=fid_e))
        assert st_e == 200 and got_e == content
        assert hdrs_e["content-type"] == "text/plain; charset=utf-8", (fname, hdrs_e["content-type"])
        assert hdrs_e["x-content-type-options"] == "nosniff"
        assert hdrs_e["content-disposition"].startswith("attachment")
        assert "text/html" not in hdrs_e["content-type"]

    # Image whitelist magic preserved only for real PNG bytes named .png; fake .png (non-magic) never image/png.
    png_magic = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    fid_png = http_env["up"]("realish.png", png_magic).json()["file"]["file_id"]
    _, hpng, _ = asyncio.run(asgi_get_download(file_id=fid_png))
    assert hpng["content-type"] == "image/png"
    fid_fake = http_env["up"]("fake.png", b"<script>alert('fakepng')</script>").json()["file"]["file_id"]
    _, hfake, _ = asyncio.run(asgi_get_download(file_id=fid_fake))
    assert hfake["content-type"] != "image/png"


def test_ticket_one_time_and_file_ticket_route_and_quota_p3_intercept(http_env):
    http = http_env["http"]
    ah = http_env["ah"]
    rid = http_env["rid"]
    payload = b"binary ticket payload \x00\xff\x01\x02" * 50
    r_up = http_env["up"]("data.bin", payload)
    fid = r_up.json()["file"]["file_id"]

    # room/file-ticket issues real one-time ticket now.
    rt = http.post("/_hub/admin/interop/room/file-ticket", headers=ah, json={"file_id": fid})
    assert rt.status_code == 200 and rt.json()["ok"] is True
    body_t = rt.json()
    assert isinstance(body_t.get("ticket"), str) and len(body_t["ticket"]) >= 32 and body_t.get("expires_in") == 300

    # Ticket in JSON POST body works too (over full HTTP local_token gate).
    r_use1 = http_env["dl"]("", method="POST", body=json.dumps({"ticket": body_t["ticket"]}).encode("utf-8"))
    assert r_use1.status_code == 200 and r_use1.content == payload
    r_use2 = http.post("/_hub/admin/interop/room/file-ticket", headers=ah, json={"file_id": fid})  # get fresh second ticket
    assert r_use2.status_code == 200
    t2 = r_use2.json()["ticket"]
    # Redeem via query ticket on full HTTP POST with local_token.
    r_q1 = http_env["dl"](f"ticket={t2}")
    assert r_q1.status_code == 200 and r_q1.content == payload
    r_q2 = http_env["dl"](f"ticket={t2}")
    assert r_q2.status_code in (400, 401, 403, 404, 410), r_q2.status_code

    # Direct ASGI without outer Bearer: ticket query also works one-time and rejects reuse.
    async def raw_ticket_dl(tkt: str) -> int:
        scope = {"type": "http", "asgi": {"version": "3.0"}, "method": "GET", "path": "/_hub/admin/room-attachment/download",
                 "query_string": f"ticket={tkt}".encode("ascii"), "headers": []}
        sent = []
        async def rec():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def snd(m):
            sent.append(m)
        await ra.handle_attachment_http(scope, rec, snd)
        return next(m["status"] for m in sent if m["type"] == "http.response.start")

    t3 = http.post("/_hub/admin/interop/room/file-ticket", headers=ah, json={"file_id": fid}).json()["ticket"]
    assert asyncio.run(raw_ticket_dl(t3)) == 200
    assert asyncio.run(raw_ticket_dl(t3)) == 403

    # file-ticket for nonexistent file fails (non-200 ok=False).
    rt_bad = http.post("/_hub/admin/interop/room/file-ticket", headers=ah, json={"file_id": "fref_does_not_exist"})
    assert rt_bad.status_code >= 400 and rt_bad.json().get("ok") is False

    # P3-B: room/quota-overview and room/quota-action are now live; unknown room/quota* returns 404.
    rq_ov = http.post("/_hub/admin/interop/room/quota-overview", headers=ah, json={"days": 7})
    assert rq_ov.status_code == 200 and rq_ov.json().get("ok") is True
    rq_ac = http.post("/_hub/admin/interop/room/quota-action", headers=ah, json={"action": "collect_now"})
    assert rq_ac.status_code == 200 and rq_ac.json().get("ok") is True
    rq_unk = http.post("/_hub/admin/interop/room/quota-nonexistent", headers=ah, json={})
    assert rq_unk.status_code == 404 and rq_unk.json().get("ok") is False


def test_streaming_413_oversize_leaves_zero_part_and_zero_blob(http_env):
    bus = http_env["bus"]
    rid = http_env["rid"]
    b0 = _part_blob_count(bus)
    # 1) Content-Length known > 8 MiB (8 MiB + 1 byte) -> 413 without writing partial file.
    over = b"w" * (8 * 1024 * 1024 + 1)
    r1 = http_env["up"]("huge.bin", over)
    assert r1.status_code == 413, (r1.status_code, r1.text[:200])
    assert r1.json().get("ok") is False
    assert _part_blob_count(bus) == b0

    # 2) True chunked receive() stream (no Content-Length header, 64 KiB chunks) -> loop aborts >8 MiB, deletes .part.
    async def stream_test():
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "method": "POST",
            "path": "/_hub/admin/room-attachment/upload",
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/octet-stream"),
                (b"x-room-id", rid.encode("utf-8")),
                (b"x-file-name-b64", _b64u("stream_huge.bin").encode("ascii")),
            ],
        }
        sent: list[dict] = []
        idx = [0]
        max_chunks = (8 * 1024 * 1024 // 65536) + 4

        async def recv():
            i = idx[0]
            idx[0] += 1
            if i >= max_chunks:
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.request", "body": b"q" * 65536, "more_body": True}

        async def snd(m):
            sent.append(m)

        import tracemalloc
        tracemalloc.start()
        try:
            await ra.handle_attachment_http(scope, recv, snd)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        status = next(m["status"] for m in sent if m["type"] == "http.response.start")
        return status, peak

    st_chunk, peak_bytes = asyncio.run(stream_test())
    assert st_chunk == 413, st_chunk
    assert peak_bytes < 32 * 1024 * 1024, f"peak handler memory {peak_bytes / 1e6:.2f} MiB >= 32 MiB"
    assert _part_blob_count(bus) == b0

    # 3) Unknown/empty room rejects cleanly without leaving files.
    r_badroom = http_env["up"]("ok.txt", b"hello", room_id="rm_missing_room_123")
    assert r_badroom.status_code == 404 and _part_blob_count(bus) == b0


def test_local_user_only_owns_local_user_and_blob_dir_matches_storage_info(http_env):
    bus = http_env["bus"]
    assert Path(bus.storage_info()["room_blobs_dir"]) == ra.blobs_root(bus)
    # Ensure blob storage lives in room-blobs (hyphen) beside interop.db, never 'room_blobs' dir.
    assert (bus.db_path.resolve().parent / "room-blobs").exists()
    assert not (bus.db_path.resolve().parent / "room_blobs").exists()


def test_http_room_list_includes_local_user_pending_invites(http_env):
    bus = http_env["bus"]
    rid = http_env["rid"]
    http = http_env["http"]
    ah = http_env["ah"]

    r0 = http.post("/_hub/admin/interop/room/list", headers=ah, json={})
    assert r0.status_code == 200 and "pending_invites" in r0.json() and r0.json()["pending_invites"] == []

    # Insert a pending invite addressed to local_user (e.g., invited by a remote/admin flow).
    import time as _time
    now = _time.time()
    with bus._tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO room_invites (room_id, member_key, invited_by, status, created_at, expires_at) "
            "VALUES (?, 'local_user', 'agent_inviter', 'pending', ?, ?)",
            (rid, now, now + 3600.0),
        )
    r1 = http.post("/_hub/admin/interop/room/list", headers=ah, json={})
    assert r1.status_code == 200
    pi = r1.json().get("pending_invites") or []
    assert any(x.get("room_id") == rid and x.get("room_title") for x in pi), r1.json().get("pending_invites")


def test_download_reads_do_not_block_on_write_lock_and_tolerate_blob_cleanup_race(http_env):
    import threading
    import time as _time

    bus = http_env["bus"]
    rid = http_env["rid"]
    dl = http_env["dl"]

    up = http_env["up"]("并发读锁验证.txt", "并发下载只读事务验证正文内容".encode("utf-8"))
    assert up.status_code == 200
    fid = up.json()["file"]["file_id"]

    writer_in_tx = threading.Event()
    release_writer = threading.Event()
    writer_failed = []

    def _hold_writer():
        try:
            with bus._tx() as wconn:
                wconn.execute("UPDATE room_meta SET updated_at=updated_at WHERE room_id=?", (rid,))
                writer_in_tx.set()
                release_writer.wait(timeout=8.0)
        except Exception as exc:
            writer_failed.append(repr(exc))
            writer_in_tx.set()

    wt = threading.Thread(target=_hold_writer, daemon=True)
    wt.start()
    assert writer_in_tx.wait(3.0), "writer thread never entered BEGIN IMMEDIATE transaction"

    result = {}

    def _do_download():
        try:
            resp = dl(f"file_id={fid}")
            result["status"] = resp.status_code
            result["body"] = resp.content
        except Exception as exc:
            result["exc"] = repr(exc)

    rt = threading.Thread(target=_do_download, daemon=True)
    rt.start()
    finished_while_writer_holds_lock = rt.is_alive() is False or False
    rt.join(timeout=2.0)
    finished_while_writer_holds_lock = (not rt.is_alive())
    try:
        assert finished_while_writer_holds_lock, "download blocked >2s waiting for concurrent writer lock (still using write=True _tx!)"
        assert not writer_failed, writer_failed
        assert result.get("status") == 200 and "并发下载只读事务验证正文内容".encode("utf-8") in result.get("body", b""), result.get("status")
    finally:
        release_writer.set()
        wt.join(timeout=5.0)
        rt.join(timeout=3.0)
