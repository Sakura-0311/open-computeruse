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

        internal void SetAccentColor(Color color)
        {
            customAccent = color;
            InvalidateVisual();
        }

        internal void Update(GuideGeometry geom, string label, bool isHighRisk)
        {
            geometry = geom;
            labelText = label ?? "";
            highRisk = isHighRisk;
            InvalidateVisual();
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
            box.Inflate(4.0, 4.0);
            dc.DrawRoundedRectangle(fillBrush, pen, box, 8.0, 8.0);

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
                var formatted = new FormattedText(
                    safe,
                    System.Globalization.CultureInfo.CurrentUICulture,
                    FlowDirection.LeftToRight,
                    typeface,
                    14.0,
                    Brushes.White);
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
        }
    }

    internal sealed class GuideOverlay : Window
    {
        private readonly GuideCanvas canvas = new GuideCanvas();
        private IntPtr trackedHwnd = IntPtr.Zero;
        private MonitorPlacement.RECT trackedRect;

        internal GuideOverlay()
        {
            Title = "Open Computer Use Guide Overlay";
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
            };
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

        internal bool ShowGuide(
            IntPtr targetHwnd, int[] windowRect, int[] elementPhysicalRect,
            int[] normalizedBox1000, int[] arrowFrom1000, string label, bool highRisk)
        {
            int[] work, full;
            uint dpi;
            if (!MonitorPlacement.TryGetWindowMonitor(targetHwnd, out work, out full, out dpi))
                return false;
            var geom = ComputeGuideOverlay(full, windowRect, dpi, elementPhysicalRect, normalizedBox1000, arrowFrom1000);
            if (!geom.HasTarget) return false;

            trackedHwnd = targetHwnd;
            MonitorPlacement.GetWindowRect(targetHwnd, out trackedRect);

            if (!IsVisible) Show();
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return false;
            MonitorPlacement.ApplyClickThroughNoActivate(hwnd);
            if (!MonitorPlacement.IsCaptureExcluded(hwnd))
                MonitorPlacement.SetWindowDisplayAffinity(hwnd, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE);
            if (!MonitorPlacement.IsCaptureExcluded(hwnd))
            {
                Hide();
                return false;
            }

            MonitorPlacement.SetWindowPos(hwnd, IntPtr.Zero,
                geom.MonitorPhysical.X, geom.MonitorPhysical.Y,
                geom.MonitorPhysical.Width, geom.MonitorPhysical.Height,
                MonitorPlacement.SWP_NOACTIVATE | MonitorPlacement.SWP_NOZORDER | MonitorPlacement.SWP_SHOWWINDOW);
            canvas.Update(geom, label, highRisk);
            return true;
        }

        internal bool IsTargetMoved()
        {
            if (trackedHwnd == IntPtr.Zero) return false;
            MonitorPlacement.RECT current;
            if (!MonitorPlacement.GetWindowRect(trackedHwnd, out current)) return true;
            return current.Left != trackedRect.Left || current.Top != trackedRect.Top
                || current.Right != trackedRect.Right || current.Bottom != trackedRect.Bottom;
        }

        internal void ClearGuide()
        {
            trackedHwnd = IntPtr.Zero;
            canvas.Update(null, "", false);
            if (IsVisible) Hide();
        }
    }
}
