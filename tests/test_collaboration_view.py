"""Regression tests for CollaborationView incremental refresh, dropdown freeze, and response disposal."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

HARNESS = r'''
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;

class CollabViewFixture {
    static void Check(bool ok, string msg) { if (!ok) throw new Exception(msg); }

    [STAThread]
    static int Main(string[] args) {
        try {
            var asm = Assembly.LoadFrom(args[0]);
            var app = Application.Current ?? new Application();
            var desktopAppType = asm.GetType("OpenComputerUseDesktop.DesktopApp");
            var loadWindow = desktopAppType.GetMethod("LoadWindow", BindingFlags.Static | BindingFlags.NonPublic);
            var win = (Window)loadWindow.Invoke(null, null);

            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
            var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
            viewType.GetField("window", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(view, win);
            viewType.GetField("collabMatrixCombos", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(view, new List<ComboBox>());
            viewType.GetField("collabViewReady", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(view, true);

            var renderMatrix = viewType.GetMethod("RenderCollabMatrix", BindingFlags.Instance | BindingFlags.NonPublic);
            var renderSessions = viewType.GetMethod("RenderCollabSessions", BindingFlags.Instance | BindingFlags.NonPublic);
            var renderChat = viewType.GetMethod("RenderCollabChat", BindingFlags.Instance | BindingFlags.NonPublic);
            var renderTl = viewType.GetMethod("RenderCollabTimeline", BindingFlags.Instance | BindingFlags.NonPublic);

            var matrixGrid = (Grid)win.FindName("CollabMatrixGrid");
            var sessionList = (StackPanel)win.FindName("CollabSessionList");
            var chatPanel = (StackPanel)win.FindName("CollabChatMessages");
            var tlPanel = (StackPanel)win.FindName("CollabTimelineRows");

            var snap = new Dictionary<string, object> {
                { "delegate_tier_enabled", false },
                { "nodes", new object[] {
                    new Dictionary<string, object> { { "fingerprint", "fp_aaa11111" }, { "display_name", "NodeA" }, { "client_type", "codex" }, { "latest_active_chain_id", "ch_a" }, { "latest_message_id", "msg_1" } },
                    new Dictionary<string, object> { { "fingerprint", "fp_bbb22222" }, { "display_name", "NodeB" }, { "client_type", "claude" }, { "latest_active_chain_id", "ch_b" }, { "latest_message_id", "msg_2" } },
                }},
                { "matrix", new object[] {
                    new Dictionary<string, object> { { "commander_fp", "fp_aaa11111" }, { "target_fp", "fp_bbb22222" }, { "level", "off" } },
                }},
                { "limits", new Dictionary<string, object> { { "global_paused", false }, { "default_context_rounds", 10L } } },
                { "chains", new object[] {
                    new Dictionary<string, object> {
                        { "chain_id", "ch_a" }, { "title", "Topic A" }, { "status", "active" }, { "paused", false },
                        { "archived", false }, { "is_legacy_history", false }, { "unread_count", 1L }, { "message_count", 1L },
                        { "queued_count", 1L }, { "last_message_summary", "hello A" }, { "participants", new object[] {
                            new Dictionary<string, object> { { "fingerprint", "fp_aaa11111" }, { "display_name", "NodeA" } }
                        }}
                    },
                    new Dictionary<string, object> {
                        { "chain_id", "ch_b" }, { "title", "Topic B" }, { "status", "paused" }, { "paused", true },
                        { "archived", false }, { "is_legacy_history", false }, { "unread_count", 0L }, { "message_count", 1L },
                        { "queued_count", 0L }, { "last_message_summary", "hello B" }, { "participants", new object[] {
                            new Dictionary<string, object> { { "fingerprint", "fp_bbb22222" }, { "display_name", "NodeB" } }
                        }}
                    }
                }},
                { "messages", new object[] {
                    new Dictionary<string, object> {
                        { "id", "msg_1" }, { "chain_id", "ch_a" }, { "from_fp", "fp_aaa11111" }, { "to_fp", "fp_bbb22222" },
                        { "from_label", "NodeA" }, { "to_label", "NodeB" }, { "sender_kind", "agent" },
                        { "kind", "message" }, { "delivery_status", "queued" }, { "limited", false },
                        { "chain_broken", false }, { "text", "hello A" }, { "result_summary", "" }, { "status_note", "" }, { "created_at", 1700000000.0 }
                    },
                    new Dictionary<string, object> {
                        { "id", "msg_2" }, { "chain_id", "ch_b" }, { "from_fp", "fp_bbb22222" }, { "to_fp", "fp_aaa11111" },
                        { "from_label", "NodeB" }, { "to_label", "NodeA" }, { "sender_kind", "agent" },
                        { "kind", "message" }, { "delivery_status", "delivered" }, { "limited", false },
                        { "chain_broken", false }, { "text", "hello B" }, { "result_summary", "" }, { "status_note", "" }, { "created_at", 1700000001.0 }
                    }
                }},
                { "timeline", new object[] {
                    new Dictionary<string, object> { { "ts", 1700000000.0 }, { "event_type", "message_sent" }, { "summary", "sent" }, { "chain_id", "ch_a" }, { "approval_record", "ok" } }
                }}
            };

            // 1. First render populates matrix, 2 session cards, ONLY active session A message bubble, and timeline.
            renderMatrix.Invoke(view, new object[] { snap });
            renderSessions.Invoke(view, new object[] { snap });
            renderChat.Invoke(view, new object[] { snap });
            renderTl.Invoke(view, new object[] { snap });
            Check(matrixGrid.Children.Count > 0 && sessionList.Children.Count == 2 && chatPanel.Children.Count == 1 && tlPanel.Children.Count == 1,
                "Initial render missing children");

            var firstCombo = (ComboBox)null;
            foreach (UIElement el in matrixGrid.Children) { if (el is ComboBox) { firstCombo = (ComboBox)el; break; } }
            var firstChat = chatPanel.Children[0];
            var firstTl = tlPanel.Children[0];
            Check(firstCombo != null, "Expected ComboBox in matrix");

            // 2. Identical snapshot skips rebuild (keeps exact UIElement instances).
            renderMatrix.Invoke(view, new object[] { snap });
            renderChat.Invoke(view, new object[] { snap });
            renderTl.Invoke(view, new object[] { snap });
            var sameCombo = (ComboBox)null;
            foreach (UIElement el in matrixGrid.Children) { if (el is ComboBox) { sameCombo = (ComboBox)el; break; } }
            Check(object.ReferenceEquals(firstCombo, sameCombo), "Unchanged matrix rebuilt ComboBox");
            Check(object.ReferenceEquals(firstChat, chatPanel.Children[0]), "Unchanged chat rebuilt bubble");
            Check(object.ReferenceEquals(firstTl, tlPanel.Children[0]), "Unchanged timeline rebuilt row");

            // 2b. Activity in Session B does NOT rebuild Session A's visible bubble!
            var snapBUpdate = new Dictionary<string, object>(snap);
            snapBUpdate["messages"] = new object[] {
                ((object[])snap["messages"])[0],
                ((object[])snap["messages"])[1],
                new Dictionary<string, object> {
                    { "id", "msg_3" }, { "chain_id", "ch_b" }, { "from_fp", "fp_bbb22222" }, { "to_fp", "fp_aaa11111" },
                    { "from_label", "NodeB" }, { "to_label", "NodeA" }, { "sender_kind", "agent" },
                    { "kind", "message" }, { "delivery_status", "queued" }, { "limited", false },
                    { "chain_broken", false }, { "text", "hello B2" }, { "result_summary", "" }, { "status_note", "" }, { "created_at", 1700000002.0 }
                }
            };
            renderChat.Invoke(view, new object[] { snapBUpdate });
            Check(object.ReferenceEquals(firstChat, chatPanel.Children[0]), "Session B message must not rebuild active Session A view");

            // 3. MatrixDropDownOpenForTest freezes rebuild on changed snapshot, then flushes cleanly.
            var updatedSnap = new Dictionary<string, object>(snap);
            updatedSnap["matrix"] = new object[] {
                new Dictionary<string, object> { { "commander_fp", "fp_aaa11111" }, { "target_fp", "fp_bbb22222" }, { "level", "message" } },
            };
            var testFlag = viewType.GetField("MatrixDropDownOpenForTest", BindingFlags.Instance | BindingFlags.NonPublic);
            testFlag.SetValue(view, true);
            renderMatrix.Invoke(view, new object[] { updatedSnap });
            var deferredFlag = (bool)viewType.GetField("collabMatrixDeferred", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(view);
            Check(deferredFlag, "Changed snapshot while dropdown open must set collabMatrixDeferred");
            var stillCombo = (ComboBox)null;
            foreach (UIElement el in matrixGrid.Children) { if (el is ComboBox) { stillCombo = (ComboBox)el; break; } }
            Check(object.ReferenceEquals(firstCombo, stillCombo), "Open dropdown must freeze matrix rebuild");

            testFlag.SetValue(view, false);
            viewType.GetMethod("FlushDeferredCollabMatrix", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(view, null);
            Check(!(bool)viewType.GetField("collabMatrixDeferred", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(view), "FlushDeferredCollabMatrix must clear deferred flag");
            var rebuiltCombo = (ComboBox)null;
            foreach (UIElement el in matrixGrid.Children) { if (el is ComboBox) { rebuiltCombo = (ComboBox)el; break; } }
            Check(!object.ReferenceEquals(firstCombo, rebuiltCombo), "Deferred rebuild must apply after dropdown closes");

            // 4. Context rounds estimate & 50-round warning visibility
            var ctxBox = (TextBox)win.FindName("CollabContextRoundsBox");
            var ctxWarn = (TextBlock)win.FindName("CollabContextRoundsWarn");
            var updateHint = viewType.GetMethod("UpdateContextRoundsHintUi", BindingFlags.Instance | BindingFlags.NonPublic);
            ctxBox.Text = "0";
            updateHint.Invoke(view, null);
            Check(ctxWarn.Visibility == Visibility.Collapsed, "Warning must be hidden at 0 rounds");
            ctxBox.Text = "50";
            updateHint.Invoke(view, null);
            Check(ctxWarn.Visibility == Visibility.Visible, "Warning must appear at 50 rounds");

            // 5. Sidebar click jump selects Agent B's latest active session & message
            viewType.GetField("lastInteropSnapshot", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(view, snap);
            viewType.GetMethod("OpenCollabChatForAgent", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(view, new object[] { "fp_bbb22222" });
            Check((string)viewType.GetField("collabSelectedSessionId", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(view) == "ch_b", "Expected jump to ch_b");
            Check((string)viewType.GetField("collabHighlightedMessageId", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(view) == "msg_2", "Expected highlight msg_2");

            Console.WriteLine("PASS CollaborationView incremental refresh, dropdown freeze, multi-session, and ctx rounds");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}
'''


class CollaborationViewTests(unittest.TestCase):
    def test_error_response_is_disposed_with_using(self):
        src = (ROOT / "desktop" / "CollaborationView.cs").read_text(encoding="utf-8")
        self.assertIn("using (var errResp = ex.Response as HttpWebResponse)", src)
        self.assertNotIn("\n                var errResp = ex.Response as HttpWebResponse;", src)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF required")
    def test_incremental_refresh_and_dropdown_freeze(self):
        exe_path = ROOT / "opencomputeruse.exe"
        self.assertTrue(exe_path.exists(), "Build opencomputeruse.exe first")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cs = folder / "CollabViewFixture.cs"
            out = folder / "CollabViewFixture.exe"
            cs.write_text(HARNESS, encoding="utf-8")
            wpf = CSC.parent / "WPF"
            comp = subprocess.run(
                [
                    str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                    f"/out:{out}",
                    f"/reference:{wpf / 'WindowsBase.dll'}",
                    f"/reference:{wpf / 'PresentationCore.dll'}",
                    f"/reference:{wpf / 'PresentationFramework.dll'}",
                    "/reference:System.Xaml.dll",
                    str(cs),
                ],
                capture_output=True, text=True, errors="replace", timeout=30,
            )
            self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
            env = {**os.environ, "GEMINI_MCP_STATE_DIR": str(folder / "state"), "LOCALAPPDATA": str(folder / "local")}
            run = subprocess.run([str(out), str(exe_path)], capture_output=True, text=True, errors="replace", timeout=20, env=env)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS CollaborationView", run.stdout)
