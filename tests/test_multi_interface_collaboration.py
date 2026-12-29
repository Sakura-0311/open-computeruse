"""Multi-interface collaboration: mixed derived HTTP + secret-file stdio principals."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

import pytest
from starlette.testclient import TestClient

from open_computeruse import instance_identity
from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.server import create_app
from open_computeruse.state import LocalState

FP_CX1 = sha256(b"codex-profile-one").hexdigest()
FP_CX2 = sha256(b"codex-profile-two").hexdigest()
FP_CU1 = sha256(b"cursor-profile-one").hexdigest()
FP_CC1 = sha256(b"claude-profile-one").hexdigest()
FP_AG1 = sha256(b"antigravity-profile-one").hexdigest()
FP_AG2 = sha256(b"antigravity-profile-two").hexdigest()
ALL_PROFILES = (FP_CX1, FP_CX2, FP_CU1, FP_CC1, FP_AG1, FP_AG2)


def _post_call(http, headers, tool, args, req_id, error):
    response = http.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
        "params": {"name": tool, "arguments": args},
    })
    assert response.status_code == 200, (response.status_code, response.text[:300])
    body = response.text
    if body.startswith(("event:", "data:")):
        body = next(x[5:] for x in body.splitlines() if x.startswith("data:"))
    result = json.loads(body)["result"]
    if error:
        assert result.get("isError") and error in result["content"][0]["text"], result
        return None
    assert not result.get("isError"), result
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def _start_http(http, kind: str, profile: str, issuer: str):
    token = instance_identity.local_credential(issuer, kind, profile)
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
    }
    response = http.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                   "clientInfo": {"name": f"{kind}-fixture", "version": "1"}},
    })
    assert response.status_code == 200, response.text[:300]
    headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
    headers["Mcp-Protocol-Version"] = "2025-11-25"
    assert http.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "method": "notifications/initialized",
    }).status_code == 202
    return headers


class StdioClient:
    """Real child-process MCP client over newline-delimited stdio."""

    def __init__(self, args: list[str], env: dict[str, str]):
        self.proc = subprocess.Popen(
            args,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._lines: queue.Queue[str] = queue.Queue()
        self._stderr_tail: list[str] = []

        def _reader():
            assert self.proc.stdout is not None
            for raw in iter(self.proc.stdout.readline, b""):
                self._lines.put(raw.decode("utf-8", "replace").strip())

        def _err_reader():
            assert self.proc.stderr is not None
            for raw in iter(self.proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self._stderr_tail.append(line)
                    if len(self._stderr_tail) > 30:
                        del self._stderr_tail[0]

        self._threads = [threading.Thread(target=_reader, daemon=True),
                         threading.Thread(target=_err_reader, daemon=True)]
        for t in self._threads:
            t.start()
        self._id = 0

    def _send(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        data = (json.dumps(payload) + "\n").encode("utf-8")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _recv_id(self, expected_id: int, timeout: float = 25.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                break
            if not line or not line.startswith("{"):
                continue
            msg = json.loads(line)
            if msg.get("id") == expected_id:
                return msg
        raise AssertionError(
            f"stdio response id={expected_id} timed out (proc={self.proc.poll()}); stderr={self._stderr_tail[-8:]}"
        )

    def initialize(self) -> None:
        self._id = 1
        self._send({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "claude-code-secret-fixture", "version": "1"}},
        })
        resp = self._recv_id(1)
        assert "result" in resp, resp
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, **args) -> dict:
        self._id += 1
        rid = self._id
        self._send({
            "jsonrpc": "2.0", "id": rid, "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        })
        resp = self._recv_id(rid)
        result = resp.get("result", {})
        assert not result.get("isError"), result
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=4)
            return
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def _hold_test_mutex(broadcast_path: Path):
    """Hold the exact named owner mutex for this isolated broadcast path (never host default)."""
    from open_computeruse.approval import StopHotkey
    name = StopHotkey(lambda: None, broadcast_path=broadcast_path)._owner_mutex_name()
    if os.name != "nt":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, name)
    assert handle, f"CreateMutexW failed: {ctypes.get_last_error()}"
    return (kernel32, handle)


def _release_test_mutex(held) -> None:
    if held and os.name == "nt":
        kernel32, handle = held
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="real named-mutex Esc follower sharing requires Windows")
def test_six_instances_collaboration_restart_rotation_and_secret_file(tmp_path, monkeypatch):
    # Aliases for path-derived profiles (never expose 64hex fingerprint or paths to peers).
    ag_meta = tmp_path / "antigravity-profiles"
    ag_meta.mkdir()
    for fp, alias in ((FP_AG1, "反重力 工作"), (FP_AG2, "反重力 个人")):
        (ag_meta / f"{fp}.json").write_text(json.dumps({"alias": alias}), encoding="utf-8")
    for kind, fp, alias in (
        ("codex", FP_CX1, "Codex 一号"),
        ("codex", FP_CX2, "Codex 二号"),
        ("cursor", FP_CU1, "Cursor 主号"),
    ):
        folder = tmp_path / "agent-profiles" / kind
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{fp}.json").write_text(json.dumps({"kind": kind, "alias": alias}), encoding="utf-8")

    (tmp_path / "config.toml").write_text(
        'tool_profile = "gemini_v1_full"\ndata_roots = []\n', encoding="utf-8"
    )
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True

    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]

    bcast = tmp_path / "isolated-esc-broadcast.json"
    held_mutex = _hold_test_mutex(bcast)

    # Secret-file payload for Claude Code (distinct state_dir string = tmp_path for same metadata root).
    secrets_dir = tmp_path / "agent-secrets"
    secrets_dir.mkdir()
    secret_payload = {
        "schema_version": 1,
        "kind": "claude-code",
        "profile": FP_CC1,
        "credential": "5" * 64,
        "state_dir": str(tmp_path),
        "coordination_db": str(tmp_path / "coordination.db"),
    }
    secret_file = secrets_dir / f"claude-code-{FP_CC1}.secret"
    secret_file.write_text(json.dumps(secret_payload), encoding="utf-8")

    isolated_local = tmp_path / "isolated-localappdata"
    isolated_local.mkdir()
    child_env = dict(os.environ)
    child_env.update({
        "GEMINI_MCP_STATE_DIR": str(tmp_path),
        "OCU_STOP_BROADCAST_FILE": str(bcast),
        "LOCALAPPDATA": str(isolated_local),  # Isolated LOCALAPPDATA must NOT fork Esc or state dir!
    })
    # Ensure child never inherits host instance bindings from test runner.
    for var in ("OCU_AG_PROFILE", "OCU_AG_CREDENTIAL", "OCU_AGENT_KIND", "OCU_INSTANCE_PROFILE", "OCU_INSTANCE_CREDENTIAL"):
        child_env.pop(var, None)

    app = create_app(
        state, ctl, port=48176, hub_local_token="synthetic-admin", full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )

    stdio_cc = None
    try:
        with TestClient(app, base_url="http://127.0.0.1:48176", client=("127.0.0.1", 43210)) as http:
            seq = [100]

            def call(h, tool="agent_list", error=None, **args):
                seq[0] += 1
                return _post_call(http, h, tool, args, seq[0], error)

            h_cx1 = _start_http(http, "codex", FP_CX1, parent)
            h_cx2 = _start_http(http, "codex", FP_CX2, parent)
            h_cu1 = _start_http(http, "cursor", FP_CU1, parent)
            h_ag1 = _start_http(http, "antigravity", FP_AG1, parent)
            h_ag2 = _start_http(http, "antigravity", FP_AG2, parent)

            # Launch real Claude Code secret-file stdio subprocess.
            stdio_cc = StdioClient(
                [sys.executable, "-m", "open_computeruse", "serve", "--stdio", "--no-bridge",
                 "--instance-secret-file", str(secret_file)],
                child_env,
            )
            stdio_cc.initialize()

            # 5 HTTP instances register + list; alias from local metadata must beat caller spoof.
            l_cx1 = call(h_cx1, display_name="spoof", client_type="cursor")
            l_cx2 = call(h_cx2, display_name="spoof")
            l_cu1 = call(h_cu1, display_name="spoof", client_type="codex")
            l_ag1 = call(h_ag1, display_name="spoof")
            l_ag2 = call(h_ag2)

            # Stdio instance registers itself in the shared interop.db and lists peers.
            stdio_listing = stdio_cc.call("agent_list", display_name="spoof-stdio", client_type="codex")
            assert "self_fingerprint" in stdio_listing

            all_fp = [
                l_cx1["self_fingerprint"], l_cx2["self_fingerprint"], l_cu1["self_fingerprint"],
                stdio_listing["self_fingerprint"], l_ag1["self_fingerprint"], l_ag2["self_fingerprint"],
            ]
            fa_cx1, fa_cx2, fa_cu1, fa_cc, fa_ag1, fa_ag2 = all_fp
            assert len(set(all_fp)) == 6

            snap = ctl.interop.admin_snapshot()
            nodes = {n["fingerprint"]: n for n in snap["nodes"]}
            assert set(all_fp).issubset(nodes.keys())
            assert nodes[fa_cx1]["display_name"] == "Codex 一号"
            assert nodes[fa_cx1]["client_type"] == "codex"
            assert nodes[fa_cx1]["transport_kind"] == "local_http"
            assert nodes[fa_cx2]["display_name"] == "Codex 二号"
            assert nodes[fa_cu1]["display_name"] == "Cursor 主号"
            assert nodes[fa_cu1]["client_type"] == "cursor"
            assert nodes[fa_cc]["client_type"] == "claude"
            assert nodes[fa_cc]["transport_kind"] == "stdio"
            assert nodes[fa_cc]["auth_scope_summary"] == "instance:claude-code"
            assert nodes[fa_ag1]["display_name"] == "反重力 工作"
            assert nodes[fa_ag1]["auth_scope_summary"] == "antigravity"

            dump = json.dumps(snap, ensure_ascii=False)
            for secret_fp in ALL_PROFILES:
                assert secret_fp not in dump, f"path fingerprint leaked: {secret_fp}"

            # Cross-instance Mcp-Session-Id replay -> 404.
            cross = {**h_cx1, "Mcp-Session-Id": h_cx2["Mcp-Session-Id"]}
            assert http.post("/mcp", headers=cross, json={
                "jsonrpc": "2.0", "id": 999, "method": "tools/list",
            }).status_code == 404
            cross_ag = {**h_ag1, "Mcp-Session-Id": h_cu1["Mcp-Session-Id"]}
            assert http.post("/mcp", headers=cross_ag, json={
                "jsonrpc": "2.0", "id": 1000, "method": "tools/list",
            }).status_code == 404

            # Identity spoofing rejected.
            call(h_cx1, "agent_send", error="IDENTITY_SPOOF_REJECTED", from_agent=fa_cx2, to_fp=fa_cu1, text="x")
            # Unapproved matrix edge rejected.
            call(h_cx1, "agent_send", error="MATRIX_NOT_APPROVED", to_fp=fa_cu1, text="blocked")

            # Approve two-way message edges between Codex#1 (HTTP) and Claude Code (secret-file stdio).
            ctl.interop.set_matrix_entry(fa_cx1, fa_cc, "message", risk_acknowledged=True)
            ctl.interop.set_matrix_entry(fa_cc, fa_cx1, "message", risk_acknowledged=True)
            sent_http = call(h_cx1, "agent_send", to_fp=fa_cc, text="codex->claude-echo-1")
            stdio_inbox = stdio_cc.call("agent_list", include_inbox=True)["inbox"]
            assert any(m["text"] == "codex->claude-echo-1" for m in stdio_inbox)
            stdio_cc.call("agent_send", to_fp=fa_cx1, text="claude->codex-echo-2")
            http_inbox = call(h_cx1, "agent_list", include_inbox=True)["inbox"]
            assert any(m["text"] == "claude->codex-echo-2" for m in http_inbox)
            assert sent_http["message_id"]

            # Full Access with all derived nodes -> shared_bearer_single_client is False.
            r_status = http.get("/_hub/admin/status", headers={"Authorization": "Bearer synthetic-admin"})
            assert r_status.status_code == 200
            assert r_status.json()["interop"]["shared_bearer_single_client"] is False

        # Restart the HTTP service stack with a brand-new FullAccess instance (client.generation changes!).
        ctl.shutdown()
        state2 = LocalState(tmp_path)
        ctl2 = Controls(state2, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
        ctl2.hotkey_registered = True
        store2 = FullAccessTokenStore(tmp_path, use_os_keychain=False)
        assert store2.get_token("local_http") == parent
        app2 = create_app(
            state2, ctl2, port=48177, hub_local_token="synthetic-admin", full_access_tokens=store2,
            public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
            oauth_access_tokens_path=tmp_path / "oauth.json",
        )
        try:
            with TestClient(app2, base_url="http://127.0.0.1:48177", client=("127.0.0.1", 43211)) as http2:
                seq2 = [5000]

                def call2(h, tool="agent_list", **args):
                    seq2[0] += 1
                    return _post_call(http2, h, tool, args, seq2[0], None)

                re_cx1 = _start_http(http2, "codex", FP_CX1, parent)
                re_cx2 = _start_http(http2, "codex", FP_CX2, parent)
                re_cu1 = _start_http(http2, "cursor", FP_CU1, parent)
                assert call2(re_cx1)["self_fingerprint"] == fa_cx1
                assert call2(re_cx2)["self_fingerprint"] == fa_cx2
                assert call2(re_cu1)["self_fingerprint"] == fa_cu1

                # Parent token rotation invalidates all derived tokens and matrix grants.
                store2.rotate("local_http")
                assert http2.post("/mcp", headers=re_cx1, json={
                    "jsonrpc": "2.0", "id": 77, "method": "tools/list",
                }).status_code == 401

                new_parent = store2.get_token("local_http")
                fresh_cx1 = _start_http(http2, "codex", FP_CX1, new_parent)
                listing_fresh = call2(fresh_cx1)
                fresh_fp = listing_fresh["self_fingerprint"]
                assert fresh_fp != fa_cx1
                # Old approved edge must not carry over to the new rotated fingerprint.
                active_edges = [e for e in ctl2.interop.admin_snapshot()["matrix"] if e["level"] != "off"]
                assert all(fresh_fp not in (e["commander_fp"], e["target_fp"]) for e in active_edges)
                r2 = http2.post("/mcp", headers=fresh_cx1, json={
                    "jsonrpc": "2.0", "id": 78, "method": "tools/call",
                    "params": {"name": "agent_send", "arguments": {"to_fp": fa_cx2, "text": "should-fail"}},
                })
                assert "MATRIX_NOT_APPROVED" in r2.text
        finally:
            ctl2.shutdown()
    finally:
        if stdio_cc is not None:
            stdio_cc.close()
        _release_test_mutex(held_mutex)


@pytest.mark.skipif(os.name != "nt", reason="Windows secret-file ACL/path checks")
def test_instance_secret_file_cli_fail_closed(tmp_path):
    base_env = dict(os.environ)
    base_env["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "state")
    (tmp_path / "state").mkdir()
    for var in ("OCU_AG_PROFILE", "OCU_AG_CREDENTIAL", "OCU_AGENT_KIND", "OCU_INSTANCE_PROFILE", "OCU_INSTANCE_CREDENTIAL"):
        base_env.pop(var, None)

    cases = []
    # Missing file
    cases.append(["serve", "--stdio", "--no-bridge", "--instance-secret-file", str(tmp_path / "state" / "agent-secrets" / f"claude-code-{FP_CC1}.secret")])
    # Outside agent-secrets
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    cases.append(["serve", "--stdio", "--no-bridge", "--instance-secret-file", str(outside)])
    # Corrupted JSON inside agent-secrets
    bad_dir = tmp_path / "state" / "agent-secrets"
    bad_dir.mkdir(parents=True)
    bad_file = bad_dir / f"claude-code-{FP_CC1}.secret"
    bad_file.write_text("{not-json", encoding="utf-8")
    cases.append(["serve", "--stdio", "--no-bridge", "--instance-secret-file", str(bad_file)])
    # Flag without --stdio
    cases.append(["serve", "--instance-secret-file", str(bad_file)])

    for extra_args in cases:
        proc = subprocess.run(
            [sys.executable, "-m", "open_computeruse", *extra_args],
            env=base_env, capture_output=True, text=True, timeout=20,
        )
        assert proc.returncode != 0, extra_args

@pytest.mark.skipif(os.name != "nt", reason="AG Stdio child + isolated named mutex require Windows")
def test_ag_transport_switch_badges_follow_real_transport(tmp_path, monkeypatch):
    for var in ("OCU_AG_PROFILE", "OCU_AG_CREDENTIAL", "OCU_AGENT_KIND", "OCU_INSTANCE_PROFILE", "OCU_INSTANCE_CREDENTIAL"):
        monkeypatch.delenv(var, raising=False)

    alias_name_a = "反重力 切换甲"
    alias_name_b = "反重力 切换乙"
    ag_meta = tmp_path / "antigravity-profiles"
    ag_meta.mkdir()
    (ag_meta / f"{FP_AG1}.json").write_text(json.dumps({"alias": alias_name_a}), encoding="utf-8")
    (ag_meta / f"{FP_AG2}.json").write_text(json.dumps({"alias": alias_name_b}), encoding="utf-8")

    (tmp_path / "config.toml").write_text(
        'tool_profile = "gemini_v1_full"\ndata_roots = []\n', encoding="utf-8"
    )
    state = LocalState(tmp_path)
    state.initialize()
    ctl = Controls(state, full_access=FullAccess.issue(), coordination_db_path=tmp_path / "coordination.db")
    ctl.hotkey_registered = True

    store = FullAccessTokenStore(tmp_path, use_os_keychain=False)
    parent = store.ensure_tokens()["local_http"]

    bcast = tmp_path / "isolated-esc-broadcast.json"
    held_mutex = _hold_test_mutex(bcast)

    isolated_local = tmp_path / "isolated-localappdata"
    isolated_local.mkdir()
    child_env = dict(os.environ)
    child_env.update({
        "GEMINI_MCP_STATE_DIR": str(tmp_path),
        "OCU_STOP_BROADCAST_FILE": str(bcast),
        "LOCALAPPDATA": str(isolated_local),
    })
    for var in ("OCU_AG_PROFILE", "OCU_AG_CREDENTIAL", "OCU_AGENT_KIND", "OCU_INSTANCE_PROFILE", "OCU_INSTANCE_CREDENTIAL"):
        child_env.pop(var, None)

    app = create_app(
        state, ctl, port=48231, hub_local_token="synthetic-admin", full_access_tokens=store,
        public_url="https://example.invalid/mcp", oauth_clients_path=tmp_path / "clients.json",
        oauth_access_tokens_path=tmp_path / "oauth.json",
    )

    stdio_clients = []
    try:
        with TestClient(app, base_url="http://127.0.0.1:48231", client=("127.0.0.1", 43231)) as http:
            seq = [700]

            def call(h, tool="agent_list", **args):
                seq[0] += 1
                return _post_call(http, h, tool, args, seq[0], None)

            def mark_stale(fp):
                with ctl.interop._tx():
                    ctl.interop._conn.execute(
                        "UPDATE interop_nodes SET status='offline', last_seen=? WHERE fingerprint=?",
                        (time.time() - 7200, fp),
                    )

            def get_snap_nodes():
                snap = ctl.interop.admin_snapshot()
                return {n["fingerprint"]: n for n in snap["nodes"]}

            # Direction 1: AG Stdio first, then switch this profile to AG Local HTTP.
            env_a_stdio = dict(child_env, OCU_AG_PROFILE=FP_AG1, OCU_AG_CREDENTIAL="7" * 64)
            s_a1 = StdioClient([sys.executable, "-m", "open_computeruse", "serve", "--stdio", "--no-bridge"], env_a_stdio)
            stdio_clients.append(s_a1)
            s_a1.initialize()
            ls_a1 = s_a1.call("agent_list", display_name="spoof", client_type="cursor")
            fp_a_stdio = ls_a1["self_fingerprint"]
            s_a1.close()

            nodes = get_snap_nodes()
            assert fp_a_stdio in nodes
            assert nodes[fp_a_stdio]["transport_kind"] == "stdio"
            assert nodes[fp_a_stdio]["client_type"] == "antigravity"
            assert nodes[fp_a_stdio]["display_name"] == alias_name_a
            assert nodes[fp_a_stdio]["auth_scope_summary"] == "antigravity"
            assert nodes[fp_a_stdio]["is_stale"] is False

            mark_stale(fp_a_stdio)
            h_a1 = _start_http(http, "antigravity", FP_AG1, parent)
            lh_a1 = call(h_a1, display_name="spoof", client_type="codex")
            fp_a_http = lh_a1["self_fingerprint"]
            assert fp_a_http != fp_a_stdio

            nodes = get_snap_nodes()
            old_std, new_http = nodes[fp_a_stdio], nodes[fp_a_http]
            assert old_std["transport_kind"] == "stdio" and old_std["is_stale"] is True and old_std["status"] == "offline"
            assert new_http["transport_kind"] == "local_http" and new_http["is_stale"] is False and new_http["status"] != "offline"
            for nd in (old_std, new_http):
                assert nd["client_type"] == "antigravity"
                assert nd["display_name"] == alias_name_a
                assert nd["auth_scope_summary"] == "antigravity"
                assert FP_AG1 not in json.dumps(nd, ensure_ascii=False)

            # Direction 2: reverse order for FP_AG2 — AG Local HTTP first, then switch to AG Stdio.
            h_a2_old = _start_http(http, "antigravity", FP_AG2, parent)
            lh_a2 = call(h_a2_old)
            fp_b_http = lh_a2["self_fingerprint"]
            mark_stale(fp_b_http)

            env_b_stdio = dict(child_env, OCU_AG_PROFILE=FP_AG2, OCU_AG_CREDENTIAL="8" * 64)
            s_b2 = StdioClient([sys.executable, "-m", "open_computeruse", "serve", "--stdio", "--no-bridge"], env_b_stdio)
            stdio_clients.append(s_b2)
            s_b2.initialize()
            ls_b2 = s_b2.call("agent_list", display_name="spoof", client_type="other")
            fp_b_stdio = ls_b2["self_fingerprint"]

            nodes = get_snap_nodes()
            old_http, new_std = nodes[fp_b_http], nodes[fp_b_stdio]
            assert old_http["transport_kind"] == "local_http" and old_http["is_stale"] is True
            assert new_std["transport_kind"] == "stdio" and new_std["is_stale"] is False
            for nd in (old_http, new_std):
                assert nd["client_type"] == "antigravity"
                assert nd["display_name"] == alias_name_b
                assert nd["auth_scope_summary"] == "antigravity"
                assert FP_AG2 not in json.dumps(nd, ensure_ascii=False)

            # Admin status snapshot: derived AG credentials must not trigger shared-Bearer warning.
            r_admin = http.get("/_hub/admin/status", headers={"Authorization": "Bearer synthetic-admin"})
            assert r_admin.status_code == 200, r_admin.text[:200]
            admin_interop = r_admin.json()["interop"]
            assert admin_interop["shared_bearer_single_client"] is False
            admin_nodes = {n["fingerprint"]: n for n in admin_interop["nodes"]}
            assert admin_nodes[fp_a_stdio]["transport_kind"] == "stdio"
            assert admin_nodes[fp_a_http]["transport_kind"] == "local_http"
            assert admin_nodes[fp_b_http]["transport_kind"] == "local_http"
            assert admin_nodes[fp_b_stdio]["transport_kind"] == "stdio"
    finally:
        for client in stdio_clients:
            client.close()
        ctl.shutdown()
        _release_test_mutex(held_mutex)


def test_interop_and_coordination_retry_transient_wal_disk_io_error(tmp_path, monkeypatch):
    import sqlite3
    from open_computeruse import coordination, interop

    real_connect = sqlite3.connect

    def _make_proxy_connect(fail_wal_count: int):
        state = {"wal_calls": 0, "closed": 0, "pragmas_per_conn": []}

        class _ConnProxy:
            def __init__(self, inner):
                self._inner = inner
                self._pragmas: list[str] = []
                state["pragmas_per_conn"].append(self._pragmas)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            @property
            def row_factory(self):
                return self._inner.row_factory

            @row_factory.setter
            def row_factory(self, val):
                self._inner.row_factory = val

            def execute(self, sql, *args, **kwargs):
                upper = sql.strip().upper()
                if upper.startswith("PRAGMA "):
                    self._pragmas.append(upper)
                if upper == "PRAGMA JOURNAL_MODE=WAL":
                    state["wal_calls"] += 1
                    if state["wal_calls"] <= fail_wal_count:
                        raise sqlite3.OperationalError("disk I/O error")
                return self._inner.execute(sql, *args, **kwargs)

            def close(self):
                state["closed"] += 1
                return self._inner.close()

        def _connect(*args, **kwargs):
            return _ConnProxy(real_connect(*args, **kwargs))

        return _connect, state

    sleeps: list[float] = []
    monkeypatch.setattr(interop.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(coordination.time, "sleep", lambda s: sleeps.append(s))

    # 1. AgentInteropBus retries 2 transient WAL disk I/O errors and succeeds on attempt 3.
    interop_connect, interop_state = _make_proxy_connect(fail_wal_count=2)
    monkeypatch.setattr(interop.sqlite3, "connect", interop_connect)
    bus = interop.AgentInteropBus(tmp_path / "interop.db")
    bus.db_path.touch()
    try:
        snap = bus.admin_snapshot()
        assert "nodes" in snap
        assert interop_state["wal_calls"] == 3
        assert interop_state["closed"] == 2
        assert len(sleeps) == 2
        for pragmas in interop_state["pragmas_per_conn"]:
            assert pragmas[0] == "PRAGMA BUSY_TIMEOUT=5000"
            assert pragmas[1] == "PRAGMA JOURNAL_MODE=WAL"
        mode = bus._conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        bus.close()

    # 2. CoordinationHub retries 2 transient WAL disk I/O errors and succeeds on attempt 3.
    sleeps.clear()
    coord_connect, coord_state = _make_proxy_connect(fail_wal_count=2)
    monkeypatch.setattr(coordination.sqlite3, "connect", coord_connect)
    hub = coordination.CoordinationHub(tmp_path / "coordination.db")
    try:
        locks = hub.lock_status()
        assert "locks" in locks
        assert coord_state["wal_calls"] == 3
        assert coord_state["closed"] == 2
        assert len(sleeps) == 2
        for pragmas in coord_state["pragmas_per_conn"]:
            assert pragmas[0] == "PRAGMA BUSY_TIMEOUT=5000"
            assert pragmas[1] == "PRAGMA JOURNAL_MODE=WAL"
        mode = hub._conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        hub.close()


def test_interop_init_failure_does_not_leave_poisoned_conn(tmp_path, monkeypatch):
    import sqlite3
    from open_computeruse import interop

    real_connect = sqlite3.connect
    state = {"inject": True, "closed": 0}

    class _ConnProxy:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        @property
        def row_factory(self):
            return self._inner.row_factory

        @row_factory.setter
        def row_factory(self, val):
            self._inner.row_factory = val

        def execute(self, sql, *args, **kwargs):
            if state["inject"] and sql.strip().upper() == "PRAGMA JOURNAL_MODE=WAL":
                raise sqlite3.OperationalError("simulated non-transient failure")
            return self._inner.execute(sql, *args, **kwargs)

        def close(self):
            state["closed"] += 1
            return self._inner.close()

    monkeypatch.setattr(interop.sqlite3, "connect", lambda *a, **kw: _ConnProxy(real_connect(*a, **kw)))
    bus = interop.AgentInteropBus(tmp_path / "interop_fail.db")
    bus.db_path.touch()
    try:
        with pytest.raises(sqlite3.OperationalError, match="simulated non-transient failure"):
            bus.admin_snapshot()
        assert state["closed"] == 1
        assert bus._conn is None

        state["inject"] = False
        snap = bus.admin_snapshot()
        assert "nodes" in snap
        assert bus._conn is not None
    finally:
        bus.close()
