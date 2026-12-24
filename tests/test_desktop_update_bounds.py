"""Offline regression for desktop updater source and hard resource limits."""
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

@unittest.skipUnless(os.name == "nt", "Windows desktop updater only")
class DesktopUpdateBounds(unittest.TestCase):
    def test_synthetic_updates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = root / "good.zip"
            count = root / "count.zip"
            ratio = root / "ratio.zip"
            with zipfile.ZipFile(good, "w") as z:
                z.writestr("package/a.txt", b"test")
            with zipfile.ZipFile(count, "w") as z:
                for i in range(10001):
                    z.writestr("package/" + str(i), b"")
            with zipfile.ZipFile(ratio, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("package/zeros", b"\0" * (11 * 1024 * 1024))
            exe = Path(os.environ.get("OCU_TEST_UPDATER_EXE", str(ROOT / "opencomputeruse.exe")))
            mode = root / "test.ps1"
            # All calls are pure reflection on synthetic metadata/streams/zips.
            # No service startup, network call or access to real settings.
            mode.write_text(r"""
param([string]$Assembly,[string]$Fixture)
$ErrorActionPreference = 'Stop'
$asm = [Reflection.Assembly]::LoadFile($Assembly)
$type = $asm.GetType('OpenComputerUseDesktop.UpdateManager')
$static = [Reflection.BindingFlags]'Static,NonPublic'
$instance = [Reflection.BindingFlags]'Instance,NonPublic'
function Reject([scriptblock]$call) {
  try { & $call | Out-Null } catch {
    $exception = $_.Exception
    while ($exception) {
      if ($exception -is [IO.InvalidDataException]) { return }
      $exception = $exception.InnerException
    }
    throw
  }
  throw 'Expected rejection'
}
function Assert([bool]$condition) { if (!$condition) { throw 'Assertion failed' } }
$env:GEMINI_MCP_GITHUB_REPO = 'Sakura-0311/open-computeruse'
$repo = 'Sakura-0311/open-computeruse'
$asset = 'Release-v99.1.0-win64-en-US.zip'
$tag = 'v99.1.0'
$prefix = "https://github.com/$repo/releases/download/$tag/"
$validate = $type.GetMethod('IsReleaseAssetUrl',$static)
Assert ($validate.Invoke($null,@("$prefix$asset",$repo,$tag,$asset)))
Assert (!$validate.Invoke($null,@("http://github.com/$repo/releases/download/$tag/$asset",$repo,$tag,$asset)))
Assert (!$validate.Invoke($null,@("https://github.com/other/repo/releases/download/$tag/$asset",$repo,$tag,$asset)))
Assert (!$validate.Invoke($null,@("$prefix$asset?fake=1",$repo,$tag,$asset)))
Assert (!$validate.Invoke($null,@("https://github.com.invalid/$repo/releases/download/$tag/$asset",$repo,$tag,$asset)))
$cdn = $type.GetMethod('IsReleaseCdn',$static)
Assert ($cdn.Invoke($null,@([uri]'https://release-assets.githubusercontent.com/github-production-release-asset/123/test?signature=test')))
Assert (!$cdn.Invoke($null,@([uri]'https://release-assets.githubusercontent.com.invalid/github-production-release-asset/123/test')))
Assert (!$cdn.Invoke($null,@([uri]'https://release-assets.githubusercontent.com/arbitrary/123/test')))
$manager = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
$localVersion = $type.GetMethod('GetLocalVersion',$instance)
Assert ($localVersion.Invoke($manager,@()) -eq $asm.GetName().Version.ToString(3))
$parse = $type.GetMethod('ParseReleaseResponse',$instance)
function Parse($repo) {
  $base = "https://github.com/$repo/releases/download/$tag/"
  $payload = @{tag_name=$tag;html_url='https://example.invalid';assets=@(
    @{name=$asset;browser_download_url="$base$asset"},
    @{name='SHA256SUMS.txt';browser_download_url="${base}SHA256SUMS.txt"}
  )} | ConvertTo-Json -Depth 5
  $parse.Invoke($manager,@([string]$payload,'test',[long]100,'en-US'))
}
$snapshot = Parse $repo
Assert ($snapshot.ZipName -eq $asset)
Assert ($snapshot.ReleaseUrl -eq "https://github.com/$repo/releases/tag/$tag")
$check = $type.GetMethod('ValidateSnapshot',$static)
$check.Invoke($null,@($snapshot,$repo)) | Out-Null
$same = $type.GetMethod('SameReleaseAssets',$static)
function CheckPin($replacement, [bool]$expected) {
  Assert ($same.Invoke($null,@($snapshot,$replacement)) -eq $expected)
}
$replacement = Parse $repo
$replacement.ETag = 'new-metadata-etag'
$replacement.LastCheckedAt = 200
CheckPin $replacement $true
$replacement.LatestVersion = '99.2.0'
CheckPin $replacement $false
$replacement = Parse $repo
$replacement.ZipName = 'Release-v99.1.0-win64-zh-CN.zip'
CheckPin $replacement $false
$replacement = Parse $repo
$replacement.ZipUrl = "$prefix/alternate.zip"
CheckPin $replacement $false
$replacement = Parse $repo
$replacement.Sha256Url = "$prefix$asset.sha256"
CheckPin $replacement $false
$replacement = Parse $repo
$replacement.UpdateAvailable = $false
CheckPin $replacement $false
CheckPin $null $false
$snapshot.Sha256Url = 'https://example.invalid/SHA256SUMS.txt'
Reject { $check.Invoke($null,@($snapshot,$repo)) }
$foreign = Parse 'fork/custom'
Assert ($null -eq $foreign.ZipName)
$env:GEMINI_MCP_GITHUB_REPO = 'fork/custom'
$custom = Parse 'fork/custom'
Assert ($custom.ZipName -eq $asset)
$check.Invoke($null,@($custom,'fork/custom')) | Out-Null
$env:GEMINI_MCP_GITHUB_REPO = 'fork/custom/../../other'
Reject { Parse 'fork/custom' }
$copy = $type.GetMethod('CopyBounded',$static)
function Test-CopyBounded([long]$limit,[long]$expected) {
  $src = [IO.MemoryStream]::new([byte[]](1,2,3,4))
  $out = [IO.MemoryStream]::new()
  try { $copy.Invoke($null,@($src,$out,$limit,$expected,$null,[int]0)) | Out-Null; return $out.Length }
  finally { $src.Dispose(); $out.Dispose() }
}
Assert ((Test-CopyBounded 4 4) -eq 4)
Assert ((Test-CopyBounded 4 -1) -eq 4)
Reject { Test-CopyBounded 3 -1 }
Reject { Test-CopyBounded 4 5 }
Reject { Test-CopyBounded 8 5 }
Reject { Test-CopyBounded 4 3 }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = $type.GetMethod('ValidateArchive',$static)
$archive.Invoke($null,@([string](Join-Path $Fixture 'good.zip'))) | Out-Null
Reject { $archive.Invoke($null,@([string](Join-Path $Fixture 'count.zip'))) }
Reject { $archive.Invoke($null,@([string](Join-Path $Fixture 'ratio.zip'))) }
$target = Join-Path $Fixture 'extracted'
[IO.Directory]::CreateDirectory($target) | Out-Null
$type.GetMethod('ExtractBoundedArchive',$static).Invoke($null,@([string](Join-Path $Fixture 'good.zip'),[string]$target)) | Out-Null
Assert (([IO.File]::ReadAllText((Join-Path $target 'package/a.txt'))) -eq 'test')
Write-Output 'OK'
""", encoding="utf-8")
            env = dict(os.environ)
            env["LOCALAPPDATA"] = str(root / "appdata")
            env["APPDATA"] = str(root / "roaming")
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(mode), str(exe.resolve()), str(root)],
                env=env, text=True, capture_output=True, timeout=90
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("OK", result.stdout)
