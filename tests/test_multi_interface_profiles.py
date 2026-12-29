"""Multi-interface instance registry, profile store, ProfileGuard and credential tests."""
from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
import threading

import pytest

from open_computeruse import instance_identity

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows desktop connector")


@pytest.fixture(scope="module")
def fixture_exe(tmp_path_factory):
    exe = tmp_path_factory.mktemp("multi-profiles") / "MultiProfiles.exe"
    result = subprocess.run([
        str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
        "/codepage:65001", "/utf8output", f"/out:{exe}",
        f"/reference:{CSC.parent / 'System.Web.Extensions.dll'}",
        str(ROOT / "desktop/AppPaths.cs"),
        *map(str, sorted((ROOT / "desktop").glob("LocalAgentConnector*.cs"))),
        str(ROOT / "tests/fixtures/multi_interface_profiles_fixture.cs"),
        str(ROOT / "tests/fixtures/multi_interface_step4_fixture.cs"),
    ], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return exe


@pytest.fixture(scope="module")
def run_result(fixture_exe, tmp_path_factory):
    root = tmp_path_factory.mktemp("multi-profiles-run")
    env = dict(
        os.environ,
        GEMINI_MCP_STATE_DIR=str(root / "metadata"),
        OCU_LOCAL_STDIO_ROOT=str(root),
        S4_PYTHON_EXE=sys.executable,
    )
    result = subprocess.run(
        [str(fixture_exe), str(root)],
        env=env, cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK all" in result.stdout
    line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT "))
    summary = json.loads(line[len("RESULT "):])
    return root, summary


def test_registry_in1_http_derivation_matches_python(run_result):
    _, summary = run_result
    fp = summary["codex_fp"]
    assert len(fp) == 64
    expected = instance_identity.local_credential("gcu-fal.master-token", "codex", fp)
    assert summary["in1_http_derived"] == expected
    expected_mac = hmac.new(
        b"gcu-fal.master-token",
        f"ocu/instance/v1/codex/{fp}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert summary["in1_http_derived"] == f"gcu-fal.in1.codex.{fp}.{expected_mac}"


def test_metadata_json_readable_by_backend_profile_name(run_result):
    _, summary = run_result
    state_dir = Path(summary["state_dir"])
    assert instance_identity.profile_name(state_dir, "claude-code", summary["cc_profile"]) == "CC 多开 A"
    record = json.loads(Path(summary["cc_store_file"]).read_text(encoding="utf-8"))
    assert record["schema_version"] == 1
    assert record["kind"] == "claude-code"
    assert record["manual"] is True
    assert hashlib.sha256(
        ("ocu/instance/v1/claude-code/" + record["isolation_root"].upper()).encode("utf-8")
    ).hexdigest() == summary["cc_profile"]


def test_secret_file_passes_python_strict_loader(run_result):
    _, summary = run_result
    secret_path = Path(summary["cc_secret_path"])
    payload = instance_identity.load_secret_file(secret_path, state_dir=summary["state_dir"])
    assert payload["schema_version"] == 1
    assert payload["kind"] == "claude-code"
    assert payload["profile"] == summary["cc_profile"]
    assert payload["credential"] == summary["cc_credential"]
    assert Path(payload["state_dir"]) == Path(summary["cc_state_dir"])
    assert Path(payload["coordination_db"]) == Path(summary["cc_db"])
    binding = instance_identity.stdio_binding({
        "OCU_AGENT_KIND": "claude-code",
        "OCU_INSTANCE_PROFILE": payload["profile"],
        "OCU_INSTANCE_CREDENTIAL": payload["credential"],
    })
    assert binding is not None
    assert binding.kind == "claude-code" and binding.profile == summary["cc_profile"]


def test_apply_cli_passthrough_and_safe_mode_no_we_contract():
    cli_text = (ROOT / "desktop/LocalAgentConnector.Cli.cs").read_text(encoding="utf-8")
    assert 'pair.Key == "env" || pair.Key == "environment"' in cli_text
    assert 'field.Key != "env" && field.Key != "environment"' in cli_text
    assert "headers" in cli_text and "oauth" in cli_text
    for rel in (
        "desktop/LocalAgentConnector.cs",
        "desktop/LocalAgentConnector.Profiles.cs",
        "desktop/LocalAgentConnector.TestConnection.cs",
        "desktop/LocalAgentConnector.Formats.cs",
        "desktop/LocalAgentConnector.Cli.cs",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "我们" not in src, rel


def _run_wire_probe(fixture_exe, root: Path, parent_token: str, server_parent: str):
    iso_root = root / "http-probe-codex-home"
    iso_root.mkdir(parents=True, exist_ok=True)
    cfg = iso_root / "config.toml"
    cfg.write_text('model = "gpt-5"\n', encoding="utf-8")

    pattern = re.compile(r"\Agcu-fal\.in1\.([a-z0-9-]+)\.([0-9a-f]{64})\.([0-9a-f]{64})\Z")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            auth = self.headers.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
            match = pattern.match(token)
            allowed = False
            if match:
                kind, profile, signature = match.groups()
                expected_sig = hmac.new(
                    server_parent.encode("utf-8"),
                    f"ocu/instance/v1/{kind}/{profile}".encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                allowed = hmac.compare_digest(signature, expected_sig)
            if not allowed:
                body = b'{"error":"unauthorized"}'
                self.send_response(401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            length = int(self.headers.get("Content-Length", "0"))
            msg = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            method = msg.get("method")
            if method == "initialize":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
            elif method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            elif method == "tools/list":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"tools": [{"name": "get_status"}]}}
            elif method == "tools/call":
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"content": [{"type": "text", "text": "ok"}], "isError": False}}
            else:
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": "nf"}}
            data = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/mcp"
    try:
        env = dict(
            os.environ,
            GEMINI_MCP_STATE_DIR=str(root / "metadata"),
            OCU_LOCAL_STDIO_ROOT=str(root),
            S4_PYTHON_EXE=sys.executable,
        )
        result = subprocess.run(
            [str(fixture_exe), "http-probe", str(root), str(iso_root), parent_token, url],
            env=env, cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        )
        return result, cfg.read_text(encoding="utf-8")
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(os.name != "nt", reason="Windows connector")
def test_in1_http_probe_sends_derived_token_over_wire(fixture_exe, tmp_path_factory):
    root = tmp_path_factory.mktemp("in1-http-wire")
    parent = "gcu-fal.s4-wire-parent"
    result, text = _run_wire_probe(fixture_exe, root, parent, parent)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "HTTP_PROBE_OK" in result.stdout
    assert "HTTP_PROBE_CONTAINS_PARENT=False" in result.stdout
    m = re.search(r"HTTP_PROBE_DERIVED=(gcu-fal\.in1\.codex\.[0-9a-f]{64}\.[0-9a-f]{64})", result.stdout)
    assert m, result.stdout
    derived = m.group(1)
    fp = derived.split(".")[3]
    assert derived == instance_identity.local_credential(parent, "codex", fp)
    assert f"Bearer {derived}" in text and parent not in text


def test_in1_http_probe_rejects_wrong_derived_credential(fixture_exe, tmp_path_factory):
    root = tmp_path_factory.mktemp("in1-http-wire-401")
    result, text = _run_wire_probe(fixture_exe, root, "gcu-fal.parent-A", "gcu-fal.parent-B")
    assert result.returncode != 0
    assert "HTTP_PROBE_OK" not in result.stdout
    assert "gcu-fal.parent-A" not in text

@pytest.mark.skipif(os.name != "nt", reason="Windows connector")
def test_manual_registration_rejects_empty_and_non_marker_dirs(run_result):
    _, summary = run_result
    assert summary["manual_marker_negative_cases"] == 6


@pytest.mark.skipif(os.name != "nt", reason="Windows connector")
def test_single_default_instance_safe_mode_local_http_refused(run_result):
    _, summary = run_result
    assert summary["single_safe_mode_refused"] is True
