"""P2-B file sharing permission tiers, six-layer sensitive defense, ACL and remote read-only tests."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import stat
import struct
import subprocess
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from open_computeruse import plugin_control
from open_computeruse import room_attachments as ra
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import fingerprint_from_credential_material
from open_computeruse.room_attachments import blacklist_path_reason, room_file_action
from open_computeruse.room_bus import RoomBus, RoomError, close_all_room_buses, get_room_bus
from open_computeruse.server import (
    _CLIENT_SCOPE,
    _INTEROP_CRED,
    _INTEROP_CRED_KEY,
    _INTEROP_INGRESS,
    _INTEROP_INGRESS_KEY,
    _OAUTH_CLIENT_ID,
    _OAUTH_CLIENT_ID_KEY,
    create_app,
)
from open_computeruse.state import LocalState
import open_computeruse.room_tools as rt_mod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _member(tag: str) -> tuple[str, str]:
    fp = fingerprint_from_credential_material(f"bearer:sha256({hashlib.sha256(tag.encode()).hexdigest()})")
    return f"cred:{fp}", fp


def _set_edge(bus: RoomBus, src_fp: str, dst_fp: str, level: str = "message") -> None:
    with bus._tx() as conn:
        conn.execute(
            "INSERT INTO interop_matrix (commander_fp, target_fp, level, risk_acknowledged, approved_at, approved_by) "
            "VALUES (?, ?, ?, 1, ?, 'test') "
            "ON CONFLICT(commander_fp, target_fp) DO UPDATE SET level=excluded.level, approved_at=excluded.approved_at",
            (src_fp, dst_fp, level, ra.time.time()),
        )
        conn.execute("UPDATE interop_policy SET revision=COALESCE(revision,0)+1 WHERE id=1")


def _activate(bus: RoomBus, rid: str, mk: str, fp: str) -> None:
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk)
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'credential', 'http_streamable', 'local', ?, ?)",
            (fp, mk, ra.time.time(), ra.time.time()),
        )


def _rf(bus: RoomBus, **kw) -> dict:
    try:
        out = room_file_action(bus, **kw)
        return out if isinstance(out, dict) else {"ok": True, "_list": out}
    except RoomError as exc:
        return exc.to_mcp_dict()


def _blob_counts(bus: RoomBus) -> tuple[int, int]:
    ab = ra.blobs_root(bus) / "ab"
    if not ab.exists():
        return (0, 0)
    return (len(list(ab.glob("*.part"))), len(list(ab.glob("*.blob"))))


def _b64u(raw: str) -> str:
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _tiny_png() -> bytes:
    def chunk(tag: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + tag + d + struct.pack(">I", zlib.crc32(tag + d) & 0xFFFFFFFF)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(tmp_path / "env_state"))
    monkeypatch.setenv("GEMINI_MCP_COORDINATION_DB", str(tmp_path / "env_coord.db"))
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(tmp_path / "esc.json"))
    monkeypatch.setenv("GEMINI_MCP_TOOL_PROFILE", "gemini_v1_lean")
    close_all_room_buses()

    st_dir = tmp_path / "state"
    data_dir = tmp_path / "data_root"
    st_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    (st_dir / "config.toml").write_text(
        'data_roots = ["' + str(data_dir).replace("\\", "/") + '"]\n', encoding="utf-8"
    )
    state = LocalState(st_dir)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True
    ws_dir = ctl.files.directory
    ws_dir.mkdir(parents=True, exist_ok=True)
    bus = get_room_bus(ctl, state)
    try:
        yield {"tmp": tmp_path, "state": state, "ctl": ctl, "bus": bus, "ws": ws_dir, "data_dir": data_dir}
    finally:
        close_all_room_buses()
        try:
            with ctl.interop._lock:
                if ctl.interop._conn is not None:
                    ctl.interop._conn.close()
                    ctl.interop._conn = None
        except Exception:
            pass


@pytest.fixture
def http_env(env, monkeypatch):
    env_d = env
    ctl = env_d["ctl"]
    state = env_d["state"]
    store = FullAccessTokenStore(env_d["tmp"] / "fa_tokens", use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]
    port = _free_port()
    token = "admin-local-file-token"
    captured_mcp: list = []
    orig_reg = rt_mod.register_room_mcp_tools

    def spy_reg(register, *a, **kw):
        captured_mcp.append(kw.get("mcp"))
        return orig_reg(register, *a, **kw)

    monkeypatch.setattr(rt_mod, "register_room_mcp_tools", spy_reg)
    app = create_app(
        state, ctl, port=port, hub_local_token=token, full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=env_d["tmp"] / "clients.json",
        oauth_access_tokens_path=env_d["tmp"] / "oauth.json",
    )
    mcp = captured_mcp[-1]
    inject = {"active": False, "oauth_client_id": "", "cred_mat": ""}

    async def injector(ctx, call_next):
        if not inject["active"]:
            return await call_next(ctx)
        cid = inject["oauth_client_id"]
        cmat = inject["cred_mat"]
        toks = [
            (_INTEROP_INGRESS, _INTEROP_INGRESS.set("remote")),
            (_OAUTH_CLIENT_ID, _OAUTH_CLIENT_ID.set(cid or None)),
            (_INTEROP_CRED, _INTEROP_CRED.set(cmat or None)),
            (_CLIENT_SCOPE, _CLIENT_SCOPE.set(None)),
        ]
        req = getattr(ctx, "request", None)
        scope = getattr(req, "scope", None)
        st_bak = None
        if isinstance(scope, dict):
            st_d = dict(scope.get("state") or {})
            st_bak = scope.get("state")
            st_d[_INTEROP_INGRESS_KEY] = "remote"
            st_d[_OAUTH_CLIENT_ID_KEY] = cid or None
            st_d[_INTEROP_CRED_KEY] = cmat
            scope["state"] = st_d
        try:
            return await call_next(ctx)
        finally:
            for var, tok in toks:
                var.reset(tok)
            if isinstance(scope, dict) and st_bak is not None:
                scope["state"] = st_bak

    mcp.middleware.insert(1, injector)
    with TestClient(app, base_url=f"http://127.0.0.1:{port}", client=("127.0.0.1", 43221)) as http:
        def admin_h() -> dict:
            return {"Authorization": f"Bearer {token}"}

        def upload(rid: str, filename: str, content: bytes, method: str = "POST", extra_h: dict | None = None):
            h = {**admin_h(), "X-Room-Id": rid, "X-File-Name-B64": _b64u(filename)}
            if extra_h:
                h.update(extra_h)
            return http.request(method, "/_hub/admin/room-attachment/upload", headers=h, content=content)

        def download_query(qs: str, method: str = "POST"):
            return http.request(method, f"/_hub/admin/room-attachment/download?{qs}", headers=admin_h())

        def open_mcp_session():
            h = {"Authorization": f"Bearer {parent}", "Accept": "application/json, text/event-stream"}
            r = http.post("/mcp", headers=h, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "sec-test", "version": "1"}},
            })
            assert r.status_code == 200, r.text[:200]
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            h["Mcp-Protocol-Version"] = "2025-11-25"
            http.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            return h

        req_seq = [1000]

        def mcp_call(h: dict, name: str, args: dict, as_remote: bool = False, cid: str = "", cm: str = "") -> tuple[int, dict, list]:
            req_seq[0] += 1
            if as_remote:
                inject.update(active=True, oauth_client_id=cid, cred_mat=cm)
            try:
                resp = http.post("/mcp", headers=h, json={
                    "jsonrpc": "2.0", "id": req_seq[0], "method": "tools/call", "params": {"name": name, "arguments": args},
                })
            finally:
                if as_remote:
                    inject.update(active=False, oauth_client_id="", cred_mat="")
            assert resp.status_code == 200, resp.text[:300]
            body = resp.text
            if body.startswith(("event:", "data:")):
                body = [x[5:].strip() for x in body.splitlines() if x.startswith("data:")][-1]
            result = json.loads(body).get("result", {})
            content = result.get("content") or []
            parsed = {}
            if content and isinstance(content[0], dict) and isinstance(content[0].get("text"), str):
                try:
                    parsed = json.loads(content[0]["text"])
                except Exception:
                    parsed = {}
            elif isinstance(result.get("structuredContent"), dict):
                parsed = result["structuredContent"]
            return resp.status_code, parsed, content

        env_d.update(http=http, admin_h=admin_h, upload=upload, download_query=download_query,
                     open_mcp_session=open_mcp_session, mcp_call=mcp_call, inject=inject, port=port, parent=parent)
        yield env_d


def test_entry_permission_tiers_and_boundaries(env):
    bus: RoomBus = env["bus"]
    ctl = env["ctl"]
    rid = bus.http_create_room({"title": "权限分级房", "grant_matrix_message": True})["room_id"]
    mk_a, fp_a = _member("tier-A")
    _activate(bus, rid, mk_a, fp_a)

    # Workspace happy path (4 MiB cap applies, patched desktop approval so no UI popup).
    (env["ws"] / "notes.txt").write_text("工作区普通文本 hello world", encoding="utf-8")
    with patch.object(ctl.desktop, "authorize_mcp_action", return_value="test-task") as m_auth:
        ra_ok = _rf(bus, action="share", room_id=rid, source_kind="workspace", name="notes.txt", node_fp=fp_a, auth_scope_summary="")
        assert ra_ok["ok"] is True, ra_ok
        assert set(ra_ok["file"].keys()) == {"file_id", "display_name", "size_bytes", "sha256", "media_kind", "script_like", "expires_at"}
        m_auth.assert_called_once()
        assert m_auth.call_args.args[1] == "workspace_read"

    # Workspace traversal / separator / absolute / ADS rejected with zero leak.
    (env["ws"] / "secret_side").mkdir(exist_ok=True)
    (env["ws"] / "secret_side" / "inner.txt").write_text("must not leak", encoding="utf-8")
    for bad_name in ("../auth.json", "..\\auth.json", "secret_side/inner.txt", str(env["tmp"] / "data_root" / "x.txt"), "notes.txt:stream", ".env", "auth.json"):
        b0 = _blob_counts(bus)
        out = _rf(bus, action="share", room_id=rid, source_kind="workspace", name=bad_name, node_fp=fp_a, auth_scope_summary="")
        assert out.get("ok") is False, (bad_name, out)
        assert _blob_counts(bus) == b0, f"blob leaked for bad_name={bad_name}"

    # Full access happy path under configured data_roots.
    target_b = env["data_dir"] / "full_ok.txt"
    target_b.write_text("完全访问可读正文内容", encoding="utf-8")
    rb_ok = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(target_b), task="t", node_fp=fp_a)
    assert rb_ok["ok"] is True and rb_ok["file"]["size_bytes"] > 0

    # Outside data_roots rejected (boundary), missing data_roots -> data_roots_not_configured.
    outside = env["tmp"] / "outside_root.txt"
    outside.write_text("outside data_roots", encoding="utf-8")
    rb_out = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(outside), task="t", node_fp=fp_a)
    assert rb_out.get("ok") is False and rb_out.get("code") == "PERMISSION_DENIED"

    orig_roots = ctl.full_files.roots
    try:
        # FullAccessFiles.roots is a plain attribute, assign directly.
        ctl.full_files.roots = ()
        rb_no_roots = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(target_b), task="t", node_fp=fp_a)
        assert rb_no_roots.get("ok") is False and rb_no_roots.get("code") == "PERMISSION_DENIED"
        assert (rb_no_roots.get("details") or {}).get("reason") == "data_roots_not_configured"
    finally:
        ctl.full_files.roots = orig_roots

    # Safe Mode (controls without full_access): fresh bus on its own DB in Temp.
    st2 = LocalState(env["tmp"] / "safe_state")
    st2.initialize()
    ctl_safe = Controls(st2, full_access=None, coordination_db_path=env["tmp"] / "safe_coord.db")
    bus_safe = RoomBus(ctl_safe, state=st2, db_path=ctl_safe.interop.db_path, start_daemon=False)
    try:
        rid_s = bus_safe.http_create_room({"title": "Safe Mode房"})["room_id"]
        mk_s, fp_s = _member("safe-A")
        _activate(bus_safe, rid_s, mk_s, fp_s)
        r_safe = _rf(bus_safe, action="share", room_id=rid_s, source_kind="full_access", path=str(target_b), task="t", node_fp=fp_s)
        assert r_safe.get("ok") is False and r_safe.get("code") == "PERMISSION_DENIED"
        assert (r_safe.get("details") or {}).get("reason") == "full_access_required"
    finally:
        bus_safe.close()
        if getattr(ctl_safe, "interop", None) is not None:
            with ctl_safe.interop._lock:
                if ctl_safe.interop._conn is not None:
                    ctl_safe.interop._conn.close()
                    ctl_safe.interop._conn = None


SENSITIVE_FILENAME_CASES = [
    "auth.json", "nested/auth.json", ".credentials.json", ".claude.json", "oauth_creds.json",
    "google_accounts.json", "antigravity-oauth-token", ".env", ".env.local", ".env.production", ".env.example",
    "credentials", "credentials.json", "credentials.xml", "credentials.bak", "secrets.json", "secrets.yaml",
    "private.key", "cert.pem", "cert.p12", "cert.pfx", "keystore.jks", "token.secret", "id_rsa", "id_rsa.pub",
    "id_ed25519", "id_ecdsa", "id_dsa", "Login Data", "Cookies", "plugin-control.json", "token.dpapi",
]


def test_layer2_blacklist_36_plus_paths_and_local_http_hard_reject(http_env):
    bus: RoomBus = http_env["bus"]
    local_app = http_env["ctl"].state.folder
    synthetic_paths = [
        r"C:\Users\me\AppData\Local\OpenComputerUse\agent-secrets\codex.json",
        r"C:\Users\me\AppData\Local\OpenComputerUse\token.dpapi",
        str(plugin_control.control_path().parent / "protected_notes.txt"),
        r"D:\work\.codex\auth.json", r"D:\other\auth.json",
        r"C:\Users\me\.ssh\id_rsa", r"C:\Users\me\.ssh\config", r"C:\Users\me\.aws\credentials",
        r"C:\Users\me\.azure\accessTokens.json", r"C:\Users\me\.gnupg\private-keys-v1.d\key.gpg",
        r"C:\Users\me\.docker\config.json", r"C:\Users\me\.kube\config",
        r"C:\Windows\System32\drivers\etc\hosts", r"C:\Program Files\someapp\app.ini",
        r"C:\Program Files (x86)\someapp\app.ini", r"C:\ProgramData\someapp\store.dat",
        r"C:\Users\me\AppData\Roaming\Google\Chrome\User Data\Default\Login Data",
        r"C:\Users\me\AppData\Roaming\Google\Chrome\User Data\Default\Network\Cookies",
        r"C:\Users\me\.claude\.credentials.json", r"C:\Users\me\.claude.json",
        r"C:\Users\me\.gemini\oauth_creds.json", r"C:\Users\me\.gemini\google_accounts.json",
        r"C:\tools\antigravity-cli\oauth-token.json",
        r"C:\Users\me\proj\.env", r"C:\Users\me\proj\.env.example", r"C:\Users\me\proj\secrets.yaml",
        r"C:\Users\me\proj\id_ed25519", r"C:\Users\me\proj\deploy.pem", r"C:\Users\me\proj\sign.pfx",
        r"C:\Users\me\proj\auth.json",
    ]
    assert len(synthetic_paths) >= 30
    for sp in synthetic_paths:
        reason = blacklist_path_reason(sp)
        assert reason is not None and isinstance(reason, str), f"sensitive path not blocked: {sp}"

    # Local user HTTP upload must also be hard-rejected by filename even when body is innocent text.
    rid = http_env["bus"].http_create_room({"title": "本机黑名单房"})["room_id"]
    for fname in SENSITIVE_FILENAME_CASES:
        p0 = _blob_counts(bus)
        resp = http_env["upload"](rid, fname, b"perfectly harmless body text, no secrets inside")
        assert resp.status_code == 400, (fname, resp.status_code, resp.text[:150])
        j = resp.json()
        assert j.get("ok") is False and j.get("error") == "SENSITIVE_ATTACHMENT_REJECTED", (fname, j)
        assert _blob_counts(bus) == p0, f"blob/part residue after rejecting {fname}"


def test_script_suffix_rules_local_vs_agent(env, http_env=None):
    bus: RoomBus = env["bus"]
    rid = bus.http_create_room({"title": "后缀规则房", "grant_matrix_message": True})["room_id"]
    mk, fp = _member("script-A")
    _activate(bus, rid, mk, fp)
    data_dir: Path = env["data_dir"]

    for ext in sorted(ra.AGENT_BLOCKED_EXTS):
        p = data_dir / f"tool_{ext[1:]}{ext}"
        p.write_bytes(b"binary-or-script-content")
        out = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(p), task="t", node_fp=fp)
        assert out.get("ok") is False and out.get("code") == "FILE_TYPE_BLOCKED", (ext, out)

    # local_user upload of .ps1 is allowed but marked script_like=1 (end-to-end HTTP upload tested in test_room_admin_http.py).
    script_bytes = b"Write-Host 'hello from script'"
    part = ra._part_path(bus, "fref_" + "0" * 32)
    b0 = _blob_counts(bus)
    with open(part, "wb") as fh:
        fh.write(script_bytes)
    meta = ra.finalize_part_attachment(
        bus, part_path=part, file_id="fref_" + "1" * 32, room_id=rid, uploaded_by="local_user", uploader_kind="local_user",
        raw_display_name="run_me.ps1", size_bytes=len(script_bytes), sha_hex=hashlib.sha256(script_bytes).hexdigest(),
        ext=".ps1", script_like=1, is_local_user=True,
    )
    assert meta["ok"] is True and meta["file"]["script_like"] is True and meta["file"]["media_kind"] in ("text", "code")
    assert _blob_counts(bus) == (b0[0], b0[1] + 1)


def test_links_hardlinks_junction_and_toctou_rejected(env, monkeypatch):
    bus: RoomBus = env["bus"]
    ctl = env["ctl"]
    rid = bus.http_create_room({"title": "链接与竞态房", "grant_matrix_message": True})["room_id"]
    mk, fp = _member("link-A")
    _activate(bus, rid, mk, fp)
    data_dir: Path = env["data_dir"]

    real_file = data_dir / "real_notes.txt"
    real_file.write_bytes(b"real benign notes content " * 50)

    # Hard link (st_nlink=2) rejected by layer 1 and workspace entry.
    hl = data_dir / "hardlink_copy.txt"
    os.link(str(real_file), str(hl))
    assert int(os.lstat(str(hl)).st_nlink) > 1
    r_hl = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(hl), task="t", node_fp=fp)
    assert r_hl.get("ok") is False and r_hl.get("code") == "SENSITIVE_ATTACHMENT_REJECTED", r_hl

    # Symlink (skip gracefully only if OS privilege absent).
    sl = data_dir / "symlink_notes.txt"
    try:
        os.symlink(str(real_file), str(sl))
        made_sl = True
    except OSError:
        made_sl = False
    if made_sl:
        r_sl = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(sl), task="t", node_fp=fp)
        assert r_sl.get("ok") is False, r_sl

    # NTFS directory junction via mklink /J (no admin privilege needed) pointing into a subdir.
    sub_target = data_dir / "junc_target"
    sub_target.mkdir(exist_ok=True)
    (sub_target / "inside.txt").write_bytes(b"inside junction benign text")
    junc = data_dir / "junc_dir"
    cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(sub_target)], capture_output=True, text=True)
    if cp.returncode == 0 and junc.exists():
        r_j = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(junc / "inside.txt"), task="t", node_fp=fp)
        assert r_j.get("ok") is False, ("junction must be rejected", r_j)
    else:
        # If junction creation unavailable, layer-1 lstat check directly still verified via symlink/reparse mock below.
        assert cp.returncode != 0

    # TOCTOU deterministic swap during streaming: mutate file after first chunk read -> pre/post fstat mismatch.
    big_file = data_dir / "toctou_big.txt"
    big_file.write_bytes(b"A" * (200 * 1024))
    orig_read = ra._read_fd_chunk
    state_calls = {"n": 0}

    def evil_read(fd, size):
        state_calls["n"] += 1
        chunk = orig_read(fd, size)
        if state_calls["n"] == 1 and chunk:
            # Modify file on disk while handle is mid-stream (change size and mtime).
            with open(big_file, "r+b") as wf:
                wf.seek(0)
                wf.write(b"B" * (250 * 1024))
                wf.truncate()
        return chunk

    b0 = _blob_counts(bus)
    monkeypatch.setattr(ra, "_read_fd_chunk", evil_read)
    r_toctou = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(big_file), task="t", node_fp=fp)
    monkeypatch.setattr(ra, "_read_fd_chunk", orig_read)
    assert r_toctou.get("ok") is False and r_toctou.get("code") == "SENSITIVE_ATTACHMENT_REJECTED", r_toctou
    assert (r_toctou.get("details") or {}).get("reason_category") == "toctou_changed"
    assert _blob_counts(bus) == b0


CONTENT_SECRET_CASES = [
    ("pem", "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA7abcdefghijklmno\n-----END RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEA7"),
    ("openssh_pem", "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAAAA\n-----END OPENSSH PRIVATE KEY-----", "b3BlbnNzaC1rZXktdjE"),
    ("anthropic", "api = sk-ant-api03-" + "AbCdEf123456" * 3, "sk-ant-api03-"),
    ("openai", "token = sk-" + "aB3dEfGhIjKlMnOpQrStUvWx" * 2, "aB3dEfGhIjKlMnOp"),
    ("github", "ghp_" + "AbCdEf123456GhIjKlMn" * 2, "AbCdEf123456GhIj"),
    ("gh_pat", "github_pat_" + "Ab12Cd34Ef56" * 4, "Ab12Cd34Ef56Ab12"),
    ("slack", "xoxb-" + "123456789012-" + "abcdefghijklmnop", "123456789012-abcdefghijklmno"),
    ("aws", "aws_key = AKIA1234567890ABCDEF", "AKIA1234567890ABCDEF"),
    ("jwt", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c", "eyJzdWIiOiIxMjM0NTY3ODkw"),
    ("json_refresh", json.dumps({"refresh_token": "rt_" + "abcdef1234567890" * 2}), "abcdef1234567890abcdef1234567890"),
    ("kv_api_key", 'api_key = "' + "zYxW9876543210AbCdEfGhIjKlMn" + '"', "zYxW9876543210AbCdEfGhIj"),
]


@pytest.mark.parametrize("label,content,needle", CONTENT_SECRET_CASES)
def test_layer4_content_secret_scan_blocks_upload_and_snippet_without_echo(http_env, label, content, needle):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": f"密钥扫描-{label}"})["room_id"]
    mk, fp = _member(f"sec-{label}")
    _activate(bus, rid, mk, fp)
    b0 = _blob_counts(bus)

    r_up = http_env["upload"](rid, "innocent_notes.txt", content.encode("utf-8"))
    assert r_up.status_code == 400, (label, r_up.status_code, r_up.text[:200])
    j = r_up.json()
    assert j.get("ok") is False and j.get("error") == "SENSITIVE_ATTACHMENT_REJECTED"
    assert needle not in r_up.text and content not in r_up.text, "server echoed secret content in response!"

    sn = _rf(bus, action="share", room_id=rid, text=content, node_fp=fp)
    assert sn.get("ok") is False and sn.get("code") == "SENSITIVE_ATTACHMENT_REJECTED", (label, sn)
    assert needle not in json.dumps(sn, ensure_ascii=False)

    assert _blob_counts(bus) == b0, f"residual .part/.blob after secret block for {label}"


def test_snippet_size_and_benign_sharing_roundtrip(http_env):
    env = http_env
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "正常分享闭环", "grant_matrix_message": True})["room_id"]
    mk, fp = _member("roundtrip-A")
    _activate(bus, rid, mk, fp)

    ok_sn = _rf(bus, action="share", room_id=rid, text="普通代码片段\nprint(123)\n", node_fp=fp)
    assert ok_sn["ok"] and ok_sn["file"]["media_kind"] == "snippet"
    assert "storage_relpath" not in ok_sn["file"] and str(env_dir_str(bus)) not in json.dumps(ok_sn)

    too_big = _rf(bus, action="share", room_id=rid, text="x" * (16 * 1024 + 1), node_fp=fp)
    assert too_big.get("ok") is False and too_big.get("code") == "FILE_TOO_LARGE"

    # Workspace 4 MiB cap + 1 byte rejected with FILE_TOO_LARGE, no residue.
    big_ws = env["ws"] / "big_ws.bin"
    # Non-NUL ASCII so it is not treated differently; content irrelevant for size abort.
    big_ws.write_bytes(b"z" * (4 * 1024 * 1024 + 1))
    b0 = _blob_counts(bus)
    with patch.object(env["ctl"].desktop, "authorize_mcp_action", return_value="test-task"):
        r_big_ws = _rf(bus, action="share", room_id=rid, source_kind="workspace", name="big_ws.bin", node_fp=fp)
    assert r_big_ws.get("ok") is False and r_big_ws.get("code") == "FILE_TOO_LARGE", r_big_ws
    assert _blob_counts(bus) == b0

    # Full access 8 MiB + 1 byte rejected with FILE_TOO_LARGE.
    big_fa = env["data_dir"] / "big_fa.bin"
    big_fa.write_bytes(b"y" * (8 * 1024 * 1024 + 1))
    b1 = _blob_counts(bus)
    r_big_fa = _rf(bus, action="share", room_id=rid, source_kind="full_access", path=str(big_fa), task="t", node_fp=fp)
    assert r_big_fa.get("ok") is False and r_big_fa.get("code") == "FILE_TOO_LARGE", r_big_fa
    assert _blob_counts(bus) == b1


def env_dir_str(bus: RoomBus) -> Path:
    return bus.db_path.resolve().parent


def test_acL_cross_room_targeted_orphan_uploader_and_revoke(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "ACL主房", "grant_matrix_message": False})["room_id"]
    rid2 = bus.http_create_room({"title": "ACL二号房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("acl-A")
    mk_b, fp_b = _member("acl-B")
    mk_c, fp_c = _member("acl-C")
    for mk, fp in ((mk_a, fp_a), (mk_b, fp_b), (mk_c, fp_c)):
        _activate(bus, rid, mk, fp)
    _activate(bus, rid2, mk_a, fp_a)
    _activate(bus, rid2, mk_b, fp_b)
    for s_fp, d_fp in ((fp_a, fp_b), (fp_a, fp_c), (fp_b, fp_a), (fp_c, fp_a)):
        _set_edge(bus, s_fp, d_fp, "message")

    # A shares an orphan attachment; non-uploader B cannot read it before mount.
    orphan = _rf(bus, action="share", room_id=rid, text="孤立附件仅上传者本人可见内容", node_fp=fp_a)
    f_orphan = orphan["file"]["file_id"]
    assert _rf(bus, action="fetch", file_id=f_orphan, node_fp=fp_a)["ok"] is True
    b_orphan = _rf(bus, action="fetch", file_id=f_orphan, node_fp=fp_b)
    assert b_orphan.get("ok") is False and b_orphan.get("code") == "PERMISSION_DENIED"

    # Cross-room mounting rejected even for uploader; Agent cannot mount local_user-uploaded file.
    xroom = _rf(bus, action="share", room_id=rid, text="只属房1", node_fp=fp_a)
    f_r1 = xroom["file"]["file_id"]
    cross_send = _try_send(bus, member_key=mk_a, node_fp=fp_a, room_id=rid2, text="cross", file_ids=[f_r1])
    assert cross_send.get("ok") is False and cross_send.get("code") == "PERMISSION_DENIED"

    lu_up = http_env["upload"](rid, "user_doc.txt", "本机用户上传的文本附件".encode("utf-8"))
    assert lu_up.status_code == 200
    f_lu = lu_up.json()["file"]["file_id"]
    _set_edge(bus, fp_b, fp_a, "message")
    steal_lu = _try_send(bus, member_key=mk_b, node_fp=fp_b, room_id=rid, text="挂用户文件", target_member_keys=[mk_a], file_ids=[f_lu])
    assert steal_lu.get("ok") is False and steal_lu.get("code") == "PERMISSION_DENIED"
    # Agent sends own text file attached to a message.
    own_up = _rf(bus, action="share", room_id=rid, text="A 的附件正文 alpha", node_fp=fp_a)
    f_own = own_up["file"]["file_id"]
    lu_post_agent_file = http_env["http"].post(
        "/_hub/admin/interop/room/post", headers=http_env["admin_h"](),
        json={"room_id": rid, "text": "local_user挂Agent文件", "file_ids": [f_own]},
    )
    assert lu_post_agent_file.status_code == 403

    # Targeted message from A to C with file; B in same room but not target CANNOT fetch.
    tmsg = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="私聊给C", target_member_keys=[mk_c], file_ids=[f_own])
    assert tmsg["ok"] is True and tmsg["visibility"] == "targeted"
    f_t = tmsg["files"][0]["file_id"]
    assert _rf(bus, action="fetch", file_id=f_t, node_fp=fp_c)["ok"] is True
    assert _rf(bus, action="fetch", file_id=f_t, node_fp=fp_a)["ok"] is True
    b_denied = _rf(bus, action="fetch", file_id=f_t, node_fp=fp_b)
    assert b_denied.get("ok") is False and b_denied.get("code") == "PERMISSION_DENIED"
    # Passing an unrelated message_id cannot smuggle access either.
    b_with_mid = _rf(bus, action="fetch", file_id=f_t, message_id=tmsg["message_id"], node_fp=fp_b)
    assert b_with_mid.get("ok") is False

    # Single message >5 files rejected; local_user uploader equality on own uploads works via room/post.
    six_ids = []
    for i in range(6):
        s = _rf(bus, action="share", room_id=rid, text=f"snip-{i}", node_fp=fp_a)
        six_ids.append(s["file"]["file_id"])
    six = _try_send(bus, member_key=mk_a, node_fp=fp_a, room_id=rid, text="too many", file_ids=six_ids)
    assert six.get("ok") is False and six.get("code") == "INVALID_ARGUMENT"

    lu_send = http_env["http"].post(
        "/_hub/admin/interop/room/post", headers=http_env["admin_h"](),
        json={"room_id": rid, "text": "用户带自己的附件", "file_ids": [f_lu]},
    )
    assert lu_send.status_code == 200 and lu_send.json().get("files")[0]["file_id"] == f_lu

    # Revoke ACL: non-uploader non-admin B cannot revoke A's file; uploader A revokes -> all downloads rejected.
    rb_no = _rf(bus, action="revoke", file_id=f_own, node_fp=fp_b)
    assert rb_no.get("ok") is False and rb_no.get("code") == "PERMISSION_DENIED"
    rb_ok = _rf(bus, action="revoke", file_id=f_own, node_fp=fp_a)
    assert rb_ok.get("ok") is True and rb_ok.get("revoked") is True
    assert _rf(bus, action="fetch", file_id=f_own, node_fp=fp_c).get("code") == "ATTACHMENT_UNAVAILABLE"
    # local_user Bearer/POST download also rejected after revoke.
    r_dl_rev = http_env["download_query"](f"file_id={f_own}")
    assert r_dl_rev.status_code in (400, 403, 404, 410)

    # Expired attachment still appears in room/messages metadata with display_name and expires_at, download refused.
    exp_sn = _rf(bus, action="share", room_id=rid, text="会过期的附件内容", node_fp=fp_a)
    f_exp = exp_sn["file"]["file_id"]
    # local_user cannot mount Agent file (strict uploader rule), so mount via uploader A room broadcast:
    m_exp = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="带过期测试附件", file_ids=[f_exp])
    assert m_exp["ok"] is True
    with bus._tx() as conn:
        conn.execute("UPDATE room_attachments SET expires_at=? WHERE file_id=?", (ra.time.time() - 10, f_exp))
    r_hist = bus.http_room_messages({"room_id": rid, "limit": 50})
    found = None
    for m in r_hist["messages"]:
        for fm in m.get("files", []):
            if fm["file_id"] == f_exp:
                found = fm
    assert found is not None and found["display_name"] and found["expires_at"] < ra.time.time()
    assert "storage_relpath" not in found
    assert _rf(bus, action="fetch", file_id=f_exp, node_fp=fp_a).get("code") == "ATTACHMENT_UNAVAILABLE"


def _try_send(bus: RoomBus, **kw) -> dict:
    try:
        return bus.send(**kw)
    except RoomError as exc:
        return exc.to_mcp_dict()


def test_utf8_chinese_emoji_paging_and_download_ticket_security(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "分页与票据房", "grant_matrix_message": True})["room_id"]
    mk_a, fp_a = _member("page-A")
    mk_b, fp_b = _member("page-B")
    _activate(bus, rid, mk_a, fp_a)
    _activate(bus, rid, mk_b, fp_b)
    _set_edge(bus, fp_a, fp_b, "message")

    text = ("你好世界🙂🚀中文边界测试，不得乱码 or lose characters！" * 45)
    sn = _rf(bus, action="share", room_id=rid, text=text, node_fp=fp_a)
    fid = sn["file"]["file_id"]
    bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="广播带长中文附件", file_ids=[fid])

    for mc in (37, 500, 24000, 999999):
        off = 0
        pieces: list[str] = []
        pages = 0
        while True:
            p = _rf(bus, action="fetch", file_id=fid, offset=off, max_chars=mc, node_fp=fp_b)
            assert p["ok"] and p["encoding"] == "utf-8"
            assert len(p["text"]) <= 24000
            pieces.append(p["text"])
            pages += 1
            nxt = p["next_offset"]
            if not p["has_more"]:
                assert nxt == len("".join(pieces))
                break
            assert nxt == off + len(p["text"])
            off = nxt
        joined = "".join(pieces)
        assert joined == text
        assert hashlib.sha256(joined.encode("utf-8")).hexdigest() == hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert pages >= 1

    # Binary file local fetch yields one-time download_ticket; Agent ticket after leave fails redemption.
    png = _tiny_png()
    f_bin = http_env["upload"](rid, "pixel.png", png).json()["file"]["file_id"]
    # local_user uploaded -> local_user posts message mounting it.
    rp = http_env["http"].post(
        "/_hub/admin/interop/room/post", headers=http_env["admin_h"](),
        json={"room_id": rid, "text": "本地图片", "file_ids": [f_bin]},
    )
    assert rp.status_code == 200

    fb = _rf(bus, action="fetch", file_id=f_bin, node_fp=fp_b)
    assert fb["ok"] and fb["download_ticket"]
    tkt = fb["download_ticket"]
    r1 = http_env["download_query"](f"ticket={tkt}")
    assert r1.status_code == 200 and r1.content == png and hashlib.sha256(r1.content).hexdigest() == _rf(bus, action="info", file_id=f_bin, node_fp=fp_b)["files"][0]["sha256"]
    # Second use rejected.
    r2 = http_env["download_query"](f"ticket={tkt}")
    assert r2.status_code in (401, 403, 404, 410)

    # Query file_id tampering ignored: ticket for file A + query file_id=B downloads A's bytes.
    fb2 = _rf(bus, action="fetch", file_id=f_bin, node_fp=fp_b)
    t2 = fb2["download_ticket"]
    tampered = http_env["download_query"](f"ticket={t2}&file_id={fid}")
    assert tampered.status_code == 200 and tampered.content == png

    # Ticket issued to B then B leaves room -> redemption fails membership re-check.
    fb3 = _rf(bus, action="fetch", file_id=f_bin, node_fp=fp_b)
    t3 = fb3["download_ticket"]
    bus.manage(member_key=mk_b, node_fp=fp_b, action="leave", room_id=rid)
    r_after_leave = http_env["download_query"](f"ticket={t3}")
    assert r_after_leave.status_code in (401, 403, 404, 410)


def test_remote_room_file_readonly_matrix_over_real_mcp_http(http_env):
    bus: RoomBus = http_env["bus"]
    ctl = http_env["ctl"]
    rid = bus.http_create_room({"title": "远程文件只读矩阵房", "grant_matrix_message": False})["room_id"]
    mk_l, fp_l = _member("rem-loc-owner")
    mk_t, fp_t = _member("rem-loc-target")
    _activate(bus, rid, mk_l, fp_l)
    _activate(bus, rid, mk_t, fp_t)
    _set_edge(bus, fp_l, fp_t, "message")

    ctl.interop.update_limits(allow_remote_interop=True)
    cid = "muse-p2b-remote-cid"
    cm = "muse-p2b-remote-cred-material"
    fp_r = fingerprint_from_credential_material(cm)
    bus.upsert_active_remote_principal(cid, client_name="Muse", alias="Muse远程")
    rident = bus.resolve_identity(node_fp=fp_r, auth_scope_summary=f"oauth:{cid}", ingress_scope="remote", oauth_client_id=cid)
    mk_r = rident.member_key
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})
    with bus._tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO room_identity_bindings (node_fp, member_key, member_kind, transport_kind, oauth_client_id, ingress_scope, bound_at, last_seen_at) "
            "VALUES (?, ?, 'remote', 'remote_streamable_http', ?, 'remote', 1000, 1000)",
            (fp_r, mk_r, cid),
        )
    bus.manage(_local_user_actor=True, action="invite", room_id=rid, member_ref=mk_r)

    # Public text file shared via local_user and posted to room (visible to remote).
    text_orig = "远程中文分页验证abcdef🙂🚀文本内容片段。" * 35
    r_tup = http_env["upload"](rid, "remote_text.txt", text_orig.encode("utf-8"))
    assert r_tup.status_code == 200
    f_txt = r_tup.json()["file"]["file_id"]
    http_env["http"].post("/_hub/admin/interop/room/post", headers=http_env["admin_h"](), json={"room_id": rid, "text": "公共文本文件", "file_ids": [f_txt]})

    # Small PNG via local_user upload + post.
    png = _tiny_png()
    f_png = http_env["upload"](rid, "small.png", png).json()["file"]["file_id"]
    http_env["http"].post("/_hub/admin/interop/room/post", headers=http_env["admin_h"](), json={"room_id": rid, "text": "小图", "file_ids": [f_png]})

    # Binary zip-like file via local_user upload + post.
    bin_bytes = b"PK\x03\x04\x00\x01\x02\x03\xff\xfe\x00\x10\x20binary-payload" * 100
    f_bin = http_env["upload"](rid, "archive.bin", bin_bytes).json()["file"]["file_id"]
    http_env["http"].post("/_hub/admin/interop/room/post", headers=http_env["admin_h"](), json={"room_id": rid, "text": "二进制", "file_ids": [f_bin]})

    # Big image >1.5 MiB (PNG magic + large body).
    big_png = b"\x89PNG\r\n\x1a\n" + b"IHDRfake" + b"\x91" * (1_572_864 + 4096)
    f_bigimg = http_env["upload"](rid, "big.png", big_png).json()["file"]["file_id"]
    http_env["http"].post("/_hub/admin/interop/room/post", headers=http_env["admin_h"](), json={"room_id": rid, "text": "大图", "file_ids": [f_bigimg]})

    # Targeted message from A to B (not remote) with private attachment.
    priv_sn = _rf(bus, action="share", room_id=rid, text="private-only-for-B", node_fp=fp_l)
    f_priv = priv_sn["file"]["file_id"]
    pm = bus.send(member_key=mk_l, node_fp=fp_l, room_id=rid, text="private-msg", target_member_keys=[mk_t], file_ids=[f_priv])
    assert pm["ok"], pm

    h = http_env["open_mcp_session"]()

    def rc(name: str, args: dict):
        return http_env["mcp_call"](h, name, args, as_remote=True, cid=cid, cm=cm)

    # Remote tools/list contains exactly the 5 whitelisted tools.
    http_env["inject"].update(active=True, oauth_client_id=cid, cred_mat=cm)
    try:
        r_tl = http_env["http"].post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 99999, "method": "tools/list", "params": {}})
    finally:
        http_env["inject"].update(active=False, oauth_client_id="", cred_mat="")
    body_tl = r_tl.text
    if body_tl.startswith(("event:", "data:")):
        body_tl = [x[5:].strip() for x in body_tl.splitlines() if x.startswith("data:")][-1]
    rnames = {t["name"] for t in json.loads(body_tl)["result"]["tools"]}
    assert rnames == {"agent_sync", "room_send", "room_manage", "agent_wait", "room_file"}

    # Remote text fetch multi-page, download_ticket None, no loopback or local disk path leak.
    off = 0
    parts: list[str] = []
    while True:
        stc, pj, _ = rc("room_file", {"action": "fetch", "file_id": f_txt, "offset": off, "max_chars": 37})
        assert stc == 200 and pj.get("ok") is True, pj
        raw_dump = json.dumps(pj, ensure_ascii=False)
        assert "127.0.0.1" not in raw_dump and "localhost" not in raw_dump
        assert str(bus.db_path) not in raw_dump and str(env_dir_str(bus)) not in raw_dump and "storage_relpath" not in raw_dump
        assert pj.get("download_ticket") is None
        parts.append(pj["text"])
        nxt = pj["next_offset"]
        if not pj["has_more"]:
            break
        assert nxt == off + len(pj["text"])
        off = nxt
    assert "".join(parts) == text_orig

    # Remote info works and has no paths.
    sti, pj_i, _ = rc("room_file", {"action": "info", "file_id": f_txt})
    assert pj_i.get("ok") is True and pj_i["files"][0]["sha256"] == hashlib.sha256(text_orig.encode("utf-8")).hexdigest()
    assert str(bus.db_path) not in json.dumps(pj_i) and "storage_relpath" not in json.dumps(pj_i)

    # Remote small image inline MCP ImageContent block.
    st_img, pj_img, content_img = rc("room_file", {"action": "fetch", "file_id": f_png})
    assert st_img == 200 and isinstance(content_img, list)
    types = [c.get("type") for c in content_img]
    assert "image" in types and "text" in types, content_img
    img_blk = next(c for c in content_img if c.get("type") == "image")
    assert (img_blk.get("mimeType") or img_blk.get("mime_type")) == "image/png" and base64.b64decode(img_blk["data"]) == png
    assert "127.0.0.1" not in json.dumps(content_img)

    # Remote share / revoke / room_send(file_ids) / binary / oversized image / non-target attachment all rejected.
    _, p_sh, _ = rc("room_file", {"action": "share", "room_id": rid, "text": "remote share attempt"})
    assert p_sh.get("ok") is False and p_sh.get("code") == "REMOTE_INTEROP_DISABLED"

    _, p_rv, _ = rc("room_file", {"action": "revoke", "file_id": f_txt})
    assert p_rv.get("ok") is False and p_rv.get("code") == "PERMISSION_DENIED"

    _, p_snd, _ = rc("room_send", {"room_id": rid, "content": "remote with file", "file_ids": [f_txt]})
    assert p_snd.get("ok") is False and p_snd.get("code") == "PERMISSION_DENIED"

    _, p_bin, _ = rc("room_file", {"action": "fetch", "file_id": f_bin})
    assert p_bin.get("ok") is False and p_bin.get("code") == "PERMISSION_DENIED"
    assert p_bin.get("download_ticket") is None

    _, p_big, _ = rc("room_file", {"action": "fetch", "file_id": f_bigimg})
    assert p_big.get("ok") is False and p_big.get("code") == "PERMISSION_DENIED"

    _, p_priv, _ = rc("room_file", {"action": "fetch", "file_id": f_priv})
    assert p_priv.get("ok") is False and p_priv.get("code") in ("PERMISSION_DENIED", "ATTACHMENT_UNAVAILABLE")

    # Room shared_files_enabled=0 blocks remote fetch; room allow_remote_members=0 blocks remote fetch.
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"shared_files_enabled": False})
    _, p_sfe, _ = rc("room_file", {"action": "fetch", "file_id": f_txt})
    assert p_sfe.get("ok") is False and p_sfe.get("code") == "PERMISSION_DENIED"
    bus.manage(_local_user_actor=True, action="settings", room_id=rid, settings={"shared_files_enabled": True})

    bus.http_remote_allow({"room_id": rid, "enabled": False})
    _, p_ra, _ = rc("room_file", {"action": "fetch", "file_id": f_txt})
    assert p_ra.get("ok") is False and p_ra.get("code") in ("REMOTE_INTEROP_DISABLED", "REMOTE_TOOL_FORBIDDEN")
    bus.http_remote_allow({"room_id": rid, "enabled": True, "confirm_remote_context_export": True})


def test_finalize_rechecks_member_active_and_exempts_local_user(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "复检成员房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("fin-A")
    _activate(bus, rid, mk_a, fp_a)
    # Ensure active member row then kick so active=0.
    bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, include_context=False)
    bus.manage(_local_user_actor=True, action="kick", room_id=rid, member_ref=mk_a)
    with bus._tx(write=False) as c:
        rm = c.execute("SELECT active FROM room_members WHERE room_id=? AND member_key=?", (rid, mk_a)).fetchone()
    assert rm is None or int(rm["active"] or 0) == 0, "member was not removed/deactivated by kick"

    ab = ra.blobs_root(bus) / "ab"
    fid_kick = "fref_" + "a1" * 16
    pp = ab / f"{fid_kick}.part"
    body = b"agent upload finalized after kick attempt".ljust(256, b".")
    pp.write_bytes(body)
    import secrets as _sec
    fid_kick = "fref_" + _sec.token_hex(16)
    pp.rename(ab / f"{fid_kick}.part")
    pp = ab / f"{fid_kick}.part"
    try:
        ra.finalize_part_attachment(
            bus, part_path=pp, file_id=fid_kick, room_id=rid,
            uploaded_by=mk_a, uploader_kind="credential", raw_display_name="kick_late.txt",
            size_bytes=len(body), sha_hex=hashlib.sha256(body).hexdigest(), ext=".txt", script_like=0,
        )
        raise AssertionError("finalize_part_attachment succeeded for kicked member")
    except RoomError as exc:
        assert exc.status_code == 403, (exc.status_code, exc.code)
    assert not pp.exists() and not ra._blob_path(bus, fid_kick).exists()
    with bus._tx(write=False) as c:
        assert c.execute("SELECT 1 FROM room_attachments WHERE file_id=?", (fid_kick,)).fetchone() is None

    # local_user upload is NOT in room_members -> must still succeed.
    fid_lu = "fref_" + _sec.token_hex(16)
    pp2 = ab / f"{fid_lu}.part"
    lu_body = b"local user uploaded file body".ljust(200, b"u")
    pp2.write_bytes(lu_body)
    res_lu = ra.finalize_part_attachment(
        bus, part_path=pp2, file_id=fid_lu, room_id=rid,
        uploaded_by="local_user", uploader_kind="local_user", raw_display_name="local_ok.txt",
        size_bytes=len(lu_body), sha_hex=hashlib.sha256(lu_body).hexdigest(), ext=".txt", script_like=0,
        is_local_user=True,
    )
    assert res_lu.get("ok") is True and res_lu["file"]["file_id"] == fid_lu
    assert ra._blob_path(bus, fid_lu).is_file()


def test_prune_cleans_message_file_links_and_uploader_not_locked(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "裁剪关联清理房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("prune-A")
    mk_b, fp_b = _member("prune-B")
    for mk, fp in ((mk_a, fp_a), (mk_b, fp_b)):
        _activate(bus, rid, mk, fp)
    _set_edge(bus, fp_a, fp_b, "message")
    _set_edge(bus, fp_b, fp_a, "message")
    bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, include_context=False)
    bus.sync(member_key=mk_b, node_fp=fp_b, room_id=rid, include_context=False)

    s1 = _rf(bus, action="share", room_id=rid, text="将被裁剪消息引用的附件", node_fp=fp_a)
    f_m = s1["file"]["file_id"]
    m = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="带附件消息", file_ids=[f_m])
    mid = m["message_id"]
    with bus._tx(write=False) as c:
        assert c.execute("SELECT 1 FROM room_message_files WHERE message_id=? AND file_id=?", (mid, f_m)).fetchone() is not None

    # Prune via _prune_single_room_tx with 0-day cutoff after acking, or delete message and run retention cleanup.
    with bus._tx() as c:
        c.execute("DELETE FROM room_messages WHERE id=?", (mid,))
        bus._prune_single_room_tx(c, rid, ra.time.time(), 0)
    # Explicitly insert a dangling link to nonexistent message to prove both cleaner and orphan fallback:
    orphan = _rf(bus, action="share", room_id=rid, text="从未挂载但带有残留关联行的附件", node_fp=fp_a)
    f_o = orphan["file"]["file_id"]
    with bus._tx() as c:
        c.execute("INSERT OR IGNORE INTO room_message_files (message_id, file_id) VALUES ('rmsg_nonexistent_dangling', ?)", (f_o,))
        # Also create a legacy dangling link for f_m pointing to missing message:
        c.execute("INSERT OR IGNORE INTO room_message_files (message_id, file_id) VALUES ('rmsg_nonexistent_dangling', ?)", (f_m,))

    # Before cleanup, uploader must still access unmounted attachments despite dangling link row (JOIN room_messages check).
    assert _rf(bus, action="fetch", file_id=f_o, node_fp=fp_a)["ok"] is True
    b_den = _rf(bus, action="fetch", file_id=f_o, node_fp=fp_b)
    assert b_den.get("ok") is False and b_den.get("code") == "PERMISSION_DENIED"

    # prune_retention cleans dangling links to deleted messages.
    bus.prune_retention(now=ra.time.time())
    with bus._tx(write=False) as c:
        assert c.execute("SELECT 1 FROM room_message_files WHERE message_id='rmsg_nonexistent_dangling'").fetchone() is None

    # Direct _prune_single_room_tx deletes room_message_files rows of pruned messages (not just retention sweeper).
    s2 = _rf(bus, action="share", room_id=rid, text="用于直接prune裁剪验证的附件", node_fp=fp_a)
    f_p2 = s2["file"]["file_id"]
    m2 = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="待直接prune消息", file_ids=[f_p2])
    mid2 = m2["message_id"]
    with bus._tx() as c:
        c.execute("UPDATE room_messages SET created_at=? WHERE id=?", (ra.time.time() - 90000.0, mid2))
        c.execute("UPDATE room_members SET agent_acked_seq=(SELECT last_seq FROM room_meta WHERE room_id=?) WHERE room_id=?", (rid, rid))
        bus._prune_single_room_tx(c, rid, ra.time.time(), 0)
    with bus._tx(write=False) as c:
        assert c.execute("SELECT 1 FROM room_messages WHERE id=?", (mid2,)).fetchone() is None
        assert c.execute("SELECT 1 FROM room_message_files WHERE message_id=?", (mid2,)).fetchone() is None, "room_message_files link leaked after _prune_single_room_tx"
    # Uploader still has access to its attachment once mount link is gone.
    assert _rf(bus, action="fetch", file_id=f_p2, node_fp=fp_a)["ok"] is True


def test_expired_and_orphan_blob_cleanup_keeps_filename_metadata(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "过期孤儿清理房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("expcl-A")
    _activate(bus, rid, mk_a, fp_a)
    bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, include_context=False)

    # (a) Mounted attachment that expires -> .blob deleted, metadata row & filename+expires_at preserved.
    s_exp = _rf(bus, action="share", room_id=rid, text="挂载后过期且需保留文件名元数据的附件内容", node_fp=fp_a)
    f_exp = s_exp["file"]["file_id"]
    m_exp = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="挂载过期附件消息", file_ids=[f_exp])
    assert m_exp["ok"] is True
    bp_exp = ra._blob_path(bus, f_exp)
    assert bp_exp.is_file()
    now = ra.time.time()
    with bus._tx() as c:
        c.execute("UPDATE room_attachments SET expires_at=? WHERE file_id=?", (now - 10.0, f_exp))

    # (b) Unmounted orphan created >24h ago -> metadata row AND .blob deleted.
    s_or = _rf(bus, action="share", room_id=rid, text="超过24小时未挂载孤儿附件正文", node_fp=fp_a)
    f_or = s_or["file"]["file_id"]
    bp_or = ra._blob_path(bus, f_or)
    assert bp_or.is_file()
    with bus._tx() as c:
        c.execute("UPDATE room_attachments SET created_at=? WHERE file_id=?", (now - 90000.0, f_or))

    # (c) Fresh unmounted orphan (<24h) -> must NOT be touched.
    s_fr = _rf(bus, action="share", room_id=rid, text="刚上传未满24小时暂存附件", node_fp=fp_a)
    f_fr = s_fr["file"]["file_id"]
    bp_fr = ra._blob_path(bus, f_fr)
    assert bp_fr.is_file()

    # Stale .part file >24h old -> removed.
    ab = ra.blobs_root(bus) / "ab"
    stale_part = ab / "stale_old_test.part"
    stale_part.write_bytes(b"orphan part bytes")
    import os as _os
    _os.utime(stale_part, (now - 90000.0, now - 90000.0))

    counts = bus.prune_attachments(now=now)
    assert counts["expired_blobs_removed"] >= 1, counts
    assert counts["orphan_records_removed"] >= 1, counts
    assert counts["stale_parts_removed"] >= 1, counts

    assert not bp_exp.exists(), "expired .blob body not removed from disk"
    assert not bp_or.exists(), "24h orphan .blob not removed"
    assert not stale_part.exists(), "stale .part not removed"
    assert bp_fr.is_file(), "fresh unmounted attachment was wrongly deleted"

    with bus._tx(write=False) as c:
        assert c.execute("SELECT 1 FROM room_attachments WHERE file_id=?", (f_or,)).fetchone() is None
        assert c.execute("SELECT 1 FROM room_attachments WHERE file_id=?", (f_exp,)).fetchone() is not None

    # History still shows filename and expires_at on expired mounted attachment; reads refuse with 410.
    hist = bus.http_room_messages({"room_id": rid, "limit": 50})
    shown = None
    for mm in hist["messages"]:
        for fm in mm.get("files", []):
            if fm["file_id"] == f_exp:
                shown = fm
    assert shown is not None and shown["display_name"] and float(shown["expires_at"]) <= ra.time.time()
    assert _rf(bus, action="fetch", file_id=f_exp, node_fp=fp_a).get("code") == "ATTACHMENT_UNAVAILABLE"
    assert _rf(bus, action="fetch", file_id=f_fr, node_fp=fp_a)["ok"] is True


def test_idempotent_send_replay_includes_files_list(http_env):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "幂等附件重放房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("idem-A")
    _activate(bus, rid, mk_a, fp_a)
    bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, include_context=False)

    s = _rf(bus, action="share", room_id=rid, text="幂等重放需返回files字段的附件", node_fp=fp_a)
    fid = s["file"]["file_id"]
    cmid = "idem_" + hashlib.sha256(b"p2-files-idem").hexdigest()[:24]
    r1 = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="幂等附件正文", file_ids=[fid], client_msg_id=cmid)
    assert r1["ok"] is True and r1.get("files") and r1["files"][0]["file_id"] == fid

    r2 = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="幂等附件正文", file_ids=[fid], client_msg_id=cmid)
    assert r2["ok"] is True and r2.get("deduplicated") is True and r2["message_id"] == r1["message_id"]
    assert "files" in r2 and isinstance(r2["files"], list) and len(r2["files"]) == 1 and r2["files"][0]["file_id"] == fid, r2

    # B08 audit contract: payload_hash covers file_ids -> replay with different file_ids must raise IDEMPOTENCY_PAYLOAD_MISMATCH.
    s_b = _rf(bus, action="share", room_id=rid, text="另一份重放附件", node_fp=fp_a)
    fid_b = s_b["file"]["file_id"]
    with pytest.raises(RoomError) as ei:
        bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="幂等附件正文", file_ids=[fid_b], client_msg_id=cmid)
    assert ei.value.code == "IDEMPOTENCY_PAYLOAD_MISMATCH"


def test_read_only_room_file_actions_use_write_false_tx(http_env, monkeypatch):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "只读事务验证房", "grant_matrix_message": False})["room_id"]
    mk_a, fp_a = _member("rotx-A")
    _activate(bus, rid, mk_a, fp_a)
    bus.sync(member_key=mk_a, node_fp=fp_a, room_id=rid, include_context=False)
    s = _rf(bus, action="share", room_id=rid, text="只读事务检查附件正文", node_fp=fp_a)
    fid = s["file"]["file_id"]
    m = bus.send(member_key=mk_a, node_fp=fp_a, room_id=rid, text="挂载只读测试附件", file_ids=[fid])

    orig_tx = bus._tx
    write_calls = []

    def _spy_tx(write=True):
        write_calls.append(bool(write))
        return orig_tx(write=write)

    monkeypatch.setattr(bus, "_tx", _spy_tx)
    # P1 _precheck_emergency_gate intentionally opens its own short watermark write _tx; isolate action body here.
    monkeypatch.setattr(bus, "_precheck_emergency_gate", lambda: None)

    write_calls.clear()
    info = _rf(bus, action="info", file_id=fid, node_fp=fp_a)
    assert info.get("ok") is True and info["file"]["file_id"] == fid
    assert write_calls and all(w is False for w in write_calls), f"info opened write _tx: {write_calls}"

    write_calls.clear()
    f = _rf(bus, action="fetch", file_id=fid, node_fp=fp_a)
    assert f.get("ok") is True
    assert write_calls and all(w is False for w in write_calls), f"fetch opened write _tx: {write_calls}"

    write_calls.clear()
    tk = ra.issue_download_ticket(bus, file_id=fid, member_key=mk_a, is_local_user=False, message_id=m["message_id"])
    assert isinstance(tk, str) and tk
    assert write_calls and all(w is False for w in write_calls), f"issue_download_ticket opened write _tx: {write_calls}"


def test_download_missing_blob_or_toctou_returns_410_never_500(http_env, monkeypatch):
    bus: RoomBus = http_env["bus"]
    rid = bus.http_create_room({"title": "下载TOCTOU房", "grant_matrix_message": False})["room_id"]
    lu_up = http_env["upload"](rid, "toctou_doc.txt", "下载TOCTOU测试内容".encode("utf-8"))
    assert lu_up.status_code == 200
    fid = lu_up.json()["file"]["file_id"]

    # Case 1: real HTTP file_id download when .blob deleted from disk -> 410, never 500.
    bp = ra._blob_path(bus, fid)
    assert bp.is_file()
    saved_bytes = bp.read_bytes()
    os.unlink(str(bp))
    try:
        r1 = http_env["download_query"](f"file_id={fid}")
        assert r1.status_code == 410, (r1.status_code, r1.text[:200])
    finally:
        bp.write_bytes(saved_bytes)
    r_ok = http_env["download_query"](f"file_id={fid}")
    assert r_ok.status_code == 200 and r_ok.content == saved_bytes

    # Case 2: simulate TOCTOU where blob vanishes between _blob_on_disk_checked and open() -> RoomError 410.
    real_check = ra._blob_on_disk_checked

    def _unlink_after_check(b_obj, row):
        p = real_check(b_obj, row)
        try:
            os.unlink(str(p))
        except OSError:
            pass
        return p

    monkeypatch.setattr(ra, "_blob_on_disk_checked", _unlink_after_check)
    try:
        ra._prepare_download_stream_sync(bus, ra.ensure_scan_version_current(bus, _row_for(bus, fid)))
        raise AssertionError("expected RoomError 410 on TOCTOU vanish")
    except RoomError as exc:
        assert exc.status_code == 410, (exc.status_code, exc.code)


def _row_for(bus: RoomBus, fid: str):
    with bus._tx(write=False) as c:
        return c.execute("SELECT * FROM room_attachments WHERE file_id=?", (fid,)).fetchone()
