"""Two real stdio clients, a WPF bar and an isolated Windows test window."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from text_bar_live import ROOT, enable_per_monitor_dpi, fixture, hub, until


@contextmanager
def stdio(runtime):
    env = dict(os.environ, GEMINI_MCP_HUB_RUNTIME_PATH=str(runtime), PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1")
    p = subprocess.Popen([sys.executable, "-m", "open_computeruse.text_agent"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, env=env)

    def rpc(method, params, notify=False):
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if not notify:
            msg["id"] = 1
        p.stdin.write((json.dumps(msg) + "\n").encode())
        p.stdin.flush()
        if not notify:
            return json.loads(p.stdout.readline())["result"]

    def tool(name, **fields):
        res = rpc("tools/call", dict(name=name, arguments=fields))
        assert not res.get("isError")
        if name == "wait_for_step":
            assert res["content"][1]["type"] == "image"
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    try:
        rpc("initialize", dict(protocolVersion="2025-03-26", capabilities={}, clientInfo=dict(name="test", version="1")))
        rpc("notifications/initialized", {}, True)
        assert {x["name"] for x in rpc("tools/list", {})["tools"]} == {
            "connect_bar", "disconnect_bar", "request_step", "wait_for_step", "propose_step"}
        yield tool
    finally:
        p.stdin.close()
        p.wait(5)


def run(root, mode):
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    exe = root / "BarProbe.exe"
    subprocess.run([str(framework / "csc.exe"), "/nologo", "/target:winexe", "/platform:x64", f"/out:{exe}",
                    "/win32manifest:desktop/application.manifest",
                    *[f"/r:{framework}/WPF/{lib}.dll" for lib in ("WindowsBase", "PresentationCore", "PresentationFramework")],
                    f"/r:{framework}/System.Xaml.dll", str(Path(__file__).with_name("BarProbe.cs"))], check=True)
    runtime = root / "hub-runtime.json"
    with hub(root / "profile", runtime), stdio(runtime) as agent, stdio(runtime) as stranger:
        pairing = agent("connect_bar")
        assert pairing["state"] == "connected"
        assert stranger("connect_bar")["code"] != pairing["code"]
        if mode == "request":
            assert agent("request_step", instruction="Click Increment once")["state"] == "queued"
            assert not (root / "events").exists()
        process = subprocess.Popen([str(exe), str(root), pairing["code"], mode],
                                   env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(root),
                                            GEMINI_MCP_HUB_RUNTIME_PATH=str(runtime)))
        try:
            until(lambda: (root / "ready").exists() or process.poll() is not None)
            assert process.poll() is None
            with fixture(root):
                frame = agent("wait_for_step")
                assert frame["instruction"] == "Click Increment once"
                ref = next(x["element_ref"] for x in frame["controls"] if x["name"] == "Increment")
                proposal = dict(snapshot=frame["snapshot"], candidate={"element_ref": ref})
                assert stranger("propose_step", **proposal)["state"] == "expired"
                result = agent("propose_step", **proposal)
                print(mode, result, flush=True)
                assert result["state"] == "observed" and result["fresh"] and result["changed"]
                assert agent("propose_step", **proposal)["state"] == "expired"
                process.wait(6)
                assert (root / "events").read_text().count("increment") == 1
                print("other client and replay refused, one click", flush=True)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(5)


if __name__ == "__main__":
    enable_per_monitor_dpi()
    for mode in ("bar", "request"):
        with TemporaryDirectory() as tmp:
            run(Path(tmp), mode)
