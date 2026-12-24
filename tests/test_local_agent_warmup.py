"""Cold-cache warmup tests: bounded best-effort installer, background cache preparation, UI hooks, and 9-locale copy."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
WARMUP_KEYS = {
    "agent.warmup_preparing": set(),
    "agent.warmup_ready": set(),
    "agent.warmup_wait": set(),
    "agent.warmup_failed": {"0"},
    "agent.warmup_cancelled": set(),
    "agent.warmup_error_timeout": {"0"},
    "agent.warmup_error_exit": {"0", "1"},
    "agent.warmup_error_generic": {"0"},
}
LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")

HARNESS_CS = r"""
using System;
using System.IO;
using System.Reflection;
using System.Threading;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal enum ControlActivity { Idle, Busy }
    internal static class I18n {
        public static string CurrentLocale = "zh-CN";
        public static string NormalizeSupportedLocale(string s) { return s; }
        public static string T(string k) { return k; }
        public static string F(string k, params object[] a) { return k + ":" + string.Join(",", a); }
    }
}

class WarmupHarness {
    static void Assert(bool condition, string message) {
        if (!condition) throw new Exception("ASSERT FAILED: " + message);
    }

    static string FakeUvx(string directory, string mode) {
        Directory.CreateDirectory(directory);
        string path = Path.Combine(directory, "uvx.exe");
        File.Copy(Assembly.GetExecutingAssembly().Location, path, true);
        File.WriteAllText(Path.Combine(directory, "mode.txt"), mode);
        return path;
    }

    static int RunFakeUvx() {
        string dir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string mode = File.ReadAllText(Path.Combine(dir, "mode.txt"));
        if (mode == "success") {
            File.AppendAllText(Path.Combine(dir, "calls.txt"), "call\n");
            return 0;
        }
        if (mode == "failure") {
            Console.Error.WriteLine("simulated network down");
            return 17;
        }
        if (mode == "hang") {
            Console.Error.WriteLine("Downloading 44 packages");
            Thread.Sleep(30000);
            return 0;
        }
        if (mode == "fallback") {
            string idx = Environment.GetEnvironmentVariable("UV_DEFAULT_INDEX") ?? "<null>";
            string ovr = Environment.GetEnvironmentVariable("UV_OVERRIDE") ?? "";
            string conc = Environment.GetEnvironmentVariable("UV_CONCURRENT_DOWNLOADS") ?? "<null>";
            string ovrBody = File.Exists(ovr) ? File.ReadAllText(ovr).Trim().Replace("\r", " ").Replace("\n", " ") : "<missing>";
            File.AppendAllText(Path.Combine(dir, "fallback-calls.txt"), idx + " | ovr=" + ovrBody + " | conc=" + conc + "\n");
            if (idx.IndexOf("unreachable", StringComparison.OrdinalIgnoreCase) >= 0) {
                Console.Error.WriteLine("error: Failed to fetch simple index: network unreachable");
                return 19;
            }
            return 0;
        }
        if (mode == "env-echo") {
            string idx = Environment.GetEnvironmentVariable("UV_DEFAULT_INDEX") ?? "<null>";
            string ovr = Environment.GetEnvironmentVariable("UV_OVERRIDE") ?? "<null>";
            string conc = Environment.GetEnvironmentVariable("UV_CONCURRENT_DOWNLOADS") ?? "<null>";
            File.WriteAllText(Path.Combine(dir, "env-echo-seen.txt"), idx + "\n" + ovr + "\n" + conc + "\n");
            string input;
            while ((input = Console.In.ReadLine()) != null) {
                if (input.IndexOf("\"initialize\"", StringComparison.Ordinal) >= 0)
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"protocolVersion\":\"2025-03-26\",\"serverInfo\":{\"name\":\"open-computeruse\",\"version\":\"3.9.0\"}}}");
                else if (input.IndexOf("\"tools/list\"", StringComparison.Ordinal) >= 0)
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"tools\":[{\"name\":\"get_status\"}]}}");
                else if (input.IndexOf("\"tools/call\"", StringComparison.Ordinal) >= 0)
                    Console.Out.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"result\":{\"content\":[{\"type\":\"text\",\"text\":\"{\\\"ok\\\":true}\"}],\"isError\":false}}");
                Console.Out.Flush();
            }
            return 0;
        }
        return 2;
    }

    static int Main(string[] args) {
        if (args.Length > 0 && args[0] == "--from") return RunFakeUvx();
        try {
            string root = args[0];
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", Path.Combine(root, "state"));

            string calls = Path.Combine(root, "success-bin", "calls.txt");
            string success = FakeUvx(Path.Combine(root, "success-bin"), "success");
            string successCache = Path.Combine(root, "success-cache");
            var first = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(first.State == LocalAgentWarmupState.Ready && !first.AlreadyWarm,
                "First successful warmup did not reach Ready: " + first.Detail);
            Assert(File.Exists(LocalAgentWarmup.WarmMarkerPath(successCache)), "Success marker missing");
            Assert(File.Exists(calls), "Fake uvx was not invoked");
            var second = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(second.State == LocalAgentWarmupState.Ready && second.AlreadyWarm, "Warm marker was not reused");
            Assert(File.ReadAllText(calls).Split(new string[] { "call" }, StringSplitOptions.None).Length == 2,
                "uvx was invoked again despite a valid marker");
            File.Delete(LocalAgentWarmup.WarmMarkerPath(successCache));
            var third = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(third.State == LocalAgentWarmupState.Ready && !third.AlreadyWarm,
                "Deleted cache marker did not trigger a fresh preparation");
            // Legacy marker without indexUrl (or orphan marker without recorded index) must NOT skip warmup.
            File.WriteAllText(LocalAgentWarmup.WarmMarkerPath(successCache), "open-computeruse --help\r\npreparedAtUtc=2026-01-01T00:00:00Z\r\n");
            var legacyMarker = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(legacyMarker.State == LocalAgentWarmupState.Ready && !legacyMarker.AlreadyWarm,
                "Legacy marker without indexUrl must trigger fresh preparation");
            File.Delete(LocalAgentConnector.GetLocalAgentUvIndexStatePath());
            var orphanMarker = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(orphanMarker.State == LocalAgentWarmupState.Ready && !orphanMarker.AlreadyWarm,
                "Marker without matching index state file must trigger fresh preparation");
            var alignedAgain = LocalAgentWarmup.WarmCache(success, successCache, 20000, CancellationToken.None);
            Assert(alignedAgain.State == LocalAgentWarmupState.Ready && alignedAgain.AlreadyWarm,
                "Aligned marker and recorded index must be reused after re-warm");

            string failure = FakeUvx(Path.Combine(root, "failure-bin"), "failure");
            string failureCache = Path.Combine(root, "failure-cache");
            var failed = LocalAgentWarmup.WarmCache(failure, failureCache, 20000, CancellationToken.None);
            Assert(failed.State == LocalAgentWarmupState.Failed && failed.Detail.Contains("agent.warmup_error_exit") && failed.Detail.Contains("17"),
                "Nonzero uvx exit was not a contained categorized failure: " + failed.Detail);
            Assert(!File.Exists(LocalAgentWarmup.WarmMarkerPath(failureCache)), "Failure must not leave a ready marker");
            var missing = LocalAgentWarmup.WarmCache(Path.Combine(root, "missing", "uvx.exe"), Path.Combine(root, "missing-cache"), 500, CancellationToken.None);
            Assert(missing.State == LocalAgentWarmupState.Failed && missing.Detail.Contains("agent.fail_uvx_not_found"),
                "Missing uvx must be contained without throwing");

            string hanging = FakeUvx(Path.Combine(root, "hanging-bin"), "hang");
            var sw = System.Diagnostics.Stopwatch.StartNew();
            var timeout = LocalAgentWarmup.WarmCache(hanging, Path.Combine(root, "hanging-cache"), 700, CancellationToken.None);
            sw.Stop();
            Assert(timeout.State == LocalAgentWarmupState.Failed && timeout.Detail.Contains("agent.warmup_error_timeout"),
                "Hung uvx did not return the warmup timeout classification: " + timeout.Detail);
            Assert(sw.ElapsedMilliseconds < 7000, "Warmup timeout cleanup exceeded its bound: " + sw.ElapsedMilliseconds);
            Assert(!File.Exists(LocalAgentWarmup.WarmMarkerPath(Path.Combine(root, "hanging-cache"))),
                "Timed out warmup left a ready marker");

            string explicitCache = Path.Combine(root, "explicit-cache");
            Assert(string.Equals(LocalAgentWarmup.ResolveUvCacheDirectory(success, explicitCache), Path.GetFullPath(explicitCache), StringComparison.OrdinalIgnoreCase),
                "Explicit cache directory was ignored");
            Environment.SetEnvironmentVariable("UV_CACHE_DIR", explicitCache);
            Assert(string.Equals(LocalAgentWarmup.ResolveUvCacheDirectory(success, null), Path.GetFullPath(explicitCache), StringComparison.OrdinalIgnoreCase),
                "UV_CACHE_DIR was ignored");

            // Mirror candidate defaults and override file
            Environment.SetEnvironmentVariable("OCU_UV_WARMUP_INDEX_CANDIDATES", null);
            Environment.SetEnvironmentVariable("UV_DEFAULT_INDEX", null);
            Environment.SetEnvironmentVariable("UV_INDEX_URL", null);
            string overridesPath = LocalAgentConnector.EnsureLocalAgentUvOverridesFile();
            Assert(!string.IsNullOrEmpty(overridesPath) && File.Exists(overridesPath), "Overrides file was not created");
            string ovBody = File.ReadAllText(overridesPath);
            Assert(ovBody.Contains("opencv-python") && ovBody.Contains("python_version") && !ovBody.Contains("headless"),
                "Overrides file content wrong: " + ovBody);
            var defaultCands = LocalAgentConnector.GetLocalAgentUvIndexCandidates();
            Assert(defaultCands.Count >= 3 && defaultCands[0] == LocalAgentConnector.UvPrimaryMirrorIndexUrl
                && defaultCands.Contains(LocalAgentConnector.UvSecondaryMirrorIndexUrl)
                && defaultCands[defaultCands.Count - 1] == LocalAgentConnector.UvOfficialPypiIndexUrl,
                "Unexpected default mirror candidate order: " + string.Join(";", defaultCands.ToArray()));

            // First mirror unreachable -> fallback to second -> never reach third; ProbeStdio reuses recorded mirror.
            Environment.SetEnvironmentVariable("OCU_UV_WARMUP_INDEX_CANDIDATES",
                "https://first-unreachable.invalid/simple;https://mirror-ok.invalid/simple;https://never-reached.invalid/simple");
            string fallbackBin = FakeUvx(Path.Combine(root, "fallback-bin"), "fallback");
            string fallbackCache = Path.Combine(root, "fallback-cache");
            var fb = LocalAgentWarmup.WarmCache(fallbackBin, fallbackCache, 10000, CancellationToken.None);
            Assert(fb.State == LocalAgentWarmupState.Ready && !fb.AlreadyWarm && fb.IndexUrl == "https://mirror-ok.invalid/simple",
                "Mirror fallback did not select second mirror: " + fb.State + " " + fb.Detail);
            Assert(File.Exists(LocalAgentWarmup.WarmMarkerPath(fallbackCache)), "Fallback ready marker missing");
            Assert(LocalAgentConnector.ReadRecordedLocalAgentUvIndex() == "https://mirror-ok.invalid/simple",
                "Recorded index URL was not persisted to the working mirror");
            string[] fbCalls = File.ReadAllLines(Path.Combine(root, "fallback-bin", "fallback-calls.txt"));
            Assert(fbCalls.Length == 2 && fbCalls[0].Contains("first-unreachable") && fbCalls[1].Contains("mirror-ok"),
                "Fallback call sequence wrong: " + string.Join(" ;; ", fbCalls));
            Assert(fbCalls[0].Contains("python_version") && fbCalls[0].Contains("conc=50"),
                "Warmup child missing UV_OVERRIDE or UV_CONCURRENT_DOWNLOADS=50: " + fbCalls[0]);

            string echoBin = FakeUvx(Path.Combine(root, "echo-bin"), "env-echo");
            var probeWarm = LocalAgentConnector.ProbeStdio(echoBin, LocalAgentConnector.StdioArgs, "codex", 8000, CancellationToken.None);
            Assert(probeWarm.Ok, "ProbeStdio failed with warmup index+override env: " + probeWarm.Message);
            string[] seen1 = File.ReadAllLines(Path.Combine(root, "echo-bin", "env-echo-seen.txt"));
            Assert(seen1[0] == "https://mirror-ok.invalid/simple" && seen1[1] == overridesPath && seen1[2] == "50",
                "ProbeStdio did not pass the recorded mirror and overrides to uvx: " + string.Join(" | ", seen1));

            // Without recorded index (e.g. legacy cache warmed from default PyPI), ProbeStdio must not force a mirror.
            File.Delete(LocalAgentConnector.GetLocalAgentUvIndexStatePath());
            var probeNoRec = LocalAgentConnector.ProbeStdio(echoBin, LocalAgentConnector.StdioArgs, "codex", 8000, CancellationToken.None);
            Assert(probeNoRec.Ok, "ProbeStdio without recorded index failed: " + probeNoRec.Message);
            string[] seen2 = File.ReadAllLines(Path.Combine(root, "echo-bin", "env-echo-seen.txt"));
            Assert(seen2[0] == "<null>" && seen2[1] == overridesPath,
                "ProbeStdio must leave index default when no warmup mirror is recorded: " + string.Join(" | ", seen2));
            Environment.SetEnvironmentVariable("OCU_UV_WARMUP_INDEX_CANDIDATES", null);

            Console.WriteLine("WARMUP_CSHARP_OK");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine("ERR: " + ex);
            return 2;
        }
    }
}
"""


class LocalAgentWarmupTests(unittest.TestCase):
    def test_csharp_warmup_success_failure_timeout_and_cache_invalidation(self):
        if os.name != "nt":
            self.skipTest("Windows-only C# harness")
        self.assertTrue(CSC_PATH.exists(), f"csc missing: {CSC_PATH}")
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            harness = Path(tmp) / "WarmupHarness.cs"
            exe = Path(tmp) / "WarmupHarness.exe"
            harness.write_text(HARNESS_CS, encoding="utf-8-sig")
            framework = CSC_PATH.parent
            refs = [
                framework / "System.dll",
                framework / "System.Core.dll",
                framework / "System.Web.Extensions.dll",
                framework / "System.Security.dll",
            ]
            sources = [
                *sorted((REPO_ROOT / "desktop").glob("LocalAgentConnector*.cs")),
                REPO_ROOT / "desktop" / "LocalAgentWarmup.cs",
                REPO_ROOT / "desktop" / "AppPaths.cs",
                harness,
            ]
            compile_cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/utf8output", f"/out:{exe}",
                *[f"/reference:{ref}" for ref in refs],
                *[str(source) for source in sources],
            ]
            compiled = subprocess.run(compile_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + "\n" + compiled.stderr)
            run_res = subprocess.run(
                [str(exe), str(Path(tmp) / "work")],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(Path(tmp) / "appdata-state")),
            )
            self.assertEqual(run_res.returncode, 0, run_res.stdout + "\n" + run_res.stderr)
            self.assertIn("WARMUP_CSHARP_OK", run_res.stdout)

    def test_mirror_fallback_and_slim_overrides_wired_into_production(self):
        repo_root = Path(__file__).resolve().parents[1]
        tc_source = (repo_root / "desktop" / "LocalAgentConnector.TestConnection.cs").read_text(encoding="utf-8-sig")
        conn_source = (repo_root / "desktop" / "LocalAgentConnector.cs").read_text(encoding="utf-8-sig")
        self.assertIn('"https://mirrors.ustc.edu.cn/pypi/simple"', tc_source)
        self.assertIn('"https://pypi.tuna.tsinghua.edu.cn/simple"', tc_source)
        self.assertIn('"https://pypi.org/simple"', tc_source)
        self.assertIn(r'opencv-python; python_version < \"0\"', tc_source)
        self.assertIn('psi.EnvironmentVariables["UV_OVERRIDE"] = overridePath;', tc_source)
        self.assertIn('ApplyLocalAgentUvProbeEnvironment(psi, command, effectiveArgs, agentId);', conn_source)
        warm_source = (repo_root / "desktop" / "LocalAgentWarmup.cs").read_text(encoding="utf-8-sig")
        self.assertIn('psi.EnvironmentVariables["UV_DEFAULT_INDEX"] = indexUrl;', warm_source)
        self.assertIn('WriteRecordedLocalAgentUvIndex(indexUrl)', warm_source)
        self.assertIn('ProbeBudgetMs - KillCleanupReserveMs', tc_source)
        self.assertIn('DefaultTestTimeoutSeconds = 15', tc_source)
        self.assertIn('UiHardTimeoutMs = 14500', tc_source)
        app_source = (repo_root / 'desktop' / 'DesktopApp.cs').read_text(encoding='utf-8-sig')
        self.assertIn('graceDone == probeTask', app_source)

    def test_installer_warmup_is_parallel_bounded_and_best_effort(self):
        source = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8-sig")
        start = source.index("# OCU-UV-WARMUP-START:")
        finish = source.index("function Complete-InstallUvWarmup")
        self.assertLess(source.index("if ($syncCode -ne 0)"), start)
        self.assertLess(start, source.index("playwright install chromium"))
        self.assertIn("Start-Process -FilePath $uvxSource", source)
        self.assertIn("@('--from', 'open-computeruse', 'open-computeruse', '--help')", source)
        self.assertIn("$uvWarmupTimeoutMs = 180000", source)
        self.assertIn("WaitForExit($remaining)", source[finish:])
        self.assertIn("taskkill.exe", source[finish:])
        self.assertRegex(source[finish:], r"finally\s*\{[\s\S]*?Complete-InstallUvWarmup")
        self.assertNotIn("$exitCode = $uvWarmupProcess.ExitCode", source)
        self.assertIn("catch", source[start:source.index("# OCU-UV-WARMUP-START-END")])
        self.assertIn("已忽略，不影响安装", source)

    def test_installer_warmup_finish_tolerates_nonzero_exit_and_process_errors(self):
        if os.name != "nt":
            self.skipTest("Windows PowerShell installer harness")
        from tempfile import TemporaryDirectory

        source = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8-sig")
        start = source.index("# OCU-UV-WARMUP-FINISH:")
        end = source.index("# OCU-UV-WARMUP-FINISH-END") + len("# OCU-UV-WARMUP-FINISH-END")
        finish = source[start:end]
        harness = r"""
$ErrorActionPreference = 'Stop'
$script:messages = @()
function Write-InstallLog { param([string]$Message) $script:messages += $Message }
function New-FakeProcess {
    param([int]$Code, [bool]$ThrowOnWait)
    $o = New-Object PSObject
    $o | Add-Member NoteProperty Id 4321
    $o | Add-Member NoteProperty Exited ($Code -ne 0)
    $o | Add-Member NoteProperty Code $Code
    $o | Add-Member NoteProperty ThrowOnWait $ThrowOnWait
    $o | Add-Member NoteProperty Killed $false
    $o | Add-Member NoteProperty Disposed $false
    $o | Add-Member ScriptProperty HasExited { $this.Exited }
    $o | Add-Member ScriptProperty ExitCode { $this.Code }
    $o | Add-Member ScriptMethod Refresh { }
    $o | Add-Member ScriptMethod WaitForExit {
        param($Milliseconds)
        if ($this.ThrowOnWait) { throw 'simulated process query failure' }
        $this.Exited = $true
        return $true
    }
    $o | Add-Member ScriptMethod Kill { $this.Killed = $true; $this.Exited = $true }
    $o | Add-Member ScriptMethod Dispose { $this.Disposed = $true }
    return $o
}
""" + finish + r"""
$uvWarmupTimeoutMs = 1000
$uvWarmupStopwatch = [Diagnostics.Stopwatch]::StartNew()
$uvWarmupProcess = New-FakeProcess -Code 23 -ThrowOnWait $false
Complete-InstallUvWarmup
if (-not $uvWarmupProcess.Disposed) { throw 'Nonzero process was not disposed' }
if (-not ($script:messages -join "`n").Contains('23')) { throw 'Nonzero exit was not logged' }

$script:messages = @()
$uvWarmupStopwatch = [Diagnostics.Stopwatch]::StartNew()
$uvWarmupProcess = New-FakeProcess -Code 0 -ThrowOnWait $true
Complete-InstallUvWarmup
if (-not $uvWarmupProcess.Killed -or -not $uvWarmupProcess.Disposed) { throw 'Faulted process was not cleaned up' }
if (-not ($script:messages -join "`n").Contains('不影响安装')) { throw 'Contained failure was not explained in the log' }
Write-Output 'INSTALL_WARMUP_FAULT_TOLERANCE_OK'
"""
        with TemporaryDirectory() as tmp:
            script = Path(tmp) / "InstallWarmupHarness.ps1"
            script.write_text(harness, encoding="utf-8-sig")
            powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            result = subprocess.run(
                [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
            self.assertIn("INSTALL_WARMUP_FAULT_TOLERANCE_OK", result.stdout)

    def test_ui_background_start_wait_and_unchanged_15s_contract(self):
        app = (REPO_ROOT / "desktop" / "DesktopApp.cs").read_text(encoding="utf-8-sig")
        xaml = (REPO_ROOT / "desktop" / "View.xaml").read_text(encoding="utf-8-sig")
        warmup = (REPO_ROOT / "desktop" / "LocalAgentWarmup.cs").read_text(encoding="utf-8-sig")
        connector = (REPO_ROOT / "desktop" / "LocalAgentConnector.TestConnection.cs").read_text(encoding="utf-8-sig")
        self.assertIn("LocalAgentWarmup.Start();", app)
        self.assertIn("LocalAgentWarmup.Stop();", app)
        self.assertIn("Task.Run(delegate", warmup)
        self.assertIn('x:Name="LocalAgentWarmupStatus"', xaml)
        handler = app[app.index("private async void HandleAgentTestConnection"):]
        self.assertLess(handler.index("LocalAgentWarmupState.Preparing"), handler.index("agentTestingIds[agent.Id] = true"))
        self.assertIn('I18n.T("agent.warmup_wait")', handler)
        self.assertIn("DefaultTestTimeoutSeconds = 15", connector)
        self.assertIn("DefaultTestTimeoutMs = DefaultTestTimeoutSeconds * 1000", connector)
        self.assertIn("UiHardTimeoutMs = 14500", connector)
        self.assertIn("DefaultWarmupTimeoutMs = 180000", warmup)

    def test_all_nine_locales_warmup_copy_and_download_timeout_guidance(self):
        loaded = {}
        for locale in LOCALES:
            raw = (REPO_ROOT / "desktop" / "locales" / f"{locale}.json").read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), locale)
            data = json.loads(raw.decode("utf-8"))
            loaded[locale] = data
            for key, expected_placeholders in WARMUP_KEYS.items():
                self.assertIn(key, data, f"{locale}: {key}")
                value = data[key]
                self.assertTrue(value.strip())
                self.assertEqual(set(re.findall(r"\{(\d+)\}", value)), expected_placeholders, f"{locale}: {key}")
                if locale in {"zh-CN", "zh-TW"}:
                    self.assertNotIn("我们", value)
                    self.assertNotIn("我們", value)
                else:
                    self.assertIsNone(re.search(r"\b(?:we|our|ours|us)\b", value, re.IGNORECASE), f"{locale}: {key}")
            timeout = data["agent.fail_handshake_timeout_uv"]
            self.assertEqual(set(re.findall(r"\{(\d+)\}", timeout)), {"0"})
            self.assertTrue(re.search(r"1.{0,3}2", timeout), f"{locale}: missing 1-2 minute guidance")
            self.assertIn("15", timeout)
        self.assertIn("首次下载依赖中，请等 1-2 分钟后重试", loaded["zh-CN"]["agent.fail_handshake_timeout_uv"])
        self.assertEqual(len({tuple(sorted(data)) for data in loaded.values()}), 1)


if __name__ == "__main__":
    unittest.main()
