"""Swarm pause is a shared dispatch gate, not another Agent's resume permission."""
from pathlib import Path
from tempfile import TemporaryDirectory
import socket
import time
import unittest

from desktop_smoke import Client
from open_computeruse.coordination import CoordinationHub
from test_multi_agent_coordination import admin_request, stage_hub


class SwarmPauseOwnerTests(unittest.TestCase):
    def test_mcp_two_agents_owner_pause_resume_and_local_admin_override(self):
        with TemporaryDirectory() as tmp, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0)); listener.listen()
            with stage_hub(Path(tmp), listener, hub_local_token="synthetic-admin") as (state, ctl, _, port):
                a, b = Client(port, state.token()), Client(port, state.token())
                try:
                    a.tool("agent_register", action="register", agent_id="agent-pause-a")
                    b.tool("agent_register", action="register", agent_id="agent-pause-b")
                    paused = a.tool("hub_task", action="pause_swarm")
                    self.assertTrue(paused["ok"] and paused["swarm_paused"] and paused["can_resume_swarm"])
                    self.assertEqual(paused["coordination"]["swarm_pause_owner"], {"kind":"agent","agent_id":"agent-pause-a"})
                    repeated = b.tool("hub_task", action="pause_swarm")
                    self.assertTrue(repeated["ok"] and repeated["swarm_paused"])
                    self.assertFalse(repeated["changed"] or repeated["can_resume_swarm"])
                    denied = b.tool("hub_task", action="resume_swarm")
                    self.assertFalse(denied["ok"])
                    self.assertEqual(denied["error_code"], "SWARM_PAUSE_NOT_OWNER")
                    self.assertTrue(ctl.hub.is_swarm_paused())
                    resumed = a.tool("hub_task", action="resume_swarm")
                    self.assertTrue(resumed["ok"] and resumed["changed"])
                    self.assertFalse(ctl.hub.is_swarm_paused())
                    a.tool("hub_task", action="pause_swarm")
                    status, admin = admin_request(port, "POST", "/_hub/admin/swarm/pause", "synthetic-admin")
                    self.assertEqual(status, 200); self.assertTrue(admin["swarm_paused"])
                    self.assertEqual(admin["coordination"]["swarm_pause_owner"], {"kind":"local_user","agent_id":None})
                    denied = a.tool("hub_task", action="resume_swarm")
                    self.assertFalse(denied["ok"])
                    self.assertTrue(ctl.hub.is_swarm_paused())
                    status, admin = admin_request(port, "POST", "/_hub/admin/swarm/resume", "synthetic-admin")
                    self.assertEqual(status, 200); self.assertFalse(admin["swarm_paused"])
                    self.assertFalse(ctl.hub.is_swarm_paused())
                    log=(Path(tmp)/"audit.jsonl").read_text(encoding="utf-8")
                    self.assertIn("reason swarm_pause_not_owner",log)
                    self.assertIn("resume_swarm actor ",log)
                    self.assertIn('"result": "denied"',log)
                    self.assertIn("hub_swarm_pause",log)
                    self.assertIn("hub_swarm_resume",log)
                finally:
                    a.request("DELETE"); b.request("DELETE")

    def test_named_credential_generation_agent_id_and_expiry_bound(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                first="client:local_http:g1"
                other="client:public_tunnel:g1"
                fresh="client:local_http:g2"
                for key, aid in [(first,"owner"),(first,"sibling"),(other,"other"),(fresh,"fresh")]:
                    hub.register_agent(action="register",session_key=key,agent_id=aid)
                owner_pause=hub.set_agent_swarm_paused(True,agent_id="owner",session_key=first)
                self.assertTrue(owner_pause["ok"])
                for key,aid in [(first,"sibling"),(other,"other"),(fresh,"fresh")]:
                    self.assertFalse(hub.set_agent_swarm_paused(False,agent_id=aid,session_key=key)["ok"])
                with self.assertRaises(ValueError):
                    hub.set_agent_swarm_paused(False,agent_id="owner",session_key=fresh)
                # Authenticated principal verification occurs before mutation under the lock.
                def revoked(): raise ValueError("revoked fixture")
                with self.assertRaises(ValueError):
                    hub.set_agent_swarm_paused(False,agent_id="owner",session_key=first,verify=revoked)
                self.assertTrue(hub.is_swarm_paused())
                with hub._lock:
                    hub._conn.execute("UPDATE agents SET expires_at=? WHERE agent_id=?",(time.time()-1,"owner"))
                    hub._conn.commit()
                with self.assertRaises(ValueError):
                    hub.set_agent_swarm_paused(False,agent_id="owner",session_key=first)
                hub.register_agent(action="heartbeat",session_key=first,agent_id="owner")
                self.assertTrue(hub.set_agent_swarm_paused(False,agent_id="owner",session_key=first)["ok"])
                self.assertFalse(hub.is_swarm_paused())
                # Local user can always undo an orphaned pause. Neither pause nor
                # resume modifies the independently latched emergency stop.
                hub.set_agent_swarm_paused(True,agent_id="owner",session_key=first)
                hub.set_emergency_stopped(True)
                hub.set_swarm_paused(False)
                self.assertTrue(hub.summary()["emergency_stopped"])
                self.assertFalse(hub.is_swarm_paused())
            finally:
                hub.close()

    def test_anonymous_coordination_label_does_not_reveal_session_key(self):
        with TemporaryDirectory() as tmp:
            hub=CoordinationHub(Path(tmp)/"coord.db")
            try:
                key="mcp:fixture-session-digest"
                actor="anon:"+key
                result=hub.set_agent_swarm_paused(True,agent_id=actor,session_key=key)
                self.assertTrue(result["ok"])
                self.assertEqual(result["coordination"]["swarm_pause_owner"], {"kind":"agent","agent_id":None})
                self.assertNotIn(key,str(result))
                with self.assertRaises(ValueError):
                    hub.set_agent_swarm_paused(False,agent_id=actor,session_key="mcp:other")
                self.assertTrue(hub.set_agent_swarm_paused(False,agent_id=actor,session_key=key)["ok"])
            finally:
                hub.close()
