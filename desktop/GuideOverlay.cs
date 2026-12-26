using System;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed class GuideGeometry
    {
        public PhysicalRect MonitorPhysical;
        public Rect TargetDip;
        public Point ArrowStartDip;
        public Point ArrowEndDip;
        public Point BadgeTopLeftDip;
        public bool HasTarget;
        public bool HasArrow;
        public bool HasActionPoint;
        public bool HasDragPath;
        public bool IsWindowAction;
        // Presentation-only hotspot. It is not an input device or delivery receipt.
        public bool HasPointer;
        public Point PointerDip;
        public Point ActionStartDip;
        public Point ActionEndDip;
    }

    internal sealed class GuideCanvas : FrameworkElement
    {
        private GuideGeometry geometry;
        private string labelText = "";
        private bool highRisk;
        private Color customAccent = Color.FromRgb(0, 212, 170);

        internal GuideCanvas()
        {
            IsHitTestVisible = false;
            Focusable = false;
        }

        // Drawable content not an actionable accessibility peer. Native HWND
        // metadata can remain visible to the OS, but carries no candidate text.
        protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() { return null; }

        internal void SetAccentColor(Color color)
        {
            if (customAccent == color) return;
            customAccent = color;
            InvalidateVisual();
        }

        internal void Update(GuideGeometry geom, string label, bool isHighRisk)
        {
            string nextLabel = label ?? "";
            if (Object.ReferenceEquals(geometry, geom) && labelText == nextLabel && highRisk == isHighRisk) return;
            geometry = geom;
            labelText = nextLabel;
            highRisk = isHighRisk;
            InvalidateVisual();
        }

        // Draw the tip exactly at the observed target. Flip the decorative body
        // toward available space rather than moving the hotspot near an edge.
        internal static Point[] ComputePointerOutline(Point tip, double width, double height)
        {
            if (Double.IsNaN(width) || Double.IsInfinity(width) || Double.IsNaN(height) ||
                Double.IsInfinity(height) || Double.IsNaN(tip.X) || Double.IsNaN(tip.Y) ||
                width <= 0 || height <= 0 || tip.X < 0 || tip.X >= width || tip.Y < 0 || tip.Y >= height)
                return null;
            double dx = width - tip.X >= tip.X ? 1.0 : -1.0;
            double dy = height - tip.Y >= tip.Y ? 1.0 : -1.0;
            double availableX = dx > 0 ? width - tip.X : tip.X;
            double availableY = dy > 0 ? height - tip.Y : tip.Y;
            double factor = Math.Min(1.0, Math.Min(availableX / 22.0, availableY / 25.0));
            if (factor <= 0) return null;
            var shape = new Point[] {
                new Point(0, 0), new Point(3, 23), new Point(9, 17),
                new Point(15, 25), new Point(19, 22), new Point(13, 14), new Point(22, 13)
            };
            for (int i = 0; i < shape.Length; ++i)
                shape[i] = new Point(tip.X + dx * factor * shape[i].X, tip.Y + dy * factor * shape[i].Y);
            return shape;
        }

        private void DrawPlanningPointer(DrawingContext dc, Color accent)
        {
            var points = ComputePointerOutline(geometry.PointerDip, ActualWidth, ActualHeight);
            if (points == null) return;
            var outline = new StreamGeometry();
            using (var ctx = outline.Open())
            {
                ctx.BeginFigure(points[0], true, true);
                for (int i = 1; i < points.Length; ++i) ctx.LineTo(points[i], true, false);
            }
            outline.Freeze();
            var fill = new SolidColorBrush(accent);
            fill.Freeze();
            var stroke = new Pen(Brushes.White, 1.6) { LineJoin = PenLineJoin.Round };
            stroke.Freeze();
            dc.DrawGeometry(fill, stroke, outline);
        }

        protected override void OnRender(DrawingContext dc)
        {
            if (geometry == null || !geometry.HasTarget) return;

            Color accent = highRisk ? Color.FromRgb(255, 140, 36) : customAccent;
            Color fill = highRisk
                ? Color.FromArgb(42, 255, 140, 36)
                : Color.FromArgb(34, customAccent.R, customAccent.G, customAccent.B);
            var pen = new Pen(new SolidColorBrush(accent), 3.0)
            {
                StartLineCap = PenLineCap.Round,
                EndLineCap = PenLineCap.Round,
                LineJoin = PenLineJoin.Round
            };
            pen.Freeze();

            var fillBrush = new SolidColorBrush(fill);
            fillBrush.Freeze();

            Rect box = geometry.TargetDip;
            if (geometry.HasActionPoint)
            {
                var start = geometry.ActionStartDip;
                var end = geometry.ActionEndDip;
                if (geometry.HasDragPath)
                    dc.DrawLine(pen, start, end);
                dc.DrawEllipse(fillBrush, pen, start, 9, 9);
                dc.DrawEllipse(Brushes.White, null, start, 2, 2);
                if (geometry.HasDragPath)
                {
                    dc.DrawEllipse(fillBrush, pen, end, 12, 12);
                    dc.DrawEllipse(Brushes.White, null, end, 2, 2);
                }
            }
            else
            {
                box.Inflate(geometry.IsWindowAction ? 0 : 4.0, geometry.IsWindowAction ? 0 : 4.0);
                dc.DrawRoundedRectangle(geometry.IsWindowAction ? null : fillBrush, pen, box, 8.0, 8.0);
            }

            if (geometry.HasArrow)
            {
                dc.DrawLine(pen, geometry.ArrowStartDip, geometry.ArrowEndDip);
                Vector dir = geometry.ArrowEndDip - geometry.ArrowStartDip;
                if (dir.Length > 4.0)
                {
                    dir.Normalize();
                    Vector perp = new Vector(-dir.Y, dir.X);
                    Point p1 = geometry.ArrowEndDip - dir * 14.0 + perp * 7.0;
                    Point p2 = geometry.ArrowEndDip - dir * 14.0 - perp * 7.0;
                    var head = new StreamGeometry();
                    using (var ctx = head.Open())
                    {
                        ctx.BeginFigure(geometry.ArrowEndDip, true, true);
                        ctx.LineTo(p1, true, false);
                        ctx.LineTo(p2, true, false);
                    }
                    head.Freeze();
                    var headBrush = new SolidColorBrush(accent);
                    headBrush.Freeze();
                    dc.DrawGeometry(headBrush, null, head);
                }
            }


            if (!string.IsNullOrWhiteSpace(labelText))
            {
                string safe = SubtitleSanitizer.Sanitize(labelText, 40);
                var typeface = new Typeface(new FontFamily("Segoe UI, Microsoft YaHei UI"),
                    FontStyles.Normal, FontWeights.SemiBold, FontStretches.Normal);
                double pixelsPerDip = VisualTreeHelper.GetDpi(this).PixelsPerDip;
                var formatted = new FormattedText(
                    safe,
                    System.Globalization.CultureInfo.CurrentUICulture,
                    FlowDirection.LeftToRight,
                    typeface,
                    14.0,
                    Brushes.White,
                    pixelsPerDip);
                double padX = 10.0, padY = 5.0;
                double bw = formatted.Width + padX * 2.0;
                double bh = formatted.Height + padY * 2.0;
                double bx = geometry.BadgeTopLeftDip.X;
                double by = geometry.BadgeTopLeftDip.Y;
                if (bx + bw > ActualWidth - 8.0) bx = Math.Max(8.0, ActualWidth - bw - 8.0);
                if (by < 8.0) by = box.Bottom + 8.0;
                if (by + bh > ActualHeight - 8.0) by = Math.Max(8.0, ActualHeight - bh - 8.0);

                var badgeBg = new SolidColorBrush(Color.FromArgb(228, 20, 26, 24));
                badgeBg.Freeze();
                var badgeBorder = new Pen(new SolidColorBrush(accent), 1.5);
                badgeBorder.Freeze();
                dc.DrawRoundedRectangle(badgeBg, badgeBorder, new Rect(bx, by, bw, bh), 8.0, 8.0);
                dc.DrawText(formatted, new Point(bx + padX, by + padY));
            }

            // Draw the independent planned cursor above the badge as well as
            // the target annotation. Near a monitor edge a clamped badge can
            // overlap the cursor body; its physical hotspot must not move.
            if (geometry.HasPointer) DrawPlanningPointer(dc, accent);
        }
    }

    internal sealed class GuideOverlay : Window
    {
        private readonly GuideCanvas canvas = new GuideCanvas();
        private IntPtr trackedHwnd = IntPtr.Zero;
        private MonitorPlacement.RECT trackedRect;
        private GuideGeometry trackedGeometry;
        private uint trackedDpi;
        private int[] trackedMonitorAnchor;
        private int[] trackedViewport;
        private bool positioning;

        internal GuideOverlay()
        {
            Title = "opencomputeruse Guide Overlay";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            Topmost = true;
            ShowInTaskbar = false;
            ShowActivated = false;
            Focusable = false;
            IsHitTestVisible = false;
            Content = canvas;

            SourceInitialized += delegate
            {
                var hwnd = new WindowInteropHelper(this).Handle;
                MonitorPlacement.ApplyClickThroughNoActivate(hwnd);
                MonitorPlacement.SetWindowDisplayAffinity(hwnd, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE);
                var source = HwndSource.FromHwnd(hwnd);
                if (source != null) source.AddHook(GuideWndProc);
            };
            LocationChanged += delegate { InvalidateMovedOverlay(); };
            SizeChanged += delegate { InvalidateMovedOverlay(); };
        }

        protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() { return null; }

        private IntPtr GuideWndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == 0x0084) { handled = true; return new IntPtr(-1); } // HTTRANSPARENT
            if (msg == 0x0021) { handled = true; return new IntPtr(4); }  // MA_NOACTIVATEANDEAT
            if (msg == 0x02E0 && !positioning && trackedGeometry != null) ClearGuide();
            return IntPtr.Zero;
        }

        private void InvalidateMovedOverlay()
        {
            if (!positioning && trackedGeometry != null && IsTargetMoved()) ClearGuide();
        }

        internal void SetAccentColor(string hex)
        {
            string s = (hex ?? "").Trim().ToUpperInvariant();
            if (!s.StartsWith("#", StringComparison.Ordinal)) s = "#" + s;
            bool ok = s.Length == 7;
            for (int i = 1; ok && i < 7; i++)
            {
                char c = s[i];
                ok = (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
            }
            if (!ok) s = "#00D4AA";
            try
            {
                var parsed = (Color)ColorConverter.ConvertFromString(s);
                canvas.SetAccentColor(parsed);
            }
            catch
            {
                canvas.SetAccentColor(Color.FromRgb(0, 212, 170));
            }
        }

        internal bool IsCaptureExcluded()
        {
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return false;
            return MonitorPlacement.IsCaptureExcluded(hwnd);
        }

        internal static GuideGeometry ComputeGuideOverlay(
            int[] monitorRect, int[] windowRect, uint dpi,
            int[] elementPhysicalRect, int[] normalizedBox1000, int[] arrowFrom1000)
        {
            var geom = new GuideGeometry();
            if (monitorRect == null || monitorRect.Length != 4) return geom;
            if (dpi < 72) dpi = 96;
            double scale = dpi / 96.0;
            int mLeft = monitorRect[0], mTop = monitorRect[1];
            int mRight = monitorRect[2], mBottom = monitorRect[3];
            geom.MonitorPhysical = new PhysicalRect
            {
                X = mLeft, Y = mTop,
                Width = Math.Max(1, mRight - mLeft),
                Height = Math.Max(1, mBottom - mTop)
            };

            int tLeft = 0, tTop = 0, tRight = 0, tBottom = 0;
            bool hasBox = false;

            if (elementPhysicalRect != null && elementPhysicalRect.Length == 4
                && elementPhysicalRect[2] > elementPhysicalRect[0]
                && elementPhysicalRect[3] > elementPhysicalRect[1])
            {
                tLeft = elementPhysicalRect[0];
                tTop = elementPhysicalRect[1];
                tRight = elementPhysicalRect[2];
                tBottom = elementPhysicalRect[3];
                hasBox = true;
            }
            else if (windowRect != null && windowRect.Length == 4 && normalizedBox1000 != null)
            {
                int wW = Math.Max(1, windowRect[2] - windowRect[0]);
                int wH = Math.Max(1, windowRect[3] - windowRect[1]);
                if (normalizedBox1000.Length == 4)
                {
                    int x1 = Math.Max(0, Math.Min(1000, normalizedBox1000[0]));
                    int y1 = Math.Max(0, Math.Min(1000, normalizedBox1000[1]));
                    int x2 = Math.Max(0, Math.Min(1000, normalizedBox1000[2]));
                    int y2 = Math.Max(0, Math.Min(1000, normalizedBox1000[3]));
                    tLeft = windowRect[0] + (int)Math.Round(Math.Min(x1, x2) * wW / 1000.0);
                    tTop = windowRect[1] + (int)Math.Round(Math.Min(y1, y2) * wH / 1000.0);
                    tRight = windowRect[0] + (int)Math.Round(Math.Max(x1, x2) * wW / 1000.0);
                    tBottom = windowRect[1] + (int)Math.Round(Math.Max(y1, y2) * wH / 1000.0);
                    if (tRight - tLeft < 18) { tLeft -= 9; tRight += 9; }
                    if (tBottom - tTop < 18) { tTop -= 9; tBottom += 9; }
                    hasBox = true;
                }
                else if (normalizedBox1000.Length == 2)
                {
                    int cx = windowRect[0] + (int)Math.Round(Math.Max(0, Math.Min(1000, normalizedBox1000[0])) * wW / 1000.0);
                    int cy = windowRect[1] + (int)Math.Round(Math.Max(0, Math.Min(1000, normalizedBox1000[1])) * wH / 1000.0);
                    int half = (int)Math.Round(18.0 * scale);
                    tLeft = cx - half; tTop = cy - half; tRight = cx + half; tBottom = cy + half;
                    hasBox = true;
                }
            }

            if (!hasBox) return geom;

            // Clamp physical target rectangle inside the target monitor.
            tLeft = Math.Max(mLeft, Math.Min(mRight - 4, tLeft));
            tTop = Math.Max(mTop, Math.Min(mBottom - 4, tTop));
            tRight = Math.Max(tLeft + 4, Math.Min(mRight, tRight));
            tBottom = Math.Max(tTop + 4, Math.Min(mBottom, tBottom));

            double dipX = (tLeft - mLeft) / scale;
            double dipY = (tTop - mTop) / scale;
            double dipW = (tRight - tLeft) / scale;
            double dipH = (tBottom - tTop) / scale;
            double monDipW = geom.MonitorPhysical.Width / scale;
            double monDipH = geom.MonitorPhysical.Height / scale;

            geom.TargetDip = new Rect(dipX, dipY, dipW, dipH);
            geom.HasTarget = true;
            geom.BadgeTopLeftDip = new Point(Math.Max(8.0, dipX), dipY - 34.0);

            double endX = dipX + dipW * 0.5;
            double endY = dipY - 2.0;
            double startX = endX - 54.0;
            double startY = Math.Max(12.0, dipY - 68.0);
            if (dipY < 80.0)
            {
                endY = dipY + dipH + 2.0;
                startY = Math.Min(monDipH - 12.0, endY + 56.0);
            }
            if (windowRect != null && windowRect.Length == 4 && arrowFrom1000 != null && arrowFrom1000.Length == 2)
            {
                int wW = Math.Max(1, windowRect[2] - windowRect[0]);
                int wH = Math.Max(1, windowRect[3] - windowRect[1]);
                double px = windowRect[0] + Math.Max(0, Math.Min(1000, arrowFrom1000[0])) * wW / 1000.0;
                double py = windowRect[1] + Math.Max(0, Math.Min(1000, arrowFrom1000[1])) * wH / 1000.0;
                startX = Math.Max(8.0, Math.Min(monDipW - 8.0, (px - mLeft) / scale));
                startY = Math.Max(8.0, Math.Min(monDipH - 8.0, (py - mTop) / scale));
                endX = dipX + dipW * 0.5;
                endY = dipY + dipH * 0.5;
            }
            startX = Math.Max(8.0, Math.Min(monDipW - 8.0, startX));
            startY = Math.Max(8.0, Math.Min(monDipH - 8.0, startY));
            geom.ArrowStartDip = new Point(startX, startY);
            geom.ArrowEndDip = new Point(endX, endY);
            geom.HasArrow = true;
            return geom;
        }

        // The candidate path has no model-provided boxes, labels, or arrows.
        // Reject targets that cannot be marked at their actual physical location
        // on this monitor rather than silently clamping to a different target.
        internal static GuideGeometry ComputeCandidateOverlay(int[] monitorRect, uint dpi, GuideCandidate action)
        {
            if (action == null || !GuideCandidate.ValidRect(monitorRect) || dpi < 72 || dpi > 480) return null;
            double scale = dpi / 96.0;
            var target = action.Target;
            if (action.Kind == "element" || action.Kind == "invoke")
            {
                if (!GuideCandidate.ContainsPoint(action.Viewport, action.ElementPoint) ||
                    !GuideCandidate.ContainsPoint(target, action.ElementPoint) ||
                    !GuideCandidate.Contains(action.Viewport, target) ||
                    !GuideCandidate.ContainsPoint(monitorRect, action.ElementPoint)) return null;
                target = GuideCandidate.Intersect(monitorRect, target);
                if (target == null) return null;
            }
            else if (!GuideCandidate.Contains(monitorRect, target)) return null;
            var geom = new GuideGeometry {
                MonitorPhysical = new PhysicalRect { X = monitorRect[0], Y = monitorRect[1],
                    Width = monitorRect[2] - monitorRect[0], Height = monitorRect[3] - monitorRect[1] },
                TargetDip = new Rect((target[0] - monitorRect[0]) / scale, (target[1] - monitorRect[1]) / scale,
                    (target[2] - target[0]) / scale, (target[3] - target[1]) / scale),
                HasTarget = true,
                IsWindowAction = action.Kind == "type" || action.Kind == "key" || action.Kind == "scroll"
            };
            geom.BadgeTopLeftDip = new Point(Math.Max(8.0, geom.TargetDip.Left), geom.TargetDip.Top - 34.0);
            if (action.Kind == "element")
            {
                // Match desktop.py:_click_observed_element exactly, including
                // the integer pixel center on a negative-coordinate monitor.
                long centerX = action.ElementPoint[0];
                long centerY = action.ElementPoint[1];
                geom.HasPointer = true;
                geom.PointerDip = new Point((centerX - monitorRect[0]) / scale,
                    (centerY - monitorRect[1]) / scale);
            }
            if (action.Start != null && action.End != null)
            {
                geom.HasActionPoint = true;
                geom.HasDragPath = action.Kind == "drag";
                geom.ActionStartDip = new Point((action.Start[0] - monitorRect[0]) / scale, (action.Start[1] - monitorRect[1]) / scale);
                geom.ActionEndDip = new Point((action.End[0] - monitorRect[0]) / scale, (action.End[1] - monitorRect[1]) / scale);
                // Coordinate clicks and drags already carry an exact physical
                // start point derived from the approved viewport.
                if (action.Kind == "click" || action.Kind == "drag")
                {
                    geom.HasPointer = true;
                    geom.PointerDip = geom.ActionStartDip;
                }
                // Distinguish drag destination from start with a larger ring and an arrow.
                if (geom.HasDragPath)
                {
                    geom.HasArrow = true;
                    geom.ArrowStartDip = geom.ActionStartDip;
                    geom.ArrowEndDip = geom.ActionEndDip;
                }
            }
            return geom;
        }

        internal static bool PlacementMatches(PhysicalRect expected, MonitorPlacement.RECT actual,
            Matrix fromDevice, uint dpi, double dipWidth, double dipHeight)
        {
            if (dpi < 72 || dpi > 480 || expected.Width <= 0 || expected.Height <= 0
                || actual.Left != expected.Left || actual.Top != expected.Top
                || actual.Right != expected.Right || actual.Bottom != expected.Bottom) return false;
            double scale = dpi / 96.0, inverse = 1.0 / scale;
            return Math.Abs(fromDevice.M11 - inverse) < 0.000001 && Math.Abs(fromDevice.M22 - inverse) < 0.000001 &&
                Math.Abs(fromDevice.M12) < 0.000001 && Math.Abs(fromDevice.M21) < 0.000001 &&
                Math.Abs(fromDevice.OffsetX) < 0.000001 && Math.Abs(fromDevice.OffsetY) < 0.000001 &&
                Math.Abs(dipWidth * scale - expected.Width) <= 1.0 && Math.Abs(dipHeight * scale - expected.Height) <= 1.0;
        }

        private bool VerifyOverlay(IntPtr hwnd, GuideGeometry geometry, uint dpi)
        {
            var source = HwndSource.FromHwnd(hwnd);
            MonitorPlacement.RECT actual;
            return source != null && source.CompositionTarget != null &&
                MonitorPlacement.IsClickThroughNoActivate(hwnd) && MonitorPlacement.IsTopmost(hwnd) &&
                MonitorPlacement.IsCaptureExcluded(hwnd) &&
                MonitorPlacement.GetWindowRect(hwnd, out actual) &&
                PlacementMatches(geometry.MonitorPhysical, actual,
                    source.CompositionTarget.TransformFromDevice, dpi, canvas.ActualWidth, canvas.ActualHeight);
        }

        private static bool TryGetGuideMonitor(IntPtr targetHwnd, int[] anchor, out int[] work, out int[] full, out uint dpi)
        {
            if (anchor != null)
                return MonitorPlacement.TryGetPointMonitor(anchor[0], anchor[1], out work, out full, out dpi);
            return MonitorPlacement.TryGetWindowMonitor(targetHwnd, out work, out full, out dpi, true);
        }

        internal static bool ViewportMatches(int[] expected, MonitorPlacement.RECT actual)
        {
            return GuideCandidate.ValidRect(expected) && expected[0] == actual.Left &&
                expected[1] == actual.Top && expected[2] == actual.Right && expected[3] == actual.Bottom;
        }

        private bool VerifyTarget(IntPtr targetHwnd, int[] anchor, int[] viewport, GuideGeometry geometry, uint dpi, MonitorPlacement.RECT original)
        {
            int[] work, full;
            uint actualDpi;
            MonitorPlacement.RECT current, client;
            return TryGetGuideMonitor(targetHwnd, anchor, out work, out full, out actualDpi) &&
                MonitorPlacement.TryClientScreenRect(targetHwnd, out client) && ViewportMatches(viewport, client) &&
                actualDpi == dpi && full[0] == geometry.MonitorPhysical.Left && full[1] == geometry.MonitorPhysical.Top &&
                full[2] == geometry.MonitorPhysical.Right && full[3] == geometry.MonitorPhysical.Bottom &&
                MonitorPlacement.GetWindowRect(targetHwnd, out current) &&
                current.Left == original.Left && current.Top == original.Top &&
                current.Right == original.Right && current.Bottom == original.Bottom;
        }

        internal bool ShowCandidate(IntPtr targetHwnd, GuideCandidate action, string summary)
        {
            ClearGuide();
            int[] work, full;
            uint dpi;
            if (action == null) return false;
            var anchor = action.MonitorAnchor();
            if (!TryGetGuideMonitor(targetHwnd, anchor, out work, out full, out dpi)) return false;
            var geom = ComputeCandidateOverlay(full, dpi, action);
            if (geom == null) return false;
            MonitorPlacement.RECT targetRect;
            if (!MonitorPlacement.GetWindowRect(targetHwnd, out targetRect)) return false;
            int[] current = new int[] {targetRect.Left, targetRect.Top, targetRect.Right, targetRect.Bottom};
            MonitorPlacement.RECT clientRect;
            if (!GuideCandidate.Contains(current, action.Viewport) ||
                !MonitorPlacement.TryClientScreenRect(targetHwnd, out clientRect) ||
                !ViewportMatches(action.Viewport, clientRect)) return false;

            positioning = true;
            bool ready = false;
            try
            {
                // Prepare a hidden HWND and check protection before showing even
                // the empty transparent canvas.
                var hwnd = new WindowInteropHelper(this).EnsureHandle();
                if (hwnd == IntPtr.Zero) return false;
                MonitorPlacement.ApplyClickThroughNoActivate(hwnd);
                if (!MonitorPlacement.IsCaptureExcluded(hwnd))
                    MonitorPlacement.SetWindowDisplayAffinity(hwnd, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE);
                if (!MonitorPlacement.IsClickThroughNoActivate(hwnd) || !MonitorPlacement.IsCaptureExcluded(hwnd)) return false;
                const uint flags = MonitorPlacement.SWP_NOACTIVATE;
                var topmost = new IntPtr(-1); // HWND_TOPMOST, preserve no-activate
                var rect = geom.MonitorPhysical;
                // Relocate hidden, then reapply the exact physical rectangle
                // after WPF processes the monitor DPI transition and show layout.
                if (!MonitorPlacement.SetWindowPos(hwnd, topmost, rect.X, rect.Y, rect.Width, rect.Height, flags)) return false;
                Show();
                UpdateLayout();
                if (!MonitorPlacement.SetWindowPos(hwnd, topmost, rect.X, rect.Y, rect.Width, rect.Height, flags)) return false;
                UpdateLayout();
                if (!VerifyOverlay(hwnd, geom, dpi) || !VerifyTarget(targetHwnd, anchor, action.Viewport, geom, dpi, targetRect)) return false;
                trackedHwnd = targetHwnd;
                trackedRect = targetRect;
                trackedGeometry = geom;
                trackedDpi = dpi;
                trackedMonitorAnchor = anchor == null ? null : (int[])anchor.Clone();
                trackedViewport = (int[])action.Viewport.Clone();
                canvas.Update(geom, summary, false);
                ready = true;
                return true;
            }
            catch (InvalidOperationException) { return false; }
            catch (System.ComponentModel.Win32Exception) { return false; }
            finally
            {
                positioning = false;
                if (!ready) ClearGuide();
            }
        }

        internal bool IsTargetMoved()
        {
            if (trackedHwnd == IntPtr.Zero || trackedGeometry == null || !IsVisible) return true;
            return !VerifyOverlay(new WindowInteropHelper(this).Handle, trackedGeometry, trackedDpi) ||
                !VerifyTarget(trackedHwnd, trackedMonitorAnchor, trackedViewport, trackedGeometry, trackedDpi, trackedRect);
        }

        private int fadeGeneration;

        internal void FadeGuide()
        {
            if (!IsVisible) return;
            int generation = ++fadeGeneration;
            var fade = new System.Windows.Media.Animation.DoubleAnimation(1, 0,
                new Duration(TimeSpan.FromMilliseconds(120)));
            fade.Completed += delegate { if (generation == fadeGeneration) ClearGuide(); };
            canvas.BeginAnimation(UIElement.OpacityProperty, fade);
        }

        internal void ClearGuide()
        {
            fadeGeneration++;
            canvas.BeginAnimation(UIElement.OpacityProperty, null);
            trackedHwnd = IntPtr.Zero;
            trackedGeometry = null;
            trackedDpi = 0;
            trackedMonitorAnchor = null;
            trackedViewport = null;
            canvas.Update(null, "", false);
            if (IsVisible) Hide();
        }
    }
}
