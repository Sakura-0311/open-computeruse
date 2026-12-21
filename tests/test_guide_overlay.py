"""Tests for Guide overlay coordinate mapping across mixed DPI and negative secondary monitors."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

GUIDE_HARNESS = r"""
using System;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        public static string GetUserDataDir() { return Environment.CurrentDirectory; }
    }
}

class Harness {
    static void Check(bool cond, string msg) {
        if (!cond) throw new Exception("FAIL: " + msg);
    }

    static bool Near(double a, double b) { return Math.Abs(a - b) < 0.6; }

    static int Main() {
        // 1. Primary 100% DPI using UIA element physical rect
        var g1 = GuideOverlay.ComputeGuideOverlay(
            new int[] { 0, 0, 1920, 1080 },
            new int[] { 100, 100, 900, 700 },
            96,
            new int[] { 500, 300, 620, 340 },
            null,
            null);
        Check(g1.HasTarget && g1.HasArrow, "g1 target and arrow");
        Check(Near(g1.TargetDip.X, 500) && Near(g1.TargetDip.Y, 300), "g1 pos");
        Check(Near(g1.TargetDip.Width, 120) && Near(g1.TargetDip.Height, 40), "g1 size");

        // 2. Primary 125% DPI using normalized box 0..1000
        var g2 = GuideOverlay.ComputeGuideOverlay(
            new int[] { 0, 0, 1920, 1080 },
            new int[] { 200, 100, 1200, 900 },
            120,
            null,
            new int[] { 500, 500, 600, 550 },
            new int[] { 300, 400 });
        Check(g2.HasTarget && g2.HasArrow, "g2 target and arrow");
        // physical left = 200 + 500 = 700, dip = 700 / 1.25 = 560
        Check(Near(g2.TargetDip.X, 560), "g2 X expected 560 got " + g2.TargetDip.X);
        // physical top = 100 + 400 = 500, dip = 500 / 1.25 = 400
        Check(Near(g2.TargetDip.Y, 400), "g2 Y expected 400 got " + g2.TargetDip.Y);

        // 3. Negative-coordinate secondary monitor at 150% DPI (-1920, -340, 0, 740)
        var g3 = GuideOverlay.ComputeGuideOverlay(
            new int[] { -1920, -340, 0, 740 },
            new int[] { -1600, -200, -400, 600 },
            144,
            new int[] { -1020, 110, -870, 170 },
            null,
            null);
        Check(g3.HasTarget, "g3 target");
        Check(g3.MonitorPhysical.X == -1920 && g3.MonitorPhysical.Y == -340, "g3 monitor origin");
        // relative physical X = -1020 - (-1920) = 900, dip = 900 / 1.5 = 600
        Check(Near(g3.TargetDip.X, 600), "g3 X expected 600 got " + g3.TargetDip.X);
        // relative physical Y = 110 - (-340) = 450, dip = 450 / 1.5 = 300
        Check(Near(g3.TargetDip.Y, 300), "g3 Y expected 300 got " + g3.TargetDip.Y);
        Check(Near(g3.TargetDip.Width, 100) && Near(g3.TargetDip.Height, 40), "g3 size");

        // 4. Out-of-bounds box is clamped cleanly inside the monitor
        var g4 = GuideOverlay.ComputeGuideOverlay(
            new int[] { 0, 0, 1280, 720 },
            new int[] { 0, 0, 1280, 720 },
            96,
            new int[] { -50, -30, 1500, 800 },
            null,
            null);
        Check(g4.TargetDip.Left >= 0 && g4.TargetDip.Top >= 0 && g4.TargetDip.Right <= 1280 && g4.TargetDip.Bottom <= 720,
            "g4 must clamp inside monitor");

        Console.WriteLine("OK");
        return 0;
    }
}
"""


class GuideOverlayTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_guide_geometry_mixed_dpi_and_negative_monitor(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as temp:
            harness = Path(temp) / "Harness.cs"
            exe = Path(temp) / "Harness.exe"
            harness.write_text(GUIDE_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Drawing.dll'}",
                f"/reference:{framework / 'System.Windows.Forms.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                str(REPO_ROOT / "desktop" / "SubtitleOverlay.cs"),
                str(REPO_ROOT / "desktop" / "GuideOverlay.cs"),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("OK", run.stdout)
