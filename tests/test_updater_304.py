"""Offline regression tests for UpdateManager 304 Not Modified and schema parity."""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows desktop updater only")
class Updater304Tests(unittest.TestCase):
    def test_304_stub_roundtrip_and_sandbox_worker(self):
        repo = "Sakura-0311/open-computeruse"
        tag = "v99.2.0"
        asset = "Release-v99.2.0-win64-en-US.zip"
        prefix = f"https://github.com/{repo}/releases/download/{tag}/"
        payload_bytes = json.dumps({
            "tag_name": tag,
            "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "assets": [
                {"name": asset, "browser_download_url": f"{prefix}{asset}"},
                {"name": "SHA256SUMS.txt", "browser_download_url": f"{prefix}SHA256SUMS.txt"},
            ],
        }).encode("utf-8")
        etag = '"v99-2-0-etag"'
        requests_log: list[dict[str, str | None]] = []
        state = {"count": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                inm = self.headers.get("If-None-Match")
                requests_log.append({"path": self.path, "inm": inm})
                state["count"] += 1
                if self.path == "/empty-cache-304":
                    self.send_response(304)
                    self.end_headers()
                    return
                if inm == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(payload_bytes)))
                self.end_headers()
                self.wfile.write(payload_bytes)

            def log_message(self, format, *args):  # noqa: A002
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            exe = Path(os.environ.get("OCU_TEST_UPDATER_EXE", str(ROOT / "opencomputeruse.exe")))
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                appdata = root / "appdata"
                install_dir = root / "install"
                install_dir.mkdir(parents=True)
                (install_dir / ".state").mkdir()
                (install_dir / ".state" / "config.toml").write_text("keep = true\n", encoding="utf-8")
                (install_dir / "mcp-endpoint.json").write_text(json.dumps({
                    "bind_host": "127.0.0.1",
                    "bind_port": 58991,
                    "tunnel_host": "127.0.0.1",
                    "tunnel_port": 58992,
                    "path": "/mcp",
                }), encoding="utf-8")
                (install_dir / "app.bin").write_bytes(b"fake-421")
                (install_dir / "version.txt").write_text("4.2.1", encoding="utf-8")
                payload_dir = root / "payload"
                payload_dir.mkdir()
                (payload_dir / "app.bin").write_bytes(b"fake-422")
                (payload_dir / "version.txt").write_text("4.2.2", encoding="utf-8")
                zip_path = root / "payload.zip"
                with zipfile.ZipFile(zip_path, "w") as zf:
                    zf.write(payload_dir / "app.bin", "pkg/app.bin")
                    zf.write(payload_dir / "version.txt", "pkg/version.txt")

                ps = root / "test_304.ps1"
                ps.write_text(r"""
param([string]$Assembly,[string]$InstallDir,[string]$ApiBase,[string]$ZipPath,[string]$WorkDir)
$ErrorActionPreference = 'Stop'
$asm = [Reflection.Assembly]::LoadFile($Assembly)
$type = $asm.GetType('OpenComputerUseDesktop.UpdateManager')
$instance = [Reflection.BindingFlags]'Instance,NonPublic'
$env:GEMINI_MCP_GITHUB_REPO = 'Sakura-0311/open-computeruse'
$mgr = [Activator]::CreateInstance($type, $instance, $null, @($InstallDir), $null)
$check = $type.GetMethod('CheckApiOnce', $instance)
$save = $type.GetMethod('SaveCachedSnapshot', $instance)
$load = $type.GetMethod('LoadCachedSnapshot', $instance)
$build304 = $type.GetMethod('BuildNotModifiedSnapshot', $instance)

function Assert([bool]$cond, [string]$msg) { if (-not $cond) { throw "Assertion failed: $msg" } }

$apiUrl = "$ApiBase/releases/latest"
$empty = $load.Invoke($mgr, @())

# 1st call: 200 OK
$s1 = $check.Invoke($mgr, @($apiUrl, $empty, 'en-US', [long]1000))
Assert ($s1.LatestVersion -eq '99.2.0') 's1 version'
Assert ($s1.TagName -eq 'v99.2.0') 's1 tag_name'
Assert ($s1.ReleaseSource -eq $apiUrl) 's1 release_source'
Assert (-not $s1.NotModified) 's1 not_modified false'
$save.Invoke($mgr, @($s1)) | Out-Null

# Confirm JSON schema parity with updater.py
$userDataDir = [string]$type.GetProperty('UserDataDir', $instance).GetValue($mgr, $null)
$stateFile = Join-Path $userDataDir 'update-state.json'
Assert (Test-Path -LiteralPath $stateFile) "state file saved at $stateFile"
$rawJson = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
Assert ($rawJson.tag_name -eq 'v99.2.0') 'json tag_name'
Assert ($rawJson.release_source -eq $apiUrl) 'json release_source'

# Reload cached snapshot
$loaded = $load.Invoke($mgr, @())
Assert ($loaded.TagName -eq 'v99.2.0') 'loaded tag_name'
Assert ($loaded.ReleaseSource -eq $apiUrl) 'loaded release_source'
Assert ($loaded.ETag -eq '"v99-2-0-etag"') 'loaded etag'

# 2nd call: 304 Not Modified
$s2 = $check.Invoke($mgr, @($apiUrl, $loaded, 'en-US', [long]2000))
Assert ($s2.NotModified) 's2 not_modified true'
Assert ($s2.LastCheckedAt -eq 2000) 's2 refreshed last_checked_at'
Assert ($s2.LatestVersion -eq '99.2.0') 's2 latest_version preserved'
Assert ($s2.ZipUrl -eq $s1.ZipUrl) 's2 zip_url preserved'
Assert ($s2.Sha256Url -eq $s1.Sha256Url) 's2 sha256_url preserved'
Assert ($s2.TagName -eq 'v99.2.0') 's2 tag_name preserved'
Assert ($s2.ReleaseSource -eq $apiUrl) 's2 release_source preserved'
$save.Invoke($mgr, @($s2)) | Out-Null

# 3rd call: consecutive 304
$loaded2 = $load.Invoke($mgr, @())
$s3 = $check.Invoke($mgr, @($apiUrl, $loaded2, 'en-US', [long]3000))
Assert ($s3.NotModified) 's3 not_modified true'
Assert ($s3.LastCheckedAt -eq 3000) 's3 refreshed last_checked_at'

# BuildNotModifiedSnapshot rejects empty cache
$rejectedEmpty = $false
try { $build304.Invoke($mgr, @($empty, $apiUrl, [long]4000, 'en-US')) | Out-Null } catch {
  $ex = $_.Exception
  while ($ex) {
    if ($ex -is [IO.InvalidDataException]) { $rejectedEmpty = $true; break }
    $ex = $ex.InnerException
  }
}
Assert $rejectedEmpty 'empty cache 304 rejected'

# Empty cache over HTTP 304 rejected
$rejectedHttpEmpty = $false
try { $check.Invoke($mgr, @("$ApiBase/empty-cache-304", $empty, 'en-US', [long]4001)) | Out-Null } catch {
  $ex = $_.Exception
  while ($ex) {
    if ($ex -is [IO.InvalidDataException]) { $rejectedHttpEmpty = $true; break }
    $ex = $ex.InnerException
  }
}
Assert $rejectedHttpEmpty 'http empty cache 304 rejected'

# Mismatched ReleaseSource does NOT send If-None-Match (stub returns 200)
$other = $load.Invoke($mgr, @())
$other.ReleaseSource = 'https://api.github.com/repos/other/repo/releases/latest'
$s4 = $check.Invoke($mgr, @($apiUrl, $other, 'en-US', [long]5000))
Assert (-not $s4.NotModified) 'mismatched release_source did not send etag'

# Sandbox update-worker.ps1 replacement test preserving .state
$stream = $asm.GetManifestResourceStream('OpenComputerUseDesktop.update-worker.ps1')
Assert ($null -ne $stream) 'embedded update-worker.ps1 exists'
$sr = New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8)
$workerBody = $sr.ReadToEnd()
$sr.Dispose()
$stream.Dispose()
$extractDir = Join-Path $WorkDir 'extracted'
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $extractDir)
$pkgDir = Join-Path $extractDir 'pkg'
$backupDir = Join-Path $WorkDir 'backup'
$logPath = Join-Path $WorkDir 'worker.log'
$dummy = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c exit 0' -PassThru -WindowStyle Hidden
$dummy.WaitForExit()
$script = @"
param([switch]`$RecoverOnly)
`$ErrorActionPreference = 'Stop'
`$TargetPid = $($dummy.Id)
`$InstallDir = '$($InstallDir.Replace("'","''"))'
`$PayloadDir = '$($pkgDir.Replace("'","''"))'
`$StagingDir = '$($WorkDir.Replace("'","''"))'
`$BackupDir = '$($backupDir.Replace("'","''"))'
`$LogPath = '$($logPath.Replace("'","''"))'
`$RestartExe = ''
`$PreservedDirs = @('.git', '.state', '.venv', '.venv-external-attempt', 'dist', 'work')
`$PreservedFiles = @('policy.json', 'mcp-endpoint.json', 'oauth-clients.json', 'oauth-access-tokens.json', 'tunnel-extension.json', 'custom-domain.json', '.env')
`$PreservedSuffixes = @('.dpapi', '.log', '.key', '.pem', '.sqlite', '.sqlite3', '.db')
`$DesktopEntry = ''
`$RestartArgs = @()
`$TimeoutSec = 10
$workerBody
"@
$workerPath = Join-Path $WorkDir 'run-worker.ps1'
[IO.File]::WriteAllText($workerPath, $script, [Text.UTF8Encoding]::new($true))
& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $workerPath
Assert ($LASTEXITCODE -eq 0) "worker exit=$LASTEXITCODE"
Assert ((Get-Content (Join-Path $InstallDir 'version.txt') -Raw).Trim() -eq '4.2.2') 'worker replaced version.txt'
Assert ((Get-Content (Join-Path $InstallDir 'app.bin') -Raw).Trim() -eq 'fake-422') 'worker replaced app.bin'
Assert ((Get-Content (Join-Path $InstallDir '.state\config.toml') -Raw).Trim() -eq 'keep = true') 'worker preserved .state'
Write-Output 'OK'
""", encoding="utf-8")
                env = dict(os.environ)
                env["GEMINI_MCP_STATE_DIR"] = str(appdata)
                env["LOCALAPPDATA"] = str(appdata)
                env["APPDATA"] = str(root / "roaming")
                env["NO_PROXY"] = "127.0.0.1,localhost"
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                     "-File", str(ps), str(exe.resolve()), str(install_dir), f"http://127.0.0.1:{port}",
                     str(zip_path), str(root / "worker_stage")],
                    env=env, text=True, capture_output=True, timeout=90,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("OK", proc.stdout)
                self.assertEqual(requests_log[0]["inm"], None)
                self.assertEqual(requests_log[1]["inm"], etag)
                self.assertEqual(requests_log[2]["inm"], etag)
                self.assertEqual(requests_log[-1]["inm"], None)
        finally:
            server.shutdown()
            server.server_close()

    def test_update_manager_handles_304_on_normal_response_path(self):
        src = (ROOT / "desktop" / "UpdateManager.cs").read_text(encoding="utf-8")
        self.assertIn("if (resp.StatusCode == HttpStatusCode.NotModified)", src)
        self.assertIn("if (httpResp != null && httpResp.StatusCode == HttpStatusCode.NotModified)", src)
        self.assertIn('{ "tag_name",', src)
        self.assertIn('{ "release_source",', src)
