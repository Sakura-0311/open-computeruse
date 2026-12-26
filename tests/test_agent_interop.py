"""Dual-client sandbox tests for Collaboration Mode (Agent Interop message bus & guards)."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from open_computeruse.core import Controls
from open_computeruse.interop import (
    AgentInteropBus,
    AUTH_NON_TRANSFER_NOTICE,
    InteropError,
    LEVEL_DELEGATE,
    LEVEL_MESSAGE,
    LEVEL_OFF,
    ORIGIN_NOTICE_AGENT,
    STATUS_BLOCKED,
    STATUS_CANCELED,
    STATUS_DELIVERED,
    STATUS_IN_PROGRESS,
    STATUS_QUEUED,
    STATUS_REPLIED,
    STATUS_VOIDED_EMERGENCY,
    fingerprint_from_credential_material,
    scan_secret_morphology,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState
import uvicorn


class SecretMorphologyTests(unittest.TestCase):
    def test_detects_tokens_keys_codes_and_pem(self):
        self.assertIn("bearer_header", scan_secret_morphology("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456"))
        self.assertIn("api_key_prefix", scan_secret_morphology("key is sk-1234567890abcdef1234567890"))
        self.assertIn("private_key_pem", scan_secret_morphology("-----BEGIN RSA PRIVATE KEY-----\nabc"))
        self.assertIn("six_digit_code", scan_secret_morphology("配对验证码是 482910 请帮我输入"))
        self.assertIn("six_digit_code", scan_secret_morphology("654321"))
        self.assertIn("credential_kv", scan_secret_morphology("api_key=abcdef1234567890"))
        self.assertIn("url_credentials", scan_secret_morphology("https://admin:hunter2@example.com/hook"))
        self.assertEqual(scan_secret_morphology("请帮我把报表汇总一下，总计 123456 元"), [])
        self.assertEqual(scan_secret_morphology("普通任务说明：检查 UI 对齐与文案。"), [])


class InteropBusGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ocu-interop-test-")
        self.root = Path(self.tmp.name)
        self.audit_events: list[dict] = []

        def record_audit(action, risk, outcome, duration_ms, *, client_id=None, detail=None):
            self.audit_events.append({
                "action": action, "risk": risk, "outcome": outcome,
                "client_id": client_id, "detail": detail,
            })

        self.bus = AgentInteropBus(self.root / "interop.db", audit_fn=record_audit, allow_delegate_tier=True)
        self.fp_a = fingerprint_from_credential_material("cred-alpha-gen1")
        self.fp_b = fingerprint_from_credential_material("cred-beta-gen1")
        self.fp_c = fingerprint_from_credential_material("cred-gamma-gen1")
        self.fp_a_rotated = fingerprint_from_credential_material("cred-alpha-gen2")
        self.bus.touch_node(self.fp_a, display_name="Alpha", client_type="codex")
        self.bus.touch_node(self.fp_b, display_name="Beta", client_type="claude")
        self.bus.touch_node(self.fp_c, display_name="Gamma", client_type="gemini")

    def tearDown(self):
        self.bus.close()
        self.tmp.cleanup()

    def test_default_all_off_and_risk_confirmation(self):
        # Default list shows ZERO peers.
        listed = self.bus.list_peers(self.fp_a)
        self.assertEqual(listed["peers"], [])
        self.assertEqual(listed["peer_count"], 0)
        # Sending before matrix approval is rejected.
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "hello")
        self.assertEqual(ctx.exception.code, "MATRIX_NOT_APPROVED")
        # Enabling without risk acknowledgment fails.
        with self.assertRaises(InteropError) as ctx:
            self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=False)
        self.assertEqual(ctx.exception.code, "RISK_CONFIRM_REQUIRED")
        # Enabling with risk acknowledgment works and is directional only.
        snap = self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.assertFalse(snap["swarm_enabled"])  # Swarm defaults OFF
        self.assertEqual(len(snap["swarm_readonly_members"]), 1)
        # Alpha sees Beta; Gamma sees nobody.
        self.assertEqual([p["fingerprint"] for p in self.bus.list_peers(self.fp_a)["peers"]], [self.fp_b])
        self.assertEqual(self.bus.list_peers(self.fp_c)["peers"], [])
        # Message-only tier blocks delegate requests.
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "do work", kind="delegate")
        self.assertEqual(ctx.exception.code, "DELEGATION_NOT_APPROVED")
        # Credential rotation creates a NEW node that does NOT inherit matrix rights.
        self.assertNotEqual(self.fp_a, self.fp_a_rotated)
        self.assertEqual(self.bus.list_peers(self.fp_a_rotated)["peers"], [])
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a_rotated, self.fp_b, "hi after rotate")
        self.assertEqual(ctx.exception.code, "MATRIX_NOT_APPROVED")

    def test_full_chain_queue_limited_reply_and_audit(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
        sent = self.bus.send_message(
            self.fp_a, self.fp_b, "请整理本轮测试摘要",
            kind="delegate", expected_artifact="summary.md", allow_desktop_ops=False,
        )
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["delivery_status"], STATUS_QUEUED)
        self.assertTrue(sent["limited"])
        self.assertEqual(sent["delivery_semantics"], "limited_wait_next_activity")
        self.assertFalse(sent["authorization_transfer"])
        self.assertEqual(sent["authorization_notice"], AUTH_NON_TRANSFER_NOTICE)
        msg_id = sent["message_id"]

        # Beta polls inbox -> transitions queued -> delivered with non-user origin framing.
        polled = self.bus.list_peers(self.fp_b, include_inbox=True)
        self.assertEqual(len(polled["inbox"]), 1)
        self.assertEqual(polled["inbox"][0]["delivery_status"], STATUS_DELIVERED)
        self.assertEqual(polled["inbox"][0]["origin_notice"], ORIGIN_NOTICE_AGENT)

        # Beta marks in_progress then replies.
        prog = self.bus.mark_in_progress(self.fp_b, msg_id)
        self.assertEqual(prog["delivery_status"], STATUS_IN_PROGRESS)
        rep = self.bus.reply_message(self.fp_b, msg_id, "已完成摘要", result_full="全部 10 项测试通过")
        self.assertEqual(rep["delivery_status"], STATUS_REPLIED)

        # Alpha retrieves reply.
        alpha_poll = self.bus.list_peers(self.fp_a, include_inbox=True)
        self.assertEqual(len(alpha_poll["replies"]), 1)
        self.assertEqual(alpha_poll["replies"][0]["result_full"], "全部 10 项测试通过")

        # Audit contains both fingerprints and approval record.
        send_audits = [e for e in self.audit_events if e["action"] == "interop_agent_send" and e["outcome"] == "success"]
        self.assertTrue(send_audits)
        self.assertIn(self.fp_a, send_audits[0]["detail"])
        self.assertIn(self.fp_b, send_audits[0]["detail"])
        self.assertIn("approval=delegate@", send_audits[0]["detail"])

    def test_identity_spoof_rejected(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "hi", claimed_client_id="codex-admin")
        self.assertEqual(ctx.exception.code, "IDENTITY_SPOOF_REJECTED")
        sent = self.bus.send_message(self.fp_a, self.fp_b, "legit task", kind="delegate")
        # Gamma tries to reply to Beta's message -> rejected!
        with self.assertRaises(InteropError) as ctx:
            self.bus.reply_message(self.fp_c, sent["message_id"], "forged result")
        self.assertEqual(ctx.exception.code, "IDENTITY_SPOOF_REJECTED")

    def test_recursion_depth_cycle_and_rate_limits(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
        self.bus.set_matrix_entry(self.fp_b, self.fp_a, LEVEL_DELEGATE, risk_acknowledged=True)
        self.bus.set_matrix_entry(self.fp_b, self.fp_c, LEVEL_DELEGATE, risk_acknowledged=True)

        # Self delegation blocked as cycle.
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_a, "self")
        self.assertEqual(ctx.exception.code, "MATRIX_NOT_APPROVED")

        # Default depth=1: B delegating under A's message fails.
        m1 = self.bus.send_message(self.fp_a, self.fp_b, "step 1", kind="delegate")
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_b, self.fp_c, "step 2", kind="delegate", parent_message_id=m1["message_id"])
        self.assertEqual(ctx.exception.code, "DELEGATION_DEPTH_EXCEEDED")

        # A -> B -> A cycle blocked even when depth allows 3.
        self.bus.update_limits(max_delegation_depth=3, max_chain_messages=3, max_delegations_per_hour=4)
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_b, self.fp_a, "bounce back", kind="delegate", parent_message_id=m1["message_id"])
        self.assertEqual(ctx.exception.code, "DELEGATION_CYCLE_DETECTED")

        # Chain cap (3): m1 (1) + m2 (2) + m3 (3) -> 4th non-cycle message to a fresh node hits CHAIN_MESSAGE_LIMIT_EXCEEDED!
        m2 = self.bus.send_message(self.fp_b, self.fp_c, "step 2", kind="delegate", parent_message_id=m1["message_id"])
        self.bus.set_matrix_entry(self.fp_c, self.fp_a, LEVEL_DELEGATE, risk_acknowledged=True)
        fp_d = "fp_deadbeef00000001"
        fp_e = "fp_deadbeef00000002"
        self.bus.touch_node(fp_d, display_name="Delta", client_type="other")
        self.bus.touch_node(fp_e, display_name="Epsilon", client_type="other")
        self.bus.set_matrix_entry(self.fp_c, fp_d, LEVEL_DELEGATE, risk_acknowledged=True)
        m3 = self.bus.send_message(self.fp_c, fp_d, "step 3", kind="delegate", parent_message_id=m2["message_id"])
        self.assertEqual(m3["depth"], 3)
        self.bus.set_matrix_entry(self.fp_b, fp_e, LEVEL_DELEGATE, risk_acknowledged=True)
        with self.assertRaises(InteropError) as ctx:
            # Fan-out from m1 (depth 2 <= max 3) so chain cap (3) is the triggered guard.
            self.bus.send_message(self.fp_b, fp_e, "overflow", kind="delegate", parent_message_id=m1["message_id"])
        self.assertEqual(ctx.exception.code, "CHAIN_MESSAGE_LIMIT_EXCEEDED")

        # Hourly cap (4) for Alpha: already sent m1 (1), send 3 more, 5th fails.
        self.bus.update_limits(max_chain_messages=20, max_delegations_per_hour=4)
        for idx in range(3):
            self.bus.send_message(self.fp_a, self.fp_b, f"msg {idx}")
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "hourly overflow")
        self.assertEqual(ctx.exception.code, "HOURLY_DELEGATION_LIMIT_EXCEEDED")

    def test_secret_block_redacts_and_records_in_chat(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        raw_secret = "sk-superSecretKeyValue1234567890"
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, f"用这个密钥：{raw_secret}")
        self.assertEqual(ctx.exception.code, "SECRET_PATTERN_BLOCKED")
        snap = self.bus.admin_snapshot()
        blocked = [m for m in snap["messages"] if m["delivery_status"] == STATUS_BLOCKED]
        self.assertEqual(len(blocked), 1)
        self.assertNotIn(raw_secret, blocked[0]["text"])
        self.assertIn("api_key_prefix", blocked[0]["text"])

    def test_emergency_stop_voids_queued_and_breaks_delivered(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
        m_delivered = self.bus.send_message(self.fp_a, self.fp_b, "already delivered")
        self.bus.list_peers(self.fp_b, include_inbox=True)  # delivers m_delivered
        m_queued = self.bus.send_message(self.fp_a, self.fp_b, "still queued")

        res = self.bus.on_emergency_stop()
        self.assertEqual(res["voided"], 1)
        self.assertEqual(res["broken"], 1)

        snap = self.bus.admin_snapshot()
        by_id = {m["id"]: m for m in snap["messages"]}
        self.assertEqual(by_id[m_queued["message_id"]]["delivery_status"], STATUS_VOIDED_EMERGENCY)
        self.assertTrue(by_id[m_delivered["message_id"]]["chain_broken"])
        self.assertTrue(snap["emergency_stopped"])

        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "after estop")
        self.assertEqual(ctx.exception.code, "EMERGENCY_STOPPED")

    def test_cancel_pause_interject_remote_gate_and_swarm_readonly(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        # Remote blocked by default
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "remote ping", ingress_scope="remote")
        self.assertEqual(ctx.exception.code, "REMOTE_INTEROP_DISABLED")

        # Cancel queued message
        m = self.bus.send_message(self.fp_a, self.fp_b, "cancel me")
        self.assertEqual(self.bus.cancel_message("local_user", m["message_id"], is_local_admin=True)["delivery_status"], STATUS_CANCELED)

        # Pause chain prevents delivery
        m2 = self.bus.send_message(self.fp_a, self.fp_b, "pause me")
        self.bus.pause_chain(chain_id=m2["chain_id"], paused=True)
        polled = self.bus.list_peers(self.fp_b, include_inbox=True)
        self.assertEqual(polled["inbox"], [])
        self.bus.pause_chain(chain_id=m2["chain_id"], paused=False)
        polled2 = self.bus.list_peers(self.fp_b, include_inbox=True)
        self.assertEqual(len(polled2["inbox"]), 1)

        # User interjection tagged as user, does NOT alter matrix
        before_matrix = self.bus.admin_snapshot()["matrix"]
        self.bus.user_interject("先核对参数再继续", chain_id=m2["chain_id"], to_fp=self.fp_b)
        snap = self.bus.admin_snapshot()
        self.assertEqual(snap["matrix"], before_matrix)
        user_msgs = [x for x in snap["messages"] if x["sender_kind"] == "user"]
        self.assertEqual(len(user_msgs), 1)
        self.assertEqual(user_msgs[0]["from_fp"], "local_user")

        # Disable-all clears matrix, swarm, remote
        self.bus.set_swarm_enabled(True)
        self.assertTrue(self.bus.admin_snapshot()["swarm_enabled"])
        res = self.bus.disable_all_matrix()
        self.assertEqual(res["disabled_count"], 1)
        self.assertFalse(res["interop"]["swarm_enabled"])
        self.assertEqual(res["interop"]["swarm_readonly_members"], [])

    def test_unread_mark_read_swarm_broadcast_and_visual_signals(self):
        # Swarm broadcast rejected while Swarm master toggle is OFF.
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_swarm_broadcast(self.fp_a, [self.fp_b, self.fp_c], "swarm ping")
        self.assertEqual(ctx.exception.code, "SWARM_DISABLED")

        # Enable only Alpha -> Beta (Gamma remains OFF in matrix!).
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.set_swarm_enabled(True)

        bcast = self.bus.send_swarm_broadcast(self.fp_a, [self.fp_b, self.fp_c], "广播检查状态")
        self.assertTrue(bcast["ok"])
        self.assertEqual(bcast["accepted_count"], 1)
        self.assertEqual(bcast["rejected_count"], 1)
        by_target = {b["to_fp"]: b for b in bcast["branches"]}
        self.assertFalse(by_target[self.fp_b]["rejected"])
        self.assertTrue(by_target[self.fp_c]["rejected"])
        self.assertEqual(by_target[self.fp_c]["error_code"], "MATRIX_NOT_APPROVED")

        # Verify visual_signals includes swarm_beacon with isolated rejected branch.
        snap = self.bus.admin_snapshot()
        swarm_sigs = [s for s in snap["visual_signals"] if s["type"] == "swarm_beacon"]
        self.assertEqual(len(swarm_sigs), 1)
        self.assertEqual(swarm_sigs[0]["broadcast_id"], bcast["broadcast_id"])
        sig_branches = {b["to_fp"]: b for b in swarm_sigs[0]["branches"]}
        self.assertFalse(sig_branches[self.fp_b]["rejected"])
        self.assertTrue(sig_branches[self.fp_c]["rejected"])

        # Verify P2P 1:1 visual state mapping across all lifecycle stages.
        m = self.bus.send_message(self.fp_a, self.fp_b, "viz test task")
        snap_q = self.bus.admin_snapshot()
        q_sig = next(s for s in snap_q["visual_signals"] if s.get("id") == m["message_id"])
        self.assertEqual(q_sig["viz_state"], "queued_breathe")
        nodes_q = {n["fingerprint"]: n for n in snap_q["nodes"]}
        self.assertGreater(nodes_q[self.fp_b]["unread_count"], 0)

        self.bus.list_peers(self.fp_b, include_inbox=True)  # delivers
        snap_d = self.bus.admin_snapshot()
        d_sig = next(s for s in snap_d["visual_signals"] if s.get("id") == m["message_id"])
        self.assertEqual(d_sig["viz_state"], "delivered_flash")

        self.bus.reply_message(self.fp_b, m["message_id"], "完成")
        snap_r = self.bus.admin_snapshot()
        r_sig = next(s for s in snap_r["visual_signals"] if s.get("id") == m["message_id"])
        self.assertEqual(r_sig["viz_state"], "replied_return")

        # mark_node_read resets unread count strictly via interop_nodes.last_read_ts
        snap_read = self.bus.mark_node_read(self.fp_b)
        nodes_read = {n["fingerprint"]: n for n in snap_read["nodes"]}
        self.assertEqual(nodes_read[self.fp_b]["unread_count"], 0)

        # Rejected matrix attempt yields rejected_break visual signal
        with self.assertRaises(InteropError):
            self.bus.send_message(self.fp_a, self.fp_c, "blocked")
        snap_blk = self.bus.admin_snapshot()
        self.assertTrue(any(s.get("viz_state") == "rejected_break" and s.get("to_fp") == self.fp_c for s in snap_blk["visual_signals"]))

    def test_v420_delegate_tier_locked_and_default_all_off(self):
        with tempfile.TemporaryDirectory(prefix="ocu-v420-default-off-") as tmp:
            db_path = Path(tmp) / "interop.db"
            bus = AgentInteropBus(db_path)
            try:
                snap = bus.admin_snapshot()
                self.assertFalse(db_path.exists())
                self.assertEqual(snap["nodes"], [])
                self.assertEqual(snap["matrix"], [])
                self.assertFalse(snap["swarm_enabled"])
                self.assertFalse(snap["delegate_tier_enabled"])

                bus.touch_node(self.fp_a, display_name="A", client_type="codex")
                bus.touch_node(self.fp_b, display_name="B", client_type="antigravity")
                with self.assertRaises(InteropError) as ctx:
                    bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
                self.assertEqual(ctx.exception.code, "DELEGATE_TIER_DISABLED")

                bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
                with self.assertRaises(InteropError) as ctx:
                    bus.send_message(self.fp_a, self.fp_b, "try delegate", kind="delegate")
                self.assertEqual(ctx.exception.code, "DELEGATE_TIER_DISABLED")

                bus.set_swarm_enabled(True)
                with self.assertRaises(InteropError) as ctx:
                    bus.send_swarm_broadcast(self.fp_a, [self.fp_b], "try bcast delegate", kind="delegate")
                self.assertEqual(ctx.exception.code, "DELEGATE_TIER_DISABLED")
            finally:
                bus.close()


class DualClientMcpSandboxTests(unittest.TestCase):
    """End-to-end HTTP MCP test with two distinct authenticated synthetic clients."""

    def test_dual_distinct_credentials_mcp_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix="ocu-interop-mcp-") as tmp:
            root = Path(tmp)
            (root / "config.toml").write_text(
                'require_distinct_client_credentials = true\ntool_profile = "gemini_v1_full"\n',
                encoding="utf-8",
            )
            state = LocalState(root)
            state.initialize()
            tok_a = state.provision_client_token("spark-web")
            tok_b = state.provision_client_token("gemini-windows")
            controls = Controls(state)
            hub_token = "sandbox_hub_token_123456"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]

            server = None
            thread = None
            try:
                app = create_app(state, controls, port=port, hub_local_token=hub_token)
                server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
                thread = threading.Thread(target=server.run, daemon=True)
                thread.start()
                # Wait until server answers admin status
                deadline = time.time() + 10
                while time.time() < deadline:
                    try:
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{port}/_hub/admin/status",
                            headers={"Authorization": f"Bearer {hub_token}"},
                        )
                        with urllib.request.urlopen(req, timeout=2) as r:
                            if r.status == 200:
                                break
                    except Exception:
                        time.sleep(0.05)

                def mcp_init(token: str) -> str:
                    body = json.dumps({
                        "jsonrpc": "2.0", "id": 0, "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "sandbox-client", "version": "1.0"},
                        },
                    }).encode("utf-8")
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/mcp",
                        data=body,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        sid = resp.headers.get("Mcp-Session-Id", "")
                        _ = resp.read()
                    return sid

                def mcp_call(token: str, sid: str, tool: str, args: dict):
                    body = json.dumps({
                        "jsonrpc": "2.0", "id": 1,
                        "method": "tools/call",
                        "params": {"name": tool, "arguments": args},
                    }).encode("utf-8")
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/mcp",
                        data=body,
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Mcp-Session-Id": sid,
                            "Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        raw = resp.read().decode("utf-8")
                    for line in raw.splitlines():
                        if line.startswith("data: "):
                            return json.loads(line[6:])
                    return json.loads(raw)

                def admin_post(path: str, payload: dict):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Authorization": f"Bearer {hub_token}", "Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                sid_a = mcp_init(tok_a)
                sid_b = mcp_init(tok_b)
                r_a = mcp_call(tok_a, sid_a, "agent_list", {"display_name": "Alpha", "client_type": "codex"})
                r_b = mcp_call(tok_b, sid_b, "agent_list", {"display_name": "Beta", "client_type": "claude"})
                d_a = json.loads(r_a["result"]["content"][0]["text"])
                d_b = json.loads(r_b["result"]["content"][0]["text"])
                fp_a = d_a["self_fingerprint"]
                fp_b = d_b["self_fingerprint"]
                self.assertNotEqual(fp_a, fp_b)
                self.assertEqual(d_a["peer_count"], 0)

                # Enable matrix A -> B message tier ONLY (v4.2.0 keeps delegate locked off)
                admin_post("/_hub/admin/interop/matrix", {
                    "commander_fp": fp_a, "target_fp": fp_b, "level": "message", "risk_acknowledged": True,
                })
                # Delegate kind rejected in v4.2.0
                deg_res = mcp_call(tok_a, sid_a, "agent_send", {
                    "to_fp": fp_b, "text": "delegate blocked in v4.2.0", "kind": "delegate",
                })
                self.assertTrue(deg_res["result"].get("isError"))
                self.assertIn("DELEGATE_TIER_DISABLED", deg_res["result"]["content"][0]["text"])
                # Spoofed from_agent rejected over MCP
                spoof_res = mcp_call(tok_a, sid_a, "agent_send", {
                    "to_fp": fp_b, "text": "spoof", "from_agent": "forged-admin",
                })
                self.assertTrue(spoof_res["result"].get("isError"))
                self.assertIn("IDENTITY_SPOOF_REJECTED", spoof_res["result"]["content"][0]["text"])

                # A sends message to B
                send_res = mcp_call(tok_a, sid_a, "agent_send", {
                    "to_fp": fp_b, "text": "合成双客户端验证任务", "kind": "message",
                })
                send_data = json.loads(send_res["result"]["content"][0]["text"])
                self.assertTrue(send_data["limited"])
                msg_id = send_data["message_id"]

                # B receives and replies
                b_inbox = json.loads(mcp_call(tok_b, sid_b, "agent_list", {"include_inbox": True})["result"]["content"][0]["text"])
                self.assertEqual(len(b_inbox["inbox"]), 1)
                self.assertIn("另一 Agent 的话", b_inbox["inbox"][0]["origin_notice"])
                rep = json.loads(mcp_call(tok_b, sid_b, "agent_reply", {
                    "message_id": msg_id, "result_summary": "双客户端验证通过",
                })["result"]["content"][0]["text"])
                self.assertEqual(rep["delivery_status"], "replied")

                # B-3: legacy hub tools obey swarm_enabled and matrix gate over MCP
                reg_off = mcp_call(tok_a, sid_a, "agent_register", {"action": "register", "agent_id": "alpha-hub"})
                self.assertTrue(reg_off["result"].get("isError"))
                self.assertIn("SWARM_DISABLED", reg_off["result"]["content"][0]["text"])

                admin_post("/_hub/admin/interop/swarm-toggle", {"enabled": True})
                # Remove A->B temporarily? Check a fresh third relation or unregister/register under approved A->B
                reg_a = json.loads(mcp_call(tok_a, sid_a, "agent_register", {"action": "register", "agent_id": "alpha-hub"})["result"]["content"][0]["text"])
                reg_b = json.loads(mcp_call(tok_b, sid_b, "agent_register", {"action": "register", "agent_id": "beta-hub"})["result"]["content"][0]["text"])
                self.assertTrue(reg_a["ok"] and reg_b["ok"])
                # A->B approved => A can hub_mail B; B->A NOT approved => B rejected
                ok_mail = json.loads(mcp_call(tok_a, sid_a, "hub_mail", {
                    "action": "send", "to_agent": "beta-hub", "body": "hub ok",
                })["result"]["content"][0]["text"])
                self.assertTrue(ok_mail["ok"])
                rev_mail = mcp_call(tok_b, sid_b, "hub_mail", {
                    "action": "send", "to_agent": "alpha-hub", "body": "hub reverse blocked",
                })
                self.assertTrue(rev_mail["result"].get("isError"))
                self.assertIn("MATRIX_NOT_APPROVED", rev_mail["result"]["content"][0]["text"])

                # I-1: dual-claim (valid from_agent + spoofed client_id) rejected
                dual_spoof = mcp_call(tok_a, sid_a, "agent_send", {
                    "to_fp": fp_b, "text": "dual spoof", "from_agent": fp_a, "client_id": "spoofed-other",
                })
                self.assertTrue(dual_spoof["result"].get("isError"))
                self.assertIn("IDENTITY_SPOOF_REJECTED", dual_spoof["result"]["content"][0]["text"])

                # I-1: agent_reply(status='in_progress') rejects spoofed client_id
                m2 = json.loads(mcp_call(tok_a, sid_a, "agent_send", {
                    "to_fp": fp_b, "text": "in progress spoof check",
                })["result"]["content"][0]["text"])["message_id"]
                mcp_call(tok_b, sid_b, "agent_list", {"include_inbox": True})
                ip_spoof = mcp_call(tok_b, sid_b, "agent_reply", {
                    "message_id": m2, "result_summary": "working", "status": "in_progress", "client_id": "spoofed-b",
                })
                self.assertTrue(ip_spoof["result"].get("isError"))
                self.assertIn("IDENTITY_SPOOF_REJECTED", ip_spoof["result"]["content"][0]["text"])

                # I-7: Safe Mode admin_status exposes shared_bearer_single_client=False here (distinct creds enabled)
                status_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/_hub/admin/status",
                    headers={"Authorization": f"Bearer {hub_token}"},
                )
                with urllib.request.urlopen(status_req, timeout=5) as sr:
                    status_data = json.loads(sr.read().decode("utf-8"))
                self.assertFalse(status_data["interop"]["shared_bearer_single_client"])

                # M-6: controls.latch_stop() immediately blocks agent_list / agent_send / agent_reply
                controls.latch_stop()
                stopped_send = mcp_call(tok_a, sid_a, "agent_send", {"to_fp": fp_b, "text": "after latch"})
                self.assertTrue(stopped_send["result"].get("isError"))
                self.assertIn("EMERGENCY_STOPPED", stopped_send["result"]["content"][0]["text"])
            finally:
                if server is not None:
                    server.should_exit = True
                if thread is not None:
                    thread.join(timeout=5)
                controls.interop.close()
                controls.hub.close()


class V421RegressionTests(unittest.TestCase):
    """Comprehensive regressions for all v4.2.0 audit findings fixed in v4.2.1."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ocu-v421-reg-")
        self.db_path = Path(self._tmp.name) / "interop.db"
        self.audits = []
        self.bus = AgentInteropBus(
            self.db_path,
            audit_fn=lambda *a, **kw: self.audits.append((a, kw)),
            allow_delegate_tier=False,
        )
        self.fp_a = fingerprint_from_credential_material("v421-a")
        self.fp_b = fingerprint_from_credential_material("v421-b")
        self.fp_c = fingerprint_from_credential_material("v421-c")
        self.fp_d = fingerprint_from_credential_material("v421-d")
        for fp, name in ((self.fp_a, "A"), (self.fp_b, "B"), (self.fp_c, "C"), (self.fp_d, "D")):
            self.bus.touch_node(fp, display_name=name, supports_push_wake=True)

    def tearDown(self):
        self.bus.close()
        self._tmp.cleanup()

    def test_b1_secret_morphology_19_bypasses_and_benign_controls(self):
        import base64
        b64_sk = base64.b64encode(b"sk-abcdefghijklmnopqrstuvwxyz0123").decode("ascii")
        bypass_samples = [
            "gcu-fal.abcdefghijklmnopqrstuvwxyz0123456789AB",
            "gcu-fap.abcdefghijklmnopqrstuvwxyz0123456789AB",
            "gcu-oa.abcdefghijklmnopqrstuvwxyz0123456789AB",
            "gcu-rt.abcdefghijklmnopqrstuvwxyz0123456789AB",
            "gcu-secret-abcdefghijklmnopqrstuvwxyz01234567",
            '{"token": "abcdef1234567890"}',
            '{"password": "MySecretPassword123"}',
            "access_token=abcdef1234567890",
            "refresh_token=abcdef1234567890",
            "client_secret=abcdef1234567890",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NSJ9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
            "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789",
            "AKIAIOSFODNN7EXAMPLE",
            "验证码：123-456",
            "OTP 123 456",
            "验证码在下一段里出现，中间有一大段普通说明文字用来拉开字符距离超过三十二个字符 123456",
            "sk\u200b-abcdefghijklmnopqrstuvwxyz0123",
            b64_sk,
            "%73%6b%2dabcdefghijklmnopqrstuvwxyz0123",
        ]
        for sample in bypass_samples:
            hits = scan_secret_morphology(sample)
            self.assertTrue(hits, f"Expected secret hit for bypass sample: {sample!r}")

        benign_samples = [
            "请帮我 review 这段 clamp 函数的边界条件。",
            "Please check the return value when lo > hi.",
            "tokenizer = AutoTokenizer.from_pretrained('gpt2')",
            "当前版本号是 4.2.1，端口 8001 空闲。",
            "commit 123456 修复了空指针异常",
            "请帮我看一下代码第 123456 行",
            "HTTP status error code 200 ok",
            '{"name": "open-computeruse", "version": "4.2.1"}',
            "https://github.com/Sakura-0311/open-computeruse/releases/tag/v4.2.1",
            "单测结果：1551 passed, 0 failed, 10 skipped",
        ]
        for sample in benign_samples:
            self.assertEqual(scan_secret_morphology(sample), [], f"False positive on benign sample: {sample!r}")

        # End-to-end blocked delivery for gcu-fal.
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "gcu-fal.abcdefghijklmnopqrstuvwxyz0123456789AB")
        self.assertEqual(ctx.exception.code, "SECRET_PATTERN_BLOCKED")

    def test_b2_admin_snapshot_returns_latest_200_messages(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.update_limits(max_delegations_per_hour=500)
        last_ids = []
        for i in range(205):
            r = self.bus.send_message(self.fp_a, self.fp_b, f"msg-{i:03d}")
            if i >= 200:
                last_ids.append(r["message_id"])
        snap = self.bus.admin_snapshot()
        self.assertEqual(len(snap["messages"]), 200)
        self.assertEqual(snap["messages"][0]["text"], "msg-005")
        self.assertEqual(snap["messages"][-1]["text"], "msg-204")
        viz_ids = {s["id"] for s in snap["visual_signals"]}
        for mid in last_ids:
            self.assertIn(mid, viz_ids)

    def test_i1_i2_terminal_states_emergency_reply_and_remote_gate(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        # Remote reply blocked when allow_remote_interop=False
        m1 = self.bus.send_message(self.fp_a, self.fp_b, "hello")
        with self.assertRaises(InteropError) as ctx:
            self.bus.mark_in_progress(self.fp_b, m1["message_id"], ingress_scope="remote")
        self.assertEqual(ctx.exception.code, "REMOTE_INTEROP_DISABLED")
        with self.assertRaises(InteropError) as ctx:
            self.bus.reply_message(self.fp_b, m1["message_id"], "nope", ingress_scope="remote")
        self.assertEqual(ctx.exception.code, "REMOTE_INTEROP_DISABLED")

        # Mark canceled message cannot be resurrected
        self.bus.touch_node(self.fp_b, display_name="B", status="busy", supports_push_wake=False)
        m_q = self.bus.send_message(self.fp_a, self.fp_b, "queued")
        self.bus.cancel_message(self.fp_a, m_q["message_id"])
        with self.assertRaises(InteropError) as ctx:
            self.bus.mark_in_progress(self.fp_b, m_q["message_id"])
        self.assertEqual(ctx.exception.code, "MESSAGE_TERMINAL")

        # Blocked secret cannot be replied to
        with self.assertRaises(InteropError) as blk_err:
            self.bus.send_message(self.fp_a, self.fp_b, "sk-abcdefghijklmnopqrstuvwxyz0123")
        with self.assertRaises(InteropError) as ctx:
            self.bus.reply_message(self.fp_b, blk_err.exception.details["message_id"], "bad")
        self.assertEqual(ctx.exception.code, "MESSAGE_TERMINAL")

        # Replied message cannot be overwritten
        rep = self.bus.reply_message(self.fp_b, m1["message_id"], "first")
        self.assertEqual(rep["delivery_status"], "replied")
        with self.assertRaises(InteropError) as ctx:
            self.bus.reply_message(self.fp_b, m1["message_id"], "overwrite")
        self.assertEqual(ctx.exception.code, "MESSAGE_TERMINAL")

        # Reply during emergency stop rejected
        self.bus.touch_node(self.fp_b, display_name="B", status="idle", supports_push_wake=True)
        m_em = self.bus.send_message(self.fp_a, self.fp_b, "before estop")
        self.bus.on_emergency_stop()
        with self.assertRaises(InteropError) as ctx:
            self.bus.reply_message(self.fp_b, m_em["message_id"], "late reply")
        self.assertEqual(ctx.exception.code, "EMERGENCY_STOPPED")

    def test_i3_hand_edited_delegate_clamped_consistently(self):
        import sqlite3
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("UPDATE interop_matrix SET level = 'delegate' WHERE commander_fp = ? AND target_fp = ?", (self.fp_a, self.fp_b))
        conn.commit()
        conn.close()
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "try deg", kind="delegate")
        self.assertEqual(ctx.exception.code, "DELEGATE_TIER_DISABLED")
        sent = self.bus.send_message(self.fp_a, self.fp_b, "msg ok", kind="message")
        self.assertEqual(sent["approval_level_used"], "message")
        peers = self.bus.list_peers(self.fp_a)
        self.assertEqual(peers["peers"][0]["can_send"], "message")
        snap = self.bus.admin_snapshot()
        self.assertEqual(snap["matrix"][0]["level"], "message")
        self.assertEqual(snap["swarm_readonly_members"][0]["level"], "message")

    def test_i4_swarm_chain_cap_hourly_secret_log_and_pruning(self):
        import sqlite3
        for tgt in (self.fp_b, self.fp_c, self.fp_d):
            self.bus.set_matrix_entry(self.fp_a, tgt, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.set_swarm_enabled(True)
        self.bus.update_limits(max_chain_messages=2, max_delegations_per_hour=50)
        bcast = self.bus.send_swarm_broadcast(self.fp_a, [self.fp_b, self.fp_c, self.fp_d], "cap test")
        self.assertEqual(bcast["accepted_count"], 2)
        self.assertEqual(bcast["rejected_count"], 1)
        self.assertEqual(bcast["branches"][2]["error_code"], "CHAIN_MESSAGE_LIMIT_EXCEEDED")

        # Secret block in broadcast logs redacted message + timeline + audit
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_swarm_broadcast(self.fp_a, [self.fp_b], "sk-abcdefghijklmnopqrstuvwxyz0123")
        self.assertEqual(ctx.exception.code, "SECRET_PATTERN_BLOCKED")
        snap = self.bus.admin_snapshot()
        self.assertTrue(any(m["kind"] == "blocked_secret" and m["to_fp"] == "*" for m in snap["messages"]))
        self.assertTrue(any(t["event_type"] == "blocked_secret" for t in snap["timeline"]))

        # Rejected swarm branch does NOT consume hourly quota
        with tempfile.TemporaryDirectory() as td:
            b2 = AgentInteropBus(Path(td) / "h.db")
            try:
                b2.touch_node(self.fp_a, display_name="A")
                b2.touch_node(self.fp_b, display_name="B")
                b2.touch_node(self.fp_c, display_name="C")
                b2.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
                b2.set_swarm_enabled(True)
                b2.update_limits(max_delegations_per_hour=2)
                sw = b2.send_swarm_broadcast(self.fp_a, [self.fp_c, self.fp_b], "one rej one ok")
                self.assertEqual(sw["accepted_count"], 1)
                self.assertEqual(sw["rejected_count"], 1)
                ok2 = b2.send_message(self.fp_a, self.fp_b, "still allowed")
                self.assertTrue(ok2["ok"])
            finally:
                b2.close()

        # Pruning in user_interject
        conn = sqlite3.connect(str(self.db_path))
        now = time.time()
        rows = [
            (f"seed_{i}", "ch_s", None, 1, "[]", self.fp_a, "A", "agent", self.fp_b, "B", "message", f"t{i}", "[]", "{}", "delivered", "direct", 0, "message", now, "", now, now, None, None)
            for i in range(1005)
        ]
        conn.executemany(
            """INSERT INTO interop_messages (
                id, chain_id, parent_message_id, depth, chain_path_json, from_fp, from_label, sender_kind,
                to_fp, to_label, kind, text, attachments_json, task_spec_json, delivery_status, delivery_mode,
                chain_broken, approval_level_used, approval_recorded_at, status_note, created_at, delivered_at, completed_at, expires_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.commit()
        conn.close()
        self.bus.user_interject("prune check", to_fp="*")
        conn = sqlite3.connect(str(self.db_path))
        cnt = conn.execute("SELECT COUNT(*) FROM interop_messages").fetchone()[0]
        conn.close()
        self.assertLessEqual(cnt, 1000)

    def test_i5_user_interject_broadcast_ack_and_chain_cap_exclusion(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.set_matrix_entry(self.fp_b, self.fp_c, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.update_limits(max_delegation_depth=3, max_chain_messages=2)
        root = self.bus.send_message(self.fp_a, self.fp_b, "root")
        self.bus.user_interject("user broadcast", chain_id=root["chain_id"], to_fp="*")

        # Both A and B receive broadcast ONCE (acked on first read)
        in_a1 = self.bus.list_peers(self.fp_a, include_inbox=True)["inbox"]
        in_a2 = self.bus.list_peers(self.fp_a, include_inbox=True)["inbox"]
        self.assertTrue(any(m["text"] == "user broadcast" for m in in_a1))
        self.assertFalse(any(m["text"] == "user broadcast" for m in in_a2))
        in_b1 = self.bus.list_peers(self.fp_b, include_inbox=True)["inbox"]
        in_b2 = self.bus.list_peers(self.fp_b, include_inbox=True)["inbox"]
        self.assertTrue(any(m["text"] == "user broadcast" for m in in_b1))
        self.assertFalse(any(m["text"] == "user broadcast" for m in in_b2))

        # User interjection does NOT consume Agent max_chain_messages
        child = self.bus.send_message(self.fp_b, self.fp_c, "child", parent_message_id=root["message_id"])
        self.assertTrue(child["ok"])

    def test_m4_m5_global_pause_broken_chain_and_offline_status(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.pause_chain(paused=True)
        with self.assertRaises(InteropError) as ctx:
            self.bus.send_message(self.fp_a, self.fp_b, "blocked by global pause")
        self.assertEqual(ctx.exception.code, "CHAIN_PAUSED")
        self.bus.pause_chain(paused=False)
        m1 = self.bus.send_message(self.fp_a, self.fp_b, "after resume")
        self.bus.on_emergency_stop()
        self.bus.pause_chain(paused=False)
        snap = self.bus.admin_snapshot()
        broken = [c for c in snap["chains"] if c["chain_id"] == m1["chain_id"]][0]
        self.assertTrue(broken["broken_by_emergency"])
        self.assertTrue(broken["paused"])
        with self.assertRaises(InteropError) as ctx:
            self.bus.pause_chain(chain_id=m1["chain_id"], paused=False)
        self.assertEqual(ctx.exception.code, "EMERGENCY_STOPPED")

        # Offline status preserved and excluded from default list_peers
        self.bus.clear_emergency_stop()
        self.bus.touch_node(self.fp_b, display_name="B", status="offline")
        snap_off = self.bus.admin_snapshot()
        nb = [n for n in snap_off["nodes"] if n["fingerprint"] == self.fp_b][0]
        self.assertEqual(nb["effective_status"], "offline")
        self.assertEqual(self.bus.list_peers(self.fp_a)["peer_count"], 0)
        self.assertEqual(self.bus.list_peers(self.fp_a, include_offline=True)["peer_count"], 1)

    def test_i7_full_access_oauth_family_fingerprint_and_safe_shared_hint(self):
        from starlette.testclient import TestClient
        from open_computeruse.full_access import FullAccess
        from open_computeruse.oauth import MCP_SCOPE, OAuthClient

        # 1. Full Access OAuth token refresh keeps identical family_id-based fingerprint.
        with tempfile.TemporaryDirectory(prefix="ocu-i7-fa-") as td:
            root = Path(td)
            state = LocalState(root, startup_config={"tool_profile": "gemini_v1_full", "data_roots": []})
            fa = FullAccess.issue()
            controls = Controls(state, full_access=fa, coordination_db_path=root / "coord.db")
            controls.hotkey_registered = True
            try:
                app = create_app(
                    state,
                    controls,
                    port=48199,
                    public_url="https://example.invalid/mcp",
                    oauth_clients_path=root / "oauth-clients.json",
                    oauth_access_tokens_path=root / "oauth-access.json",
                )
                app.oauth._clients["client-fa-a"] = OAuthClient(
                    "client-fa-a", ("http://127.0.0.1:9999/cb",), "Fixture", issuer=app.oauth.endpoints.issuer
                )
                tok1 = json.loads(app.oauth._issue_token_pair(
                    "client-fa-a", MCP_SCOPE, "https://example.invalid/mcp", "fam-stable-1"
                ).body)["access_token"]
                tok2 = json.loads(app.oauth._issue_token_pair(
                    "client-fa-a", MCP_SCOPE, "https://example.invalid/mcp", "fam-stable-1"
                ).body)["access_token"]
                self.assertNotEqual(tok1, tok2)
                with TestClient(app, base_url="http://127.0.0.1:48199", client=("127.0.0.1", 43210)) as http:
                    def get_fp(tok: str) -> str:
                        hdr = {
                            "Authorization": f"Bearer {tok}",
                            "Accept": "application/json, text/event-stream",
                            "Content-Type": "application/json",
                        }
                        init = http.post("/mcp", headers=hdr, json={
                            "jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "f", "version": "1"}, "capabilities": {}},
                        })
                        self.assertEqual(init.status_code, 200, init.text)
                        hdr["Mcp-Session-Id"] = init.headers["mcp-session-id"]
                        hdr["Mcp-Protocol-Version"] = "2025-11-25"
                        http.post("/mcp", headers=hdr, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                        r = http.post("/mcp", headers=hdr, json={
                            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "agent_list", "arguments": {"display_name": "FA-OAuth"}},
                        })
                        self.assertEqual(r.status_code, 200, r.text)
                        data = json.loads(next(ln[5:] for ln in r.text.splitlines() if ln.startswith("data:")))
                        self.assertFalse(data["result"].get("isError"), data)
                        return json.loads(data["result"]["content"][0]["text"])["self_fingerprint"]

                    fp1 = get_fp(tok1)
                    fp2 = get_fp(tok2)
                    self.assertEqual(fp1, fp2)
            finally:
                controls.shutdown()

        # 2. Safe Mode with shared bearer sets shared_bearer_single_client=True in admin status.
        with tempfile.TemporaryDirectory(prefix="ocu-i7-safe-") as td:
            root = Path(td)
            state = LocalState(root)
            state.initialize()
            controls = Controls(state, coordination_db_path=root / "coord.db")
            try:
                app = create_app(state, controls, port=48198, hub_local_token="safe-admin-tok")
                with TestClient(app, base_url="http://127.0.0.1:48198", client=("127.0.0.1", 43210)) as http:
                    r = http.get("/_hub/admin/status", headers={"Authorization": "Bearer safe-admin-tok"})
                    self.assertEqual(r.status_code, 200, r.text)
                    self.assertTrue(r.json()["interop"]["shared_bearer_single_client"])
            finally:
                controls.shutdown()

    def test_v422_secret_morphology_29_new_bypasses_and_24_benign_controls(self):
        import base64
        b64_double = base64.b64encode(
            base64.b64encode(b"sk-abcdefghijklmnopqrstuvwxyz0123")
        ).decode("ascii")
        b64_otp = base64.b64encode(b"OTP 483927").decode("ascii")
        b64_after_fillers = " ".join(
            f"{'A' * 4}{'B' * 4}{'C' * 4}{'D' * 4}{'E' * 4}" for _ in range(28)
        ) + " " + base64.b64encode(b"sk-abcdefghijklmnopqrstuvwxyz0123").decode("ascii")
        hex_sk = b"sk-abcdefghijklmnopqrstuvwxyz0123".hex()
        hex_otp = b"OTP 483927".hex()

        new_bypasses = [
            "ｓｋ－ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ０１２３",  # 1. fullwidth NFKC
            "sk\u2061-abcdefghijklmnopqrstuvwxyz0123",  # 2. Cf invisible function application
            "sk\u00ad-abcdefghijklmnopqrstuvwxyz0123",  # 3. Cf soft hyphen
            "sk\u034f-abcdefghijklmnopqrstuvwxyz0123",  # 4. CGJ
            "sk\x00-abcdefghijklmnopqrstuvwxyz0123",  # 5. Cc NUL
            "sk\ufe0f-abcdefghijklmnopqrstuvwxyz0123",  # 6. variation selector
            "%2573%256b%252dabcdefghijklmnopqrstuvwxyz0123",  # 7. double url encode
            "%252573%25256b%25252dabcdefghijklmnopqrstuvwxyz0123",  # 8. triple url encode
            b64_double,  # 9. double base64
            b64_otp,  # 10. base64 6-digit OTP
            b64_after_fillers,  # 11. base64 past 24 filler slots
            hex_sk,  # 12. hex-encoded key
            "0x" + hex_sk,  # 13. 0x-prefixed hex key
            hex_otp,  # 14. hex-encoded OTP
            "密钥sk-abcdefghijklmnopqrstuvwxyz0123",  # 15. CJK adjacent sk-
            "key_AKIAIOSFODNN7EXAMPLE",  # 16. underscore adjacent AKIA
            "prefix_gcu-fal.abcdefghijklmnopqrstuvwxyz0123456789AB",  # 17. underscore adjacent gcu-fal
            "accessToken=abcdef1234567890",  # 18. CamelCase KV
            'clientSecret: "mySecretVal123"',  # 19. CamelCase secret KV
            "密码：Abc!1234",  # 20. Chinese KV + strong password charset
            'password="P@ssw0rd!23"',  # 21. strong password charset
            "Authorization: Basic dXNlcjpwYXNz",  # 22. Authorization Basic
            "Authorization: Token abcdef1234567890",  # 23. Authorization Token
            "Basic c2VjcmV0OnBhc3M=",  # 24. standalone Basic
            "postgres://admin:s3cr3t@db.local:5432/app",  # 25. postgres URI
            "redis://:mysecret@localhost:6379/0",  # 26. redis URI
            "mongodb+srv://user:pass@cluster.example/db",  # 27. mongodb+srv URI
            "mysql://root:pw@localhost/db",  # 28. mysql URI
            "amqp://guest:guest@mq.local/vhost",  # 29. amqp URI
            "wss://user:pass@ws.example/sock",  # 30. wss URI
            "sk_live_0123456789abcdefABCDEF",  # 31. Stripe live
            "rk_live_0123456789abcdefABCDEF",  # 32. Stripe restricted
            "whsec_0123456789abcdefABCDEF",  # 33. Stripe webhook
            "".join(("ASIA", "IOSFODNN7EXAMPLE")),  # 34. AWS STS
            "hf_abcdefghijklmnopqrstuvwxyz1234",  # 35. HuggingFace
            "glpat-abcdefghijklmnopqrst",  # 36. GitLab
            "gsk_abcdefghijklmnopqrstuvwxyz1234",  # 37. Groq
            "pypi-abcdefghijklmnopqrstuvwxyz1234",  # 38. PyPI
            "-----BEGIN PGP PRIVATE KEY BLOCK-----",  # 39. PGP private key block
            "AccountKey=YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo=",  # 40. Azure AccountKey
            "SharedAccessKey=YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo=",  # 41. Azure SharedAccessKey
            "验证码 12-34-56",  # 42. grouped 2-2-2
            "OTP 1 2 3 4 5 6",  # 43. spaced single digits
            "12 34 56",  # 44. standalone 2-2-2
            "1-2-3-4-5-6",  # 45. standalone 1-1-1-1-1-1
        ]
        for sample in new_bypasses:
            self.assertTrue(scan_secret_morphology(sample), f"Missed bypass sample: {sample!r}")

        benign_controls = [
            "请帮我 review 这段 clamp 函数的边界条件。",
            "Please check the return value when lo > hi.",
            "tokenizer = AutoTokenizer.from_pretrained('gpt2')",
            "当前版本号是 4.2.2，端口 8001 空闲。",
            "commit 123456 修复了空指针异常",
            "请帮我看一下代码第 123456 行",
            "HTTP status error code 200 ok",
            '{"name": "open-computeruse", "version": "4.2.2"}',
            "https://github.com/Sakura-0311/open-computeruse/releases/tag/v4.2.2",
            "单测结果：1551 passed, 0 failed, 10 skipped",
            "Git commit ed36122511e42cdb102d0a0934e757967fce6e0f is the baseline.",
            "SHA-256 7554c52bdd76be300a8412ce815577a09c24dc53f9db33e72539ac8c586b1989",
            "发布日期 2026-12-25，准备更新文档。",
            "Basic configuration options are listed in config.toml.",
            'password_policy = "strict-mode"',
            '{"password": "required", "token": "disabled"}',
            "https://example.com/docs/getting-started?page=2",
            "请检查 update-state.json 里的 last_checked_at 字段。",
            "maxTokens = 4096, temperature = 0.2",
            "已修复 Windows 混合 DPI 下的窗口布局偏移。",
            "第 1 2 3 4 5 6 行需要对齐缩进。",
            "Build succeeded in 12.4 seconds with 0 warnings.",
            "Run winget install astral-sh.uv in your terminal.",
            "postgres://example.com/public-docs",
        ]
        self.assertGreaterEqual(len(benign_controls), 24)
        for sample in benign_controls:
            self.assertEqual(scan_secret_morphology(sample), [], f"False positive on benign: {sample!r}")

    def test_v422_user_interject_blocked_after_emergency_stop(self):
        with tempfile.TemporaryDirectory() as td:
            bus = AgentInteropBus(Path(td) / "interop.db")
            try:
                bus.on_emergency_stop()
                with self.assertRaises(InteropError) as ctx:
                    bus.user_interject("should be blocked")
                self.assertEqual(ctx.exception.code, "EMERGENCY_STOPPED")
            finally:
                bus.close()

    def test_v422_require_swarm_gate_rejects_global_paused(self):
        with tempfile.TemporaryDirectory() as td:
            bus = AgentInteropBus(Path(td) / "interop.db")
            try:
                fa = fingerprint_from_credential_material("p-a")
                fb = fingerprint_from_credential_material("p-b")
                bus.touch_node(fa, display_name="A")
                bus.touch_node(fb, display_name="B")
                bus.set_matrix_entry(fa, fb, LEVEL_MESSAGE, risk_acknowledged=True)
                bus.set_swarm_enabled(True)
                bus.require_swarm_gate(fa, target_fp=fb)
                bus.pause_chain(paused=True)
                with self.assertRaises(InteropError) as ctx:
                    bus.require_swarm_gate(fa, target_fp=fb)
                self.assertEqual(ctx.exception.code, "CHAIN_PAUSED")
            finally:
                bus.close()

    def test_v422_hub_lock_task_gates_and_secret_scan_e2e(self):
        from starlette.testclient import TestClient
        from open_computeruse.core import Controls
        from open_computeruse.full_access import FullAccess
        from open_computeruse.full_access_tokens import FullAccessTokenStore
        from open_computeruse.oauth import MCP_SCOPE, OAuthClient
        from open_computeruse.server import create_app
        from open_computeruse.state import LocalState

        with tempfile.TemporaryDirectory(prefix="ocu-v422-gates-") as td:
            root = Path(td)
            state = LocalState(root, startup_config={"tool_profile": "gemini_v1_full", "data_roots": []})
            fa = FullAccess.issue()
            controls = Controls(state, full_access=fa, coordination_db_path=root / "coord.db")
            controls.hotkey_registered = True
            try:
                app = create_app(
                    state,
                    controls,
                    port=48197,
                    public_url="https://example.invalid/mcp",
                    oauth_clients_path=root / "oauth-clients.json",
                    oauth_access_tokens_path=root / "oauth-access.json",
                )
                for cid in ("client-alpha", "client-beta", "client-gamma"):
                    app.oauth._clients[cid] = OAuthClient(
                        cid, ("http://127.0.0.1:9999/cb",), cid, issuer=app.oauth.endpoints.issuer
                    )
                tok_a = json.loads(app.oauth._issue_token_pair(
                    "client-alpha", MCP_SCOPE, "https://example.invalid/mcp", "fam-a"
                ).body)["access_token"]
                tok_b = json.loads(app.oauth._issue_token_pair(
                    "client-beta", MCP_SCOPE, "https://example.invalid/mcp", "fam-b"
                ).body)["access_token"]
                tok_c = json.loads(app.oauth._issue_token_pair(
                    "client-gamma", MCP_SCOPE, "https://example.invalid/mcp", "fam-c"
                ).body)["access_token"]

                with TestClient(app, base_url="http://127.0.0.1:48197", client=("127.0.0.1", 43210)) as http:
                    def open_session(tok: str) -> dict[str, str]:
                        hdr = {
                            "Authorization": f"Bearer {tok}",
                            "Accept": "application/json, text/event-stream",
                            "Content-Type": "application/json",
                        }
                        init = http.post("/mcp", headers=hdr, json={
                            "jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "t", "version": "1"}, "capabilities": {}},
                        })
                        self.assertEqual(init.status_code, 200, init.text)
                        hdr["Mcp-Session-Id"] = init.headers["mcp-session-id"]
                        hdr["Mcp-Protocol-Version"] = "2025-11-25"
                        http.post("/mcp", headers=hdr, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                        return hdr

                    def call_tool(hdr: dict[str, str], name: str, args: dict):
                        r = http.post("/mcp", headers=hdr, json={
                            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": name, "arguments": args},
                        })
                        self.assertEqual(r.status_code, 200, r.text)
                        data = json.loads(next(ln[5:] for ln in r.text.splitlines() if ln.startswith("data:")))
                        res = data["result"]
                        text = res["content"][0]["text"]
                        if text.startswith("Error executing tool "):
                            _, _, rest = text.partition(": ")
                            text = rest
                        return bool(res.get("isError")), json.loads(text)

                    hdr_a = open_session(tok_a)
                    hdr_b = open_session(tok_b)
                    hdr_c = open_session(tok_c)

                    # Discover fingerprints
                    _, list_a = call_tool(hdr_a, "agent_list", {"display_name": "Alpha"})
                    _, list_b = call_tool(hdr_b, "agent_list", {"display_name": "Beta"})
                    _, list_c = call_tool(hdr_c, "agent_list", {"display_name": "Gamma"})
                    fp_a = list_a["self_fingerprint"]
                    fp_b = list_b["self_fingerprint"]
                    fp_c = list_c["self_fingerprint"]

                    # hub_lock rejected when swarm is off
                    err, body = call_tool(hdr_a, "hub_lock", {"action": "status"})
                    self.assertTrue(err)
                    self.assertEqual(body["error_code"], "SWARM_DISABLED")

                    # Enable swarm without matrix edge -> MATRIX_NOT_APPROVED
                    controls.interop.set_swarm_enabled(True)
                    err, body = call_tool(hdr_a, "hub_lock", {"action": "acquire", "resource": "r1"})
                    self.assertTrue(err)
                    self.assertEqual(body["error_code"], "MATRIX_NOT_APPROVED")

                    # Approve A->B only (NOT A->C, NOT B->C)
                    controls.interop.set_matrix_entry(fp_a, fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
                    controls.interop.set_matrix_entry(fp_b, fp_c, LEVEL_MESSAGE, risk_acknowledged=True)

                    # Register agents
                    self.assertFalse(call_tool(hdr_a, "agent_register", {"action": "register", "agent_id": "alpha"})[0])
                    self.assertFalse(call_tool(hdr_b, "agent_register", {"action": "register", "agent_id": "beta"})[0])
                    self.assertFalse(call_tool(hdr_c, "agent_register", {"action": "register", "agent_id": "gamma"})[0])

                    # hub_lock works when approved and swarm enabled
                    err, body = call_tool(hdr_a, "hub_lock", {"action": "acquire", "resource": "clipboard"})
                    self.assertFalse(err, body)
                    self.assertTrue(body["ok"])

                    # global_paused blocks hub_lock with CHAIN_PAUSED
                    controls.interop.pause_chain(paused=True)
                    err, body = call_tool(hdr_a, "hub_lock", {"action": "status"})
                    self.assertTrue(err)
                    self.assertEqual(body["error_code"], "CHAIN_PAUSED")
                    controls.interop.pause_chain(paused=False)

                    # hub_task secret scans block create/split/update/complete/reassign
                    secret = "sk-abcdefghijklmnopqrstuvwxyz0123"
                    err, body = call_tool(hdr_a, "hub_task", {"action": "create", "title": secret})
                    self.assertTrue(err)
                    self.assertEqual(body["error_code"], "SECRET_PATTERN_BLOCKED")
                    err, body = call_tool(hdr_a, "hub_task", {
                        "action": "split",
                        "subtasks": [{"title": "ok", "description": secret}],
                    })
                    self.assertTrue(err)
                    self.assertEqual(body["error_code"], "SECRET_PATTERN_BLOCKED")

                    # Create clean task from A (unassigned) -> C must NOT claim_next it (no A->C edge), B CAN claim_next it
                    err, created = call_tool(hdr_a, "hub_task", {"action": "create", "title": "clean task"})
                    self.assertFalse(err, created)
                    tid = created["task"]["task_id"]

                    err, c_claim = call_tool(hdr_c, "hub_task", {"action": "claim_next"})
                    self.assertFalse(err, c_claim)
                    self.assertFalse(c_claim["claimed"])

                    # A updating assigned_to -> gamma (no A->C edge) must be rejected
                    err, upd_bad = call_tool(hdr_a, "hub_task", {"action": "update", "task_id": tid, "assigned_to": "gamma"})
                    self.assertTrue(err)
                    self.assertEqual(upd_bad["error_code"], "MATRIX_NOT_APPROVED")

                    # Secret scan on update/complete/reassign
                    for act in ("update", "complete", "reassign"):
                        args = {"action": act, "task_id": tid, "summary": secret}
                        if act == "reassign":
                            args["target_agent_id"] = "beta"
                        err, sec_res = call_tool(hdr_a, "hub_task", args)
                        self.assertTrue(err, act)
                        self.assertEqual(sec_res["error_code"], "SECRET_PATTERN_BLOCKED")

                    # B has A->B edge so claim_next succeeds
                    err, b_claim = call_tool(hdr_b, "hub_task", {"action": "claim_next"})
                    self.assertFalse(err, b_claim)
                    self.assertTrue(b_claim["claimed"])
                    self.assertEqual(b_claim["task"]["task_id"], tid)

                    # Interop emergency stop latch blocks hub_lock at the tool gate
                    controls.interop.latch_emergency_stop()
                    err, estop_res = call_tool(hdr_a, "hub_lock", {"action": "status"})
                    self.assertTrue(err)
                    self.assertEqual(estop_res["error_code"], "EMERGENCY_STOPPED")

                    # Full Controls.latch_stop() additionally closes HTTP auth (401)
                    controls.latch_stop()
                    r_closed = http.post("/mcp", headers=hdr_a, json={
                        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "hub_lock", "arguments": {"action": "status"}},
                    })
                    self.assertEqual(r_closed.status_code, 401)
            finally:
                controls.shutdown()
