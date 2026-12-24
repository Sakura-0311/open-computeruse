"""Exercise the actual WPF client against an isolated OCU hub and loopback planner."""

from base64 import b64decode
import ctypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading

from PIL import Image
from text_bar_live import enable_per_monitor_dpi, fixture, hub, until


class Planner(BaseHTTPRequestHandler):
    calls = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == "/chat/completions"
        assert self.headers["Authorization"].startswith("Bearer ")
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert data["model"] == "fixture"
        content = data["messages"][1]["content"]
        request = json.loads(content[0]["text"])
        ref = next(x["element_ref"] for x in request["controls"] if x["name"] == "Increment")
        image = Image.open(BytesIO(b64decode(content[1]["image_url"]["url"].split(",")[1]))).convert("RGB")
        marker = sum(1 for r, g, b in image.get_flattened_data() if r > 200 and g < 60 and b > 200)
        print("Image received by local planner", image.size, "magenta bar pixels", marker, flush=True)
        assert marker == 0
        type(self).calls += 1
        result = json.dumps({"choices": [{"message": {"content": json.dumps({"element_ref": ref})},
                                          "finish_reason": "stop"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)


def probe(root):
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    exe = root / "BarProbe.exe"
    subprocess.run([str(framework / "csc.exe"), "/nologo", "/target:winexe", "/platform:x64", f"/out:{exe}",
                    "/win32manifest:desktop/application.manifest", "/debug",
                    *[f"/r:{framework}/WPF/{lib}.dll" for lib in ("WindowsBase", "PresentationCore", "PresentationFramework")],
                    f"/r:{framework}/System.Xaml.dll", str(Path(__file__).with_name("BarProbe.cs"))], check=True)
    runtime = root / "hub-runtime.json"
    with HTTPServer(("127.0.0.1", 0), Planner) as server, hub(root / "profile", runtime):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/chat/completions"
        proc = subprocess.Popen([str(exe), str(root), url], env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(root),
                                GEMINI_MCP_HUB_RUNTIME_PATH=str(runtime)))
        try:
            until(lambda: (root / "ready").exists() or proc.poll() is not None)
            if (root / "failure").exists():
                raise AssertionError((root / "failure").read_text())
            bar = int((root / "ready").read_text())
            print("WDA verified, no-key gate and DPAPI round trip passed", flush=True)
            with fixture(root) as hwnd:
                rect = ctypes.wintypes.RECT()
                assert ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
                win = ctypes.WinDLL("user32", use_last_error=True)
                if not win.SetWindowPos(ctypes.c_void_p(bar), None, rect.left + 8, rect.top + 165, 0, 0, 0x15):
                    print(ctypes.get_last_error(), bar, win.IsWindow(bar), proc.poll())
                    print("window state", proc.poll(), (root / "result").read_text(encoding="utf-8") if (root / "result").exists() else "unknown")
                    raise AssertionError("Bar is not visible")
                proc.wait(timeout=25)
                print((root / "result").read_text(encoding="utf-8"))
                assert Planner.calls == 1 and (root / "events").read_text().count("increment") == 1
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(3)
            server.shutdown()


if __name__ == "__main__":
    enable_per_monitor_dpi()
    with TemporaryDirectory() as tmp:
        try:
            probe(Path(tmp))
        finally:
            if len(sys.argv) > 1:
                for image in Path(tmp).glob("*.png"):
                    shutil.copy2(image, sys.argv[1])
