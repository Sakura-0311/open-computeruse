"""Offline Windows updater guard tests; never launch OCU or use live listeners."""
from base64 import b64decode, b64encode
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from open_computeruse import __main__ as cli
from open_computeruse import updater

WORKER = Path(updater.__file__).with_name("update-worker.ps1")
BLOCK = WORKER.read_text(encoding="utf-8-sig").split(
    "# BEGIN UPDATE RUNTIME PROBE\n", 1
)[1].split("# END UPDATE RUNTIME PROBE", 1)[0]


def _powershell(script):
    encoded = b64encode(script.encode("utf-16le")).decode("ascii")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )


@pytest.mark.parametrize("status", ["running", "unknown"])
def test_cli_ignores_claimed_idle_if_runtime_is_not_proven_stopped(monkeypatch, tmp_path, status):
    monkeypatch.setattr(sys, "argv", ["open-computeruse", "update", "--yes",
                                    "--control-activity", "idle", "--install-dir", str(tmp_path)])
    verify = Mock(return_value=status)
    monkeypatch.setattr(cli, "update_runtime_status", verify)
    for name in ("fetch_latest_release", "download_and_stage_release", "spawn_detached_updater"):
        monkeypatch.setattr(cli, name, Mock(side_effect=AssertionError(name)))
    assert cli.main() == 2
    verify.assert_called_once_with(tmp_path.resolve())


@pytest.mark.parametrize("later_status", ["stopped", "running", "unknown"])
def test_cli_rechecks_before_download(monkeypatch, tmp_path, later_status):
    monkeypatch.setattr(sys, "argv", ["open-computeruse", "update", "--yes", "--install-dir", str(tmp_path)])
    monkeypatch.setattr(cli, "update_runtime_status", Mock(side_effect=["stopped", later_status]))
    monkeypatch.setattr(cli, "fetch_latest_release", Mock(return_value=SimpleNamespace(version="1000.0.0")))
    download = Mock(return_value=(tmp_path / "staging", tmp_path / "staging" / "payload"))
    launch = Mock()
    monkeypatch.setattr(cli, "download_and_stage_release", download)
    monkeypatch.setattr(cli, "spawn_detached_updater", launch)
    assert cli.main() == (0 if later_status == "stopped" else 2)
    assert download.called == launch.called == (later_status == "stopped")


def _endpoint_config(port):
    return json.dumps({"bind_host": "127.0.0.1", "bind_port": port,
                       "tunnel_host": "127.0.0.1", "tunnel_port": 18001, "path": "/mcp"})


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
@pytest.mark.parametrize(
    "powershell_fixture,expected",
    [
        ("", "stopped"),
        ("$listen=17331", "running"),
        (r"$exepath='C:\ocu\app\.venv\Scripts\python.exe'", "running"),
        (r"$exepath='C:\ocu\app\opencomputeruse.exe'", "running"),
        (r"$exepath='C:\ocu\app\Open Computer Use.exe'", "running"),
        (r"$exepath='C:\ocu\app-sibling\python.exe'", "stopped"),
        ("$unreadable=$true", "unknown"),
        ("$broken=$true", "unknown"),
        (r"$exepath='C:\ocu\app\.venv\Scripts\python.exe'; $caller=42", "stopped"),
    ],
)
def test_shared_probe_classifies_synthetic_listener_or_process(tmp_path, powershell_fixture, expected):
    (tmp_path / "mcp-endpoint.json").write_text(_endpoint_config(17331), encoding="ascii")
    # Real safe path parsing for a custom configured listener; the process
    # fixtures use the same install root for path containment.
    root_expr = "'" + str(tmp_path).replace("'", "''") + "'"
    fixtures = r"""
$ErrorActionPreference='Stop'
function Get-UpdateTcpListeners() { if ($listen) { [pscustomobject]@{Port=$listen} } }
function Get-CimInstance() {
    [CmdletBinding()]
    param([string]$ClassName, [string]$Filter, [string[]]$Property)
    if ($broken) { throw 'mock process provider error' }
    if ($unreadable -or $exepath) {
        $path = if ($exepath) { $exepath.Replace('C:\ocu\app', $fixtureRoot) } else { $null }
        [pscustomobject]@{ProcessId=42;ParentProcessId=7;ExecutablePath=$path}
    }
}
"""
    result = _powershell(BLOCK + fixtures + f"\n$fixtureRoot={root_expr}\n$caller=0\n" +
                         powershell_fixture + "\nGet-UpdateRuntimeStatus $fixtureRoot $caller")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected



@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
@pytest.mark.parametrize(
    "root_config,fallback_config,synthetic_port,expected",
    [
        (_endpoint_config(17331), _endpoint_config(8001), 8001, "stopped"),
        ("\ufeff" + _endpoint_config(17331), _endpoint_config(8001), 8001, "stopped"),
        (_endpoint_config(17331).encode("utf-16"), _endpoint_config(8001), 8001, "unknown"),
        (_endpoint_config(17331), _endpoint_config(8001), 17331, "running"),
        (_endpoint_config(17331), "{invalid fallback", 8001, "stopped"),
        (None, _endpoint_config(17331), 17331, "running"),
        (None, _endpoint_config(17331), 8001, "stopped"),
        (None, None, 8001, "running"),
        (None, None, 17331, "stopped"),
        ("{invalid root", _endpoint_config(8001), 8001, "unknown"),
        ('{"bind_port": 17331}', _endpoint_config(8001), 8001, "unknown"),
        (f"[{_endpoint_config(17331)}]", _endpoint_config(8001), 8001, "unknown"),
        (_endpoint_config(18001), _endpoint_config(8001), 8001, "unknown"),
        (None, "{invalid fallback", 8001, "unknown"),
    ],
)
def test_shared_probe_uses_only_the_effective_endpoint(tmp_path, root_config,
                                                        fallback_config, synthetic_port, expected):
    if root_config is not None:
        raw = root_config if isinstance(root_config, bytes) else root_config.encode("utf-8")
        (tmp_path / "mcp-endpoint.json").write_bytes(raw)
    if fallback_config is not None:
        package = tmp_path / "src" / "open_computeruse"
        package.mkdir(parents=True)
        (package / "mcp-endpoint.json").write_text(fallback_config, encoding="ascii")
    root_expr = "'" + str(tmp_path).replace("'", "''") + "'"
    fixtures = f"""
$ErrorActionPreference='Stop'
function Get-UpdateTcpListeners() {{ [pscustomobject]@{{Port={synthetic_port}}} }}
function Get-CimInstance() {{ @() }}
Get-UpdateRuntimeStatus {root_expr}
"""
    result = _powershell(BLOCK + fixtures)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_preflight_uses_shared_probe_and_fails_closed_on_query_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(updater.sys, "platform", "win32")
    invoke = Mock(return_value=SimpleNamespace(stdout="stopped\r\n"))
    monkeypatch.setattr(updater.subprocess, "run", invoke)
    root = tmp_path / "user's installation"
    assert updater.update_runtime_status(root) == "stopped"
    command, = invoke.call_args.args
    code = b64decode(command[-1]).decode("utf-16le")
    assert BLOCK in code
    assert b64encode(str(root).encode("utf-16le")).decode("ascii") in code
    invoke.side_effect = subprocess.TimeoutExpired(command, 15)
    assert updater.update_runtime_status(root) == "unknown"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
@pytest.mark.parametrize("status", ["running", "unknown", "stopped"])
def test_detached_worker_rechecks_after_handoff_before_replacement(tmp_path, status):
    install = tmp_path / "installed"
    install.mkdir()
    (install / "probe.txt").write_text("original", encoding="ascii")
    staging = tmp_path / "stage"
    payload = staging / "payload"
    payload.mkdir(parents=True)
    (payload / "probe.txt").write_text("updated", encoding="ascii")
    log = tmp_path / "update.log"
    script = updater._build_worker_script(
        target_pid=2147483647, install_dir=install, staging_dir=staging,
        payload_dir=payload, backup_dir=staging / "backup", log_path=log,
        restart_exe=None, restart_args=[],
    )
    marker = "# END UPDATE RUNTIME PROBE"
    # Replace live process/listener checks with an inert transition fixture.
    script = script.replace(marker, marker + "\nfunction Get-InstallExeProcs() {}\nfunction Get-Process() {}\n"
                            f"function Get-UpdateRuntimeStatus() {{ return '{status}' }}")
    worker = tmp_path / "update-worker.ps1"
    worker.write_text(script, encoding="utf-8-sig")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(worker)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    observed = (install / "probe.txt").read_text(encoding="ascii")
    if status == "stopped":
        assert result.returncode == 0, result.stderr
        assert observed == "updated"
    else:
        assert result.returncode == 6, result.stderr
        assert observed == "original"
        assert "no installation files changed" in log.read_text(encoding="utf-8")
