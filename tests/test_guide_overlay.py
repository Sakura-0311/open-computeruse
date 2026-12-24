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
using System.Collections.Generic;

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

    [STAThread]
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

        Check(GuideOverlay.ViewportMatches(new int[] {100,100,700,600},
            new MonitorPlacement.RECT {Left=100,Top=100,Right=700,Bottom=600}), "exact captured client");
        Check(!GuideOverlay.ViewportMatches(new int[] {100,100,700,600},
            new MonitorPlacement.RECT {Left=100,Top=101,Right=700,Bottom=600}), "client changed with same top-level bounds fails");
        // Strict overlay placement: physical rectangle, real inverse DPI transform
        // and layout extent must all agree, including negative monitor coordinates.
        var physical = new PhysicalRect { X = -1920, Y = -340, Width = 1920, Height = 1080 };
        var actual = new MonitorPlacement.RECT { Left = -1920, Top = -340, Right = 0, Bottom = 740 };
        foreach (uint dpi in new uint[] {96,120,144})
        {
            double scale = dpi / 96.0, inverse = 1.0 / scale;
            var stable = new System.Windows.Media.Matrix(inverse,0,0,inverse,0,0);
            Check(GuideOverlay.PlacementMatches(physical,actual,stable,dpi,1920/scale,1080/scale), "matching physical bounds and monitor DPI");
            var wrong = actual; wrong.Right++;
            Check(!GuideOverlay.PlacementMatches(physical,wrong,stable,dpi,1920/scale,1080/scale), "WPF moved the physical edge");
            Check(!GuideOverlay.PlacementMatches(physical,actual,stable,dpi,1920/scale-2,1080/scale), "canvas scale mismatch");
            Check(!GuideOverlay.PlacementMatches(physical,actual,stable,dpi,Double.NaN,1080/scale), "non-finite layout refused");
            Check(!GuideOverlay.PlacementMatches(physical,actual,new System.Windows.Media.Matrix(inverse,0,0,inverse,2,0),dpi,1920/scale,1080/scale), "transform offset refused");
        }
        Check(!GuideOverlay.PlacementMatches(physical,actual,System.Windows.Media.Matrix.Identity,144,1280,720), "WPF delayed DPI update refused");
        Check(!GuideOverlay.PlacementMatches(physical,actual,System.Windows.Media.Matrix.Identity,0,1920,1080), "unknown DPI refused");
        // Raw Agent action without model Guide metadata: all types are derivable.
        var view = new Dictionary<string, object> {
            { "rect", new int[] { 100, 200, 900, 600 } },
            { "jpeg", "synthetic" },
            { "controls", new object[] { new Dictionary<string, object> {
                { "element_ref", "ref1" }, { "role", "Button" }, { "rect", new int[] { 110, 210, 180, 250 } }
            } } }
        };
        var element = GuideCandidate.Derive(view, "{\"element_ref\":\"ref1\"}");
        Check(element != null && element.Target[0] == 110, "pinned element rect");
        var elementGeom = GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800},120,element);
        Check(elementGeom.HasPointer && Near(elementGeom.PointerDip.X, 145/1.25) &&
            Near(elementGeom.PointerDip.Y, 230/1.25), "element planned pointer at exact integer center");
        var semantic = GuideCandidate.Derive(view, "{\"invoke_element_ref\":\"ref1\"}");
        Check(semantic != null && semantic.Kind == "invoke" && semantic.SummaryKey == "guide_action_invoke",
            "semantic action has a distinct non-pointer summary");
        var semanticGeom = GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800},120,semantic);
        Check(semanticGeom.HasTarget && !semanticGeom.HasPointer && !semanticGeom.HasActionPoint,
            "semantic action outlines target without depicting a pointer movement");
        var receipt = new Dictionary<string, object> {
            {"state","observed"},{"delivered",true},{"unknown",false},{"fresh",true},{"uncertain",false},{"changed",true},{"accessibility_complete",true},
            {"after_view",new Dictionary<string,object>()},
            {"evidence",new Dictionary<string,object> {{"changed",true},{"uncertain",false},{"title_changed",false},
                {"focus_changed",false},{"controls_added",new object[0]},{"controls_removed",new object[0]},
                {"summary","Changed"},{"title_before","Fixture"},{"title_after","Fixture"}} }
        };
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "pixel-only repaint is weak evidence");
        ((Dictionary<string,object>)receipt["evidence"])["controls_added"]=new object[] {"Counter 2"};
        Check(GuideCandidate.SemanticFeedbackVerified(receipt), "valid observed structural semantic effect");
        receipt["accessibility_complete"]=false;
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "incomplete UIA cannot prove structural effect");
        receipt.Remove("accessibility_complete");
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "missing UIA completeness rejects");
        receipt["accessibility_complete"]=true;
        receipt["uncertain"]=true;
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "delivered but uncertain never permits next action");
        receipt["uncertain"]=false;receipt.Remove("fresh");
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "missing freshness never permits next action");
        receipt["fresh"]=true;receipt["unknown"]="false";
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "invalid boolean never permits next action");
        receipt["unknown"]=false;receipt["changed"]=false;
        Check(!GuideCandidate.SemanticFeedbackVerified(receipt), "contradictory evidence never permits next action");
        var negative = new GuideCandidate { Kind = "element",
            Target = new int[] {-1021,-101,-870,42}, ElementPoint = new int[] {-946,-30},
            Viewport = new int[] {-1600,-200,-400,600} };
        var negativeGeom = GuideOverlay.ComputeCandidateOverlay(new int[]{-1920,-340,0,740},144,negative);
        Check(negativeGeom.HasPointer && Near(negativeGeom.PointerDip.X, 974/1.5) &&
            Near(negativeGeom.PointerDip.Y, 310/1.5), "negative odd rect floor center at 150% DPI");
        var crossView = new Dictionary<string, object> {
            { "rect", new int[] {-200,100,300,500} }, { "jpeg", "synthetic" },
            { "controls", new object[] {
                new Dictionary<string, object> { {"element_ref","partial"}, {"rect",new int[]{-240,110,-140,160}} },
                new Dictionary<string, object> { {"element_ref","outside"}, {"rect",new int[]{-270,110,-210,160}} },
                new Dictionary<string, object> { {"element_ref","cross"}, {"rect",new int[]{-21,150,100,190}} }
            } }
        };
        var partial = GuideCandidate.Derive(crossView,"{\"element_ref\":\"partial\"}");
        Check(partial != null && partial.ElementPoint[0] == -190 && partial.Target[0] == -200,
            "clip presentation to viewport, preserve the backend center");
        Check(GuideCandidate.Derive(crossView,"{\"element_ref\":\"outside\"}") == null,
            "non-client center is refused even if valid UIA metadata exists");
        var cross = GuideCandidate.Derive(crossView,"{\"element_ref\":\"cross\"}");
        Check(cross != null && cross.MonitorAnchor()[0] == 39, "monitor anchor uses original backend center");
        Check(GuideOverlay.ComputeCandidateOverlay(new int[]{-1920,0,0,1080},96,cross) == null,
            "never render a misleading marker on the left monitor");
        var crossRight = GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1920,1080},144,cross);
        Check(crossRight != null && crossRight.TargetDip.Left == 0 &&
            Near(crossRight.PointerDip.X,39/1.5) && Near(crossRight.PointerDip.Y,170/1.5),
            "right monitor renders only its visible portion and unchanged center");
        var crossDrag = GuideCandidate.Derive(crossView,"{\"drag\":[0,500,1000,500]}");
        Check(crossDrag != null &&
            GuideOverlay.ComputeCandidateOverlay(new int[]{-1920,0,0,1080},96,crossDrag) == null &&
            GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1920,1080},144,crossDrag) == null,
            "cross-monitor drag cannot be marked by a single monitor");
        var click = GuideCandidate.Derive(view, "{\"click\":[1000,1000]}");
        Check(click != null && click.Start[0] == 899 && click.Start[1] == 599, "click exact endpoint");
        var clickGeom = GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800}, 120, click);
        Check(clickGeom.HasActionPoint && Near(clickGeom.ActionStartDip.X, 899/1.25), "click exact marker");
        Check(clickGeom.HasPointer && clickGeom.PointerDip == clickGeom.ActionStartDip,
            "planned pointer hotspot equals click");
        // Decorative cursor flips rather than shifting the actual target at all monitor corners.
        foreach (var tip in new[] {new System.Windows.Point(0, 0),new System.Windows.Point(1279, 0),
            new System.Windows.Point(0, 719),new System.Windows.Point(1279, 719)})
        {
            var outline = GuideCanvas.ComputePointerOutline(tip,1280,720);
            Check(outline != null && outline.Length == 7 && outline[0] == tip, "edge pointer preserves hotspot");
            foreach (var p in outline)
                Check(p.X >= 0 && p.X <= 1280 && p.Y >= 0 && p.Y <= 720, "body folds inside monitor");
        }
        // Exercise actual WPF drawing order, including edge-clamped badge
        // placement. The final drawing must be the independent pointer at the
        // unchanged physical hotspot, not a badge covering its body.
        foreach (var tip in new[] {new System.Windows.Point(150, 4),new System.Windows.Point(295, 90),
            new System.Windows.Point(150, 175),new System.Windows.Point(4, 90),
            new System.Windows.Point(4, 4),new System.Windows.Point(295, 4),
            new System.Windows.Point(295, 175),new System.Windows.Point(4, 175)})
        {
            var canvas = new GuideCanvas();
            canvas.Measure(new System.Windows.Size(300,180));
            canvas.Arrange(new System.Windows.Rect(0,0,300,180));
            canvas.Update(new GuideGeometry {
                HasTarget = true, HasActionPoint = true, HasPointer = true,
                TargetDip = new System.Windows.Rect(tip.X,tip.Y,1,1),
                PointerDip = tip, ActionStartDip = tip, ActionEndDip = tip,
                BadgeTopLeftDip = new System.Windows.Point(tip.X,tip.Y-34)
            }, "Planned control action near monitor edge", false);
            // Invoke the actual production drawing method into an offscreen
            // DrawingVisual, not an interactive window or the live desktop.
            var visual = new System.Windows.Media.DrawingVisual();
            using (var dc = visual.RenderOpen())
                typeof(GuideCanvas).GetMethod("OnRender", System.Reflection.BindingFlags.Instance |
                    System.Reflection.BindingFlags.NonPublic).Invoke(canvas, new object[] { dc });
            var group = visual.Drawing;
            Check(group != null && group.Children.Count >= 5, "badge and cursor rendered");
            var cursor = group.Children[group.Children.Count-1] as System.Windows.Media.GeometryDrawing;
            Check(cursor != null && cursor.Brush is System.Windows.Media.SolidColorBrush,
                "pointer is topmost drawing, beyond badge text");
            var path = cursor.Geometry.GetFlattenedPathGeometry();
            Check(path.Figures.Count == 1 && path.Figures[0].StartPoint == tip,
                "rendered hotspot remains exact at every edge");
        }
        Check(GuideCanvas.ComputePointerOutline(new System.Windows.Point(1280,720),1280,720) == null,
            "offscreen hotspot refused");
        Check(GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,899,800}, 120, click) == null,
            "off-monitor target must reject, not clamp");
        var drag = GuideCandidate.Derive(view, "{\"drag\":[0,1000,1000,0]}");
        var dragGeom = GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800}, 96, drag);
        Check(dragGeom.HasDragPath && dragGeom.ActionStartDip.X == 100 && dragGeom.ActionStartDip.Y == 599 &&
            dragGeom.ActionEndDip.X == 899 && dragGeom.ActionEndDip.Y == 200, "drag endpoints exact");
        Check(dragGeom.HasPointer && dragGeom.PointerDip == dragGeom.ActionStartDip,
            "drag planned cursor remains at the actual start");
        var typed = GuideCandidate.Derive(view, "{\"type\":\"PRIVATE_SENTINEL\"}");
        Check(typed != null && typed.Kind == "type" && (int)typed.SummaryArg == 16 &&
            GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800}, 96, typed).IsWindowAction,
            "type content never returned, only count and window outline");
        Check(!GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800},96,typed).HasPointer,
            "typing has no invented pointer");
        foreach (string character in new[] { "a", Char.ConvertFromUtf32(0x1F600) })
        {
            string value = String.Concat(System.Linq.Enumerable.Repeat(character, 400));
            string raw = "{\"type\":\"" + value + "\"}";
            var atLimit = GuideCandidate.Derive(view, raw);
            Check(atLimit != null && (int)atLimit.SummaryArg == 400, "400 code points");
            Check(GuideCandidate.Derive(view, "{\"type\":\"" + value + character + "\"}") == null,
                "401 code points rejected");
            string padded = raw + new string(' ', 1024 - CandidateUnicode.CountScalars(raw, 1024));
            Check(GuideCandidate.Derive(view, padded) != null && GuideCandidate.Derive(view, padded + " ") == null,
                  "raw Unicode cap matches backend");
        }
        Check(GuideCandidate.Derive(view, "{\"type\":\"\\uD83D\\uDE00\"}") != null, "valid escaped pair");
        Check(GuideCandidate.Derive(view, "{\"type\":\"\\uD800\"}") == null, "escaped isolated high surrogate");
        Check(GuideCandidate.Derive(view, "{\"type\":\"\\uDC00\"}") == null, "escaped isolated low surrogate");
        Check(GuideCandidate.Derive(view, "{\"type\":\"" + '\uD800' + "\"}") == null, "literal isolated surrogate");
        Check(GuideCandidate.Derive(view, "{\"type\":\"\\\\uD800\"}") != null, "escaped literal backslash");
        Check(GuideCandidate.Derive(view, "{\"type\":\"\\uFFFD\"}") != null, "genuine replacement character");
        var key = GuideCandidate.Derive(view, "{\"key\":\"ctrl+s\"}");
        Check(key != null && (string)key.SummaryArg == "ctrl+s", "safe named shortcut");
        var badKey = GuideCandidate.Derive(view, "{\"key\":\"PRIVATE_SENTINEL\"}");
        Check(badKey != null && badKey.SummaryArg == null, "unknown key content redacted");
        var scroll = GuideCandidate.Derive(view, "{\"scroll\":-3}");
        Check(scroll != null && scroll.SummaryKey == "guide_action_scroll_down" && (int)scroll.SummaryArg == 3,
            "scroll direction and amount");
        Check(!GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800},96,key).HasPointer &&
            !GuideOverlay.ComputeCandidateOverlay(new int[]{0,0,1000,800},96,scroll).HasPointer,
            "keyboard/scroll have no invented pointer");
        Check(GuideCandidate.Derive(view, "{\"element_ref\":\"missing\"}") == null, "missing authorized reference");
        Check(GuideCandidate.Derive(view, "{\"click\":[2000,0]}") == null, "coordinate out of range");
        Check(GuideCandidate.Derive(view, "{\"click\":[0,0],\"guide\":{\"box\":[900,900,1000,1000]}}") == null,
            "embedded guide cannot alter a raw candidate");
        view.Remove("jpeg");
        Check(GuideCandidate.Derive(view, "{\"click\":[1,1]}") == null, "pixel observation required");
        // Zoomed observation's final candidate is already remapped into full viewport.
        view["zoom_jpeg"] = "synthetic";
        var relocated = GuideCandidate.Derive(view, "{\"click\":[750,250]}");
        Check(relocated != null && relocated.Start[0] == 699 && relocated.Start[1] == 300, "final full-viewport zoom mapping");

        Console.WriteLine("OK");
        return 0;
    }
}
"""


class GuideOverlayTests(unittest.TestCase):
    def test_planning_pointer_is_visual_only_and_excluded(self):
        guide = (REPO_ROOT / "desktop" / "GuideOverlay.cs").read_text(encoding="utf-8")
        self.assertIn("if (geometry.HasPointer) DrawPlanningPointer(dc, accent);", guide)
        self.assertLess(guide.index("dc.DrawText(formatted"), guide.index("if (geometry.HasPointer) DrawPlanningPointer"))
        self.assertIn("ShowActivated = false;", guide)
        self.assertIn("IsHitTestVisible = false;", guide)
        self.assertIn("SWP_NOACTIVATE", guide)
        self.assertIn("ApplyClickThroughNoActivate(hwnd)", guide)
        self.assertIn("WDA_EXCLUDEFROMCAPTURE", guide)
        self.assertIn("canvas.Update(null, \"\", false);", guide)
        placement = guide[guide.index("internal bool ShowCandidate("):guide.index("internal bool IsTargetMoved()")]
        self.assertLess(placement.index(".EnsureHandle()"), placement.index("Show();"))
        self.assertLess(placement.index("IsClickThroughNoActivate(hwnd)"), placement.index("Show();"))
        self.assertLess(placement.index("IsCaptureExcluded(hwnd)"), placement.index("Show();"))
        self.assertEqual(placement.count("SetWindowPos(hwnd"), 2)
        self.assertLess(placement.index("VerifyOverlay(hwnd"), placement.index("canvas.Update(geom"))
        self.assertIn("TryGetGuideMonitor(targetHwnd, anchor", placement)
        self.assertIn("TryGetPointMonitor(anchor[0], anchor[1]", guide)
        self.assertIn("MonitorPlacement.IsTopmost(hwnd)", guide)
        self.assertIn("var topmost = new IntPtr(-1)", placement)
        self.assertEqual(guide.count("OnCreateAutomationPeer() { return null; }"), 2)
        self.assertIn("if (!ready) ClearGuide();", placement)
        self.assertIn("HTTRANSPARENT", guide)
        self.assertIn("MA_NOACTIVATEANDEAT", guide)
        for forbidden in ("SetCursorPos(", "SetPhysicalCursorPos(", "SendInput(", ".Activate("):
            self.assertNotIn(forbidden, guide)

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
                str(REPO_ROOT / "desktop" / "I18n.cs"),
                str(REPO_ROOT / "desktop" / "GuideOverlay.cs"),
                str(REPO_ROOT / "desktop" / "GuideCandidate.cs"),
                str(REPO_ROOT / "desktop" / "CandidateUnicode.cs"),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, errors="replace", check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("OK", run.stdout)
