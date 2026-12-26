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
        internal const uint MONITOR_DEFAULTTOPRIMARY = 1;

        internal static uint GetPrimaryMonitorDpi()
        {
            IntPtr hmon = MonitorFromPoint(new POINT { X = 0, Y = 0 }, MONITOR_DEFAULTTOPRIMARY);
            if (hmon == IntPtr.Zero) return 96;
            try
            {
                uint dx, dy;
                if (GetDpiForMonitor(hmon, 0, out dx, out dy) == 0 && dx >= 72 && dx <= 480)
                    return dx;
            }
            catch { }
            return 96;
        }

        internal static bool TryGetHostMonitorWorkArea(Window owner, out int[] work, out int[] full, out uint dpi)
        {
            work = null;
            full = null;
            dpi = 96;
            IntPtr hwnd = IntPtr.Zero;
            try
            {
                if (owner != null) hwnd = new System.Windows.Interop.WindowInteropHelper(owner).Handle;
            }
            catch { }
            IntPtr hmon = IntPtr.Zero;
            if (hwnd != IntPtr.Zero) hmon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            if (hmon == IntPtr.Zero)
            {
                try
                {
                    var cur = System.Windows.Forms.Cursor.Position;
                    hmon = MonitorFromPoint(new POINT { X = cur.X, Y = cur.Y }, MONITOR_DEFAULTTONEAREST);
                }
                catch { }
            }
            if (hmon == IntPtr.Zero)
                hmon = MonitorFromPoint(new POINT { X = 0, Y = 0 }, MONITOR_DEFAULTTOPRIMARY);
            return hmon != IntPtr.Zero && TryGetMonitor(hmon, out work, out full, out dpi, false);
        }

        // Pure geometry helper: origin uses primaryScale (WPF virtual screen coordinates)
        // while dimensions use the target monitor's own DPI scale so mixed-DPI monitors never shift origin.
        internal static Rect ComputeHostWorkAreaRect(int[] work, uint monitorDpi, uint primaryDpi)
        {
            if (work == null || work.Length != 4)
                return new Rect(0, 0, 1024, 720);
            double monScale = Math.Max(72u, monitorDpi) / 96.0;
            double priScale = Math.Max(72u, primaryDpi) / 96.0;
            return new Rect(
                work[0] / priScale,
                work[1] / priScale,
                Math.Max(320.0, (work[2] - work[0]) / monScale),
                Math.Max(240.0, (work[3] - work[1]) / monScale));
        }

        internal static PhysicalRect ComputePhysicalRectInWorkArea(
            int workLeft, int workTop, int workRight, int workBottom,
            uint dpi, double logicalWidth, double logicalHeight,
            int? preferredPhysicalX, int? preferredPhysicalY,
            bool anchorBottomRight, int marginDips)
        {
            if (dpi < 72) dpi = 96;
            double scale = dpi / 96.0;
            int areaW = Math.Max(1, workRight - workLeft);
            int areaH = Math.Max(1, workBottom - workTop);
            int margin = Math.Max(0, (int)Math.Round(marginDips * scale));
            int maxW = Math.Max(1, areaW - margin * 2);
            int maxH = Math.Max(1, areaH - margin * 2);
            int w = Math.Max(1, Math.Min(maxW > 0 ? maxW : areaW, (int)Math.Ceiling(Math.Max(1.0, logicalWidth) * scale)));
            int h = Math.Max(1, Math.Min(maxH > 0 ? maxH : areaH, (int)Math.Ceiling(Math.Max(1.0, logicalHeight) * scale)));

            int minX = workLeft + Math.Min(margin, Math.Max(0, areaW - w));
            int maxX = workRight - w - Math.Min(margin, Math.Max(0, areaW - w));
            if (maxX < minX) maxX = minX;
            int minY = workTop + Math.Min(margin, Math.Max(0, areaH - h));
            int maxY = workBottom - h - Math.Min(margin, Math.Max(0, areaH - h));
            if (maxY < minY) maxY = minY;

            int x;
            int y;
            if (anchorBottomRight)
            {
                x = maxX;
                y = maxY;
            }
            else if (preferredPhysicalX.HasValue && preferredPhysicalY.HasValue)
            {
                x = preferredPhysicalX.Value;
                y = preferredPhysicalY.Value;
            }
            else
            {
                x = workLeft + Math.Max(0, (areaW - w) / 2);
                y = workTop + Math.Max(0, (areaH - h) / 2);
            }
            x = Math.Max(minX, Math.Min(maxX, x));
            y = Math.Max(minY, Math.Min(maxY, y));
            return new PhysicalRect { X = x, Y = y, Width = w, Height = h };
        }

        internal static bool PlaceWindowInOwnerWorkArea(
            Window window, Window owner,
            double logicalWidth, double logicalHeight,
            bool anchorBottomRight, int marginDips,
            bool keepSize = false)
        {
            if (window == null) return false;
            int[] work, full;
            uint dpi;
            if (!TryGetHostMonitorWorkArea(owner ?? window, out work, out full, out dpi))
                return false;
            IntPtr hwnd = new System.Windows.Interop.WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return false;
            int? prefX = null, prefY = null;
            double targetW = logicalWidth;
            double targetH = logicalHeight;
            RECT cur;
            if (GetWindowRect(hwnd, out cur))
            {
                double scale = Math.Max(72u, dpi) / 96.0;
                if (keepSize || targetW <= 0) targetW = Math.Max(1.0, (cur.Right - cur.Left) / scale);
                if (keepSize || targetH <= 0) targetH = Math.Max(1.0, (cur.Bottom - cur.Top) / scale);
                prefX = cur.Left;
                prefY = cur.Top;
            }
            PhysicalRect rect = ComputePhysicalRectInWorkArea(
                work[0], work[1], work[2], work[3], dpi,
                targetW, targetH, prefX, prefY, anchorBottomRight, marginDips);
            uint flags = SWP_NOACTIVATE | SWP_NOZORDER;
            return SetWindowPos(hwnd, IntPtr.Zero, rect.X, rect.Y, rect.Width, rect.Height, flags);
        }

        internal static Rect HostWorkArea(Window owner)
        {
            int[] work, full;
            uint dpi;
            if (TryGetHostMonitorWorkArea(owner, out work, out full, out dpi))
                return ComputeHostWorkAreaRect(work, dpi, GetPrimaryMonitorDpi());
            return SystemParameters.WorkArea;
        }
    }
}
