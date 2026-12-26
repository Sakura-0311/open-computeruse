"""Tests for mixed-DPI MonitorPlacement work-area math and window positioning contracts."""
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

class MixedDpiFixture {
    static void Check(bool ok, string msg) { if (!ok) throw new Exception(msg); }

    static void AssertClose(double actual, double expected, string label) {
        if (Math.Abs(actual - expected) > 0.5)
            throw new Exception(label + ": expected " + expected + ", got " + actual);
    }

    static int Main(string[] args) {
        try {
            var asm = Assembly.LoadFrom(args[0]);
            var mp = asm.GetType("OpenComputerUseDesktop.MonitorPlacement");
            var hostRectFn = mp.GetMethod("ComputeHostWorkAreaRect", BindingFlags.Static | BindingFlags.NonPublic);
            var physRectFn = mp.GetMethod("ComputePhysicalRectInWorkArea", BindingFlags.Static | BindingFlags.NonPublic);
            Check(hostRectFn != null && physRectFn != null, "Missing MonitorPlacement helpers");

            // Secondary monitor to the right: physical x=1920..4800 (2880x1620 @ 150% = 1920x1080 DIP), primary @ 100% (96 DPI)
            var rightRect = (Rect)hostRectFn.Invoke(null, new object[] { new int[] { 1920, 0, 4800, 1620 }, 144u, 96u });
            AssertClose(rightRect.Left, 1920.0, "right monitor origin uses primary scale");
            AssertClose(rightRect.Top, 0.0, "right monitor top");
            AssertClose(rightRect.Width, 1920.0, "right monitor logical width");
            AssertClose(rightRect.Height, 1080.0, "right monitor logical height");

            // Secondary monitor to the left: negative physical X=-2560..0 (2560x1440 @ 200% = 1280x720 DIP), primary @ 100% (96 DPI)
            var leftRect = (Rect)hostRectFn.Invoke(null, new object[] { new int[] { -2560, 0, 0, 1440 }, 192u, 96u });
            AssertClose(leftRect.Left, -2560.0, "left negative-X origin uses primary scale");
            AssertClose(leftRect.Width, 1280.0, "left monitor logical width");
            AssertClose(leftRect.Height, 720.0, "left monitor logical height");

            // Primary 125% (120 DPI), secondary right starting at x=1920 @ 100% (96 DPI)
            var sec100 = (Rect)hostRectFn.Invoke(null, new object[] { new int[] { 1920, 0, 3840, 1040 }, 96u, 120u });
            AssertClose(sec100.Left, 1920.0 / 1.25, "origin scales by primary 125%");
            AssertClose(sec100.Width, 1920.0, "width scales by monitor 100%");

            // Physical bottom-right clamp inside negative-X 200% monitor
            object br = physRectFn.Invoke(null, new object[] { -2560, 0, 0, 1440, 192u, 400.0, 300.0, null, null, true, 18 });
            var rt = br.GetType();
            int brX = (int)rt.GetField("X").GetValue(br);
            int brY = (int)rt.GetField("Y").GetValue(br);
            int brW = (int)rt.GetField("Width").GetValue(br);
            int brH = (int)rt.GetField("Height").GetValue(br);
            Check(brW == 800 && brH == 600, "Expected 800x600 physical @ 200%, got " + brW + "x" + brH);
            Check(brX + brW == -36 && brY + brH == 1404, "Expected bottom-right margin 36px, got x=" + brX + " y=" + brY);

            // Physical clamp oversized window strictly inside owner work area
            object big = physRectFn.Invoke(null, new object[] { 1920, 0, 2920, 720, 144u, 900.0, 700.0, 9999, -500, false, 16 });
            int bx = (int)rt.GetField("X").GetValue(big);
            int by = (int)rt.GetField("Y").GetValue(big);
            int bw = (int)rt.GetField("Width").GetValue(big);
            int bh = (int)rt.GetField("Height").GetValue(big);
            Check(bx >= 1920 && bx + bw <= 2920, "Oversized X escaped monitor bounds");
            Check(by >= 0 && by + bh <= 720, "Oversized Y escaped monitor bounds");

            Console.WriteLine("PASS MixedDpiPlacement");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}
'''


class MixedDpiPlacementTests(unittest.TestCase):
    def test_dialogs_and_fitworkarea_avoid_primary_only_workarea(self):
        consent = (ROOT / "desktop" / "OAuthConsentWindow.cs").read_text(encoding="utf-8")
        grants = (ROOT / "desktop" / "GrantsWindow.cs").read_text(encoding="utf-8")
        app = (ROOT / "desktop" / "DesktopApp.cs").read_text(encoding="utf-8")
        self.assertNotIn("SystemParameters.WorkArea", consent)
        self.assertNotIn("SystemParameters.WorkArea", grants)
        fit_idx = app.index("private static void FitWorkArea(Window window)")
        fit_body = app[fit_idx:fit_idx + 450]
        self.assertNotIn("SystemParameters.WorkArea", fit_body)
        self.assertIn("MonitorPlacement.HostWorkArea(window)", fit_body)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF required")
    def test_compute_host_workarea_and_physical_clamp(self):
        exe_path = ROOT / "opencomputeruse.exe"
        self.assertTrue(exe_path.exists(), "Build opencomputeruse.exe first")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cs = folder / "MixedDpiFixture.cs"
            out = folder / "MixedDpiFixture.exe"
            cs.write_text(HARNESS, encoding="utf-8")
            wpf = CSC.parent / "WPF"
            comp = subprocess.run(
                [
                    str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                    f"/out:{out}",
                    f"/reference:{wpf / 'WindowsBase.dll'}",
                    str(cs),
                ],
                capture_output=True, text=True, errors="replace", timeout=30,
            )
            self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
            run = subprocess.run([str(out), str(exe_path)], capture_output=True, text=True, errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS MixedDpiPlacement", run.stdout)
