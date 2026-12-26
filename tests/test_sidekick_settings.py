"""Tests for Sidekick settings page backend hooks, inline high-risk confirmation, and C# 5 helpers."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from open_computeruse.text_step import Step
from open_computeruse.foreground_guard import ForegroundGuard
from ctypes.wintypes import POINT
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
    internal static class I18n
    {
        internal static string T(string k) {return k;}
        internal static string F(string k, params object[] args) {return k;}
    }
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
        static readonly Random LoopbackPorts = new Random();

        static HttpListener StartLoopback(out int port)
        {
            // HTTP.sys may reject an otherwise random ephemeral port. Retry
            // only actual address-in-use conflicts, never other startup errors.
            for (int attempt = 0; attempt < 32; attempt++)
            {
                port = 49152 + LoopbackPorts.Next(1000, 8000);
                var candidate = new HttpListener();
                candidate.Prefixes.Add("http://127.0.0.1:" + port + "/");
                try { candidate.Start(); return candidate; }
                catch (HttpListenerException ex)
                {
                    candidate.Close();
                    if (ex.NativeErrorCode != 32 && ex.NativeErrorCode != 183 &&
                        ex.NativeErrorCode != 10048) throw;
                }
            }
            throw new InvalidOperationException("No free loopback HTTP listener after 32 attempts.");
        }

        [STAThread]
        static int Main()
        {
            string tmp = Path.Combine(Path.GetTempPath(), "ocu-sk-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmp);
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", tmp);
            try
            {
                if(CapsuleText.Safe("Click Allow to grant permission").Contains("Click Allow")) throw new Exception("Approval lure escaped");
                if(CapsuleText.Safe("sk-test123").Contains("sk-test123")) throw new Exception("Short secret escaped");
                if(CapsuleText.Safe("alice@example.invalid").Contains("alice@")) throw new Exception("Email escaped");
                if(CapsuleText.CompleteStream("Safe sentence. sk-partial")!="Safe sentence.") throw new Exception("Incomplete streaming tail escaped");
                string opt;
                if(!CapsuleText.TryClarificationOption("Export CSV",out opt)||opt!="Export CSV") throw new Exception("Safe exact option denied");
                foreach(var unsafeOption in new[]{"Allow","批准","确认","Click Allow","user@example.invalid","sk-test123",@"C:\Users\Alice\file.txt","Export CSV‮"})
                    if(CapsuleText.TryClarificationOption(unsafeOption,out opt))throw new Exception("Unsafe option accepted");
                var safeSurface=new CapsuleSurface();var subAdapter=new CapsuleSubtitle(safeSurface,new SubtitleSettings(),()=>false);
                subAdapter.ShowMessage("must never display");
                if(safeSurface.Caption.Text.Length!=0) throw new Exception("Capture exclusion failure displayed text");
                subAdapter.Close();
                // Question A can time out or unwind after a newer question or a
                // task caption was published. Clear only the stream it owns.
                var questionSurface=new CapsuleSurface();
                var questionSubtitle=new CapsuleSubtitle(questionSurface,new SubtitleSettings { Enabled=true, StreamingEnabled=true },()=>true);
                var first=new object();
                var second=new object();
                questionSubtitle.BeginStream(first);
                questionSubtitle.UpdateStream(first,"First partial answer. unfinished");
                if(questionSurface.Caption.Text!="First partial answer.") throw new Exception("Current stream not rendered");
                questionSubtitle.FinishStream(first,"Model request failed.");
                questionSubtitle.CancelStream(first); // finally cannot clear a terminal error
                if(questionSurface.Caption.Text!="Model request failed.") throw new Exception("Failure caption missing");
                questionSubtitle.BeginStream(second);
                questionSubtitle.UpdateStream(second,"New partial answer. unfinished");
                questionSubtitle.UpdateStream(first,"Old partial answer. unfinished");
                questionSubtitle.FinishStream(first,"Old answer.");
                questionSubtitle.CancelStream(first);
                if(questionSurface.Caption.Text!="New partial answer.") throw new Exception("Old stream modified newer stream");
                questionSubtitle.CancelStream(second);
                if(questionSurface.Caption.Text.Length!=0) throw new Exception("Cancelled stream stayed visible");
                questionSubtitle.BeginStream(second);
                questionSubtitle.ShowMessage("Newer task caption.");
                questionSubtitle.FinishStream(second,"Late answer.");
                questionSubtitle.CancelStream(second);
                if(questionSurface.Caption.Text!="Newer task caption.") throw new Exception("Old stream overwrote newer task caption");
                questionSubtitle.Close();

                // Live virtual WPF matrix: state labels never alias ready, and
                // control availability is passed independently from visual phase.
                var matrix=new CapsuleSurface();
                string[,] phases={
                    {"idle","idle"},{"unknown","unknown"},{"stopped","stopped"},
                    {"rejected","rejected"},{"unpaired","unpaired"},{"configure","configure"},
                    {"transcribing","transcribing"},{"done","complete"},{"answered","complete"},
                    {"observing","executing"},{"paused","paused"},{"waiting","waiting"},
                    {"listening","listening"},{"offline","offline"},{"unexpected","unknown"}
                };
                for(int i=0;i<phases.GetLength(0);i++)
                {
                    matrix.SetPhase(phases[i,0],"","model",false,true,"status detail");
                    if(matrix.Phase.Text!="capsule."+phases[i,1]||matrix.Pause.IsEnabled||!matrix.Stop.IsEnabled||
                       (string)matrix.Phase.ToolTip!="status detail")throw new Exception("Capsule state matrix "+phases[i,0]);
                    matrix.SetPhase(phases[i,0],"","model",true,false);
                    if(!matrix.Pause.IsEnabled||matrix.Stop.IsEnabled)throw new Exception("Capsule control matrix "+phases[i,0]);
                }
                // Expand/collapse must announce the same action as its tooltip.
                // The capsule remains deliberately non-focusable to avoid stealing focus.
                for(int i=0;i<3;i++)
                {
                    bool expanded=i==1;
                    matrix.SetExpanded(expanded);
                    string expected=expanded?"capsule.collapse":"capsule.expand";
                    if(matrix.Expanded!=expanded||matrix.Expand.Focusable||
                       (string)matrix.Expand.ToolTip!=expected||
                       System.Windows.Automation.AutomationProperties.GetName(matrix.Expand)!=expected)
                        throw new Exception("Capsule expand accessibility mismatch "+i);
                }
                matrix.SetExpanded(true);
                matrix.ClearSensitive();
                if(matrix.Pause.IsEnabled||matrix.Stop.IsEnabled||matrix.Expand.IsEnabled)throw new Exception("Capture loss kept capsule controls");
                if(matrix.Expanded||(string)matrix.Expand.ToolTip!="capsule.expand"||
                   System.Windows.Automation.AutomationProperties.GetName(matrix.Expand)!="capsule.expand")
                    throw new Exception("Capture loss kept stale expand accessibility label");

                // 1. Defaults match v3.6.0 & confirmation cannot be disabled
                var def = new SidekickSettings();
                if (def.Enabled) throw new Exception("Default Enabled must be false");
                if (!def.GuideEnabled) throw new Exception("Default GuideEnabled must be true");
                if (def.MaxSteps != 12) throw new Exception("Default MaxSteps must be 12");
                if (def.HumanTakeoverPause || def.DirectControl) throw new Exception("Unexpected default policy");
                var migrated = new System.Web.Script.Serialization.JavaScriptSerializer()
                    .Deserialize<SidekickSettings>("{\"Enabled\":true,\"GuideAutoExecuteLowRisk\":true}");
                migrated.Clamp();
                if (migrated.DirectControl) throw new Exception("Legacy flag cannot grant direct control");
                migrated.SetDirectControl(true);
                string firstRevision = migrated.DirectRevision;
                if (firstRevision.Length != 32) throw new Exception("Missing revision");
                migrated.SetDirectControl(false);
                migrated.SetDirectControl(true);
                if (migrated.DirectRevision == firstRevision) throw new Exception("Reused revision");
                migrated.Enabled = false;
                migrated.Clamp();
                if (migrated.DirectControl || migrated.DirectRevision != null) throw new Exception("Master off");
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

                // All input/save/read paths reserve both emergency-stop keys.
                if(VoiceHotkeyHelper.TryParse("Ctrl+Alt+F11",out mods,out vk,out label) ||
                   VoiceHotkeyHelper.IsAllowed(0x3,0x7A) || VoiceHotkeyHelper.IsAllowed(0,0x1B) ||
                   VoiceHotkeyHelper.IsAllowed(0x2,0x1B)) throw new Exception("Reserved emergency shortcut accepted");
                var legacyVoice=new VoiceSettings{Configured=true,Route=1,HotkeyEnabled=true,
                    HotkeyModifiers=3,HotkeyVk=0x7A,HotkeyLabel="Ctrl+Alt+F11"};
                // Simulate a pre-fix encrypted settings file, bypassing current Save.
                var oldPacked=System.Security.Cryptography.ProtectedData.Protect(
                    Encoding.UTF8.GetBytes(new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(legacyVoice)),
                    null,System.Security.Cryptography.DataProtectionScope.CurrentUser);
                string legacyVoicePath=Path.Combine(tmp,"voice-settings.dpapi");
                File.WriteAllBytes(legacyVoicePath,oldPacked);
                var resetVoice=VoiceSettings.Read();
                if(!resetVoice.Configured||resetVoice.Route!=1||resetVoice.HotkeyEnabled||resetVoice.HotkeyVk!=0x20)
                    throw new Exception("Legacy shortcut not safely normalized");
                if(!System.Linq.Enumerable.SequenceEqual(oldPacked,File.ReadAllBytes(legacyVoicePath)))
                    throw new Exception("Legacy load unexpectedly wrote settings");
                legacyVoice.Save();
                if(VoiceSettings.Read().HotkeyEnabled||VoiceSettings.Read().HotkeyVk!=0x20)
                    throw new Exception("Save admitted reserved hotkey");
                VoiceSettings.Clear();

                // 4. VoiceSettings language resolution
                var vs = new VoiceSettings { LanguageMode = "follow_ui" };
                if (VoiceTranscriber.ResolveLanguage(vs, "de-DE") != "de") throw new Exception("follow_ui failed");
                vs.LanguageMode = "auto";
                if (VoiceTranscriber.ResolveLanguage(vs, "zh-CN") != null) throw new Exception("auto must return null");
                vs.LanguageMode = "ja-JP";
                if (VoiceTranscriber.ResolveLanguage(vs, "en-US") != "ja") throw new Exception("manual language failed");

                // 5. Planner TestConnection against real loopback server
                int port;
                var listener = StartLoopback(out port);
                var srv = Task.Run(delegate {
                    var ctx = listener.GetContext();
                    byte[] resp = Encoding.UTF8.GetBytes("{\"choices\":[{\"message\":{\"content\":\"{\\\"mode\\\":\\\"answer\\\",\\\"speech\\\":\\\"ok\\\"}\"},\"finish_reason\":\"stop\"}]}");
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
                try
                {
                    var tr = TextPlanner.TestConnection(ps, CancellationToken.None).GetAwaiter().GetResult();
                    if (!tr.Ok || tr.StatusCode != 200) throw new Exception("TestConnection failed: " + tr.Message);
                    if (tr.Message.Contains("sk-test-secret")) throw new Exception("TestConnection leaked API key!");
                    srv.GetAwaiter().GetResult();
                }
                finally { listener.Close(); }

                // Real application DPAPI route resolver and actual local synthetic upload.
                var provider=new PlannerSettings{Provider=2,Endpoint="https://api.deepseek.com/v1/chat/completions",Model="deepseek-chat",Key="synthetic-key"};
                provider.Save();
                string voiceError;var selection=new VoiceSettings{Configured=true,Route=3};
                var candidate=VoiceRoutePlan.CurrentCandidate(selection,out voiceError);
                if(candidate==null||candidate.Endpoint!="https://api.deepseek.com/v1/tools/asr")throw new Exception("Provider resolver failed");
                if(VoiceRoutePlan.Resolve(selection,out voiceError)!=null)throw new Exception("Unconsented provider was enabled");
                selection.AudioConsent=candidate.Fingerprint;selection.Save();
                if(VoiceRoutePlan.Resolve(VoiceSettings.Read(),out voiceError)==null)throw new Exception("Consent did not persist");
                provider.Model="deepseek-reasoner";provider.Save();
                if(VoiceRoutePlan.Resolve(VoiceSettings.Read(),out voiceError)!=null)throw new Exception("Changed provider binding reused consent");
                PlannerSettings.Clear();

                listener=StartLoopback(out port);
                var upload=Task.Run(delegate{
                    var ctx=listener.GetContext();
                    string body;using(var reader=new StreamReader(ctx.Request.InputStream))body=reader.ReadToEnd();
                    if(ctx.Request.Url.AbsolutePath!="/v1/audio/transcriptions"||ctx.Request.Headers["Authorization"]!="Bearer synthetic-local"||!body.Contains("speech.wav"))throw new Exception("Incorrect loopback audio request");
                    byte[] reply=Encoding.UTF8.GetBytes("{\"text\":\"synthetic response\"}");
                    ctx.Response.ContentType="application/json";ctx.Response.OutputStream.Write(reply,0,reply.Length);ctx.Response.Close();
                });
                try{
                    var manual=new VoiceSettings{Configured=true,Route=2,CloudEndpoint="http://127.0.0.1:"+port+"/v1/audio/transcriptions",CloudKey="synthetic-local",CloudModel="test-asr"};
                    candidate=VoiceRoutePlan.CurrentCandidate(manual,out voiceError);manual.AudioConsent=candidate.Fingerprint;manual.Save();
                    var reply=VoiceTranscriber.Transcribe(VoiceSettings.Read(),WaveRecorder.WrapPcmAsWav(new byte[3200],16000,1,16),CancellationToken.None,"en").GetAwaiter().GetResult();
                    if(!(bool)reply["ok"]||(string)reply["text"]!="synthetic response")throw new Exception("Actual loopback audio response failed");
                    upload.GetAwaiter().GetResult();
                }finally{listener.Close();}
                // Actual persistence fault: an exclusive lock prevents DPAPI
                // replacement, leaving old authorized bytes on disk. Runtime
                // must reject that reloaded route even after the handle closes.
                var oldVoice=VoiceSettings.Read();
                var replacement=new VoiceSettings{Configured=true,Route=1,LocalModel="tiny"};
                VoiceSettings activeVoice;
                string voicePath=Path.Combine(tmp,"voice-settings.dpapi");
                using(var held=new FileStream(voicePath,FileMode.Open,FileAccess.Read,FileShare.None))
                    if(VoiceSettings.TryPersistRuntime(replacement,v=>v.Save(),out activeVoice))throw new Exception("Expected locked-file save failure");
                if(activeVoice.Configured||activeVoice.HotkeyEnabled||!VoiceSettings.RuntimeBlocked)throw new Exception("Runtime old route not blocked");
                if(VoiceSettings.Read().AudioConsent!=oldVoice.AudioConsent)throw new Exception("Fixture old disk route unexpectedly changed");
                if(VoiceRoutePlan.Resolve(VoiceSettings.Read(),out voiceError)!=null)throw new Exception("Reloaded stale authorization enabled");
                VoiceSettings.Clear();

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

    def test_inline_approval_low_medium_only_allows_once_or_deny(self):
        controls = self._dummy_controls()
        step = Step(controls, False, confirm_mode="subtitle_bar", capsule_hwnd=42)
        # Use the actual guard and event handler, with only Win32 geometry/hit
        # queries stubbed. No physical input, foreground activation or hooks.
        with patch("open_computeruse.foreground_guard._cursor", return_value=True), patch(
                "open_computeruse.foreground_guard.physical_dpi_context"):
            step.monitor = ForegroundGuard((0,0,800,600), overlay=False, target_hwnd=7)
        step.monitor._ok = True
        step.monitor._capsule_rect = lambda hwnd: (400, 40, 600, 100) if hwnd == 42 else None
        result_box: list[str] = []

        def waiter():
            res = step.request_inline_approval(
                {"action": "删除文件", "target": "test.txt", "risk": "L2"},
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
        # Non-reusable inline MUST reject "30d" or "forever"
        self.assertFalse(step.submit_inline_decision(aid, "30d"))
        self.assertFalse(step.submit_inline_decision("wrong-id", "once"))
        guard = step.monitor
        with patch("open_computeruse.foreground_guard._hit", return_value=42), patch(
                "open_computeruse.foreground_guard._root", return_value=42):
            for x,y in [(0,0),(100,10),(250,20),(410,70),(450,75)]:
                guard.mouse_event(0x200, POINT(x,y), injected=False)
            guard.mouse_event(0x201, POINT(450,75), injected=False)
        self.assertFalse(guard.interrupted.is_set())
        self.assertTrue(step.submit_inline_decision(aid, "once"))
        t.join(2.0)
        self.assertEqual(result_box, ["once"])
        self.assertIsNone(guard._inline_target)
        guard.mouse_event(0x200, POINT(490,75), injected=False)
        self.assertTrue(guard.interrupted.is_set())

    def test_inline_guard_denies_external_input_and_ends_scope(self):
        for action in ("external_click", "right_click", "wheel", "keyboard", "foreground", "move_away", "invalid_window", "timeout"):
            with self.subTest(action=action), patch(
                    "open_computeruse.foreground_guard._cursor", return_value=True), patch(
                    "open_computeruse.foreground_guard.physical_dpi_context"), patch(
                    "open_computeruse.foreground_guard._hit", return_value=7), patch(
                    "open_computeruse.foreground_guard._root", return_value=7):
                step = Step(self._dummy_controls(), False, confirm_mode="subtitle_bar", capsule_hwnd=42)
                guard = ForegroundGuard((0,0,800,600), overlay=False, target_hwnd=7)
                step.monitor = guard
                guard._ok = True
                guard._capsule_rect = lambda hwnd: (400,40,600,100) if hwnd == 42 else None
                result = []
                def wait():
                    result.append(step.request_inline_approval({"risk":"L1"},time.monotonic()+.4,lambda:False,False))
                t = threading.Thread(target=wait); t.start()
                deadline = time.monotonic()+.2
                while not step.approval_info and time.monotonic()<deadline:
                    time.sleep(.005)
                self.assertIsNotNone(step.approval_info)
                if action == "keyboard":
                    guard.takeover.button_or_key(injected=False)
                elif action == "foreground":
                    guard.changed.set()
                elif action == "move_away":
                    guard.mouse_event(0x200, POINT(-100,0), injected=False)
                elif action == "invalid_window":
                    guard._capsule_rect = lambda hwnd: None
                    guard.mouse_event(0x200, POINT(400,50), injected=False)
                elif action != "timeout":
                    guard.mouse_event({"external_click":0x201,"right_click":0x204,"wheel":0x20A}[action],
                                      POINT(450,75), injected=False)
                t.join(1)
                self.assertEqual(result, ["deny"])
                self.assertIsNone(guard._inline_target)
                self.assertIsNone(step.approval_info)

    def test_inline_rejects_l3_unknown_and_reusable_without_pending(self):
        step = Step(self._dummy_controls(), False, confirm_mode="subtitle_bar")
        for risk,reusable in (("L3",False),("unknown",False),("L2",True),("L1",True)):
            self.assertEqual(step.request_inline_approval({"risk":risk,"action":"test","target":"fixture"},
                time.monotonic()+1, lambda:False, reusable), "deny")
            self.assertIsNone(step.approval_info)
            self.assertFalse(step.submit_inline_decision("forged","once"))

    def test_first_window_selection_without_guard_uses_native_confirmation(self):
        from open_computeruse import approval
        from open_computeruse.foreground_guard import current_step
        step = Step(self._dummy_controls(), False, confirm_mode="subtitle_bar", capsule_hwnd=42)
        self.assertIsNone(step.monitor)
        token = current_step.set(step)
        try:
            with patch.object(approval.os, "name", "nt"), patch.object(
                    approval, "_show_confirmation", return_value=approval._APPROVE) as native:
                self.assertEqual(approval._request_approval("select","fixture","select window","L1",5,None),approval._APPROVE)
                native.assert_called_once()
                self.assertIsNone(step.approval_info)
        finally:
            current_step.reset(token)

    def test_native_dialog_for_l3_unknown_and_scope_even_when_inline_configured(self):
        from open_computeruse import approval
        from open_computeruse.foreground_guard import current_step
        step = MagicMock(confirm_mode="subtitle_bar")
        with unittest.mock.patch.object(approval.os,"name","nt"), unittest.mock.patch.object(
                approval,"_show_confirmation",return_value=approval._APPROVE) as native:
            token=current_step.set(step)
            try:
                for risk,kwargs in (("L3",{}),("unknown",{}),("L2",{"durations":True}),("L1",{"application":True})):
                    approval._request_approval("test","fixture","test",risk,5,None,**kwargs)
                self.assertEqual(native.call_count,4)
                step.request_inline_approval.assert_not_called()
                step.request_inline_approval.return_value="once"
                self.assertEqual(approval._request_approval("test","fixture","test","L2",5,None),approval._APPROVE)
                self.assertEqual(native.call_count,4)
                step.request_inline_approval.assert_called_once()
            finally:
                current_step.reset(token)

    def test_capsule_nine_languages_and_unified_subtitle_surface(self):
        import json
        keys={"capsule."+key for key in ("idle","listening","executing","paused","waiting","offline","mic","pause",
            "stop","expand","collapse","close","history","preview","redacted","untrusted","approval_notice","clarify_manual")}
        locales=list((REPO_ROOT/"desktop/locales").glob("*.json"))
        self.assertEqual(len(locales),9)
        for locale in locales:
            self.assertTrue(keys <= json.loads(locale.read_text(encoding="utf-8")).keys(),locale.name)
        bar=(REPO_ROOT/"desktop/TextBar.cs").read_text(encoding="utf-8")
        app=(REPO_ROOT/"desktop/DesktopApp.cs").read_text(encoding="utf-8")
        self.assertIn("new CapsuleSubtitle(capsule, subtitleSettings, Excluded)",bar)
        self.assertNotIn("new SubtitleOverlay(",bar)
        self.assertNotIn("new SubtitleOverlay(",app)
        self.assertIn("CaptionGeneration".lower(),bar.lower())
        self.assertIn("ShowActivated = false",bar)
        self.assertIn("Interlocked.Exchange(ref captureFailure,1)",bar)
        self.assertIn("ShowWindow(hwnd,0)",bar)
        self.assertIn("capsule.ClearSensitive()",bar)
        self.assertIn("CapsuleText.TryClarificationOption(options[i],out opt)",bar)
        self.assertIn('code == "finished" || code == "expired") { HideInlineApproval()',bar)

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
                str(REPO_ROOT / "desktop" / "CapsuleSurface.cs"),
                str(REPO_ROOT / "desktop" / "CapsuleText.cs"),
                str(REPO_ROOT / "desktop" / "VoiceInput.cs"),
                str(REPO_ROOT / "desktop" / "TextPlanner.cs"),
                str(REPO_ROOT / "desktop" / "AcpAgentClient.cs"),
                str(REPO_ROOT / "desktop" / "CandidateUnicode.cs"),
                str(REPO_ROOT / "desktop" / "DshHostClient.cs"),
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
