"""Tests for Sidekick settings page backend hooks, inline high-risk confirmation, and C# 5 helpers."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import MagicMock

from open_computeruse.text_step import Step
from open_computeruse.voice_stt import LocalWhisperEngine

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

CS_HARNESS = r"""
using System;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    internal static class DesktopView
    {
        internal static bool TryReadHubEndpoint(out int port, out string bearer)
        {
            port = 0; bearer = ""; return false;
        }
    }
}

namespace SidekickTests
{
    internal static class Program
    {
        static int Main()
        {
            string tmp = Path.Combine(Path.GetTempPath(), "ocu-sk-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmp);
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", tmp);
            try
            {
                // 1. Defaults match v3.6.0 & confirmation cannot be disabled
                var def = new SidekickSettings();
                if (def.Enabled) throw new Exception("Default Enabled must be false");
                if (!def.GuideEnabled) throw new Exception("Default GuideEnabled must be true");
                if (def.MaxSteps != 12) throw new Exception("Default MaxSteps must be 12");
                if (!def.HumanTakeoverPause) throw new Exception("Default HumanTakeoverPause must be true");
                if (def.HighRiskConfirmMode != "dialog") throw new Exception("Default HighRiskConfirmMode must be dialog");
                if (SidekickSettings.NormalizeConfirmMode("off") != "dialog") throw new Exception("Confirm mode off must fall back to dialog");
                if (SidekickSettings.NormalizeConfirmMode("none") != "dialog") throw new Exception("Confirm mode none must fall back to dialog");
                if (SidekickSettings.NormalizeConfirmMode("subtitle_bar") != "subtitle_bar") throw new Exception("subtitle_bar must be accepted");

                def.Enabled = true;
                def.GuideColor = "#2d8cff";
                def.MaxSteps = 99;
                def.HighRiskConfirmMode = "disabled";
                def.LogRetentionDays = 0;
                def.Save();
                var loaded = SidekickSettings.Read();
                if (!loaded.Enabled) throw new Exception("Enabled not persisted");
                if (loaded.GuideColor != "#2D8CFF") throw new Exception("GuideColor not normalized");
                if (loaded.MaxSteps != 30) throw new Exception("MaxSteps not clamped to 30");
                if (loaded.HighRiskConfirmMode != "dialog") throw new Exception("Invalid confirm mode must fall back to dialog");
                if (loaded.LogRetentionDays != 1) throw new Exception("LogRetentionDays not clamped to 1");

                // 2. Subtitle top & bottom positioning (including negative secondary monitor)
                var topRect = MonitorPlacement.ComputeSubtitleRect(-1920, -340, 0, 740, 120, 400, 70, false);
                var botRect = MonitorPlacement.ComputeSubtitleRect(-1920, -340, 0, 740, 120, 400, 70, true);
                if (topRect.Y >= botRect.Y) throw new Exception("Bottom subtitle must be lower than top subtitle");
                if (botRect.Bottom > 740 || topRect.Top < -340) throw new Exception("Subtitle rect escaped monitor bounds");

                // 3. Hotkey parsing rejects bare letters and accepts Ctrl+Alt+V / F8
                uint mods, vk;
                string label;
                if (VoiceHotkeyHelper.TryParse("v", out mods, out vk, out label)) throw new Exception("Bare letter must be rejected");
                if (!VoiceHotkeyHelper.TryParse("ctrl+alt+v", out mods, out vk, out label) || label != "Ctrl+Alt+V")
                    throw new Exception("Expected Ctrl+Alt+V");
                if (!VoiceHotkeyHelper.TryParse("f8", out mods, out vk, out label) || label != "F8")
                    throw new Exception("Expected F8");

                // 4. VoiceSettings language resolution
                var vs = new VoiceSettings { LanguageMode = "follow_ui" };
                if (VoiceTranscriber.ResolveLanguage(vs, "de-DE") != "de") throw new Exception("follow_ui failed");
                vs.LanguageMode = "auto";
                if (VoiceTranscriber.ResolveLanguage(vs, "zh-CN") != null) throw new Exception("auto must return null");
                vs.LanguageMode = "ja-JP";
                if (VoiceTranscriber.ResolveLanguage(vs, "en-US") != "ja") throw new Exception("manual language failed");

                // 5. Planner TestConnection against real loopback server
                var listener = new HttpListener();
                int port = 49152 + new Random().Next(1000, 8000);
                listener.Prefixes.Add("http://127.0.0.1:" + port + "/");
                listener.Start();
                var srv = Task.Run(delegate {
                    var ctx = listener.GetContext();
                    byte[] resp = Encoding.UTF8.GetBytes("{\"choices\":[{\"message\":{\"content\":\"ok\"},\"finish_reason\":\"stop\"}]}");
                    ctx.Response.StatusCode = 200;
                    ctx.Response.ContentType = "application/json";
                    ctx.Response.OutputStream.Write(resp, 0, resp.Length);
                    ctx.Response.Close();
                });
                var ps = new PlannerSettings
                {
                    Provider = 4,
                    Endpoint = "http://127.0.0.1:" + port + "/v1/chat/completions",
                    Model = "mock-model",
                    Key = "sk-test-secret"
                };
                var tr = TextPlanner.TestConnection(ps, CancellationToken.None).GetAwaiter().GetResult();
                listener.Stop();
                if (!tr.Ok || tr.StatusCode != 200) throw new Exception("TestConnection failed: " + tr.Message);
                if (tr.Message.Contains("sk-test-secret")) throw new Exception("TestConnection leaked API key!");

                // Also verify VoiceSettings and SubtitleSettings round-trip
                var sub = new SubtitleSettings { Position = "bottom", StreamingEnabled = false, FontSize = 30 };
                sub.Save();
                var subLoaded = SubtitleSettings.Read();
                if (subLoaded.Position != "bottom" || subLoaded.StreamingEnabled) throw new Exception("SubtitleSettings not persisted");
                if (subLoaded.FontSize != 30) throw new Exception("SubtitleSettings FontSize not persisted");

                Console.WriteLine("OK");
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.GetType().FullName + ": " + ex.Message);
                return 2;
            }
            finally
            {
                try { Directory.Delete(tmp, true); } catch { }
            }
        }
    }
}
"""


class SidekickSettingsTests(unittest.TestCase):
    def _dummy_controls(self):
        controls = MagicMock()
        controls.desktop = MagicMock()
        controls.stopped = threading.Event()
        controls.paused = threading.Event()
        controls.cancelled = threading.Event()
        return controls

    def test_step_confirm_mode_cannot_be_disabled(self):
        controls = self._dummy_controls()
        s1 = Step(controls, False, takeover_pause=True, confirm_mode="off")
        self.assertEqual(s1.confirm_mode, "dialog")
        s2 = Step(controls, False, takeover_pause=False, confirm_mode="subtitle_bar")
        self.assertEqual(s2.confirm_mode, "subtitle_bar")
        self.assertFalse(s2.takeover_pause)

    def test_step_takeover_pause_flag_respects_emergency_stop(self):
        controls = self._dummy_controls()
        s = Step(controls, False, takeover_pause=False)
        s.monitor = MagicMock()
        s.monitor.interrupted = threading.Event()
        s.monitor.interrupted.set()
        s.monitor.healthy = True
        s.monitor.changed = threading.Event()
        self.assertFalse(s.interrupted())
        # Emergency stop must always override takeover_pause=False
        controls.stopped.set()
        self.assertTrue(s.interrupted())
        self.assertEqual(s.reason, "stopped")

    def test_inline_approval_blocks_high_risk_and_only_allows_once_or_deny(self):
        controls = self._dummy_controls()
        step = Step(controls, False, confirm_mode="subtitle_bar")
        result_box: list[str] = []

        def waiter():
            res = step.request_inline_approval(
                {"action": "删除文件", "target": "test.txt", "risk": "L3"},
                time.monotonic() + 3.0,
                lambda: False,
                reusable=False,
            )
            result_box.append(res)

        t = threading.Thread(target=waiter)
        t.start()
        deadline = time.monotonic() + 1.0
        while not step.approval_info and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertIsNotNone(step.approval_info)
        aid = step.approval_info["approval_id"]
        # High-risk non-reusable MUST reject "30d" or "forever"
        self.assertFalse(step.submit_inline_decision(aid, "30d"))
        self.assertFalse(step.submit_inline_decision("wrong-id", "once"))
        self.assertTrue(step.submit_inline_decision(aid, "once"))
        t.join(2.0)
        self.assertEqual(result_box, ["once"])

    def test_voice_engine_status_includes_download_progress(self):
        with TemporaryDirectory() as tmp:
            engine = LocalWhisperEngine(model_dir=Path(tmp))
            st = engine.status("tiny")
            self.assertTrue(st["ok"])
            self.assertIn("download", st)
            self.assertEqual(st["download"]["stage"], "idle")
            self.assertEqual(st["download"]["percent"], 0)

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_sidekick_settings_hotkey_subtitle_and_test_connection(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as tmp:
            harness = Path(tmp) / "Harness.cs"
            exe = Path(tmp) / "Harness.exe"
            harness.write_text(CS_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Net.Http.dll'}",
                f"/reference:{framework / 'System.Security.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                f"/reference:{framework / 'System.Windows.Forms.dll'}",
                f"/reference:{framework / 'System.Drawing.dll'}",
                str(harness),
                str(REPO_ROOT / "desktop" / "AppPaths.cs"),
                str(REPO_ROOT / "desktop" / "SidekickSettings.cs"),
                str(REPO_ROOT / "desktop" / "SubtitleOverlay.cs"),
                str(REPO_ROOT / "desktop" / "VoiceInput.cs"),
                str(REPO_ROOT / "desktop" / "TextPlanner.cs"),
            ]
            # Rename DesktopView class in TextPlanner call by compiling a tiny shim? No, namespace differs:
            # SidekickTests.DesktopView vs OpenComputerUseDesktop.DesktopView. Add alias in Harness.
            comp = subprocess.run(cmd, text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            if comp.returncode != 0:
                # Expected only if TextPlanner expects OpenComputerUseDesktop.DesktopView
                self.fail(f"csc failed: {comp.stdout}\n{comp.stderr}")
            run = subprocess.run([str(exe)], text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, msg=f"stdout={run.stdout}\nstderr={run.stderr}")
            self.assertIn("OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
