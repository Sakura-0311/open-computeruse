using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed class SubtitleSettings
    {
        public bool Enabled { get; set; }
        public double FontSize { get; set; }
        public double Opacity { get; set; }
        public bool Pinned { get; set; }
        public double AutoFadeSeconds { get; set; }
        public string Position { get; set; }
        public bool StreamingEnabled { get; set; }

        public SubtitleSettings()
        {
            Enabled = true;
            FontSize = 26.0;
            Opacity = 0.86;
            Pinned = false;
            AutoFadeSeconds = 4.5;
            Position = "top";
            StreamingEnabled = true;
        }

        private static string FileName
        {
            get { return Path.Combine(AppPaths.GetUserDataDir(), "subtitle-settings.json"); }
        }

        internal void Clamp()
        {
            if (double.IsNaN(FontSize) || double.IsInfinity(FontSize)) FontSize = 26.0;
            if (FontSize < 18.0) FontSize = 18.0;
            if (FontSize > 36.0) FontSize = 36.0;

            if (double.IsNaN(Opacity) || double.IsInfinity(Opacity)) Opacity = 0.86;
            if (Opacity < 0.45) Opacity = 0.45;
            if (Opacity > 0.98) Opacity = 0.98;

            if (double.IsNaN(AutoFadeSeconds) || double.IsInfinity(AutoFadeSeconds)) AutoFadeSeconds = 4.5;
            if (AutoFadeSeconds < 1.5) AutoFadeSeconds = 1.5;
            if (AutoFadeSeconds > 30.0) AutoFadeSeconds = 30.0;

            if (!string.Equals(Position, "bottom", StringComparison.OrdinalIgnoreCase))
                Position = "top";
            else
                Position = "bottom";
        }

        internal static SubtitleSettings Read()
        {
            try
            {
                string path = FileName;
                if (!File.Exists(path)) return new SubtitleSettings();
                string json = File.ReadAllText(path, Encoding.UTF8);
                SubtitleSettings parsed = new JavaScriptSerializer().Deserialize<SubtitleSettings>(json);
                if (parsed == null) return new SubtitleSettings();
                parsed.Clamp();
                return parsed;
            }
            catch
            {
                return new SubtitleSettings();
            }
        }

        internal void Save()
        {
            Clamp();
            string path = FileName;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string json = new JavaScriptSerializer().Serialize(this);
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllText(temp, json, new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
        }
    }

    internal static class SubtitleSanitizer
    {
        private static readonly Regex[] PathPatterns = new Regex[]
        {
            new Regex(@"(?<![A-Za-z0-9])[A-Za-z]:\\(?:[^\\/:*?""<>|\r\n]+\\)*[^\\/:*?""<>|\r\n]*"),
            new Regex(@"(?<![A-Za-z0-9])[A-Za-z]:/(?:[^/:*?""<>|\r\n\s]+/)*[^/:*?""<>|\r\n\s]*"),
            new Regex(@"\\\\[^\\/\s]+\\[^\\/\s]+\\[^\s""']+"),
            new Regex(@"(?<![A-Za-z0-9:])/(?:Users|home|etc|var|opt|tmp|root|private)/[^\s""'，。；：、]+")
        };

        private static readonly Regex[] SecretPatterns = new Regex[]
        {
            new Regex(@"[""\x27](?:type|key)[""\x27]\s*:\s*(?:""(?:\\.|[^""\\])*""?|\x27(?:\\.|[^\x27\\])*\x27?)", RegexOptions.IgnoreCase),
            new Regex(@"(?:api[_ -]?key|access[_ -]?token|auth[_ -]?token|token|secret|password|passwd|otp|verification[_ -]?code|local[_ -]?code|one[_ -]?time[_ -]?code|\u5bc6\u7801|\u53e3\u4ee4|\u4ee4\u724c|\u5bc6\u94a5|\u91d1\u9470|\u9a8c\u8bc1\u7801|\u9a57\u8b49\u78bc)[""\x27]?\s*[:=\uff1a]\s*(?:""(?:\\.|[^""\\])*""?|\x27(?:\\.|[^\x27\\])*\x27?|(?:Bearer|Basic)\s+[^\s,;\uff0c\uff1b""\x27{}\[\]]+|[^\s,;\uff0c\uff1b""\x27{}\[\]]+)", RegexOptions.IgnoreCase),
            new Regex(@"\bsk-[A-Za-z0-9_-]{8,}\b"),
            new Regex(@"\bgcu-[A-Za-z0-9._-]{8,}\b"),
            new Regex(@"\bghp_[A-Za-z0-9]{8,}\b"),
            new Regex(@"\bAIza[A-Za-z0-9_-]{12,}\b"),
            new Regex(@"\b(?:Bearer|Basic)\s+[^\s,;""\x27}]+", RegexOptions.IgnoreCase),
            new Regex(@"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", RegexOptions.IgnoreCase),
            new Regex(@"\b(?:xox[baprs]-|github_pat_)[A-Za-z0-9_-]+", RegexOptions.IgnoreCase),
            new Regex(@"(?:\bOTP\b|\bverification code\b|\blocal code\b|\bone.time code\b|\u9a8c\u8bc1\u7801|\u9a57\u8b49\u78bc)\s*(?:(?:is\b|\u4e3a|\u70ba|\u662f)\s*)?[:=\uff1a]?\s*\d{4,10}\b", RegexOptions.IgnoreCase),
            new Regex(@"\b[A-Fa-f0-9]{24,}\b"),
            new Regex(@"\b[A-Za-z0-9+/_-]{32,}={0,2}\b")
        };

        private static readonly Regex SentenceSplit = new Regex(@"(?<=[。！？!?；;\n])|(?<=\.)\s+");

        // Normalized stop commands (lowercase, no spaces, no punctuation) across all 9 UI locales + Spanish.
        private static readonly System.Collections.Generic.HashSet<string> StopPhrases =
            new System.Collections.Generic.HashSet<string>(StringComparer.Ordinal)
        {
            // zh-CN (简体中文)
            "停", "停下", "停止", "停止操作", "停止任务", "停止执行", "停下吧",
            "暂停任务", "暂停一下", "别动", "快停", "停下来", "给我停", "马上停",
            "立刻停", "住手", "取消", "取消任务", "取消操作", "中止", "中止任务",
            // zh-TW (繁體中文)
            "停止任務", "停止執行", "暫停任務", "暫停一下", "別動", "停下來",
            "給我停", "馬上停", "取消任務", "中止任務",
            // en-US (English)
            "stop", "halt", "cancel", "abort", "stopnow", "stopit",
            "pleasestop", "stopplease", "stopall", "stoptask", "stopthetask",
            "stopexecution", "stopoperation", "canceltask", "aborttask", "holdon",
            // ja-JP (日本語)
            "止まれ", "とまれ", "ストップ", "すとっぷ", "中止", "キャンセル", "きゃんせる",
            "やめて", "止めて", "とめて", "ストップして", "停止して", "止まって", "とまって",
            "操作を停止", "タスクを停止",
            // ko-KR (한국어)
            "멈춰", "멈춰줘", "멈춰라", "멈추기", "중지", "중지해", "중지해줘",
            "중단", "중단해", "중단해줘", "그만", "그만해", "취소", "취소해",
            "스톱", "정지", "정지해",
            // fr-FR (Français)
            "arrête", "arrete", "arrêtez", "arretez", "arrêter", "arreter",
            "arrêtetoi", "arretetoi", "arrêteça", "arreteca", "annule", "annuler",
            "annulez", "stoppe", "stopper", "stoppez", "interromps", "interrompre",
            // de-DE (Deutsch)
            "stopp", "stoppen", "stoppe", "anhalten", "haltan", "abbrechen",
            "abbruch", "brichab", "beenden", "aufhören", "aufhoeren", "hörauf",
            "hoerauf", "sofortstoppen", "bittestoppen",
            // es (Español)
            "detente", "deten", "detén", "detener", "detenga", "deténgase",
            "detengase", "alto", "para", "parar", "cancela", "cancelar",
            "aborta", "abortar", "basta", "porfavordetente",
            // it-IT (Italiano)
            "fermati", "ferma", "fermare", "fermate", "fermatiora", "fermatutto",
            "annulla", "annullare", "interrompi", "interrompere", "alt",
            "smetti", "smettila",
            // ru-RU (Русский)
            "стоп", "остановись", "останови", "остановить", "остановка",
            "отмена", "отмени", "отменить", "прерви", "прервать", "хватит",
            "прекрати", "прекратить", "стой", "постой"
        };

        internal static string DetailHint { get { return I18n.T("bar.detail_hint"); } }

        internal static string StripControlAndBidi(string text)
        {
            if (string.IsNullOrEmpty(text)) return "";
            var sb = new StringBuilder(text.Length);
            bool lastSpace = false;
            for (int i = 0; i < text.Length; i++)
            {
                char ch = text[i];
                if (ch == '\n' || ch == '\r' || ch == '\t' || char.IsWhiteSpace(ch))
                {
                    if (!lastSpace && sb.Length > 0)
                    {
                        sb.Append(' ');
                        lastSpace = true;
                    }
                    continue;
                }
                var cat = System.Globalization.CharUnicodeInfo.GetUnicodeCategory(ch);
                if (cat == System.Globalization.UnicodeCategory.Control ||
                    cat == System.Globalization.UnicodeCategory.Format ||
                    cat == System.Globalization.UnicodeCategory.LineSeparator ||
                    cat == System.Globalization.UnicodeCategory.ParagraphSeparator)
                {
                    continue;
                }
                sb.Append(ch);
                lastSpace = false;
            }
            return sb.ToString().Trim();
        }

        internal static string Sanitize(string text, int maxChars)
        {
            if (string.IsNullOrEmpty(text)) return "";
            string value = StripControlAndBidi(text);
            if (value.Length == 0) return "";
            for (int i = 0; i < SecretPatterns.Length; i++)
                value = SecretPatterns[i].Replace(value, "[已隐藏敏感信息]");
            for (int i = 0; i < PathPatterns.Length; i++)
                value = PathPatterns[i].Replace(value, "[已隐藏路径]");
            value = Regex.Replace(value, @"(?:\[已隐藏敏感信息\]\s*){2,}", "[已隐藏敏感信息] ").Trim();
            value = Regex.Replace(value, @"(?:\[已隐藏路径\]\s*){2,}", "[已隐藏路径] ").Trim();
            if (maxChars > 1 && value.Length > maxChars)
                return value.Substring(0, maxChars - 1).TrimEnd() + "…";
            return value;
        }

        internal static string SplitConclusionAndDetail(string fullText, out string detail, int maxSubtitleChars)
        {
            detail = null;
            if (string.IsNullOrWhiteSpace(fullText)) return "";
            string raw = fullText.Trim();
            string clean = Sanitize(raw, 2000);
            string[] rawParts = SentenceSplit.Split(clean);
            var parts = new System.Collections.Generic.List<string>();
            for (int i = 0; i < rawParts.Length; i++)
            {
                string trimmed = rawParts[i].Trim();
                if (trimmed.Length > 0) parts.Add(trimmed);
            }
            if (clean.Length <= maxSubtitleChars && parts.Count <= 2)
                return clean;

            int budget = Math.Max(1, maxSubtitleChars - DetailHint.Length);
            string picked = "";
            int limit = Math.Min(2, parts.Count);
            for (int i = 0; i < limit; i++)
            {
                string part = parts[i];
                string candidate = picked.Length == 0
                    ? part
                    : (part[0] < 128 ? picked + " " + part : picked + part);
                if (candidate.Length <= budget)
                {
                    picked = candidate;
                }
                else if (picked.Length == 0)
                {
                    picked = part.Substring(0, Math.Max(1, budget - 1)).TrimEnd() + "…";
                    break;
                }
                else
                {
                    break;
                }
            }
            if (picked.Length == 0)
                picked = clean.Substring(0, Math.Max(1, budget - 1)).TrimEnd() + "…";
            detail = clean;
            return picked + DetailHint;
        }

        internal static string FormatHighRisk(string action, string target, int stepIndex, int totalSteps)
        {
            string safeAction = Sanitize(string.IsNullOrWhiteSpace(action) ? "敏感操作" : action, 36);
            string safeTarget = Sanitize(string.IsNullOrWhiteSpace(target) ? "当前对象" : target, 36);
            string prefix = (stepIndex > 0 && totalSteps >= stepIndex)
                ? string.Format("第 {0}/{1} 步：", stepIndex, totalSteps)
                : "";
            return Sanitize(prefix + "高风险操作「" + safeAction + "」目标「" + safeTarget + "」，等你确认", 120);
        }

        internal static string NormalizeStopPhrase(string text)
        {
            if (string.IsNullOrEmpty(text)) return "";
            string nfkc = text.Normalize(NormalizationForm.FormKC).ToLowerInvariant();
            var sb = new StringBuilder(nfkc.Length);
            for (int i = 0; i < nfkc.Length; i++)
            {
                char ch = nfkc[i];
                var cat = System.Globalization.CharUnicodeInfo.GetUnicodeCategory(ch);
                if (cat == System.Globalization.UnicodeCategory.Control ||
                    cat == System.Globalization.UnicodeCategory.Format ||
                    cat == System.Globalization.UnicodeCategory.SpaceSeparator ||
                    cat == System.Globalization.UnicodeCategory.LineSeparator ||
                    cat == System.Globalization.UnicodeCategory.ParagraphSeparator ||
                    cat == System.Globalization.UnicodeCategory.ConnectorPunctuation ||
                    cat == System.Globalization.UnicodeCategory.DashPunctuation ||
                    cat == System.Globalization.UnicodeCategory.OpenPunctuation ||
                    cat == System.Globalization.UnicodeCategory.ClosePunctuation ||
                    cat == System.Globalization.UnicodeCategory.InitialQuotePunctuation ||
                    cat == System.Globalization.UnicodeCategory.FinalQuotePunctuation ||
                    cat == System.Globalization.UnicodeCategory.OtherPunctuation ||
                    char.IsWhiteSpace(ch))
                {
                    continue;
                }
                sb.Append(ch);
            }
            return sb.ToString();
        }

        internal static bool IsStopPhrase(string text)
        {
            string norm = NormalizeStopPhrase(text);
            return norm.Length > 0 && StopPhrases.Contains(norm);
        }
    }

    internal struct PhysicalRect
    {
        public int X;
        public int Y;
        public int Width;
        public int Height;

        public int Left { get { return X; } }
        public int Top { get { return Y; } }
        public int Right { get { return X + Width; } }
        public int Bottom { get { return Y + Height; } }
    }

    internal static class MonitorPlacement
    {
        internal const int GWL_EXSTYLE = -20;
        internal const uint WS_EX_TOPMOST = 0x00000008;
        internal const uint WS_EX_LAYERED = 0x00080000;
        internal const uint WS_EX_TRANSPARENT = 0x00000020;
        internal const uint WS_EX_NOACTIVATE = 0x08000000;
        internal const uint WS_EX_TOOLWINDOW = 0x00000080;
        internal const uint WDA_EXCLUDEFROMCAPTURE = 0x00000011;
        internal const uint SWP_NOACTIVATE = 0x0010;
        internal const uint SWP_NOZORDER = 0x0004;
        internal const uint SWP_SHOWWINDOW = 0x0040;
        internal const uint SWP_NOSIZE = 0x0001;
        internal const uint MONITOR_DEFAULTTONEAREST = 2;

        [StructLayout(LayoutKind.Sequential)]
        internal struct RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct MONITORINFO
        {
            public int cbSize;
            public RECT rcMonitor;
            public RECT rcWork;
            public uint dwFlags;
        }

        [DllImport("user32.dll")]
        internal static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);

        [StructLayout(LayoutKind.Sequential)]
        internal struct POINT { public int X, Y; }

        [DllImport("user32.dll")]
        internal static extern IntPtr MonitorFromPoint(POINT point, uint flags);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        internal static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFO info);

        [DllImport("shcore.dll")]
        private static extern int GetDpiForMonitor(IntPtr hMonitor, int dpiType, out uint dpiX, out uint dpiY);

        [DllImport("user32.dll")]
        internal static extern bool SetWindowDisplayAffinity(IntPtr hwnd, uint affinity);

        [DllImport("user32.dll")]
        internal static extern bool GetWindowDisplayAffinity(IntPtr hwnd, out uint affinity);

        [DllImport("user32.dll")]
        internal static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int cx, int cy, uint flags);

        [DllImport("user32.dll")]
        internal static extern bool GetWindowRect(IntPtr hwnd, out RECT rect);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool GetClientRect(IntPtr hwnd, out RECT rect);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern int MapWindowPoints(IntPtr from, IntPtr to, ref RECT rect, uint points);

        [DllImport("kernel32.dll")]
        private static extern void SetLastError(uint error);

        internal static bool TryClientScreenRect(IntPtr hwnd, out RECT rect)
        {
            if (!GetClientRect(hwnd, out rect)) return false;
            // Map both edges as one RECT so mirrored windows are normalized in
            // the same way as the backend's physical client capture.
            SetLastError(0);
            int offset = MapWindowPoints(hwnd, IntPtr.Zero, ref rect, 2);
            if (offset == 0 && Marshal.GetLastWin32Error() != 0) return false;
            return rect.Right > rect.Left && rect.Bottom > rect.Top;
        }

        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
        private static extern IntPtr GetWindowLongPtr64(IntPtr hwnd, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")]
        private static extern IntPtr SetWindowLongPtr64(IntPtr hwnd, int index, IntPtr newLong);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
        private static extern int GetWindowLong32(IntPtr hwnd, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongW")]
        private static extern int SetWindowLong32(IntPtr hwnd, int index, int newLong);

        internal static void ApplyClickThroughNoActivate(IntPtr hwnd)
        {
            uint extra = WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
            if (IntPtr.Size == 8)
            {
                long style = GetWindowLongPtr64(hwnd, GWL_EXSTYLE).ToInt64();
                SetWindowLongPtr64(hwnd, GWL_EXSTYLE, new IntPtr(style | (long)extra));
            }
            else
            {
                int style = GetWindowLong32(hwnd, GWL_EXSTYLE);
                SetWindowLong32(hwnd, GWL_EXSTYLE, style | (int)extra);
            }
        }

        internal static bool IsClickThroughNoActivate(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            uint required = WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
            long style = IntPtr.Size == 8 ? GetWindowLongPtr64(hwnd, GWL_EXSTYLE).ToInt64() : GetWindowLong32(hwnd, GWL_EXSTYLE);
            return (style & required) == required;
        }

        internal static bool IsTopmost(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return false;
            long style = IntPtr.Size == 8 ? GetWindowLongPtr64(hwnd, GWL_EXSTYLE).ToInt64() : GetWindowLong32(hwnd, GWL_EXSTYLE);
            return (style & WS_EX_TOPMOST) != 0;
        }

        internal static bool IsCaptureExcluded(IntPtr hwnd)
        {
            uint value;
            return hwnd != IntPtr.Zero && GetWindowDisplayAffinity(hwnd, out value) && value == WDA_EXCLUDEFROMCAPTURE;
        }

        internal static bool TryGetWindowMonitor(IntPtr hwnd, out int[] monitorWorkRect, out int[] monitorFullRect, out uint dpi)
        {
            return TryGetWindowMonitor(hwnd, out monitorWorkRect, out monitorFullRect, out dpi, false);
        }

        // Guide marks cannot use a guessed display scale. Keep the legacy
        // subtitle fallback separate.
        internal static bool TryGetWindowMonitor(IntPtr hwnd, out int[] monitorWorkRect, out int[] monitorFullRect, out uint dpi, bool strictDpi)
        {
            return TryGetMonitor(hwnd == IntPtr.Zero ? IntPtr.Zero : MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST),
                out monitorWorkRect, out monitorFullRect, out dpi, strictDpi);
        }

        internal static bool TryGetPointMonitor(int x, int y, out int[] monitorWorkRect, out int[] monitorFullRect, out uint dpi)
        {
            // DEFAULTTONULL: gaps in display topology cannot be clamped.
            return TryGetMonitor(MonitorFromPoint(new POINT { X = x, Y = y }, 0),
                out monitorWorkRect, out monitorFullRect, out dpi, true);
        }

        private static bool TryGetMonitor(IntPtr hmon, out int[] monitorWorkRect, out int[] monitorFullRect, out uint dpi, bool strictDpi)
        {
            monitorWorkRect = null;
            monitorFullRect = null;
            dpi = 96;
            if (hmon == IntPtr.Zero) return false;
            var info = new MONITORINFO { cbSize = Marshal.SizeOf(typeof(MONITORINFO)) };
            if (!GetMonitorInfoW(hmon, ref info)) return false;
            monitorWorkRect = new int[] { info.rcWork.Left, info.rcWork.Top, info.rcWork.Right, info.rcWork.Bottom };
            monitorFullRect = new int[] { info.rcMonitor.Left, info.rcMonitor.Top, info.rcMonitor.Right, info.rcMonitor.Bottom };
            try
            {
                uint dx, dy;
                if (GetDpiForMonitor(hmon, 0, out dx, out dy) == 0 && dx >= 72 && dx <= 480 && (!strictDpi || dx == dy))
                    dpi = dx;
                else if (strictDpi) { dpi = 0; return false; }
            }
            catch
            {
                if (strictDpi) { dpi = 0; return false; }
                dpi = 96;
            }
            return true;
        }

        // Pure geometry helper used by both runtime positioning and synthetic mixed-DPI tests.
        internal static PhysicalRect ComputeSubtitleRect(
            int workLeft, int workTop, int workRight, int workBottom,
            uint dpi, double logicalWidth, double logicalHeight)
        {
            return ComputeSubtitleRect(workLeft, workTop, workRight, workBottom, dpi, logicalWidth, logicalHeight, false);
        }

        internal static PhysicalRect ComputeSubtitleRect(
            int workLeft, int workTop, int workRight, int workBottom,
            uint dpi, double logicalWidth, double logicalHeight, bool bottom)
        {
            if (dpi < 72) dpi = 96;
            double scale = dpi / 96.0;
            int areaW = Math.Max(1, workRight - workLeft);
            int areaH = Math.Max(1, workBottom - workTop);
            int w = Math.Max(1, Math.Min(areaW, (int)Math.Ceiling(Math.Max(1.0, logicalWidth) * scale)));
            int h = Math.Max(1, Math.Min(areaH, (int)Math.Ceiling(Math.Max(1.0, logicalHeight) * scale)));
            int margin = (int)Math.Round(18.0 * scale);
            int x = workLeft + Math.Max(0, (areaW - w) / 2);
            int y = bottom
                ? workBottom - h - Math.Min(margin, Math.Max(0, areaH - h))
                : workTop + Math.Min(margin, Math.Max(0, areaH - h));
            return new PhysicalRect { X = x, Y = y, Width = w, Height = h };
        }
    }

    internal sealed class SubtitleOverlay : Window
    {
        private readonly Border pill = new Border();
        private readonly StackPanel row = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
        private readonly Border badgeBorder = new Border();
        private readonly TextBlock badgeText = new TextBlock();
        private readonly TextBlock pinIcon = new TextBlock();
        private readonly TextBlock messageText = new TextBlock();
        private readonly DispatcherTimer fadeTimer = new DispatcherTimer();
        private readonly DispatcherTimer streamThrottle = new DispatcherTimer();
        private SubtitleSettings settings;
        private IntPtr targetHwnd = IntPtr.Zero;
        private bool streaming;
        private bool streamDirty;
        private string pendingStreamText = "";
        private string currentStepBadge = "";
        private bool currentlyPersistent;
        private bool captureExcluded;

        internal event Action<string> DetailAvailable;

        internal SubtitleOverlay(SubtitleSettings initialSettings)
        {
            settings = initialSettings ?? new SubtitleSettings();
            settings.Clamp();

            Title = "opencomputeruse Subtitle";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            Topmost = true;
            ShowInTaskbar = false;
            ShowActivated = false;
            Focusable = false;
            IsHitTestVisible = false;
            SizeToContent = SizeToContent.WidthAndHeight;
            Opacity = 0.0;
            FontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");

            badgeText.FontSize = 14;
            badgeText.FontWeight = FontWeights.SemiBold;
            badgeText.Foreground = new SolidColorBrush(Color.FromRgb(185, 245, 224));
            badgeBorder.CornerRadius = new CornerRadius(10);
            badgeBorder.Background = new SolidColorBrush(Color.FromArgb(110, 26, 98, 76));
            badgeBorder.Padding = new Thickness(9, 3, 9, 3);
            badgeBorder.Margin = new Thickness(0, 0, 12, 0);
            badgeBorder.VerticalAlignment = VerticalAlignment.Center;
            badgeBorder.Child = badgeText;
            badgeBorder.Visibility = Visibility.Collapsed;

            pinIcon.Text = "📌";
            pinIcon.FontSize = 14;
            pinIcon.Foreground = new SolidColorBrush(Color.FromRgb(235, 242, 238));
            pinIcon.Margin = new Thickness(10, 0, 0, 0);
            pinIcon.VerticalAlignment = VerticalAlignment.Center;
            pinIcon.Visibility = settings.Pinned ? Visibility.Visible : Visibility.Collapsed;

            messageText.Foreground = Brushes.White;
            messageText.TextWrapping = TextWrapping.Wrap;
            messageText.MaxWidth = 820;
            messageText.VerticalAlignment = VerticalAlignment.Center;
            messageText.LineHeight = settings.FontSize * 1.32;

            row.Children.Add(badgeBorder);
            row.Children.Add(messageText);
            row.Children.Add(pinIcon);

            pill.CornerRadius = new CornerRadius(16);
            pill.Padding = new Thickness(24, 12, 24, 12);
            pill.Margin = new Thickness(10);
            pill.BorderThickness = new Thickness(1);
            pill.BorderBrush = new SolidColorBrush(Color.FromArgb(65, 255, 255, 255));
            pill.Effect = new DropShadowEffect
            {
                Color = Colors.Black,
                BlurRadius = 18,
                ShadowDepth = 4,
                Opacity = 0.32
            };
            pill.Child = row;
            Content = pill;

            ApplyVisualStyle();

            fadeTimer.Tick += delegate
            {
                fadeTimer.Stop();
                if (!settings.Pinned && !currentlyPersistent && !streaming)
                    FadeTo(0.0, 320);
            };

            streamThrottle.Interval = TimeSpan.FromMilliseconds(35);
            streamThrottle.Tick += delegate
            {
                if (!streamDirty) return;
                streamDirty = false;
                RenderStreamFrame();
            };

            SourceInitialized += delegate
            {
                var hwnd = new WindowInteropHelper(this).Handle;
                MonitorPlacement.ApplyClickThroughNoActivate(hwnd);
                bool ok = MonitorPlacement.SetWindowDisplayAffinity(hwnd, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE);
                captureExcluded = ok && MonitorPlacement.IsCaptureExcluded(hwnd);
                Reposition();
            };

            SizeChanged += delegate { Reposition(); };
            Closed += delegate
            {
                fadeTimer.Stop();
                streamThrottle.Stop();
            };
        }

        internal bool IsCaptureExcluded()
        {
            var hwnd = new WindowInteropHelper(this).Handle;
            if (hwnd == IntPtr.Zero) return false;
            captureExcluded = MonitorPlacement.IsCaptureExcluded(hwnd);
            return captureExcluded;
        }

        internal string CurrentText
        {
            get { return messageText.Text ?? ""; }
        }

        internal void ApplySettings(SubtitleSettings next)
        {
            if (next == null) return;
            settings = next;
            settings.Clamp();
            ApplyVisualStyle();
            if (!settings.Enabled)
            {
                fadeTimer.Stop();
                streamThrottle.Stop();
                Opacity = 0.0;
                if (IsVisible) Hide();
                return;
            }
            if (settings.Pinned)
            {
                fadeTimer.Stop();
                if (!string.IsNullOrEmpty(messageText.Text))
                {
                    EnsureShown();
                    FadeTo(1.0, 140);
                }
            }
            else if (!currentlyPersistent && !streaming && Opacity > 0.1)
            {
                RestartFadeTimer();
            }
            Reposition();
        }

        private void ApplyVisualStyle()
        {
            byte alpha = (byte)Math.Round(settings.Opacity * 255.0);
            pill.Background = new SolidColorBrush(Color.FromArgb(alpha, 20, 26, 24));
            messageText.FontSize = settings.FontSize;
            messageText.LineHeight = settings.FontSize * 1.32;
            pinIcon.Visibility = settings.Pinned ? Visibility.Visible : Visibility.Collapsed;
            fadeTimer.Interval = TimeSpan.FromSeconds(settings.AutoFadeSeconds);
        }

        internal void AttachTargetWindow(IntPtr hwnd)
        {
            if (hwnd != IntPtr.Zero) targetHwnd = hwnd;
            Reposition();
        }

        internal void Reposition()
        {
            var handle = new WindowInteropHelper(this).Handle;
            if (handle == IntPtr.Zero) return;
            IntPtr anchor = targetHwnd != IntPtr.Zero ? targetHwnd : handle;
            int[] work, full;
            uint dpi;
            if (!MonitorPlacement.TryGetWindowMonitor(anchor, out work, out full, out dpi))
            {
                var area = System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position).WorkingArea;
                work = new int[] { area.Left, area.Top, area.Right, area.Bottom };
                dpi = 96;
            }
            double w = ActualWidth > 1 ? ActualWidth : (pill.DesiredSize.Width > 1 ? pill.DesiredSize.Width : 360);
            double h = ActualHeight > 1 ? ActualHeight : (pill.DesiredSize.Height > 1 ? pill.DesiredSize.Height : 64);
            bool atBottom = string.Equals(settings.Position, "bottom", StringComparison.OrdinalIgnoreCase);
            var rect = MonitorPlacement.ComputeSubtitleRect(work[0], work[1], work[2], work[3], dpi, w, h, atBottom);
            MonitorPlacement.SetWindowPos(handle, IntPtr.Zero, rect.X, rect.Y, 0, 0,
                MonitorPlacement.SWP_NOSIZE | MonitorPlacement.SWP_NOZORDER | MonitorPlacement.SWP_NOACTIVATE);
        }

        private void EnsureShown()
        {
            if (!IsVisible) Show();
            var handle = new WindowInteropHelper(this).Handle;
            if (handle != IntPtr.Zero)
            {
                MonitorPlacement.ApplyClickThroughNoActivate(handle);
                if (!MonitorPlacement.IsCaptureExcluded(handle))
                    MonitorPlacement.SetWindowDisplayAffinity(handle, MonitorPlacement.WDA_EXCLUDEFROMCAPTURE);
            }
            Reposition();
        }

        private void SetBadge(string badge)
        {
            currentStepBadge = badge ?? "";
            if (string.IsNullOrWhiteSpace(currentStepBadge))
            {
                badgeBorder.Visibility = Visibility.Collapsed;
                badgeText.Text = "";
            }
            else
            {
                badgeText.Text = SubtitleSanitizer.Sanitize(currentStepBadge, 24);
                badgeBorder.Visibility = Visibility.Visible;
            }
        }

        private void CrossFadeMessage(string text)
        {
            if (messageText.Text == text && Opacity > 0.9) return;
            var fadeOut = new DoubleAnimation(1.0, 0.25, TimeSpan.FromMilliseconds(90));
            fadeOut.Completed += delegate
            {
                messageText.Text = text;
                Reposition();
                var fadeIn = new DoubleAnimation(0.25, 1.0, TimeSpan.FromMilliseconds(160));
                messageText.BeginAnimation(UIElement.OpacityProperty, fadeIn);
            };
            if (!IsVisible || Opacity < 0.05 || string.IsNullOrEmpty(messageText.Text))
            {
                messageText.Text = text;
                messageText.Opacity = 1.0;
                Reposition();
            }
            else
            {
                messageText.BeginAnimation(UIElement.OpacityProperty, fadeOut);
            }
        }

        private void FadeTo(double targetOpacity, int durationMs)
        {
            var anim = new DoubleAnimation(Opacity, targetOpacity, TimeSpan.FromMilliseconds(durationMs));
            if (targetOpacity <= 0.01)
            {
                anim.Completed += delegate
                {
                    if (Opacity <= 0.02 && !streaming && !settings.Pinned && !currentlyPersistent)
                        Hide();
                };
            }
            BeginAnimation(UIElement.OpacityProperty, anim);
        }

        private void RestartFadeTimer()
        {
            fadeTimer.Stop();
            if (!settings.Pinned && !currentlyPersistent && !streaming)
            {
                fadeTimer.Interval = TimeSpan.FromSeconds(settings.AutoFadeSeconds);
                fadeTimer.Start();
            }
        }

        internal void ShowMessage(string text, string stepBadge = null, bool persistent = false)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { ShowMessage(text, stepBadge, persistent); }));
                return;
            }
            streaming = false;
            streamThrottle.Stop();
            streamDirty = false;
            currentlyPersistent = persistent;
            string detail;
            string display = SubtitleSanitizer.SplitConclusionAndDetail(text, out detail, 72);
            if (detail != null && DetailAvailable != null) DetailAvailable(detail);
            if (!settings.Enabled || string.IsNullOrWhiteSpace(display)) return;
            if (stepBadge != null) SetBadge(stepBadge);
            EnsureShown();
            CrossFadeMessage(display);
            FadeTo(1.0, 160);
            RestartFadeTimer();
        }

        internal void ShowPreview(string text)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { ShowPreview(text); }));
                return;
            }
            if (!settings.Enabled)
            {
                Opacity = 0.0;
                if (IsVisible) Hide();
                return;
            }
            ShowMessage(string.IsNullOrWhiteSpace(text) ? I18n.T("sidekick.subtitle_preview_text") : text, "", false);
        }

        internal void BeginStream(string stepBadge = null)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { BeginStream(stepBadge); }));
                return;
            }
            streaming = true;
            currentlyPersistent = true;
            pendingStreamText = "";
            streamDirty = false;
            fadeTimer.Stop();
            if (stepBadge != null) SetBadge(stepBadge);
            if (!settings.Enabled) return;
            if (!settings.StreamingEnabled) return;
            EnsureShown();
            messageText.Opacity = 1.0;
            FadeTo(1.0, 120);
            streamThrottle.Start();
        }

        internal void UpdateStream(string accumulatedText)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { UpdateStream(accumulatedText); }));
                return;
            }
            pendingStreamText = accumulatedText ?? "";
            if (!settings.StreamingEnabled) return;
            streamDirty = true;
        }

        private void RenderStreamFrame()
        {
            if (!settings.Enabled) return;
            string detail;
            string display = SubtitleSanitizer.SplitConclusionAndDetail(pendingStreamText, out detail, 72);
            if (string.IsNullOrEmpty(display)) return;
            EnsureShown();
            messageText.Opacity = 1.0;
            messageText.Text = display;
            Reposition();
        }

        internal void FinishStream(string finalFullText)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { FinishStream(finalFullText); }));
                return;
            }
            streaming = false;
            streamThrottle.Stop();
            streamDirty = false;
            currentlyPersistent = false;
            string detail;
            string display = SubtitleSanitizer.SplitConclusionAndDetail(finalFullText, out detail, 72);
            if (detail != null && DetailAvailable != null) DetailAvailable(detail);
            if (!settings.Enabled || string.IsNullOrWhiteSpace(display)) return;
            EnsureShown();
            messageText.Opacity = 1.0;
            messageText.Text = display;
            Reposition();
            FadeTo(1.0, 120);
            RestartFadeTimer();
        }

        internal void ShowStopped()
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { ShowStopped(); }));
                return;
            }
            streaming = false;
            streamThrottle.Stop();
            streamDirty = false;
            currentlyPersistent = false;
            SetBadge("");
            if (!settings.Enabled) return;
            EnsureShown();
            messageText.Opacity = 1.0;
            messageText.Text = I18n.T("bar.stopped");
            Reposition();
            FadeTo(1.0, 80);
            RestartFadeTimer();
        }
    }
}
