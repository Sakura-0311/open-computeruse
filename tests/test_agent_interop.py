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
            finally:
                if server is not None:
                    server.should_exit = True
                if thread is not None:
                    thread.join(timeout=5)
                controls.interop.close()
                controls.hub.close()
