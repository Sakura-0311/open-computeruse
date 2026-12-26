"""Unit tests for CollaborationSidebar geometry, mixed-DPI docking, no-activate style, and reduced motion."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

HARNESS = r'''
using System;
using System.Reflection;
using System.Windows;
using System.Windows.Interop;

class SidebarFixture {
    static void Check(bool ok, string msg) { if (!ok) throw new Exception(msg); }

    [STAThread]
    static int Main(string[] args) {
        try {
            var asm = Assembly.LoadFrom(args[0]);
            var sidebarType = asm.GetType("OpenComputerUseDesktop.CollaborationSidebar");
            var edgeEnum = asm.GetType("OpenComputerUseDesktop.SidebarDockEdge");
            var compute = sidebarType.GetMethod("ComputeSidebarRect", BindingFlags.Static | BindingFlags.NonPublic);
            var noActivateCheck = sidebarType.GetMethod("IsNoActivateToolWindow", BindingFlags.Static | BindingFlags.NonPublic);
            Check(compute != null && noActivateCheck != null, "Missing sidebar static helpers");

            // Never docks to Top: Sidekick occupies top safe margin.
            string[] edgeNames = Enum.GetNames(edgeEnum);
            Check(edgeNames.Length == 2, "Sidebar must only support Left and Right edges");

            object leftEdge = Enum.Parse(edgeEnum, "Left");
            object rightEdge = Enum.Parse(edgeEnum, "Right");

            // Test mixed DPI: 96, 144 (150%), 192 (200%)
            uint[] dpis = new uint[] { 96u, 144u, 192u };
            foreach (uint dpi in dpis) {
                double scale = dpi / 96.0;
                int workW = (int)(1920 * scale);
                int workH = (int)(1040 * scale);
                int workLeft = (dpi == 144u) ? 1920 : 0; // secondary monitor offset
                int workRight = workLeft + workW;
                object rObj = compute.Invoke(null, new object[] { workLeft, 0, workRight, workH, dpi, rightEdge, false, 96.0, 260.0, 96.0 });
                var t = rObj.GetType();
                int x = (int)t.GetField("X").GetValue(rObj);
                int y = (int)t.GetField("Y").GetValue(rObj);
                int w = (int)t.GetField("Width").GetValue(rObj);
                int h = (int)t.GetField("Height").GetValue(rObj);
                Check(x + w == workRight, "Right dock did not flush to right edge at dpi=" + dpi);
                Check(y >= (int)Math.Round(96.0 * scale), "Sidebar invaded Sidekick top safe margin at dpi=" + dpi);
                Check(y + h <= workH, "Sidebar overflowed monitor work height at dpi=" + dpi);

                object lObj = compute.Invoke(null, new object[] { workLeft, 0, workRight, workH, dpi, leftEdge, true, 96.0, 260.0, 96.0 });
                int lx = (int)t.GetField("X").GetValue(lObj);
                int lw = (int)t.GetField("Width").GetValue(lObj);
                Check(lx == workLeft, "Left dock did not flush to left edge at dpi=" + dpi);
                Check(lw < w, "Collapsed width must be narrower than expanded width at dpi=" + dpi);
            }

            // Instantiate sidebar, verify WS_EX_NOACTIVATE + WS_EX_TOOLWINDOW and ReducedMotion toggle
            var app = Application.Current ?? new Application();
            var ctor = sidebarType.GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic, null, new Type[] { typeof(Action<string>) }, null);
            var sb = (Window)ctor.Invoke(new object[] { new Action<string>(fp => { }) });
            var helper = new WindowInteropHelper(sb);
            IntPtr hwnd = helper.EnsureHandle();
            bool isNoAct = (bool)noActivateCheck.Invoke(null, new object[] { hwnd });
            Check(isNoAct, "Sidebar HWND missing WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW");

            var forceReduced = sidebarType.GetProperty("ForceReducedMotion", BindingFlags.Instance | BindingFlags.NonPublic);
            var reducedProp = sidebarType.GetProperty("ReducedMotion", BindingFlags.Instance | BindingFlags.NonPublic);
            forceReduced.SetValue(sb, true, null);
            Check((bool)reducedProp.GetValue(sb, null) == true, "ReducedMotion did not activate when forced");

            // Fresh empty snapshot must render zero nodes and zero active signals (no false positives).
            sbTypeEnsureNoPersist(sidebarType, sb);
            var applySnap = sidebarType.GetMethod("ApplySnapshot", BindingFlags.Instance | BindingFlags.NonPublic);
            applySnap.Invoke(sb, new object[] { new System.Collections.Generic.Dictionary<string, object> {
                { "nodes", new object[0] }, { "visual_signals", new object[0] }
            } });
            int nodeCnt = (int)sidebarType.GetProperty("RenderedNodeCount", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb, null);
            int sigCnt = (int)sidebarType.GetProperty("ActiveSignalCount", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb, null);
            Check(nodeCnt == 0 && sigCnt == 0, "Empty snapshot showed phantom nodes/signals");

            // I-6: Swarm queued+limited branch renders AMBER (not green), ReducedMotion blinks branch dots
            var swarmSnap = new System.Collections.Generic.Dictionary<string, object> {
                { "nodes", new object[] {
                    new System.Collections.Generic.Dictionary<string, object> { { "fingerprint", "fp_a" }, { "display_name", "A" }, { "status", "idle" }, { "effective_status", "idle" }, { "unread_count", 0 } },
                    new System.Collections.Generic.Dictionary<string, object> { { "fingerprint", "fp_b" }, { "display_name", "B" }, { "status", "busy" }, { "effective_status", "busy" }, { "unread_count", 1 } },
                    new System.Collections.Generic.Dictionary<string, object> { { "fingerprint", "fp_c" }, { "display_name", "C" }, { "status", "idle" }, { "effective_status", "idle" }, { "unread_count", 0 } },
                }},
                { "visual_signals", new object[] {
                    new System.Collections.Generic.Dictionary<string, object> {
                        { "type", "swarm_beacon" }, { "id", "swb_1" }, { "from_fp", "fp_a" }, { "ts", 1.0 },
                        { "branches", new object[] {
                            new System.Collections.Generic.Dictionary<string, object> { { "to_fp", "fp_b" }, { "delivery_status", "queued" }, { "limited", true }, { "rejected", false } },
                            new System.Collections.Generic.Dictionary<string, object> { { "to_fp", "fp_c" }, { "delivery_status", "blocked" }, { "limited", false }, { "rejected", true } },
                        }}
                    }
                }}
            };
            applySnap.Invoke(sb, new object[] { swarmSnap });
            var canvas = (System.Windows.Controls.Canvas)sidebarType.GetField("railVizCanvas", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb);
            int greenBranch = 0, amberBranch = 0;
            foreach (UIElement el in canvas.Children) {
                var ln = el as System.Windows.Shapes.Line;
                if (ln != null && ln.Stroke is System.Windows.Media.SolidColorBrush) {
                    var col = ((System.Windows.Media.SolidColorBrush)ln.Stroke).Color;
                    if (col.G > 180 && col.R < 100 && col.B < 160) greenBranch++;
                    if (col.R > 220 && col.G > 140 && col.B < 100) amberBranch++;
                }
            }
            Check(amberBranch >= 1 && greenBranch == 0, "Queued swarm branch must draw amber, not green (amber=" + amberBranch + ", green=" + greenBranch + ")");
            var blinkTick = sidebarType.GetMethod("OnReducedBlinkTick", BindingFlags.Instance | BindingFlags.NonPublic);
            blinkTick.Invoke(sb, new object[] { sb, EventArgs.Empty });
            var dots = (System.Collections.Generic.Dictionary<string, System.Windows.Shapes.Ellipse>)sidebarType.GetField("nodeStatusDots", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb);
            bool blinked = dots["fp_b"].Opacity < 0.99 || dots["fp_c"].Opacity < 0.99;
            if (!blinked) {
                blinkTick.Invoke(sb, new object[] { sb, EventArgs.Empty });
                blinked = dots["fp_b"].Opacity < 0.99 || dots["fp_c"].Opacity < 0.99;
            }
            Check(blinked, "ReducedMotion must blink swarm branch status dots");

            // M-1: animTimer stops after delivered_flash expires and stale signal IDs are pruned
            forceReduced.SetValue(sb, false, null);
            var firstSeen = (System.Collections.Generic.Dictionary<string, double>)sidebarType.GetField("signalFirstSeenSec", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb);
            var doneSnap = new System.Collections.Generic.Dictionary<string, object> {
                { "nodes", swarmSnap["nodes"] },
                { "visual_signals", new object[] {
                    new System.Collections.Generic.Dictionary<string, object> { { "type", "p2p" }, { "id", "msg_fin" }, { "from_fp", "fp_a" }, { "to_fp", "fp_b" }, { "viz_state", "delivered_flash" }, { "ts", 2.0 } }
                }}
            };
            applySnap.Invoke(sb, new object[] { doneSnap });
            Check(firstSeen.Count == 1 && firstSeen.ContainsKey("msg_fin"), "Expected stale signal IDs pruned, got " + firstSeen.Count);
            firstSeen["msg_fin"] = firstSeen["msg_fin"] - 3.0;
            sidebarType.GetMethod("OnAnimationTick", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(sb, new object[] { sb, EventArgs.Empty });
            var animTimer = (System.Windows.Threading.DispatcherTimer)sidebarType.GetField("animTimer", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb);
            Check(!animTimer.IsEnabled, "animTimer must stop after finite delivered_flash expires");

            // ReducedMotion: stops reducedBlinkTimer and resets dot opacity after finite signal expiry
            forceReduced.SetValue(sb, true, null);
            applySnap.Invoke(sb, new object[] { doneSnap });
            firstSeen["msg_fin"] = firstSeen["msg_fin"] - 3.0;
            blinkTick.Invoke(sb, new object[] { sb, EventArgs.Empty });
            var blinkTimer = (System.Windows.Threading.DispatcherTimer)sidebarType.GetField("reducedBlinkTimer", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(sb);
            Check(!blinkTimer.IsEnabled, "reducedBlinkTimer must stop after finite signal expires");
            Check(dots["fp_b"].Opacity > 0.99, "Status dot opacity must reset to 1.0 after ReducedMotion expires");

            // Swarm beacon clears from canvas after 2.4s when no branch is queued/in_progress
            forceReduced.SetValue(sb, false, null);
            var doneSwarm = new System.Collections.Generic.Dictionary<string, object> {
                { "nodes", swarmSnap["nodes"] },
                { "visual_signals", new object[] {
                    new System.Collections.Generic.Dictionary<string, object> {
                        { "type", "swarm_beacon" }, { "id", "swb_done" }, { "from_fp", "fp_a" }, { "ts", 3.0 },
                        { "branches", new object[] {
                            new System.Collections.Generic.Dictionary<string, object> { { "to_fp", "fp_b" }, { "delivery_status", "delivered" }, { "limited", false }, { "rejected", false } }
                        }}
                    }
                }}
            };
            applySnap.Invoke(sb, new object[] { doneSwarm });
            firstSeen["swb_done"] = firstSeen["swb_done"] - 3.0;
            sidebarType.GetMethod("OnAnimationTick", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(sb, new object[] { sb, EventArgs.Empty });
            Check(canvas.Children.Count == 0, "Expired non-active swarm beacon must clear from canvas");

            // WM_DPICHANGED deferred while isDragging == true
            var isDragField = sidebarType.GetField("isDragging", BindingFlags.Instance | BindingFlags.NonPublic);
            var pendDpiField = sidebarType.GetField("pendingDpiReposition", BindingFlags.Instance | BindingFlags.NonPublic);
            isDragField.SetValue(sb, true);
            pendDpiField.SetValue(sb, false);
            var wpDrag = sidebarType.GetMethod("WndProc", BindingFlags.Instance | BindingFlags.NonPublic);
            object[] wpDragArgs = new object[] { IntPtr.Zero, 0x02E0, IntPtr.Zero, IntPtr.Zero, false };
            wpDrag.Invoke(sb, wpDragArgs);
            Check((bool)wpDragArgs[4] == true && (bool)pendDpiField.GetValue(sb) == true, "WM_DPICHANGED must defer reposition while dragging");
            isDragField.SetValue(sb, false);
            pendDpiField.SetValue(sb, false);

            // M-2: WndProc handles WM_DPICHANGED (0x02E0)
            var wp = sidebarType.GetMethod("WndProc", BindingFlags.Instance | BindingFlags.NonPublic);
            object[] wpArgs = new object[] { IntPtr.Zero, 0x02E0, IntPtr.Zero, IntPtr.Zero, false };
            wp.Invoke(sb, wpArgs);
            Check((bool)wpArgs[4] == true, "Sidebar WndProc must handle WM_DPICHANGED (0x02E0)");

            // M-3: Narrow high-DPI (1024x768@120) leaves clearance for multiline top subtitle (640x110)
            var mpType = asm.GetType("OpenComputerUseDesktop.MonitorPlacement");
            var computeSub = mpType.GetMethod("ComputeSubtitleRect", BindingFlags.Static | BindingFlags.NonPublic, null, new Type[] {
                typeof(int), typeof(int), typeof(int), typeof(int), typeof(uint), typeof(double), typeof(double), typeof(bool)
            }, null);
            var nSb = compute.Invoke(null, new object[] { 0, 0, 1024, 728, 120u, rightEdge, false, 96.0, 422.0, 96.0 });
            var nSub = computeSub.Invoke(null, new object[] { 0, 0, 1024, 728, 120u, 640.0, 110.0, false });
            var rt2 = nSb.GetType();
            int nsx = (int)rt2.GetField("X").GetValue(nSb), nsy = (int)rt2.GetField("Y").GetValue(nSb), nsw = (int)rt2.GetField("Width").GetValue(nSb), nsh = (int)rt2.GetField("Height").GetValue(nSb);
            int nbx = (int)rt2.GetField("X").GetValue(nSub), nby = (int)rt2.GetField("Y").GetValue(nSub), nbw = (int)rt2.GetField("Width").GetValue(nSub), nbh = (int)rt2.GetField("Height").GetValue(nSub);
            bool overlap = !(nsx + nsw <= nbx || nbx + nbw <= nsx || nsy + nsh <= nby || nby + nbh <= nsy);
            Check(!overlap, "Expected zero overlap at 1024x768@120 with tall subtitle");

            var closeMethod = sidebarType.GetMethod("CloseSidebar", BindingFlags.Instance | BindingFlags.NonPublic);
            closeMethod.Invoke(sb, null);
            Console.WriteLine("PASS CollaborationSidebar geometry, mixed-DPI, no-activate, and reduced-motion");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }

    static void sbTypeEnsureNoPersist(Type sidebarType, Window sb) {
        var pf = sidebarType.GetField("PersistPreferences", BindingFlags.Instance | BindingFlags.NonPublic);
        if (pf != null) pf.SetValue(sb, false);
    }
}
'''


class CollabSidebarTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF required")
    def test_sidebar_geometry_dpi_noactivate_and_reduced_motion(self):
        exe_path = ROOT / "opencomputeruse.exe"
        self.assertTrue(exe_path.exists(), "Build opencomputeruse.exe before running sidebar fixture test")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cs = folder / "SidebarFixture.cs"
            out = folder / "SidebarFixture.exe"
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
            run = subprocess.run([str(out), str(exe_path)], capture_output=True, text=True, errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS CollaborationSidebar", run.stdout)
