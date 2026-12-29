using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    public enum SidebarDockEdge
    {
        Left,
        Right
    }

    internal sealed class CollaborationSidebar : Window
    {
        private const int WM_MOUSEACTIVATE = 0x0021;
        private const int WM_DPICHANGED = 0x02E0;
        private const int WM_DISPLAYCHANGE = 0x007E;
        private const int MA_NOACTIVATE = 3;
        private const double ExpandedLogicalWidth = 96.0;
        private const double CollapsedLogicalWidth = 30.0;
        private const double TopSafeMarginLogical = 96.0;
        private const double VizCanvasWidth = 30.0;
        private const double BadgeSize = 46.0;
        private const double BadgeRowHeight = 62.0;

        private readonly Action<string> onAgentClicked;
        private readonly Border shellBorder;
        private readonly StackPanel microBar;
        private readonly Button collapseButton;
        private readonly Button flipEdgeButton;
        private readonly Border dragHandle;
        private readonly Grid bodyGrid;
        private readonly Canvas railVizCanvas;
        private readonly StackPanel badgeStack;
        private readonly TextBlock emptyDotText;
        private readonly Popup hoverPopup;
        private readonly Border hoverCard;
        private readonly StackPanel hoverContent;
        private readonly DispatcherTimer animTimer;
        private readonly DispatcherTimer reducedBlinkTimer;

        private SidebarDockEdge dockEdge = SidebarDockEdge.Right;
        private bool isCollapsed;
        private bool isDragging;
        private bool pendingDpiReposition;
        private bool reducedBlinkPhase;
        private bool forceReducedMotion;
        private double demoPhase = -1.0;
        private IntPtr hwnd = IntPtr.Zero;
        private HwndSource hwndSource;
        private double currentDpiScale = 1.0;
        private int lastWorkLeft, lastWorkTop, lastWorkRight, lastWorkBottom;
        private uint lastDpi = 96;
        private Dictionary<string, object> lastSnapshot;
        private readonly Dictionary<string, double> nodeCenterY = new Dictionary<string, double>();
        private readonly Dictionary<string, Ellipse> nodeStatusDots = new Dictionary<string, Ellipse>();
        private readonly Dictionary<string, Border> nodeUnreadPills = new Dictionary<string, Border>();
        private readonly Dictionary<string, Dictionary<string, object>> nodeDataMap = new Dictionary<string, Dictionary<string, object>>();
        private readonly Dictionary<string, double> signalFirstSeenSec = new Dictionary<string, double>();
        private readonly Dictionary<string, string> signalLastState = new Dictionary<string, string>();
        private readonly List<Dictionary<string, object>> activeSignals = new List<Dictionary<string, object>>();
        private readonly System.Diagnostics.Stopwatch animClock = System.Diagnostics.Stopwatch.StartNew();
        private bool isClosingInternal;
        private string hoveredFp;
        private FrameworkElement hoveredAnchor;
        internal bool PersistPreferences = true;

        internal event EventHandler PreferenceChanged;

        internal CollaborationSidebar(Action<string> onAgentClicked)
        {
            this.onAgentClicked = onAgentClicked;
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            Topmost = true;
            ShowInTaskbar = false;
            ShowActivated = false;
            Focusable = false;
            ResizeMode = ResizeMode.NoResize;
            Width = ExpandedLogicalWidth;
            Height = 260;
            Title = "OCU Collaboration Sidebar";

            DesignSystem.Apply(this);
            LoadPreference();

            shellBorder = new Border
            {
                Background = new SolidColorBrush(Color.FromArgb(236, 13, 33, 25)),
                BorderBrush = new SolidColorBrush(Color.FromArgb(200, 56, 102, 80)),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(12),
                Padding = new Thickness(4, 6, 4, 8),
                Effect = new DropShadowEffect
                {
                    Color = Color.FromRgb(2, 11, 7),
                    BlurRadius = 16,
                    ShadowDepth = 2,
                    Opacity = 0.55
                }
            };

            var rootStack = new StackPanel { Orientation = Orientation.Vertical };

            // Top micro-bar: collapse, flip edge, drag-to-switch-edge handle
            microBar = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 0, 0, 6)
            };

            collapseButton = MakeMicroButton("›", I18n.T("collab.sidebar_collapse"));
            collapseButton.Click += delegate { ToggleCollapsed(); };

            flipEdgeButton = MakeMicroButton("⇄", I18n.T("collab.sidebar_switch_edge"));
            flipEdgeButton.Click += delegate { SwitchEdge(); };

            dragHandle = new Border
            {
                Width = 22,
                Height = 22,
                CornerRadius = new CornerRadius(5),
                Background = Brushes.Transparent,
                Cursor = Cursors.SizeAll,
                ToolTip = I18n.T("collab.sidebar_drag_hint"),
                Child = new TextBlock
                {
                    Text = "⋮⋮",
                    FontSize = 11,
                    Foreground = new SolidColorBrush(Color.FromRgb(157, 187, 169)),
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center
                }
            };
            dragHandle.MouseLeftButtonDown += OnDragHandleDown;
            dragHandle.MouseMove += OnDragHandleMove;
            dragHandle.MouseLeftButtonUp += OnDragHandleUp;

            microBar.Children.Add(collapseButton);
            microBar.Children.Add(flipEdgeButton);
            microBar.Children.Add(dragHandle);
            rootStack.Children.Add(microBar);

            // Body: narrow light-path / beacon rail canvas + vertical badge stack
            bodyGrid = new Grid { HorizontalAlignment = HorizontalAlignment.Stretch };
            bodyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(VizCanvasWidth) });
            bodyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            railVizCanvas = new Canvas
            {
                Width = VizCanvasWidth,
                MinHeight = 60,
                IsHitTestVisible = false,
                ClipToBounds = false
            };
            badgeStack = new StackPanel
            {
                Orientation = Orientation.Vertical,
                HorizontalAlignment = HorizontalAlignment.Center
            };
            emptyDotText = new TextBlock
            {
                Text = "·",
                FontSize = 18,
                Foreground = new SolidColorBrush(Color.FromRgb(123, 158, 137)),
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(0, 12, 0, 12),
                Visibility = Visibility.Visible
            };

            Grid.SetColumn(railVizCanvas, 0);
            Grid.SetColumn(badgeStack, 1);
            bodyGrid.Children.Add(railVizCanvas);
            bodyGrid.Children.Add(badgeStack);
            rootStack.Children.Add(bodyGrid);
            rootStack.Children.Add(emptyDotText);

            shellBorder.Child = rootStack;
            Content = shellBorder;

            // Non-activating hover flyout popup
            hoverContent = new StackPanel { Orientation = Orientation.Vertical };
            hoverCard = new Border
            {
                Width = 264,
                Background = new SolidColorBrush(Color.FromRgb(16, 40, 30)),
                BorderBrush = new SolidColorBrush(Color.FromRgb(74, 155, 117)),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(12, 10, 12, 10),
                Child = hoverContent,
                Effect = new DropShadowEffect
                {
                    Color = Color.FromRgb(2, 11, 7),
                    BlurRadius = 18,
                    ShadowDepth = 3,
                    Opacity = 0.55
                }
            };
            hoverPopup = new Popup
            {
                AllowsTransparency = true,
                StaysOpen = true,
                Focusable = false,
                PopupAnimation = PopupAnimation.Fade,
                Placement = PlacementMode.Left,
                HorizontalOffset = -8,
                Child = hoverCard
            };

            animTimer = new DispatcherTimer(DispatcherPriority.Render)
            {
                Interval = TimeSpan.FromMilliseconds(33)
            };
            animTimer.Tick += OnAnimationTick;

            reducedBlinkTimer = new DispatcherTimer(DispatcherPriority.Background)
            {
                Interval = TimeSpan.FromMilliseconds(650)
            };
            reducedBlinkTimer.Tick += OnReducedBlinkTick;

            SourceInitialized += OnSourceInitialized;
            Closing += OnSidebarClosing;
            ApplyDockLayoutChrome();
            UpdateTranslations();
        }

        internal SidebarDockEdge DockEdge { get { return dockEdge; } }
        internal bool IsCollapsed { get { return isCollapsed; } }
        internal bool ForceReducedMotion
        {
            get { return forceReducedMotion; }
            set
            {
                forceReducedMotion = value;
                SyncAnimationTimers();
                RedrawVisuals();
            }
        }
        internal bool ReducedMotion
        {
            get { return forceReducedMotion || !SystemParameters.ClientAreaAnimation; }
        }
        internal int RenderedNodeCount { get { return nodeDataMap.Count; } }
        internal int ActiveSignalCount { get { return activeSignals.Count; } }

        private Button MakeMicroButton(string glyph, string tooltip)
        {
            var btn = new Button
            {
                Width = 22,
                Height = 22,
                Margin = new Thickness(1, 0, 1, 0),
                Padding = new Thickness(0),
                Background = Brushes.Transparent,
                BorderBrush = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                Foreground = new SolidColorBrush(Color.FromRgb(185, 220, 200)),
                FontSize = 12,
                Focusable = false,
                Cursor = Cursors.Hand,
                ToolTip = tooltip,
                Content = glyph
            };
            return btn;
        }

        private void OnSourceInitialized(object sender, EventArgs e)
        {
            hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd != IntPtr.Zero)
            {
                ApplyNoActivateStyle(hwnd);
                hwndSource = HwndSource.FromHwnd(hwnd);
                if (hwndSource != null)
                    hwndSource.AddHook(WndProc);
            }
            RepositionToCurrentMonitor();
        }

        private static void ApplyNoActivateStyle(IntPtr windowHandle)
        {
            uint extra = MonitorPlacement.WS_EX_NOACTIVATE | MonitorPlacement.WS_EX_TOOLWINDOW;
            if (IntPtr.Size == 8)
            {
                long style = GetWindowLongPtr64(windowHandle, MonitorPlacement.GWL_EXSTYLE).ToInt64();
                SetWindowLongPtr64(windowHandle, MonitorPlacement.GWL_EXSTYLE, new IntPtr(style | (long)extra));
            }
            else
            {
                int style = GetWindowLong32(windowHandle, MonitorPlacement.GWL_EXSTYLE);
                SetWindowLong32(windowHandle, MonitorPlacement.GWL_EXSTYLE, style | (int)extra);
            }
        }

        internal static bool IsNoActivateToolWindow(IntPtr windowHandle)
        {
            if (windowHandle == IntPtr.Zero) return false;
            uint required = MonitorPlacement.WS_EX_NOACTIVATE | MonitorPlacement.WS_EX_TOOLWINDOW;
            long style = IntPtr.Size == 8
                ? GetWindowLongPtr64(windowHandle, MonitorPlacement.GWL_EXSTYLE).ToInt64()
                : GetWindowLong32(windowHandle, MonitorPlacement.GWL_EXSTYLE);
            return (style & required) == required;
        }

        private IntPtr WndProc(IntPtr wnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_MOUSEACTIVATE)
            {
                handled = true;
                return new IntPtr(MA_NOACTIVATE);
            }
            if (msg == WM_DPICHANGED || msg == WM_DISPLAYCHANGE)
            {
                handled = true;
                if (isDragging)
                {
                    pendingDpiReposition = true;
                    return IntPtr.Zero;
                }
                try { RepositionToCurrentMonitor(); }
                catch { }
                return IntPtr.Zero;
            }
            return IntPtr.Zero;
        }

        private void OnSidebarClosing(object sender, System.ComponentModel.CancelEventArgs e)
        {
            hoverPopup.IsOpen = false;
            animTimer.Stop();
            reducedBlinkTimer.Stop();
            if (hwndSource != null)
            {
                hwndSource.RemoveHook(WndProc);
                hwndSource = null;
            }
        }

        internal void CloseSidebar()
        {
            isClosingInternal = true;
            hoverPopup.IsOpen = false;
            animTimer.Stop();
            reducedBlinkTimer.Stop();
            try { Close(); }
            catch { }
        }

        internal void UpdateTranslations()
        {
            collapseButton.ToolTip = I18n.T(isCollapsed ? "collab.sidebar_expand" : "collab.sidebar_collapse");
            flipEdgeButton.ToolTip = I18n.T("collab.sidebar_switch_edge");
            dragHandle.ToolTip = I18n.T("collab.sidebar_drag_hint");
            UpdateCollapseGlyph();
            if (hoverPopup.IsOpen && !string.IsNullOrEmpty(hoveredFp))
                PopulateHoverCard(hoveredFp);
        }

        private void UpdateCollapseGlyph()
        {
            if (dockEdge == SidebarDockEdge.Right)
                collapseButton.Content = isCollapsed ? "‹" : "›";
            else
                collapseButton.Content = isCollapsed ? "›" : "‹";
        }

        internal void SetCollapsed(bool collapsed)
        {
            isCollapsed = collapsed;
            hoverPopup.IsOpen = false;
            ApplyDockLayoutChrome();
            UpdateTranslations();
            RepositionToCurrentMonitor();
            SavePreference();
            NotifyPreferenceChanged();
        }

        internal void ToggleCollapsed()
        {
            SetCollapsed(!isCollapsed);
        }

        internal void SwitchEdge()
        {
            SetDockEdge(dockEdge == SidebarDockEdge.Right ? SidebarDockEdge.Left : SidebarDockEdge.Right);
        }

        internal void SetDockEdge(SidebarDockEdge edge)
        {
            dockEdge = edge;
            hoverPopup.IsOpen = false;
            ApplyDockLayoutChrome();
            UpdateTranslations();
            RepositionToCurrentMonitor();
            SavePreference();
            NotifyPreferenceChanged();
        }

        private void ApplyDockLayoutChrome()
        {
            if (isCollapsed)
            {
                bodyGrid.Visibility = Visibility.Collapsed;
                emptyDotText.Visibility = Visibility.Collapsed;
                flipEdgeButton.Visibility = Visibility.Collapsed;
                dragHandle.Visibility = Visibility.Collapsed;
                Width = CollapsedLogicalWidth;
                shellBorder.CornerRadius = dockEdge == SidebarDockEdge.Right
                    ? new CornerRadius(10, 0, 0, 10)
                    : new CornerRadius(0, 10, 10, 0);
                shellBorder.Padding = new Thickness(2, 6, 2, 6);
            }
            else
            {
                bodyGrid.Visibility = Visibility.Visible;
                flipEdgeButton.Visibility = Visibility.Visible;
                dragHandle.Visibility = Visibility.Visible;
                Width = ExpandedLogicalWidth;
                shellBorder.CornerRadius = dockEdge == SidebarDockEdge.Right
                    ? new CornerRadius(12, 0, 0, 12)
                    : new CornerRadius(0, 12, 12, 0);
                shellBorder.Padding = new Thickness(4, 6, 4, 8);

                // Put the viz canvas on the INNER side (facing the screen content)
                if (dockEdge == SidebarDockEdge.Right)
                {
                    bodyGrid.ColumnDefinitions[0].Width = new GridLength(VizCanvasWidth);
                    bodyGrid.ColumnDefinitions[1].Width = new GridLength(1, GridUnitType.Star);
                    Grid.SetColumn(railVizCanvas, 0);
                    Grid.SetColumn(badgeStack, 1);
                    hoverPopup.Placement = PlacementMode.Left;
                    hoverPopup.HorizontalOffset = -8;
                }
                else
                {
                    bodyGrid.ColumnDefinitions[0].Width = new GridLength(1, GridUnitType.Star);
                    bodyGrid.ColumnDefinitions[1].Width = new GridLength(VizCanvasWidth);
                    Grid.SetColumn(badgeStack, 0);
                    Grid.SetColumn(railVizCanvas, 1);
                    hoverPopup.Placement = PlacementMode.Right;
                    hoverPopup.HorizontalOffset = 8;
                }
            }
        }

        // Pure geometry helper used at runtime AND by synthetic mixed-DPI unit tests.
        // Never docks to the Top edge (Sidekick occupies the top edge).
        internal static PhysicalRect ComputeSidebarRect(
            int workLeft, int workTop, int workRight, int workBottom,
            uint dpi, SidebarDockEdge edge, bool collapsed,
            double logicalWidth, double logicalHeight, double topSafeMarginLogical)
        {
            if (dpi < 72) dpi = 96;
            double scale = dpi / 96.0;
            int areaW = Math.Max(1, workRight - workLeft);
            int areaH = Math.Max(1, workBottom - workTop);
            int topSafe = (int)Math.Round(Math.Max(0.0, topSafeMarginLogical) * scale);
            // On narrow high-DPI screens (e.g. 1024x768@125%), multiline top subtitles can extend down near 136 logical px.
            if (areaW < (int)Math.Round(900.0 * scale))
            {
                int narrowTopSafe = (int)Math.Round(136.0 * scale);
                if (narrowTopSafe > topSafe) topSafe = narrowTopSafe;
            }
            if (topSafe > areaH / 3) topSafe = areaH / 3;
            double effW = collapsed ? CollapsedLogicalWidth : Math.Max(48.0, logicalWidth);
            int w = Math.Max(24, Math.Min(areaW, (int)Math.Ceiling(effW * scale)));
            int availableH = Math.Max(80, areaH - topSafe - (int)Math.Round(16.0 * scale));
            int h = Math.Max(64, Math.Min(availableH, (int)Math.Ceiling(Math.Max(64.0, logicalHeight) * scale)));
            int x = (edge == SidebarDockEdge.Left) ? workLeft : (workRight - w);
            int centeredY = workTop + topSafe + Math.Max(0, (availableH - h) / 2);
            int minY = workTop + topSafe;
            int maxY = Math.Max(minY, workBottom - h);
            int y = Math.Max(minY, Math.Min(maxY, centeredY));
            return new PhysicalRect { X = x, Y = y, Width = w, Height = h };
        }

        private double ComputeLogicalHeight()
        {
            if (isCollapsed) return 44.0;
            int count = nodeDataMap.Count;
            double rowsH = count > 0 ? count * BadgeRowHeight + 10.0 : 54.0;
            return Math.Max(108.0, Math.Min(560.0, 40.0 + rowsH));
        }

        internal void RepositionToCurrentMonitor()
        {
            int[] work = null, full = null;
            uint dpi = 96;
            bool ok = false;
            if (hwnd != IntPtr.Zero)
                ok = MonitorPlacement.TryGetWindowMonitor(hwnd, out work, out full, out dpi, false);
            if (!ok)
            {
                try
                {
                    var cur = System.Windows.Forms.Cursor.Position;
                    ok = MonitorPlacement.TryGetPointMonitor(cur.X, cur.Y, out work, out full, out dpi);
                }
                catch { }
            }
            if (!ok || work == null)
            {
                var wa = SystemParameters.WorkArea;
                work = new int[] { (int)wa.Left, (int)wa.Top, (int)wa.Right, (int)wa.Bottom };
                dpi = 96;
            }
            ApplyMonitorRect(work, dpi);
        }

        private void ApplyMonitorRect(int[] work, uint dpi)
        {
            lastWorkLeft = work[0];
            lastWorkTop = work[1];
            lastWorkRight = work[2];
            lastWorkBottom = work[3];
            lastDpi = Math.Max(72u, dpi);
            currentDpiScale = lastDpi / 96.0;
            double logicalW = isCollapsed ? CollapsedLogicalWidth : ExpandedLogicalWidth;
            double logicalH = ComputeLogicalHeight();
            PhysicalRect rect = ComputeSidebarRect(
                work[0], work[1], work[2], work[3],
                lastDpi, dockEdge, isCollapsed, logicalW, logicalH, TopSafeMarginLogical);
            if (hwnd != IntPtr.Zero)
            {
                MonitorPlacement.SetWindowPos(
                    hwnd, IntPtr.Zero, rect.X, rect.Y, rect.Width, rect.Height,
                    MonitorPlacement.SWP_NOACTIVATE | MonitorPlacement.SWP_NOZORDER);
            }
            else
            {
                Width = logicalW;
                Height = logicalH;
                Left = rect.X / currentDpiScale;
                Top = rect.Y / currentDpiScale;
            }
        }

        private void OnDragHandleDown(object sender, MouseButtonEventArgs e)
        {
            if (e.LeftButton != MouseButtonState.Pressed) return;
            isDragging = true;
            hoverPopup.IsOpen = false;
            dragHandle.CaptureMouse();
            e.Handled = true;
        }

        private void OnDragHandleMove(object sender, MouseEventArgs e)
        {
            if (!isDragging || hwnd == IntPtr.Zero) return;
            try
            {
                var pt = System.Windows.Forms.Cursor.Position;
                int[] work, full;
                uint dpi;
                if (MonitorPlacement.TryGetPointMonitor(pt.X, pt.Y, out work, out full, out dpi))
                    currentDpiScale = Math.Max(72u, dpi) / 96.0;
                int wPx = (int)Math.Ceiling(Width * currentDpiScale);
                int hPx = (int)Math.Ceiling(Height * currentDpiScale);
                MonitorPlacement.SetWindowPos(
                    hwnd, IntPtr.Zero, pt.X - wPx / 2, pt.Y - 14, wPx, hPx,
                    MonitorPlacement.SWP_NOACTIVATE | MonitorPlacement.SWP_NOZORDER | MonitorPlacement.SWP_NOSIZE);
            }
            catch { }
        }

        private void OnDragHandleUp(object sender, MouseButtonEventArgs e)
        {
            if (!isDragging) return;
            isDragging = false;
            bool needDpiReposition = pendingDpiReposition;
            pendingDpiReposition = false;
            dragHandle.ReleaseMouseCapture();
            try
            {
                var pt = System.Windows.Forms.Cursor.Position;
                int[] work, full;
                uint dpi;
                if (!MonitorPlacement.TryGetPointMonitor(pt.X, pt.Y, out work, out full, out dpi))
                {
                    work = new int[] { lastWorkLeft, lastWorkTop, lastWorkRight, lastWorkBottom };
                    dpi = lastDpi;
                }
                int midX = (work[0] + work[2]) / 2;
                dockEdge = pt.X < midX ? SidebarDockEdge.Left : SidebarDockEdge.Right;
                ApplyDockLayoutChrome();
                UpdateTranslations();
                ApplyMonitorRect(work, dpi);
                if (needDpiReposition) RepositionToCurrentMonitor();
                SavePreference();
                NotifyPreferenceChanged();
            }
            catch { }
            e.Handled = true;
        }

        internal void ApplySnapshot(Dictionary<string, object> interop)
        {
            lastSnapshot = interop;
            badgeStack.Children.Clear();
            nodeCenterY.Clear();
            nodeStatusDots.Clear();
            nodeUnreadPills.Clear();
            nodeDataMap.Clear();
            activeSignals.Clear();

            var nodes = interop != null ? JsonArray(interop, "nodes") : null;
            if (nodes == null || nodes.Length == 0)
            {
                emptyDotText.Visibility = isCollapsed ? Visibility.Collapsed : Visibility.Visible;
                railVizCanvas.Height = 60;
                RepositionToCurrentMonitor();
                RedrawVisuals();
                SyncAnimationTimers();
                return;
            }
            emptyDotText.Visibility = Visibility.Collapsed;

            int idx = 0;
            foreach (var obj in nodes)
            {
                var n = obj as Dictionary<string, object>;
                if (n == null) continue;
                var fp = JsonString(n, "fingerprint") ?? "";
                if (string.IsNullOrEmpty(fp)) continue;
                nodeDataMap[fp] = n;
                double cy = idx * BadgeRowHeight + BadgeRowHeight / 2.0;
                nodeCenterY[fp] = cy;
                badgeStack.Children.Add(BuildNodeBadge(n, fp));
                idx++;
            }

            railVizCanvas.Height = Math.Max(60.0, idx * BadgeRowHeight);

            double nowSec = animClock.Elapsed.TotalSeconds;
            var activeIds = new HashSet<string>(StringComparer.Ordinal);
            var signals = interop != null ? JsonArray(interop, "visual_signals") : null;
            if (signals != null)
            {
                foreach (var sObj in signals)
                {
                    var s = sObj as Dictionary<string, object>;
                    if (s == null) continue;
                    string id = JsonString(s, "id") ?? "";
                    string state = JsonString(s, "viz_state") ?? JsonString(s, "type") ?? "";
                    if (!string.IsNullOrEmpty(id))
                    {
                        activeIds.Add(id);
                        string prevState;
                        if (!signalLastState.TryGetValue(id, out prevState) || prevState != state)
                        {
                            signalLastState[id] = state;
                            signalFirstSeenSec[id] = nowSec;
                        }
                    }
                    activeSignals.Add(s);
                }
            }
            var staleKeys = new List<string>();
            foreach (var k in signalFirstSeenSec.Keys)
                if (!activeIds.Contains(k)) staleKeys.Add(k);
            foreach (var k in staleKeys)
            {
                signalFirstSeenSec.Remove(k);
                signalLastState.Remove(k);
            }

            RepositionToCurrentMonitor();
            RedrawVisuals();
            SyncAnimationTimers();
            if (hoverPopup.IsOpen && !string.IsNullOrEmpty(hoveredFp))
                PopulateHoverCard(hoveredFp);
        }

        private UIElement BuildNodeBadge(Dictionary<string, object> n, string fp)
        {
            var name = JsonString(n, "display_name") ?? fp;
            var effStatus = JsonString(n, "effective_status") ?? JsonString(n, "status") ?? "idle";
            long unread = JsonLong(n, "unread_count");

            var rowHost = new Grid
            {
                Width = BadgeSize + 8,
                Height = BadgeRowHeight,
                Background = Brushes.Transparent,
                Cursor = Cursors.Hand,
                Tag = fp
            };

            var circle = new Border
            {
                Width = BadgeSize,
                Height = BadgeSize,
                CornerRadius = new CornerRadius(13),
                Background = new SolidColorBrush(Color.FromRgb(22, 54, 41)),
                BorderBrush = StatusBrush(effStatus, true),
                BorderThickness = new Thickness(effStatus == "error" || effStatus == "busy" ? 1.8 : 1.2),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };

            var monogram = new TextBlock
            {
                Text = BuildMonogram(name),
                FontSize = 13,
                FontWeight = FontWeights.Bold,
                Foreground = new SolidColorBrush(Color.FromRgb(235, 244, 238)),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            circle.Child = monogram;
            rowHost.Children.Add(circle);
            if (JsonBool(n, "is_stale")) circle.Opacity = 0.45;
            rowHost.ToolTip = name + " · " + (JsonString(n, "client_type") ?? "other") + " · " + TransportLabel(n) + " · " + ShortFp(fp) +
                (JsonBool(n, "is_stale") ? " · " + I18n.T("mi.stale_badge") : "");

            // Status color dot (bottom-right)
            var dot = new Ellipse
            {
                Width = 11,
                Height = 11,
                Fill = StatusBrush(effStatus, false),
                Stroke = new SolidColorBrush(Color.FromRgb(13, 33, 25)),
                StrokeThickness = 1.8,
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Bottom,
                Margin = new Thickness(0, 0, 2, 6)
            };
            nodeStatusDots[fp] = dot;
            rowHost.Children.Add(dot);

            // Unread pill (top-right)
            var unreadPill = new Border
            {
                MinWidth = 18,
                Height = 18,
                CornerRadius = new CornerRadius(9),
                Padding = new Thickness(4, 0, 4, 0),
                Background = new SolidColorBrush(Color.FromRgb(58, 217, 130)),
                BorderBrush = new SolidColorBrush(Color.FromRgb(13, 33, 25)),
                BorderThickness = new Thickness(1.2),
                HorizontalAlignment = HorizontalAlignment.Right,
                VerticalAlignment = VerticalAlignment.Top,
                Margin = new Thickness(0, 4, 1, 0),
                Visibility = unread > 0 ? Visibility.Visible : Visibility.Collapsed,
                Child = new TextBlock
                {
                    Text = unread > 99 ? "99+" : unread.ToString(CultureInfo.InvariantCulture),
                    FontSize = 10,
                    FontWeight = FontWeights.Bold,
                    Foreground = new SolidColorBrush(Color.FromRgb(11, 29, 22)),
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center
                }
            };
            nodeUnreadPills[fp] = unreadPill;
            rowHost.Children.Add(unreadPill);

            rowHost.MouseEnter += delegate
            {
                hoveredFp = fp;
                hoveredAnchor = rowHost;
                circle.Background = new SolidColorBrush(Color.FromRgb(30, 68, 52));
                PopulateHoverCard(fp);
                hoverPopup.PlacementTarget = rowHost;
                hoverPopup.IsOpen = true;
            };
            rowHost.MouseLeave += delegate
            {
                circle.Background = new SolidColorBrush(Color.FromRgb(22, 54, 41));
                if (hoveredFp == fp)
                {
                    hoveredFp = null;
                    hoverPopup.IsOpen = false;
                }
            };
            rowHost.MouseLeftButtonUp += delegate
            {
                hoverPopup.IsOpen = false;
                if (onAgentClicked != null)
                    onAgentClicked(fp);
            };
            return rowHost;
        }

        private void PopulateHoverCard(string fp)
        {
            hoverContent.Children.Clear();
            Dictionary<string, object> n;
            if (!nodeDataMap.TryGetValue(fp, out n)) return;

            var name = JsonString(n, "display_name") ?? fp;
            var effStatus = JsonString(n, "effective_status") ?? "idle";
            var task = JsonString(n, "current_task") ?? "";
            var unread = JsonLong(n, "unread_count");

            var hdr = new DockPanel { LastChildFill = false };
            var nameStack = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            nameStack.Children.Add(new Ellipse
            {
                Width = 8,
                Height = 8,
                Fill = StatusBrush(effStatus, false),
                Margin = new Thickness(0, 0, 6, 0),
                VerticalAlignment = VerticalAlignment.Center
            });
            nameStack.Children.Add(new TextBlock
            {
                Text = name,
                FontSize = 13,
                FontWeight = FontWeights.SemiBold,
                Foreground = new SolidColorBrush(Color.FromRgb(235, 244, 238))
            });
            DockPanel.SetDock(nameStack, Dock.Left);
            hdr.Children.Add(nameStack);

            var statusLabel = new TextBlock
            {
                Text = FormatNodeStatusText(effStatus),
                FontSize = 11,
                Foreground = StatusBrush(effStatus, false),
                VerticalAlignment = VerticalAlignment.Center
            };
            DockPanel.SetDock(statusLabel, Dock.Right);
            hdr.Children.Add(statusLabel);
            hoverContent.Children.Add(hdr);

            hoverContent.Children.Add(new TextBlock
            {
                Text = (JsonString(n, "client_type") ?? "other") + " · " + TransportLabel(n) + " · " + ShortFp(fp) +
                    (JsonBool(n, "is_stale") ? " · " + I18n.T("mi.stale_badge") : "") +
                    (unread > 0 ? " · " + I18n.F("collab.sidebar_unread_fmt", unread) : ""),
                FontSize = 10,
                Foreground = new SolidColorBrush(Color.FromRgb(157, 187, 169)),
                Margin = new Thickness(0, 2, 0, 6)
            });

            if (!string.IsNullOrEmpty(task))
            {
                hoverContent.Children.Add(new Border
                {
                    Background = new SolidColorBrush(Color.FromArgb(40, 58, 217, 130)),
                    CornerRadius = new CornerRadius(6),
                    Padding = new Thickness(8, 5, 8, 5),
                    Margin = new Thickness(0, 0, 0, 6),
                    Child = new TextBlock
                    {
                        Text = I18n.F("collab.sidebar_task_fmt", task),
                        FontSize = 11,
                        Foreground = new SolidColorBrush(Color.FromRgb(220, 245, 230)),
                        TextWrapping = TextWrapping.Wrap
                    }
                });
            }

            var recent = JsonArray(n, "recent_messages");
            if (recent != null && recent.Length > 0)
            {
                hoverContent.Children.Add(new TextBlock
                {
                    Text = I18n.T("collab.sidebar_recent"),
                    FontSize = 10,
                    FontWeight = FontWeights.SemiBold,
                    Foreground = new SolidColorBrush(Color.FromRgb(157, 187, 169)),
                    Margin = new Thickness(0, 0, 0, 3)
                });
                foreach (var obj in recent)
                {
                    var m = obj as Dictionary<string, object>;
                    if (m == null) continue;
                    var text = JsonString(m, "text") ?? "";
                    if (text.Length > 68) text = text.Substring(0, 68) + "…";
                    hoverContent.Children.Add(new TextBlock
                    {
                        Text = "• " + JsonString(m, "from_label") + "→" + JsonString(m, "to_label") + ": " + text,
                        FontSize = 11,
                        Foreground = new SolidColorBrush(Color.FromRgb(210, 226, 216)),
                        TextWrapping = TextWrapping.Wrap,
                        Margin = new Thickness(0, 1, 0, 1)
                    });
                }
            }
            else
            {
                hoverContent.Children.Add(new TextBlock
                {
                    Text = I18n.T("collab.sidebar_no_recent"),
                    FontSize = 11,
                    Foreground = new SolidColorBrush(Color.FromRgb(123, 158, 137))
                });
            }

            hoverContent.Children.Add(new TextBlock
            {
                Text = I18n.T("collab.sidebar_click_hint"),
                FontSize = 10,
                Foreground = new SolidColorBrush(Color.FromRgb(114, 196, 255)),
                Margin = new Thickness(0, 6, 0, 0)
            });
        }

        private bool HasRunningAnimation(double nowSec)
        {
            if (activeSignals.Count == 0) return false;
            int startIdx = Math.Max(0, activeSignals.Count - 3);
            for (int i = startIdx; i < activeSignals.Count; i++)
            {
                var s = activeSignals[i];
                var type = JsonString(s, "type") ?? "p2p";
                var id = JsonString(s, "id") ?? ("s" + i);
                double seenAt;
                if (!signalFirstSeenSec.TryGetValue(id, out seenAt)) seenAt = nowSec;
                double elapsed = Math.Max(0.0, nowSec - seenAt);
                if (type == "swarm_beacon")
                {
                    var branches = JsonArray(s, "branches");
                    if (branches != null)
                    {
                        foreach (var bObj in branches)
                        {
                            var b = bObj as Dictionary<string, object>;
                            var bStatus = b != null ? JsonString(b, "delivery_status") : "";
                            if (b != null && (bStatus == "queued" || bStatus == "in_progress") && !JsonBool(b, "rejected"))
                                return true;
                        }
                    }
                    if (elapsed < 2.4) return true;
                    continue;
                }
                var vizState = JsonString(s, "viz_state") ?? "";
                if (vizState == "queued_breathe" || vizState == "in_progress" || vizState == "slide")
                    return true;
                if (vizState == "delivered_flash" && elapsed < 1.4)
                    return true;
                if (vizState == "replied_return" && elapsed < 1.2)
                    return true;
                if (vizState == "rejected_break" && elapsed < 1.8)
                    return true;
            }
            return false;
        }

        private void SyncAnimationTimers()
        {
            bool hasSignals = activeSignals.Count > 0;
            bool shouldAnimate = demoPhase < 0 && hasSignals && HasRunningAnimation(animClock.Elapsed.TotalSeconds);
            if (ReducedMotion)
            {
                animTimer.Stop();
                if (shouldAnimate)
                {
                    if (!reducedBlinkTimer.IsEnabled) reducedBlinkTimer.Start();
                }
                else
                {
                    reducedBlinkTimer.Stop();
                    ResetStatusDotOpacities();
                }
                return;
            }
            reducedBlinkTimer.Stop();
            ResetStatusDotOpacities();
            if (shouldAnimate)
            {
                if (!animTimer.IsEnabled) animTimer.Start();
            }
            else
            {
                animTimer.Stop();
            }
        }

        private void OnAnimationTick(object sender, EventArgs e)
        {
            double nowSec = animClock.Elapsed.TotalSeconds;
            if (isCollapsed || !HasRunningAnimation(nowSec))
            {
                RedrawVisuals();
                animTimer.Stop();
                return;
            }
            RedrawVisuals();
        }

        private void OnReducedBlinkTick(object sender, EventArgs e)
        {
            double nowSec = animClock.Elapsed.TotalSeconds;
            if (!HasRunningAnimation(nowSec))
            {
                reducedBlinkTimer.Stop();
                ResetStatusDotOpacities();
                RedrawVisuals();
                return;
            }
            reducedBlinkPhase = !reducedBlinkPhase;
            ResetStatusDotOpacities();
            int startIdx = Math.Max(0, activeSignals.Count - 3);
            for (int i = startIdx; i < activeSignals.Count; i++)
            {
                var s = activeSignals[i];
                var type = JsonString(s, "type") ?? "p2p";
                var id = JsonString(s, "id") ?? ("s" + i);
                double seenAt;
                if (!signalFirstSeenSec.TryGetValue(id, out seenAt)) seenAt = nowSec;
                double elapsed = Math.Max(0.0, nowSec - seenAt);
                if (type == "swarm_beacon")
                {
                    var branches = JsonArray(s, "branches");
                    if (branches == null) continue;
                    foreach (var bObj in branches)
                    {
                        var b = bObj as Dictionary<string, object>;
                        if (b == null) continue;
                        var bTo = JsonString(b, "to_fp") ?? "";
                        var bStatus = JsonString(b, "delivery_status") ?? "";
                        bool bRej = JsonBool(b, "rejected");
                        Ellipse bDot;
                        bool bActive = bStatus == "queued" || bStatus == "in_progress"
                            || ((bRej || bStatus == "delivered") && elapsed < 2.4);
                        if (bActive && !string.IsNullOrEmpty(bTo) && nodeStatusDots.TryGetValue(bTo, out bDot))
                            bDot.Opacity = reducedBlinkPhase ? 1.0 : 0.35;
                    }
                    continue;
                }
                var st = JsonString(s, "viz_state") ?? "";
                var toFp = JsonString(s, "to_fp") ?? "";
                bool sigActive = st == "queued_breathe" || st == "in_progress" || st == "slide"
                    || (st == "delivered_flash" && elapsed < 1.4)
                    || (st == "replied_return" && elapsed < 1.2)
                    || (st == "rejected_break" && elapsed < 1.8);
                Ellipse dot;
                if (sigActive && !string.IsNullOrEmpty(toFp) && nodeStatusDots.TryGetValue(toFp, out dot))
                    dot.Opacity = reducedBlinkPhase ? 1.0 : 0.35;
            }
            RedrawVisuals();
        }

        private void ResetStatusDotOpacities()
        {
            foreach (var kv in nodeStatusDots)
                kv.Value.Opacity = 1.0;
        }

        // 1+2 Combo Visualization: P2P Light-Path Pulse + Swarm Broadcast Beacon Relay
        private void RedrawVisuals()
        {
            railVizCanvas.Children.Clear();
            if (nodeCenterY.Count == 0 || activeSignals.Count == 0) return;

            double nowSec = animClock.Elapsed.TotalSeconds;
            double xAnchor = dockEdge == SidebarDockEdge.Right ? VizCanvasWidth - 3.0 : 3.0;
            double xApex = dockEdge == SidebarDockEdge.Right ? 6.0 : VizCanvasWidth - 6.0;

            // Render up to 3 most recent signals cleanly without clutter
            int startIdx = Math.Max(0, activeSignals.Count - 3);
            for (int i = startIdx; i < activeSignals.Count; i++)
            {
                var s = activeSignals[i];
                var type = JsonString(s, "type") ?? "p2p";
                var id = JsonString(s, "id") ?? ("s" + i);
                double seenAt;
                if (!signalFirstSeenSec.TryGetValue(id, out seenAt)) seenAt = nowSec;
                double elapsed = demoPhase >= 0 ? demoPhase : Math.Max(0.0, nowSec - seenAt);

                if (type == "swarm_beacon")
                    DrawSwarmBeacon(s, xAnchor, xApex, elapsed);
                else
                    DrawP2PLightPath(s, xAnchor, xApex, elapsed);
            }
        }

        private void DrawP2PLightPath(Dictionary<string, object> s, double xAnchor, double xApex, double elapsed)
        {
            var fromFp = JsonString(s, "from_fp") ?? "";
            var toFp = JsonString(s, "to_fp") ?? "";
            var vizState = JsonString(s, "viz_state") ?? "queued_breathe";
            double y1, y2;
            if (!nodeCenterY.TryGetValue(fromFp, out y1) || !nodeCenterY.TryGetValue(toFp, out y2))
                return;
            if (Math.Abs(y2 - y1) < 2.0) y2 = y1 + 12.0;

            double midY = (y1 + y2) / 2.0;
            var p0 = new Point(xAnchor, y1);
            var p1 = new Point(xApex, midY);
            var p2 = new Point(xAnchor, y2);

            if (vizState == "rejected_break")
            {
                if (demoPhase < 0 && elapsed >= 1.8)
                    return;
                // Broken red curve split in the middle with an X marker
                var red = new SolidColorBrush(Color.FromRgb(255, 90, 96));
                var segA = BuildQuadSubCurve(p0, p1, p2, 0.0, 0.38, red, 2.2, true);
                var segB = BuildQuadSubCurve(p0, p1, p2, 0.62, 1.0, red, 1.6, true);
                railVizCanvas.Children.Add(segA);
                railVizCanvas.Children.Add(segB);
                var gap = EvalQuad(p0, p1, p2, 0.50);
                DrawBreakCross(gap.X, gap.Y, red);
                return;
            }

            if (ReducedMotion)
            {
                if (demoPhase < 0)
                {
                    if (vizState == "delivered_flash" && elapsed >= 1.4) return;
                    if (vizState == "replied_return" && elapsed >= 1.2) return;
                }
                // Reduced motion: static solid state-colored line only (no line blinking).
                Color c = vizState == "replied_return" ? Color.FromRgb(58, 217, 130)
                    : vizState == "queued_breathe" ? Color.FromRgb(245, 163, 27)
                    : vizState == "in_progress" ? Color.FromRgb(78, 205, 196)
                    : Color.FromRgb(61, 173, 255);
                var staticPath = BuildQuadSubCurve(p0, p1, p2, 0.0, 1.0,
                    new SolidColorBrush(Color.FromArgb(200, c.R, c.G, c.B)),
                    2.0, vizState == "queued_breathe");
                railVizCanvas.Children.Add(staticPath);
                if (vizState == "queued_breathe" || vizState == "in_progress")
                {
                    var gate = EvalQuad(p0, p1, p2, 0.80);
                    DrawGlowDot(gate.X, gate.Y, 6.0, c, 0.9);
                }
                return;
            }

            if (vizState == "in_progress")
            {
                // Continuous distinct cyan pulse while the target node is actively executing.
                double pulse = 0.45 + 0.55 * (0.5 + 0.5 * Math.Sin(elapsed * 5.0));
                railVizCanvas.Children.Add(BuildQuadSubCurve(p0, p1, p2, 0.0, 1.0,
                    new SolidColorBrush(Color.FromArgb(165, 78, 205, 196)), 2.2, false));
                double t = 0.15 + 0.70 * (0.5 + 0.5 * Math.Sin(elapsed * 2.8));
                var pos = EvalQuad(p0, p1, p2, t);
                DrawGlowDot(pos.X, pos.Y, 8.0, Color.FromRgb(120, 232, 224), pulse);
                return;
            }

            if (vizState == "slide")
            {
                // Explicit sliding transit state (also used for deterministic 5-state showcase)
                double t = Math.Max(0.05, Math.Min(0.95, (elapsed % 1.0)));
                railVizCanvas.Children.Add(BuildQuadSubCurve(p0, p1, p2, 0.0, 1.0,
                    new SolidColorBrush(Color.FromArgb(115, 61, 173, 255)), 1.6, false));
                var pos = EvalQuad(p0, p1, p2, t);
                DrawGlowDot(pos.X, pos.Y, 8.0, Color.FromRgb(124, 201, 255), 1.0);
                return;
            }

            if (vizState == "queued_breathe")
            {
                // Slide up to target gate (0.82), then stay parked breathing opacity — NEVER pretends delivered!
                double t = elapsed < 0.45 ? (elapsed / 0.45) * 0.82 : 0.82;
                double breath = 0.35 + 0.65 * (0.5 + 0.5 * Math.Sin(elapsed * 4.2));
                railVizCanvas.Children.Add(BuildQuadSubCurve(p0, p1, p2, 0.0, 0.82,
                    new SolidColorBrush(Color.FromArgb(130, 245, 163, 27)), 1.7, true));
                var gatePt = EvalQuad(p0, p1, p2, t);
                DrawGlowDot(gatePt.X, gatePt.Y, 8.5, Color.FromRgb(255, 193, 94), breath);
                return;
            }

            if (vizState == "delivered_flash")
            {
                if (demoPhase < 0 && elapsed >= 1.4)
                    return;
                // Flash brightly for a moment then extinguish cleanly; receiver unread badge stays lit.
                double fade = demoPhase >= 0 ? 0.92 : Math.Max(0.0, 1.0 - (elapsed / 1.4));
                byte alpha = (byte)Math.Round(235 * fade);
                railVizCanvas.Children.Add(BuildQuadSubCurve(p0, p1, p2, 0.0, 1.0,
                    new SolidColorBrush(Color.FromArgb(alpha, 91, 242, 160)), 2.8, false));
                if (fade > 0.4)
                {
                    var endPt = EvalQuad(p0, p1, p2, 0.95);
                    DrawGlowDot(endPt.X, endPt.Y, 8.5, Color.FromRgb(176, 255, 208), fade);
                }
                return;
            }

            if (vizState == "replied_return")
            {
                if (demoPhase < 0 && elapsed >= 1.2)
                    return;
                // Reverse glide from receiver (1.0) back to sender (0.0)
                double revT = demoPhase >= 0 ? (1.0 - (elapsed % 1.0)) : Math.Max(0.0, 1.0 - (elapsed / 1.2));
                railVizCanvas.Children.Add(BuildQuadSubCurve(p0, p1, p2, 0.0, 1.0,
                    new SolidColorBrush(Color.FromArgb(110, 58, 217, 130)), 1.8, false));
                var retPt = EvalQuad(p0, p1, p2, revT);
                DrawGlowDot(retPt.X, retPt.Y, 8.5, Color.FromRgb(224, 242, 163), 1.0);
            }
        }

        private void DrawSwarmBeacon(Dictionary<string, object> s, double xAnchor, double xApex, double elapsed)
        {
            var fromFp = JsonString(s, "from_fp") ?? "";
            var branches = JsonArray(s, "branches");
            double yFrom;
            if (!nodeCenterY.TryGetValue(fromFp, out yFrom) || branches == null || branches.Length == 0)
                return;

            var branchTargets = new List<double>();
            var branchRejected = new List<bool>();
            var branchQueued = new List<bool>();
            var branchInProgress = new List<bool>();
            bool anyActive = false;
            foreach (var bObj in branches)
            {
                var b = bObj as Dictionary<string, object>;
                if (b == null) continue;
                var tfp = JsonString(b, "to_fp") ?? "";
                double yt;
                if (!nodeCenterY.TryGetValue(tfp, out yt)) continue;
                var status = JsonString(b, "delivery_status") ?? "";
                bool rej = JsonBool(b, "rejected");
                bool q = !rej && status == "queued";
                bool ip = !rej && status == "in_progress";
                if (q || ip) anyActive = true;
                branchTargets.Add(yt);
                branchRejected.Add(rej);
                branchQueued.Add(q);
                branchInProgress.Add(ip);
            }
            if (branchTargets.Count == 0) return;
            if (demoPhase < 0 && !anyActive && elapsed >= 2.4) return;

            double xSpine = (xAnchor + xApex) * 0.5;
            double minY = yFrom;
            double maxY = yFrom;
            for (int i = 0; i < branchTargets.Count; i++)
            {
                minY = Math.Min(minY, branchTargets[i]);
                maxY = Math.Max(maxY, branchTargets[i]);
            }

            // Central broadcast spine
            var spine = new Line
            {
                X1 = xSpine, Y1 = minY, X2 = xSpine, Y2 = maxY,
                Stroke = new SolidColorBrush(Color.FromArgb(150, 91, 184, 255)),
                StrokeThickness = 2.0,
                StrokeDashArray = new DoubleCollection { 2, 2 }
            };
            railVizCanvas.Children.Add(spine);

            // Sender tap
            railVizCanvas.Children.Add(new Line
            {
                X1 = xAnchor, Y1 = yFrom, X2 = xSpine, Y2 = yFrom,
                Stroke = new SolidColorBrush(Color.FromRgb(91, 184, 255)),
                StrokeThickness = 2.0
            });

            // Per-branch taps: rejected=red broken, queued/Limited=amber breathing, delivered=green solid.
            double breath = ReducedMotion ? (reducedBlinkPhase ? 1.0 : 0.35) : (0.35 + 0.65 * (0.5 + 0.5 * Math.Sin(elapsed * 4.2)));
            for (int i = 0; i < branchTargets.Count; i++)
            {
                double yt = branchTargets[i];
                bool rej = branchRejected[i];
                bool queued = branchQueued[i];
                if (rej)
                {
                    var red = new SolidColorBrush(Color.FromRgb(255, 90, 96));
                    railVizCanvas.Children.Add(new Line
                    {
                        X1 = xSpine, Y1 = yt, X2 = (xSpine + xAnchor) * 0.5, Y2 = yt,
                        Stroke = red, StrokeThickness = 2.0, StrokeDashArray = new DoubleCollection { 2, 2 }
                    });
                    DrawBreakCross((xSpine + xAnchor) * 0.5 + (dockEdge == SidebarDockEdge.Right ? 4 : -4), yt, red);
                }
                else if (queued)
                {
                    double gateX = xSpine + (xAnchor - xSpine) * 0.78;
                    var amber = new SolidColorBrush(Color.FromArgb(190, 245, 163, 27));
                    railVizCanvas.Children.Add(new Line
                    {
                        X1 = xSpine, Y1 = yt, X2 = gateX, Y2 = yt,
                        Stroke = amber, StrokeThickness = 2.0, StrokeDashArray = new DoubleCollection { 2, 2 }
                    });
                    DrawGlowDot(gateX, yt, 6.5, Color.FromRgb(255, 193, 94), breath);
                }
                else if (branchInProgress[i])
                {
                    var cyan = new SolidColorBrush(Color.FromRgb(78, 205, 196));
                    railVizCanvas.Children.Add(new Line
                    {
                        X1 = xSpine, Y1 = yt, X2 = xAnchor, Y2 = yt,
                        Stroke = cyan, StrokeThickness = 2.4
                    });
                    DrawGlowDot(xAnchor, yt, 6.2, Color.FromRgb(120, 232, 224), breath);
                }
                else
                {
                    var okBrush = new SolidColorBrush(Color.FromRgb(58, 217, 130));
                    railVizCanvas.Children.Add(new Line
                    {
                        X1 = xSpine, Y1 = yt, X2 = xAnchor, Y2 = yt,
                        Stroke = okBrush, StrokeThickness = 2.4
                    });
                    DrawGlowDot(xAnchor, yt, 6.0, Color.FromRgb(91, 242, 160), 0.95);
                }
            }

            // Hopping beacon dot along the spine across all branches
            if (!ReducedMotion)
            {
                int count = branchTargets.Count;
                double cycle = (elapsed * 1.15) % count;
                int hopIdx = Math.Min(count - 1, (int)Math.Floor(cycle));
                double nextY = branchTargets[hopIdx];
                double prevY = hopIdx == 0 ? yFrom : branchTargets[hopIdx - 1];
                double frac = cycle - Math.Floor(cycle);
                double beaconY = prevY + (nextY - prevY) * frac;
                Color bc = branchRejected[hopIdx] ? Color.FromRgb(255, 115, 115)
                    : branchQueued[hopIdx] ? Color.FromRgb(255, 193, 94)
                    : Color.FromRgb(224, 242, 163);
                DrawGlowDot(xSpine, beaconY, 9.0, bc, 1.0);
            }
            else
            {
                DrawGlowDot(xSpine, yFrom, 6.5, Color.FromRgb(124, 201, 255), reducedBlinkPhase ? 1.0 : 0.35);
            }
        }

        private static System.Windows.Shapes.Path BuildQuadSubCurve(
            Point p0, Point p1, Point p2, double tStart, double tEnd, Brush stroke, double thickness, bool dashed)
        {
            var geom = new PathGeometry();
            var fig = new PathFigure();
            int steps = 16;
            fig.StartPoint = EvalQuad(p0, p1, p2, tStart);
            var seg = new PolyLineSegment();
            for (int i = 1; i <= steps; i++)
            {
                double t = tStart + (tEnd - tStart) * (i / (double)steps);
                seg.Points.Add(EvalQuad(p0, p1, p2, t));
            }
            fig.Segments.Add(seg);
            geom.Figures.Add(fig);
            var path = new System.Windows.Shapes.Path
            {
                Data = geom,
                Stroke = stroke,
                StrokeThickness = thickness,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round
            };
            if (dashed) path.StrokeDashArray = new DoubleCollection { 2, 2 };
            return path;
        }

        private static Point EvalQuad(Point p0, Point p1, Point p2, double t)
        {
            double u = 1.0 - t;
            return new Point(
                u * u * p0.X + 2.0 * u * t * p1.X + t * t * p2.X,
                u * u * p0.Y + 2.0 * u * t * p1.Y + t * t * p2.Y);
        }

        private void DrawGlowDot(double cx, double cy, double size, Color color, double opacity)
        {
            var halo = new Ellipse
            {
                Width = size * 1.9,
                Height = size * 1.9,
                Fill = new SolidColorBrush(Color.FromArgb((byte)Math.Round(100 * opacity), color.R, color.G, color.B)),
                Opacity = opacity
            };
            Canvas.SetLeft(halo, cx - halo.Width / 2.0);
            Canvas.SetTop(halo, cy - halo.Height / 2.0);
            railVizCanvas.Children.Add(halo);

            var core = new Ellipse
            {
                Width = size,
                Height = size,
                Fill = new SolidColorBrush(color),
                Opacity = opacity
            };
            Canvas.SetLeft(core, cx - core.Width / 2.0);
            Canvas.SetTop(core, cy - core.Height / 2.0);
            railVizCanvas.Children.Add(core);
        }

        private void DrawBreakCross(double cx, double cy, Brush brush)
        {
            const double r = 4.0;
            railVizCanvas.Children.Add(new Line { X1 = cx - r, Y1 = cy - r, X2 = cx + r, Y2 = cy + r, Stroke = brush, StrokeThickness = 2.0 });
            railVizCanvas.Children.Add(new Line { X1 = cx - r, Y1 = cy + r, X2 = cx + r, Y2 = cy - r, Stroke = brush, StrokeThickness = 2.0 });
        }

        // Deterministic sandbox preview hooks (zero effect during normal runtime)
        internal void ApplyVisualDemoFrame(double phase)
        {
            demoPhase = phase;
            animTimer.Stop();
            RedrawVisuals();
        }

        internal void ShowHoverForTest(string fp)
        {
            if (string.IsNullOrEmpty(fp) || !nodeDataMap.ContainsKey(fp)) return;
            hoveredFp = fp;
            PopulateHoverCard(fp);
            hoverPopup.PlacementTarget = this;
            hoverPopup.IsOpen = true;
        }

        internal Border BuildHoverCardCopyForCapture(string fp)
        {
            PopulateHoverCard(fp);
            hoverCard.Child = null;
            var copy = new Border
            {
                Width = hoverCard.Width,
                Background = hoverCard.Background,
                BorderBrush = hoverCard.BorderBrush,
                BorderThickness = hoverCard.BorderThickness,
                CornerRadius = hoverCard.CornerRadius,
                Padding = hoverCard.Padding,
                Child = hoverContent
            };
            return copy;
        }

        private static string BuildMonogram(string name)
        {
            if (string.IsNullOrEmpty(name)) return "AG";
            var parts = name.Trim().Split(new char[] { ' ', '-', '_' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length >= 2 && parts[0].Length > 0 && parts[1].Length > 0)
                return (parts[0].Substring(0, 1) + parts[1].Substring(0, 1)).ToUpperInvariant();
            string clean = name.Trim();
            return clean.Length >= 2 ? clean.Substring(0, 2).ToUpperInvariant() : clean.ToUpperInvariant();
        }

        private static Brush StatusBrush(string effStatus, bool isBorder)
        {
            if (effStatus == "busy")
                return new SolidColorBrush(isBorder ? Color.FromRgb(58, 217, 130) : Color.FromRgb(58, 217, 130));
            if (effStatus == "waiting_approval")
                return new SolidColorBrush(isBorder ? Color.FromRgb(245, 163, 27) : Color.FromRgb(245, 163, 27));
            if (effStatus == "error")
                return new SolidColorBrush(isBorder ? Color.FromRgb(245, 90, 96) : Color.FromRgb(245, 90, 96));
            if (effStatus == "offline")
                return new SolidColorBrush(isBorder ? Color.FromRgb(52, 68, 60) : Color.FromRgb(90, 108, 98));
            return new SolidColorBrush(isBorder ? Color.FromRgb(64, 102, 84) : Color.FromRgb(130, 157, 140));
        }

        private static string FormatNodeStatusText(string effStatus)
        {
            if (effStatus == "busy") return I18n.T("collab.sidebar_st_busy");
            if (effStatus == "waiting_approval") return I18n.T("collab.sidebar_st_waiting");
            if (effStatus == "error") return I18n.T("collab.sidebar_st_error");
            if (effStatus == "offline") return I18n.T("collab.sidebar_st_offline");
            return I18n.T("collab.sidebar_st_idle");
        }

        private static string TransportLabel(Dictionary<string, object> n)
        {
            string tk = JsonString(n, "transport_kind");
            if (tk == "stdio") return "Stdio";
            if (tk == "local_http") return "HTTP";
            if (tk == "oauth") return "OAuth";
            if (tk == "remote") return "Remote";
            return string.IsNullOrEmpty(tk) ? "HTTP" : tk;
        }

        private static string ShortFp(string fp)
        {
            if (string.IsNullOrEmpty(fp)) return "—";
            if (fp == "local_user") return "local";
            if (fp == "*") return "*";
            return fp.Length > 8 ? fp.Substring(fp.Length - 8) : fp;
        }

        private static string PreferencePath()
        {
            try
            {
                string dir = AppPaths.GetUserDataDir();
                if (string.IsNullOrEmpty(dir)) return null;
                return System.IO.Path.Combine(dir, "collab-sidebar.json");
            }
            catch { return null; }
        }

        private void LoadPreference()
        {
            if (!PersistPreferences) return;
            try
            {
                string path = PreferencePath();
                if (path == null || !File.Exists(path)) return;
                var dict = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path)) as Dictionary<string, object>;
                if (dict == null) return;
                string edgeStr = JsonString(dict, "edge");
                if (string.Equals(edgeStr, "left", StringComparison.OrdinalIgnoreCase))
                    dockEdge = SidebarDockEdge.Left;
                else
                    dockEdge = SidebarDockEdge.Right;
                isCollapsed = JsonBool(dict, "collapsed");
            }
            catch { }
        }

        private void SavePreference()
        {
            if (!PersistPreferences) return;
            try
            {
                string path = PreferencePath();
                if (path == null) return;
                string dir = System.IO.Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                    Directory.CreateDirectory(dir);
                var data = new Dictionary<string, object>
                {
                    { "edge", dockEdge == SidebarDockEdge.Left ? "left" : "right" },
                    { "collapsed", isCollapsed }
                };
                File.WriteAllText(path, new JavaScriptSerializer().Serialize(data));
            }
            catch { }
        }

        private void NotifyPreferenceChanged()
        {
            var h = PreferenceChanged;
            if (h != null) h(this, EventArgs.Empty);
        }

        private static string JsonString(Dictionary<string, object> obj, string key)
        {
            object v;
            return (obj != null && obj.TryGetValue(key, out v) && v != null) ? v.ToString() : null;
        }

        private static bool JsonBool(Dictionary<string, object> obj, string key)
        {
            object v;
            return obj != null && obj.TryGetValue(key, out v) && v is bool && (bool)v;
        }

        private static long JsonLong(Dictionary<string, object> obj, string key)
        {
            object v;
            if (obj == null || !obj.TryGetValue(key, out v) || v == null) return 0;
            try { return Convert.ToInt64(v, CultureInfo.InvariantCulture); }
            catch { return 0; }
        }

        private static object[] JsonArray(Dictionary<string, object> obj, string key)
        {
            object v;
            return (obj != null && obj.TryGetValue(key, out v)) ? v as object[] : null;
        }

        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
        private static extern IntPtr GetWindowLongPtr64(IntPtr hwnd, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")]
        private static extern IntPtr SetWindowLongPtr64(IntPtr hwnd, int index, IntPtr newLong);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
        private static extern int GetWindowLong32(IntPtr hwnd, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongW")]
        private static extern int SetWindowLong32(IntPtr hwnd, int index, int newLong);
    }
}
