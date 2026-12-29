"""Step 5: matrix preset subset scope, clear_subset and stale-node pruning tests."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.interop import (
    AgentInteropBus,
    InteropError,
    LEVEL_DELEGATE,
    LEVEL_MESSAGE,
    LEVEL_OFF,
    STATUS_CANCELED,
    STATUS_QUEUED,
    STATUS_REPLIED,
    fingerprint_from_credential_material,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


class MatrixSubsetAndPruneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ocu-matrix-preset-test-", ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.audit_rows: list[tuple] = []
        self.bus = AgentInteropBus(
            self.root / "interop.db",
            audit_fn=lambda action, risk, outcome, ms, client_id=None, detail="": self.audit_rows.append(
                (action, outcome, client_id, detail)
            ),
            allow_delegate_tier=False,
        )
        self.fp_a = fingerprint_from_credential_material("preset-alpha")
        self.fp_b = fingerprint_from_credential_material("preset-beta")
        self.fp_c = fingerprint_from_credential_material("preset-gamma")
        self.fp_d = fingerprint_from_credential_material("preset-delta")
        self.all3 = sorted([self.fp_a, self.fp_b, self.fp_c])
        self.all4 = sorted([self.fp_a, self.fp_b, self.fp_c, self.fp_d])
        for fp, label in ((self.fp_a, "Alpha"), (self.fp_b, "Beta"), (self.fp_c, "Gamma"), (self.fp_d, "Delta")):
            self.bus.touch_node(fp, display_name=label, client_type="codex")

    def tearDown(self):
        self.bus.close()
        self.tmp.cleanup()

    def _revision(self) -> int:
        return self.bus.admin_snapshot()["matrix_revision"]

    def _active_edges(self, snap: dict | None = None) -> dict[tuple[str, str], str]:
        snap = snap if snap is not None else self.bus.admin_snapshot()
        return {
            (m["commander_fp"], m["target_fp"]): m["level"]
            for m in snap["matrix"]
            if m["level"] != LEVEL_OFF
        }

    def _call_preset(self, preset: str, *, revision: int | None = None, nodes=None, **extra):
        body = {
            "preset": preset,
            "revision": self._revision() if revision is None else revision,
            "nodes": self.all4 if nodes is None else nodes,
            "risk_acknowledged": True,
        }
        body.update(extra)
        return self.bus.change_matrix(body)

    def _expect_error(self, code: str, fn, *args, **kwargs):
        with self.assertRaises(InteropError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, f"expected {code}, got {ctx.exception.code}: {ctx.exception.message}")

    def _send_queued_message(self, src: str, dst: str, kind: str = "message") -> str:
        sent = self.bus.send_message(src, dst, f"task-{src[-4:]}-{dst[-4:]}", kind=kind)
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["delivery_status"], STATUS_QUEUED)
        return sent["message_id"]

    def _message_status(self, message_id: str) -> str:
        with self.bus._tx():
            row = self.bus._conn.execute(
                "SELECT delivery_status FROM interop_messages WHERE id = ?", (message_id,)
            ).fetchone()
        return row[0]

    def test_v460_full_presets_regression_and_cas(self):
        # Non-unlock/lock presets require risk_acknowledged=True (except lock).
        self._expect_error("RISK_CONFIRM_REQUIRED", self.bus.change_matrix, {
            "preset": "message", "revision": self._revision(), "nodes": self.all3,
        })
        self._expect_error("DELEGATE_TIER_DISABLED", self._call_preset, "delegate")
        self._expect_error("INVALID_LEVEL", self._call_preset, "bogus")
        self._expect_error("MATRIX_STALE", self._call_preset, "message", revision=self._revision() + 99)
        self._expect_error("MATRIX_STALE", self._call_preset, "message", nodes=self.all3)
        self._expect_error("INVALID_TARGET", self._call_preset, "out", main="fp_not_registered")

        snap = self._call_preset("out", main=self.fp_a)
        edges = self._active_edges(snap)
        self.assertEqual(edges, {
            (self.fp_a, self.fp_b): LEVEL_MESSAGE,
            (self.fp_a, self.fp_c): LEVEL_MESSAGE,
            (self.fp_a, self.fp_d): LEVEL_MESSAGE,
        })
        self.assertFalse(snap["swarm_enabled"])

        snap = self._call_preset("star", main=self.fp_b)
        edges = self._active_edges(snap)
        for fp in (self.fp_a, self.fp_c, self.fp_d):
            self.assertEqual(edges[(self.fp_b, fp)], LEVEL_MESSAGE)
            self.assertEqual(edges[(fp, self.fp_b)], LEVEL_MESSAGE)
        self.assertNotIn((self.fp_c, self.fp_d), edges)

        snap = self._call_preset("pair", main=self.fp_a, peer=self.fp_c)
        edges = self._active_edges(snap)
        self.assertEqual(edges[(self.fp_a, self.fp_c)], LEVEL_MESSAGE)
        self.assertEqual(edges[(self.fp_c, self.fp_a)], LEVEL_MESSAGE)

        snap = self._call_preset("message")
        edges = self._active_edges(snap)
        self.assertEqual(len(edges), 12)
        self.assertTrue(all(v == LEVEL_MESSAGE for v in edges.values()))

        rev_before_unlock = self._revision()
        snap = self.bus.change_matrix({
            "preset": "unlock", "revision": rev_before_unlock, "risk_acknowledged": True, "selected_nodes": [self.fp_a],
        })
        self.assertTrue(snap["delegate_tier_enabled"])
        self.assertEqual(snap["matrix_revision"], rev_before_unlock + 1)

        snap = self._call_preset("delegate")
        self.assertTrue(all(v == LEVEL_DELEGATE for v in self._active_edges(snap).values()))

    def test_selected_nodes_subset_does_not_affect_unselected_instances(self):
        self._call_preset("unlock", nodes=self.all4)
        self.bus.set_matrix_entry(self.fp_c, self.fp_d, LEVEL_DELEGATE, risk_acknowledged=True)
        self.bus.set_matrix_entry(self.fp_c, self.fp_a, LEVEL_MESSAGE, risk_acknowledged=True)

        # message inside {A, B} leaves C-D, C-A and B-C edges untouched.
        snap = self._call_preset("message", selected_nodes=[self.fp_a, self.fp_b])
        edges = self._active_edges(snap)
        self.assertEqual(edges[(self.fp_a, self.fp_b)], LEVEL_MESSAGE)
        self.assertEqual(edges[(self.fp_b, self.fp_a)], LEVEL_MESSAGE)
        self.assertEqual(edges[(self.fp_c, self.fp_d)], LEVEL_DELEGATE)
        self.assertEqual(edges[(self.fp_c, self.fp_a)], LEVEL_MESSAGE)
        self.assertNotIn((self.fp_b, self.fp_c), edges)
        self.assertNotIn((self.fp_a, self.fp_d), edges)

        # delegate inside {B, C} upgrades only B-C within subset; A-B stays message.
        snap = self._call_preset("delegate", selected_nodes=[self.fp_b, self.fp_c])
        edges = self._active_edges(snap)
        self.assertEqual(edges[(self.fp_b, self.fp_c)], LEVEL_DELEGATE)
        self.assertEqual(edges[(self.fp_c, self.fp_b)], LEVEL_DELEGATE)
        self.assertEqual(edges[(self.fp_a, self.fp_b)], LEVEL_MESSAGE)
        self.assertNotIn((self.fp_a, self.fp_d), edges)

        # out/star/pair restricted to subset scope.
        self.bus.set_matrix_entry(self.fp_b, self.fp_a, LEVEL_OFF, risk_acknowledged=True)
        snap = self._call_preset("out", selected_nodes=[self.fp_b, self.fp_d], main=self.fp_b)
        edges = self._active_edges(snap)
        self.assertEqual(edges[(self.fp_b, self.fp_d)], LEVEL_MESSAGE)
        self.assertNotIn((self.fp_b, self.fp_a), edges)  # A is outside selected_nodes!

        # selected_nodes validation
        for bad in ([], [self.fp_a], [self.fp_a, self.fp_a], [self.fp_a, "fp_missing"],
                    "not-a-list", 123, [1, 2]):
            self._expect_error("INVALID_TARGET", self._call_preset, "message", selected_nodes=bad)
        for bad_main_kwargs in (
            {"preset": "out", "main": self.fp_c, "selected_nodes": [self.fp_a, self.fp_b]},
            {"preset": "star", "main": self.fp_c, "selected_nodes": [self.fp_a, self.fp_b]},
            {"preset": "pair", "main": self.fp_a, "peer": self.fp_c, "selected_nodes": [self.fp_a, self.fp_b]},
            {"preset": "pair", "main": self.fp_a, "peer": self.fp_a, "selected_nodes": [self.fp_a, self.fp_b]},
        ):
            preset_name = bad_main_kwargs.pop("preset")
            self._expect_error("INVALID_TARGET", self._call_preset, preset_name, **bad_main_kwargs)

        # CAS: selected_nodes never relaxes full-nodes or revision match.
        self._expect_error("MATRIX_STALE", self._call_preset, "message",
                           selected_nodes=[self.fp_a, self.fp_b], nodes=[self.fp_a, self.fp_b])
        self._expect_error("MATRIX_STALE", self._call_preset, "message",
                           selected_nodes=[self.fp_a, self.fp_b], revision=self._revision() - 1)

    def test_clear_subset_local_clear_cancels_inflight_without_disabling_swarm(self):
        self._call_preset("unlock")
        self.bus.set_swarm_enabled(True)
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_DELEGATE, risk_acknowledged=True)
        for s, d in ((self.fp_b, self.fp_a), (self.fp_a, self.fp_c), (self.fp_c, self.fp_a), (self.fp_c, self.fp_d)):
            self.bus.set_matrix_entry(s, d, LEVEL_MESSAGE, risk_acknowledged=True)

        m_ab = self._send_queued_message(self.fp_a, self.fp_b)
        m_ac = self._send_queued_message(self.fp_a, self.fp_c)
        m_ca = self._send_queued_message(self.fp_c, self.fp_a)
        m_cd = self._send_queued_message(self.fp_c, self.fp_d)
        # One in-flight message on an edge outside selected_nodes (B -> A is inside; C-D is outside).
        rev_before = self._revision()

        # No risk_acknowledged required; selected_nodes = {A, B}.
        snap = self.bus.change_matrix({
            "preset": "clear_subset",
            "revision": rev_before,
            "nodes": self.all4,
            "selected_nodes": [self.fp_a, self.fp_b],
        })
        self.assertEqual(snap["matrix_revision"], rev_before + 1)
        self.assertTrue(snap["swarm_enabled"], "clear_subset must NOT turn off global swarm_enabled")
        self.assertTrue(snap["delegate_tier_enabled"], "clear_subset must NOT change global delegate policy switch")

        edges = self._active_edges(snap)
        for pair in ((self.fp_a, self.fp_b), (self.fp_b, self.fp_a), (self.fp_a, self.fp_c)):
            self.assertNotIn(pair, edges)
        self.assertEqual(edges.get((self.fp_c, self.fp_d)), LEVEL_MESSAGE)
        self.assertNotIn((self.fp_c, self.fp_a), edges)  # touches A (in selected_nodes) -> cleared

        self.assertEqual(self._message_status(m_ab), STATUS_CANCELED)
        self.assertEqual(self._message_status(m_ac), STATUS_CANCELED)
        self.assertEqual(self._message_status(m_ca), STATUS_CANCELED)
        self.assertEqual(self._message_status(m_cd), STATUS_QUEUED, "unrelated in-flight message must survive")

        # Validation on clear_subset
        for bad in ([], [self.fp_a], [self.fp_a, self.fp_a], [self.fp_a, "fp_unknown"], "AB"):
            self._expect_error("INVALID_TARGET", self._call_preset, "clear_subset", selected_nodes=bad)
        self._expect_error("MATRIX_STALE", self._call_preset, "clear_subset",
                           selected_nodes=[self.fp_a, self.fp_b], revision=self._revision() + 5)
        self._expect_error("MATRIX_STALE", self._call_preset, "clear_subset",
                           selected_nodes=[self.fp_a, self.fp_b], nodes=[self.fp_a, self.fp_b])

        # Default scope (selected_nodes omitted) clears all edges without touching swarm_enabled.
        snap = self.bus.change_matrix({
            "preset": "clear_subset", "revision": self._revision(), "nodes": self.all4,
        })
        self.assertEqual(self._active_edges(snap), {})
        self.assertTrue(snap["swarm_enabled"])

    def test_lock_and_clear_subset_allowed_during_emergency_stop_others_refused(self):
        self.bus.set_matrix_entry(self.fp_a, self.fp_b, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus._emergency_stopped = True
        try:
            self._expect_error("RISK_CONFIRM_REQUIRED", self._call_preset, "message")
            # clear_subset is as safe as lock (no risk_acknowledged needed even under emergency stop).
            snap = self._call_preset("clear_subset", selected_nodes=[self.fp_a, self.fp_b], risk_acknowledged=False)
            self.assertEqual(self._active_edges(snap), {})
            snap = self._call_preset("lock", selected_nodes=[self.fp_a, self.fp_b], risk_acknowledged=False)
            self.assertFalse(snap["delegate_tier_enabled"])
        finally:
            self.bus._emergency_stopped = False

    def test_unlock_and_lock_are_always_global_and_ignore_selected_nodes(self):
        self._call_preset("unlock")
        # Unlock ignored selected_nodes by enabling global delegate tier.
        self.bus.set_matrix_entry(self.fp_c, self.fp_a, LEVEL_DELEGATE, risk_acknowledged=True)
        self._call_preset("delegate", selected_nodes=[self.fp_a, self.fp_b])
        edges = self._active_edges()
        self.assertEqual(edges[(self.fp_a, self.fp_b)], LEVEL_DELEGATE)
        self.assertEqual(edges[(self.fp_c, self.fp_a)], LEVEL_DELEGATE)
        self.assertNotIn((self.fp_c, self.fp_b), edges)

        # In-flight delegate message outside selected_nodes must be canceled by global lock.
        m_delegate = self._send_queued_message(self.fp_c, self.fp_a, kind="delegate")

        rev_before_lock = self._revision()
        snap = self.bus.change_matrix({
            "preset": "lock",
            "revision": rev_before_lock,
            "selected_nodes": [self.fp_a, self.fp_b],
        })
        self.assertFalse(snap["delegate_tier_enabled"])
        self.assertEqual(snap["matrix_revision"], rev_before_lock + 1)
        edges = self._active_edges(snap)
        self.assertEqual(edges[(self.fp_a, self.fp_b)], LEVEL_MESSAGE)
        self.assertEqual(edges[(self.fp_b, self.fp_a)], LEVEL_MESSAGE)
        self.assertEqual(edges[(self.fp_c, self.fp_a)], LEVEL_MESSAGE, "lock globally downgrades ALL delegate edges")
        self.assertEqual(self._message_status(m_delegate), STATUS_CANCELED)

        # Locked delegate preset refused even for subset with risk_acknowledged=True.
        self._expect_error("DELEGATE_TIER_DISABLED", self._call_preset, "delegate", selected_nodes=[self.fp_a, self.fp_b])

    def test_prune_stale_node_rejects_online_and_inflight_and_prunes_clean_stale(self):
        fp_online = self.fp_a
        fp_stale = self.fp_b
        fp_peer = self.fp_c
        self.bus.set_matrix_entry(fp_stale, fp_peer, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.set_matrix_entry(fp_peer, fp_stale, LEVEL_MESSAGE, risk_acknowledged=True)
        self.bus.set_matrix_entry(fp_online, fp_peer, LEVEL_MESSAGE, risk_acknowledged=True)
        m_inflight = self._send_queued_message(fp_stale, fp_peer)
        self.bus.send_message(fp_online, fp_peer, "keep peer relation")
        with self.bus._tx():
            self.bus._conn.execute(
                "UPDATE interop_messages SET delivery_status = 'replied' WHERE from_fp = ? AND to_fp = ?",
                (fp_online, fp_peer),
            )
        # Mark fp_stale offline AFTER messaging (send_message refreshes node last_seen/status via touch_node).
        with self.bus._tx():
            self.bus._conn.execute("UPDATE interop_nodes SET status = 'offline' WHERE fingerprint = ?", (fp_stale,))

        nodes = {n["fingerprint"]: n for n in self.bus.admin_snapshot()["nodes"]}
        self.assertFalse(nodes[fp_online]["is_stale"])
        self.assertTrue(nodes[fp_stale]["is_stale"])

        # 1) Online node refused.
        self._expect_error("NODE_NOT_STALE", self.bus.prune_stale_node, fp_online)
        # 2) Stale node with in-flight messages refused (both directions checked).
        self._expect_error("NODE_HAS_INFLIGHT_MESSAGES", self.bus.prune_stale_node, fp_stale)
        rev_unchanged = self._revision()
        self.assertIn(fp_stale, {n["fingerprint"] for n in self.bus.admin_snapshot()["nodes"]})

        # Complete the in-flight message -> pruning now allowed.
        with self.bus._tx():
            self.bus._conn.execute(
                "UPDATE interop_messages SET delivery_status = ? WHERE id = ?",
                (STATUS_REPLIED, m_inflight),
            )
        snap = self.bus.prune_stale_node(fp_stale)
        remaining_nodes = {n["fingerprint"] for n in snap["nodes"]}
        self.assertNotIn(fp_stale, remaining_nodes)
        self.assertIn(fp_online, remaining_nodes)
        self.assertIn(fp_peer, remaining_nodes)
        self.assertEqual(snap["matrix_revision"], rev_unchanged + 1)

        # Matrix rows involving the pruned node are removed from DB and snapshot; unrelated edges remain.
        edges = self._active_edges(snap)
        self.assertIn((fp_online, fp_peer), edges)
        with self.bus._tx():
            cnt = self.bus._conn.execute(
                "SELECT COUNT(*) FROM interop_matrix WHERE commander_fp = ? OR target_fp = ?",
                (fp_stale, fp_stale),
            ).fetchone()[0]
            tl_cnt = self.bus._conn.execute(
                "SELECT COUNT(*) FROM interop_timeline WHERE event_type = 'node_pruned' AND from_fp = ?",
                (fp_stale,),
            ).fetchone()[0]
        self.assertEqual(cnt, 0)
        self.assertEqual(tl_cnt, 1)
        self.assertTrue(any(r[0] == "interop_prune_stale_node" and r[1] == "success" for r in self.audit_rows))

        # Unknown node refused cleanly.
        self._expect_error("NODE_NOT_FOUND", self.bus.prune_stale_node, "fp_does_not_exist")

    def test_prune_stale_node_by_last_seen_timeout_without_offline_status(self):
        # status is 'idle' but last_seen is older than stale_node_s -> is_stale is True.
        with self.bus._tx():
            self.bus._conn.execute(
                "UPDATE interop_nodes SET last_seen = ? WHERE fingerprint = ?",
                (time.time() - 3600.0, self.fp_d),
            )
        nodes = {n["fingerprint"]: n for n in self.bus.admin_snapshot()["nodes"]}
        self.assertTrue(nodes[self.fp_d]["is_stale"])
        snap = self.bus.prune_stale_node(self.fp_d)
        self.assertNotIn(self.fp_d, {n["fingerprint"] for n in snap["nodes"]})

    def test_serialized_node_exposes_transport_kind_and_is_stale(self):
        fp_s = fingerprint_from_credential_material("transport-stdio")
        fp_o = fingerprint_from_credential_material("transport-oauth")
        self.bus.touch_node(fp_s, display_name="S", client_type="codex",
                            auth_scope_summary="instance-stdio:codex:abcd", status="offline")
        self.bus.touch_node(fp_o, display_name="O", client_type="cursor",
                            auth_scope_summary="oauth:cursor", ingress_scope="remote")
        nodes = {n["fingerprint"]: n for n in self.bus.admin_snapshot()["nodes"]}
        self.assertEqual(nodes[fp_s]["transport_kind"], "stdio")
        self.assertTrue(nodes[fp_s]["is_stale"])
        self.assertEqual(nodes[self.fp_a]["transport_kind"], "local_http")
        self.assertFalse(nodes[self.fp_a]["is_stale"])
        self.assertIn(nodes[fp_o]["transport_kind"], ("oauth", "remote"))

    def test_serialized_node_ag_scope_variants_produce_real_transport_kind(self):
        import json
        from open_computeruse import instance_identity
        profile_fp = "c" * 64
        alias_dir = self.root / "antigravity-profiles"
        alias_dir.mkdir(exist_ok=True)
        (alias_dir / f"{profile_fp}.json").write_text(json.dumps({"alias": "反重力 单元"}), encoding="utf-8")

        fp_std = fingerprint_from_credential_material("ag-stdio-badge-unit")
        self.bus.touch_node(
            fp_std, display_name="Antigravity unit", client_type="antigravity",
            auth_scope_summary=instance_identity.instance_stdio_scope("antigravity", profile_fp),
        )
        n_std = self.bus.admin_snapshot()["nodes"]
        row_std = next(n for n in n_std if n["fingerprint"] == fp_std)
        self.assertEqual(row_std["transport_kind"], "stdio")
        self.assertEqual(row_std["auth_scope_summary"], "antigravity")
        self.assertEqual(row_std["client_type"], "antigravity")
        self.assertEqual(row_std["display_name"], "反重力 单元")

        fp_http = fingerprint_from_credential_material("ag-http-badge-unit")
        self.bus.touch_node(
            fp_http, display_name="Antigravity unit", client_type="antigravity",
            auth_scope_summary=f"antigravity:{profile_fp}",
        )
        row_http = next(n for n in self.bus.admin_snapshot()["nodes"] if n["fingerprint"] == fp_http)
        self.assertEqual(row_http["transport_kind"], "local_http")
        self.assertEqual(row_http["auth_scope_summary"], "antigravity")
        self.assertEqual(row_http["client_type"], "antigravity")
        self.assertEqual(row_http["display_name"], "反重力 单元")

    def test_http_admin_routes_for_matrix_preset_subset_and_node_prune(self):
        state_dir = self.root / "http-state"
        state_dir.mkdir(parents=True, exist_ok=True)
        state = LocalState(state_dir)
        state.initialize()
        controls = Controls(state, coordination_db_path=self.root / "coord.db")
        try:
            with controls.interop._tx():
                controls.interop._conn.execute("DELETE FROM interop_nodes")
            controls.interop.touch_node(self.fp_a, display_name="A", client_type="codex")
            controls.interop.touch_node(self.fp_b, display_name="B", client_type="cursor")
            controls.interop.touch_node(self.fp_c, display_name="OldC", client_type="claude", status="offline")
            app = create_app(state, controls, port=48193, hub_local_token="preset-admin-tok")
            hdrs = {"Authorization": "Bearer preset-admin-tok"}
            with TestClient(app, base_url="http://127.0.0.1:48193", client=("127.0.0.1", 43211)) as http:
                # Existing v4.6.0 matrix revision guard untouched (409 when delegate lacks revision).
                r_legacy = http.post("/_hub/admin/interop/matrix", headers=hdrs, json={
                    "commander_fp": self.fp_a, "target_fp": self.fp_b, "level": "delegate", "risk_acknowledged": True,
                })
                self.assertEqual(r_legacy.status_code, 409)

                snap = controls.interop.admin_snapshot()
                nodes = sorted(n["fingerprint"] for n in snap["nodes"])
                r_preset = http.post("/_hub/admin/interop/matrix/preset", headers=hdrs, json={
                    "preset": "out",
                    "revision": snap["matrix_revision"],
                    "nodes": nodes,
                    "selected_nodes": [self.fp_a, self.fp_b],
                    "main": self.fp_a,
                    "risk_acknowledged": True,
                })
                self.assertEqual(r_preset.status_code, 200, r_preset.text)
                active = [(m["commander_fp"], m["target_fp"]) for m in r_preset.json()["interop"]["matrix"]
                          if m["level"] != LEVEL_OFF]
                self.assertEqual(len(active), 1)
                self.assertIn(self.fp_a, active[0])
                self.assertIn(self.fp_b, active[0])

                # Prune online node over HTTP -> 400 with error_code.
                r_online = http.post("/_hub/admin/interop/node/prune", headers=hdrs, json={"fingerprint": self.fp_a})
                self.assertEqual(r_online.status_code, 400)
                self.assertEqual(r_online.json()["error_code"], "NODE_NOT_STALE")

                # Prune stale node over HTTP -> 200 and node removed.
                r_prune = http.post("/_hub/admin/interop/node/prune", headers=hdrs, json={"fingerprint": self.fp_c})
                self.assertEqual(r_prune.status_code, 200, r_prune.text)
                self.assertTrue(r_prune.json()["ok"])
                self.assertNotIn(self.fp_c, {n["fingerprint"] for n in r_prune.json()["interop"]["nodes"]})
        finally:
            controls.shutdown()


if __name__ == "__main__":
    unittest.main()
