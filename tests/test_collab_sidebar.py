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
