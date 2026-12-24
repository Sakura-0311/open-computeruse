"""Tests the update file transaction inside synthetic directories only."""

from pathlib import Path
import json
import os
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKER = (ROOT / "src/open_computeruse/update-worker.ps1").read_text(encoding="utf-8-sig")
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Win32 file transaction")


def _ps(value):
    return "'" + str(value).replace("'", "''") + "'"


@pytest.mark.parametrize("scenario, exit_code", [
    ("canonical", 0), ("legacy", 0), ("launch_failure", 1),
    ("invalid_alias", 1), ("outside_desktop", 1), ("missing_payload", 1),
    ("hardlink", 1), ("redirected_desktop", 1),
])
def test_desktop_entry_transaction(tmp_path, scenario, exit_code):
    install = tmp_path / "install"
    desktop = tmp_path / "synthetic-desktop"
    stage = tmp_path / "stage"
    payload = stage / "payload"
    for directory in (install, payload):
        directory.mkdir(parents=True)
    if scenario == "redirected_desktop":
        target = tmp_path / "synthetic-junction-target"
        target.mkdir()
        cmd = "New-Item -ItemType Junction -Path " + _ps(desktop) + " -Target " + _ps(target)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, check=True, timeout=15)
    else:
        desktop.mkdir()
    canonical = "opencomputeruse.exe"
    alias = "Gemini MCP.exe" if scenario in ("legacy", "launch_failure") else canonical
    if scenario == "invalid_alias":
        alias = "Other.exe"
    entry = (tmp_path if scenario == "outside_desktop" else desktop) / alias
    installed_exe = install / canonical
    installed_exe.write_bytes(b"old installed exe")
    entry.write_bytes(b"old desktop exe")
    if scenario == "hardlink":
        os.link(entry, desktop / "secondary-link.exe")
    outside = tmp_path / "unrelated.txt"
    outside.write_bytes(b"untouched")
    if scenario != "missing_payload":
        (payload / canonical).write_bytes(b"official replacement")
    (payload / "component.txt").write_bytes(b"new component")
    marker = tmp_path / "launch.txt"
    log = tmp_path / "update.log"
    variables = {
        "InstallDir": install, "PayloadDir": payload, "StagingDir": stage,
        "BackupDir": stage / "backup", "LogPath": log,
        "RestartExe": entry, "DesktopEntry": entry, "SyntheticDesktop": desktop,
        "LaunchMarker": marker,
    }
    shim = """
$TargetPid=2147483647
$TimeoutSec=2
$RestartArgs=@()
$PreservedDirs=@('.state')
$PreservedFiles=@()
$PreservedSuffixes=@()
function Get-CimInstance { param($Filter, $ErrorAction, $ClassName, $Property) return @() }
function Start-Process {
    param($FilePath, $WorkingDirectory, [switch]$PassThru, $ArgumentList)
    if ($FilePath -ne $DesktopEntry) { throw 'Wrong restart entry' }
    if ([IO.File]::ReadAllText($FilePath) -ne 'official replacement') { throw 'Started old payload' }
    [IO.File]::WriteAllText($LaunchMarker, $FilePath)
    FAIL_LAUNCH
    return $null
}
""".replace("FAIL_LAUNCH", "throw 'synthetic restart failure'" if scenario == "launch_failure" else "")
    desktop_lookup = "[Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)"
    assert WORKER.count(desktop_lookup) == 1
    worker_script = WORKER.replace(desktop_lookup, "$SyntheticDesktop").replace(
        "return [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()",
        "return @()")
    worker = stage / "update-worker.ps1"
    header = "param([switch]$RecoverOnly)\n" + "\n".join(
        "$" + name + "=" + _ps(value) for name, value in variables.items())
    worker.write_text(header + shim + worker_script, encoding="utf-8-sig")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(worker)], capture_output=True, text=True, errors="replace", timeout=45)
    assert proc.returncode == exit_code, (proc.stdout, proc.stderr, log.read_text() if log.exists() else "")
    if scenario in ("invalid_alias", "outside_desktop"):
        assert "Refusing unsupported desktop update entry" in proc.stderr
    elif scenario == "redirected_desktop":
        assert "Redirected update path refused" in proc.stderr
    else:
        assert log.is_file()
    assert outside.read_bytes() == b"untouched"
    if exit_code == 0:
        assert installed_exe.read_bytes() == entry.read_bytes() == b"official replacement"
        assert marker.read_text() == str(entry)
        recovery = install / ".state/update-recovery"
        assert (recovery / "desktop-entry.backup").read_bytes() == b"old desktop exe"
        journal = json.loads((recovery / "journal-verified.json").read_text())
        assert [row["desktopEntry"] for row in journal if row.get("desktopEntry")] == [str(entry)]
        check = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(recovery / "Recover.ps1"), "-RecoverOnly"], capture_output=True,
            text=True, errors="replace", timeout=45)
        assert check.returncode == 0, (check.stdout, check.stderr)
        assert "Verified installation check passed" in check.stdout
        assert entry.read_bytes() == b"official replacement"
    else:
        assert installed_exe.read_bytes() == b"old installed exe"
        assert entry.read_bytes() == b"old desktop exe"
        assert not (install / "component.txt").exists()
        assert marker.exists() == (scenario == "launch_failure")


@pytest.mark.parametrize("change, expected", [
    ("missing_optional", 0),
    ("active_optional", 0),
    ("changed_active", 5),
    ("missing_active", 5),
    ("changed_optional", 5),
    ("redirected_optional", 5),
    ("missing_core", 5),
    ("changed_core", 5),
    ("pending_missing_optional", 1),
])
def test_later_install_update_checks_previous_desktop_entry(tmp_path, change, expected):
    install = tmp_path / "install"
    desktop = tmp_path / "synthetic-desktop"
    install.mkdir()
    desktop.mkdir()
    canonical = "opencomputeruse.exe"
    installed = install / canonical
    entry = desktop / "Gemini MCP.exe"
    installed.write_bytes(b"old installed exe")
    entry.write_bytes(b"old desktop exe")
    marker = tmp_path / "launch.txt"
    log = tmp_path / "update.log"
    recovery = install / ".state/update-recovery"

    def invoke(stage_name, version, desktop_entry):
        stage = tmp_path / stage_name
        payload = stage / "payload"
        payload.mkdir(parents=True)
        (payload / canonical).write_text(version)
        (payload / "component.txt").write_text(version)
        variables = {
            "InstallDir": install, "PayloadDir": payload, "StagingDir": stage,
            "BackupDir": stage / "backup", "LogPath": log,
            "RestartExe": desktop_entry or installed, "DesktopEntry": desktop_entry or "",
            "SyntheticDesktop": desktop, "LaunchMarker": marker, "Version": version,
        }
        script = "param([switch]$RecoverOnly)\n" + "\n".join(
            "$" + key + "=" + _ps(value) for key, value in variables.items())
        script += """
$TargetPid=2147483647
$TimeoutSec=2
$RestartArgs=@()
$PreservedDirs=@('.state')
$PreservedFiles=@()
$PreservedSuffixes=@()
function Get-CimInstance { param($Filter, $ErrorAction, $ClassName, $Property) return @() }
function Start-Process {
    param($FilePath, $WorkingDirectory, [switch]$PassThru, $ArgumentList)
    if ($FilePath -ne $RestartExe) { throw 'Wrong restart entry' }
    if ([IO.File]::ReadAllText($FilePath) -ne $Version) { throw 'Started old payload' }
    [IO.File]::WriteAllText($LaunchMarker, $FilePath)
    return $null
}
"""
        script += WORKER.replace(
            "[Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)",
            "$SyntheticDesktop").replace(
            "return [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()",
            "return @()")
        worker = stage / "update-worker.ps1"
        worker.write_text(script, encoding="utf-8-sig")
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(worker)], capture_output=True, text=True, errors="replace", timeout=45)

    first = invoke("stage-first", "first upgrade", entry)
    assert first.returncode == 0, (first.stdout, first.stderr)
    assert marker.read_text() == str(entry)
    assert installed.read_text() == entry.read_text() == "first upgrade"
    verified = recovery / "journal-verified.json"
    assert verified.is_file()

    if change in ("missing_optional", "missing_active", "pending_missing_optional", "redirected_optional"):
        entry.unlink()
    if change in ("changed_optional", "changed_active"):
        entry.write_bytes(b"changed desktop exe")
    if change == "redirected_optional":
        target = tmp_path / "empty-target"
        target.mkdir()
        cmd = "New-Item -ItemType Junction -Path " + _ps(entry) + " -Target " + _ps(target)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, check=True, timeout=15)
    core = install / "component.txt"
    if change == "missing_core":
        core.unlink()
    if change == "changed_core":
        core.write_bytes(b"changed core")
    if change == "pending_missing_optional":
        verified.rename(recovery / "journal.json")
    marker.unlink()

    active = change in ("active_optional", "changed_active", "missing_active")
    second = invoke("stage-second", "second upgrade", entry if active else None)
    assert second.returncode == expected, (second.stdout, second.stderr, log.read_text())
    if expected == 0:
        assert marker.read_text() == str(entry if active else installed)
        assert installed.read_text() == core.read_text() == "second upgrade"
        if active:
            assert entry.read_text() == "second upgrade"
        else:
            assert not entry.exists()
            assert not any(row.get("desktopEntry") for row in json.loads(verified.read_text()))
    elif change == "pending_missing_optional":
        assert not marker.exists()
        assert installed.read_bytes() == b"old installed exe"
        assert entry.read_bytes() == b"old desktop exe"
        assert not core.exists()
        assert not (recovery / "journal.json").exists()
    else:
        assert not marker.exists()
        assert installed.read_text() == "first upgrade"
        assert (recovery / "journal-previous.json").is_file()
        if change in ("changed_optional", "changed_active"):
            assert entry.read_bytes() == b"changed desktop exe"
        if change == "missing_active":
            assert not entry.exists()
        if change == "redirected_optional":
            assert entry.is_dir() and not list(target.iterdir())
