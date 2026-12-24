"""Real stdio planner bridge into a temporary fake hub; no vendor model or desktop access."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest

from open_computeruse.agent_planning import LocalPlanners
from open_computeruse.text_step import parse_candidate

ROOT = Path(__file__).resolve().parents[1]

@contextmanager
def planner_client(runtime):
    env=dict(os.environ,GEMINI_MCP_HUB_RUNTIME_PATH=str(runtime),PYTHONPATH=str(ROOT / "src"),PYTHONUTF8="1")
    proc=subprocess.Popen([sys.executable,"-m","open_computeruse.text_agent"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env)
    lines=queue.Queue()
    def read():
        for line in iter(proc.stdout.readline,b""): lines.put(line)
    threading.Thread(target=read,daemon=True).start()
    counter=0
    def rpc(method,params,notify=False):
        nonlocal counter
        counter+=1; payload={"jsonrpc":"2.0","method":method,"params":params}
        if not notify: payload["id"]=counter
        proc.stdin.write((json.dumps(payload)+"\n").encode()); proc.stdin.flush()
        if notify: return None
        result=json.loads(lines.get(timeout=30)); assert result["id"]==counter and "result" in result
        return result["result"]
    def tool(name,**arguments):
        result=rpc("tools/call",{"name":name,"arguments":arguments}); assert not result.get("isError")
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])
    try:
        rpc("initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"isolated-fake-agent","version":"1"}})
        rpc("notifications/initialized",{},True)
        names={x["name"] for x in rpc("tools/list",{})["tools"]}
        assert names=={"connect_bar","disconnect_bar","request_step","wait_for_step","propose_step"}
        yield tool
    finally:
        if proc.stdin: proc.stdin.close()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=5)
        proc.stdout.close()

class RealPairingBridgeTests(unittest.TestCase):
    def test_fake_agent_isolation_schema_and_receipt(self):
        planners=LocalPlanners(); token=secrets.token_hex(24); received=[]; lock=threading.Lock()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,fmt,*args): pass
            def do_POST(self):
                if self.path!="/_hub/admin/text-step" or self.headers.get("Authorization")!="Bearer "+token:
                    self.send_error(403); return
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with lock:
                    result=planners.handle(body["op"],body); received.append(body["op"])
                    if body["op"]=="propose" and result["state"]=="submitted":
                        # Simulated receipt only after the real OCU candidate parser verifies the one allowed reference.
                        self.server.test.assertEqual(parse_candidate(body["candidate"],{"r1"},False),("element","r1"))
                        planners.lookup(self.server.owner_code).complete(self.server.frame)
                raw=json.dumps(result).encode(); self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw)
        with TemporaryDirectory() as tmp:
            server=ThreadingHTTPServer(("127.0.0.1",0),Handler); server.test=self
            worker=threading.Thread(target=server.serve_forever,daemon=True); worker.start()
            runtime=Path(tmp)/"hub-runtime.json"; runtime.write_text(json.dumps({"port":server.server_port,"local_token":token,"access_mode":"safe"}),encoding="utf-8")
            try:
                with planner_client(runtime) as owner, planner_client(runtime) as stranger:
                    pairing=owner("connect_bar"); self.assertEqual(pairing["state"],"connected")
                    self.assertNotEqual(pairing["code"],stranger("connect_bar")["code"])
                    self.assertEqual(owner("request_step",instruction="Fixture task")["state"],"queued")
                    request = planners.handle("inbox",{"code":pairing["code"]})
                    self.assertEqual(request["instruction"],"Fixture task")
                    frame=SimpleNamespace(busy=False,view={"controls":[{"element_ref":"r1","name":"Synthetic"}]},snapshot="fixture-1",candidate=None,collected=False,interrupted=lambda:False,response={"state":"observed"})
                    self.assertTrue(planners.lookup(pairing["code"]).bind(frame,"Fixture task",request["request_id"])); server.owner_code=pairing["code"]; server.frame=frame
                    observation=owner("wait_for_step"); self.assertEqual(observation["snapshot"],"fixture-1")
                    self.assertEqual(stranger("propose_step",snapshot="fixture-1",candidate={"element_ref":"r1"})["state"],"expired")
                    self.assertEqual(owner("propose_step",snapshot="fixture-1",candidate={"element_ref":"r1"})["state"],"observed")
                    self.assertEqual(owner("propose_step",snapshot="fixture-1",candidate={"element_ref":"r1"})["state"],"expired")
                    self.assertIn("collect",received); self.assertIn("receipt",received)
                    # Bar-initiated second frame: no agent request and no automatic execution.
                    second=SimpleNamespace(busy=False,view={"controls":[{"element_ref":"r1"}]},snapshot="fixture-2",candidate=None,collected=False,interrupted=lambda:False,response={"state":"observed"})
                    self.assertTrue(planners.lookup(pairing["code"]).bind(second,"Bar only")); server.frame=second
                    self.assertEqual(owner("wait_for_step")["snapshot"],"fixture-2")
                    self.assertEqual(owner("propose_step",snapshot="fixture-1",candidate={"element_ref":"r1"})["state"],"expired")
                    self.assertEqual(owner("propose_step",snapshot="fixture-2",candidate={"element_ref":"r1"})["state"],"observed")
                    self.assertEqual(owner("disconnect_bar")["state"],"revoked")
                    self.assertEqual(owner("request_step",instruction="Late")["state"],"unpaired")
                    replacement=owner("connect_bar")
                    self.assertNotEqual(replacement["code"],pairing["code"])
                    self.assertEqual(planners.handle("inbox",{"code":pairing["code"]})["state"],"unpaired")
                # Both real stdio adapters closed cleanly; lifespan revokes their active pairing.
                self.assertIsNone(planners.lookup(replacement["code"]))
            finally: server.shutdown(); server.server_close(); worker.join(5)
