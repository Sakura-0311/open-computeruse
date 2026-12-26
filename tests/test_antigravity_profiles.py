"""Isolated current-user profile fixtures. No WMI, real homes, or installed clients."""
from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest


ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows desktop connector")


@pytest.fixture(scope="module")
def fixture_exe(tmp_path_factory):
    exe = tmp_path_factory.mktemp("ag-connector") / "Profiles.exe"
    result = subprocess.run([
        str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
        "/codepage:65001", "/utf8output", f"/out:{exe}",
        f"/reference:{CSC.parent / 'System.Web.Extensions.dll'}",
        str(ROOT / "desktop/AppPaths.cs"),
        *map(str, sorted((ROOT / "desktop").glob("LocalAgentConnector*.cs"))),
        str(ROOT / "tests/fixtures/antigravity_profiles_fixture.cs"),
    ], capture_output=True, encoding="utf-8", errors="replace", timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


@pytest.fixture
def profiles(tmp_path):
    paths = []
    for account in ("acc1", "acc2", "acc3"):
        folder = tmp_path / "Sandbox Accounts" / account
        (folder / "User Data").mkdir(parents=True)
        config = folder / "home/.gemini/config/mcp_config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"preserve": account, "mcpServers": {}}), encoding="utf-8")
        paths.append(config)
    return paths


def _run(exe, root, mode, *extra):
    result = subprocess.run([str(exe), str(root), mode, *extra],
        env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(root / "metadata"), OCU_LOCAL_STDIO_ROOT=str(root)),
        cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK " + mode in result.stdout


def test_running_offline_dedup_and_persistent_rename(fixture_exe, tmp_path, profiles):
    _run(fixture_exe, tmp_path, "discover")
    records = list((tmp_path / "metadata/antigravity-profiles").glob("*.json"))
    assert len(records) == 3
    for path in records:
        record = json.loads(path.read_text(encoding="utf-8"))
        assert path.stem == hashlib.sha256(record["home"].upper().encode()).hexdigest()
        assert record["display_name"] == "反重力 " + Path(record["home"]).parent.name


def test_selection_mismatch_unknown_mapping_and_hardlink_refused(fixture_exe, tmp_path, profiles):
    originals = [p.read_bytes() for p in profiles]
    os.link(profiles[2], tmp_path / "other-config.json")
    _run(fixture_exe, tmp_path, "guard")
    assert [p.read_bytes() for p in profiles] == originals


def test_three_profile_config_backup_probe_and_rotation(fixture_exe, tmp_path, profiles):
    profile = hashlib.sha256(str(profiles[1].parents[2]).upper().encode()).hexdigest()
    mac = hmac.digest(b"test-master-local", ("ocu/antigravity/v1/" + profile).encode("ascii"), "sha256").hex()
    expected = f"Bearer gcu-fal.ag1.{profile}.{mac}"
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("Authorization") != expected:
                self.send_error(401)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = request["method"]
            calls.append(method)
            result = {
                "initialize": {"protocolVersion": "2025-03-26", "capabilities": {}},
                "notifications/initialized": {},
                "tools/list": {"tools": [{"name": "get_status"}]},
                "tools/call": {"content": [{"type": "text", "text": "ok"}]},
            }[method]
            body = json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            _run(fixture_exe, tmp_path, "configure", f"http://127.0.0.1:{server.server_port}/mcp")
        finally:
            server.shutdown()
            worker.join(timeout=5)
    assert calls == ["initialize", "notifications/initialized", "tools/list", "tools/call"]
    for index, config in enumerate(profiles, 1):
        record = json.loads(config.read_text(encoding="utf-8"))
        assert record["preserve"] == f"acc{index}"
        assert ("open-computeruse" in record["mcpServers"]) == (index == 1)
