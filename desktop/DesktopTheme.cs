using System;
using System.Collections.Generic;
using System.IO;
using System.Security;
using System.Text;
using System.Windows;
using System.Windows.Data;
using System.Windows.Interop;
using System.Windows.Media;
using Microsoft.Win32;

namespace OpenComputerUseDesktop
{
    // A theme supplies values only. Views own templates, labels, state and animation.
    // Only the two built-in providers are registered in this version.
    internal interface IDesktopTheme
    {
        string Id { get; }
        IDictionary<string, Color> Colors { get; }
        IDictionary<string, CornerRadius> Radii { get; }
        IDictionary<string, Thickness> Spacing { get; }
    }

    internal sealed class BuiltInTheme : IDesktopTheme
    {
        private readonly bool dark;
        public string Id { get { return dark ? "dark" : "light"; } }
        public IDictionary<string, Color> Colors { get; private set; }
        public IDictionary<string, CornerRadius> Radii { get; private set; }
        public IDictionary<string, Thickness> Spacing { get; private set; }

        internal BuiltInTheme(bool dark)
        {
            this.dark = dark;
            Colors = new Dictionary<string, Color>(StringComparer.Ordinal);
            Radii = new Dictionary<string, CornerRadius> {
                { "CardRadius", new CornerRadius(20) },
                { "ControlRadius", new CornerRadius(12) },
                { "LogoRadius", new CornerRadius(10) },
                { "StatusCardRadius", new CornerRadius(14) },
                { "PillRadius", new CornerRadius(999) },
                { "InsetRadius", new CornerRadius(12) },
                { "BadgeRadius", new CornerRadius(16) }
            };
            Spacing = new Dictionary<string, Thickness> {
                { "CardPadding", new Thickness(24, 22, 24, 22) },
                { "CompactCardPadding", new Thickness(20, 16, 20, 16) },
                { "HeroPadding", new Thickness(28, 26, 28, 26) },
                { "InsetPadding", new Thickness(14, 10, 14, 10) },
                { "CardGap", new Thickness(0, 16, 0, 0) },
                { "ControlPadding", new Thickness(14, 6, 14, 6) }
            };

            // Named aliases let procedural forms, popups and the main XAML share a palette.
            Define("#F7F7F5", "#151516", SystemColors.WindowColor, "Canvas", "NavStripBg", "StatusStripBg");
            Define("#FFFFFF", "#212123", SystemColors.WindowColor,
                "Paper", "Surface", "HeroSurface", "SecondaryBg", "DangerBg",
                "UpdateSoftBg", "SegBg", "DsSurface", "DsField", "DsBtnBg", "DsDangerBg");
            Define("#F7F7F5", "#19191B", SystemColors.WindowColor,
                "Inset", "InsetBg", "RowBgToken", "HeroBadgeBg", "HeroModeBg", "WarnSoft");
            Define("#F0F0ED", "#303034", SystemColors.ControlColor,
                "Hover", "AccentSoft", "DsHover", "DsBtnHover", "DsDangerHover");
            Define("#E4E4DF", "#424246", SystemColors.ControlDarkColor,
                "Pressed", "DsPressed", "DsBtnPressed", "DsDangerPressed");
            Define("#E9E9E3", "#363638", SystemColors.WindowTextColor,
                "Line", "LineToken", "DsLine", "HeroBorderToken", "HeroBadgeLine", "HeroModeLine", "WarnLine", "SegLine");
            Define("#CECEC7", "#525257", SystemColors.WindowTextColor,
                "LineStrong", "LineStrongToken", "DsLineStrong", "DsBtnLine", "DsDangerLine", "DangerBorder");
            Define("#1A1A18", "#F5F5F2", SystemColors.WindowTextColor,
                "Ink", "TextInkToken", "DsInk", "HeroTitleInk", "CodeInk", "HeroModeFgSafe", "HeroModeFgWarn",
                "WarnInk", "DangerFg", "DsDangerFg", "DsError", "StatusError", "DeepTeal");
            Define("#8A8A84", "#B6B6B2", SystemColors.WindowTextColor,
                "Muted", "DsMuted", "HeroDescInk", "IconInk");
            Define("#8A8A84", "#A7A7A1", SystemColors.WindowTextColor, "Faint");
            Define("#1A1A18", "#F5F5F2", SystemColors.HighlightColor,
                "Accent", "PrimaryBg", "DsPrimaryBg", "DsPrimaryLine", "DsAccent", "TabActiveBg",
                "SegActiveBg", "SegActiveLine", "HeroCtaIdleBg", "HeroCtaFullIdleBg", "HeroCtaStopBg",
                "HeroCtaLine", "FocusRingBrush", "FocusRingToken", "DsFocus");
            Define("#FFFFFF", "#1A1A18", SystemColors.HighlightTextColor,
                "AccentInk", "DsPrimaryFg", "TabActiveFg", "HeroCtaIdleInk", "HeroCtaStopInk");
            Define("#363633", "#DBDBD6", SystemColors.HighlightColor, "TabActiveHoverBg", "DsPrimaryHover");
            Define("#050504", "#C8C8C2", SystemColors.HighlightColor, "TabActivePressedBg", "DsPrimaryPressed");
            Define("#22A06B", "#51CB90", SystemColors.HighlightColor, "StatusOk");
            Define("#EEFAF3", "#1D3429", SystemColors.WindowColor, "VerifiedSurface");
            Define("#C9A227", "#E6C151", SystemColors.HighlightColor, "StatusGold");
            Define("#F0F0EC", "#19191B", SystemColors.ControlColor, "ModeTrack");
            Define("#FFFFFF", "#414144", SystemColors.HighlightColor, "ThumbBg", "ThumbLine");
            Define("#1A1A18", "#F5F5F2", SystemColors.HighlightTextColor, "ThumbInkActive", "ThumbInkWarn");
            Define("#FAFAF8", "#19191B", SystemColors.WindowColor, "AddressSurface");
            Define("#E8A13A", "#FFB460", SystemColors.WindowTextColor, "StatusWarn", "StatusProgress");
            Define("#10000000", "#16FFFFFF", System.Windows.Media.Colors.Transparent, "BtnHoverTint");
            Define("#20000000", "#28FFFFFF", System.Windows.Media.Colors.Transparent, "BtnPressedTint");
            foreach (var state in new[] { "Ok", "Warn", "Progress", "Neutral", "Error" })
            {
                var signal = state == "Ok" ? "StatusOk" : state == "Neutral" ? "Faint" : "StatusWarn";
                Colors["SemanticDot_" + state] = Colors[signal];
                Colors["SemanticDotHero_" + state] = Colors[signal];
                Colors["SemanticFg_" + state] = Colors[state == "Neutral" ? "Muted" : "Ink"];
                Colors["HeroFg_" + state] = Colors["Ink"];
                Colors["SemanticBg_" + state] = Colors["Inset"];
                Colors["SemanticBorder_" + state] = Colors["Line"];
            }
        }

        private void Define(string light, string night, Color contrast, params string[] names)
        {
            var value = SystemParameters.HighContrast
                ? contrast : (Color)ColorConverter.ConvertFromString(dark ? night : light);
            foreach (var name in names) Colors.Add(name, value);
        }
    }

    // WPF normalizes large X/Y radii independently. Clamp to half the measured
    // height to keep straight edges on wide pills at any text size and DPI.
    public sealed class PillCornersConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, System.Globalization.CultureInfo culture)
        {
            double height = value is double ? (double)value : 0;
            var limit = DesktopTheme.Radius("PillRadius").TopLeft;
            return new CornerRadius(height > 0 ? Math.Min(limit, height / 2) : 0);
        }

        public object ConvertBack(object value, Type targetType, object parameter, System.Globalization.CultureInfo culture)
        {
            throw new NotSupportedException();
        }
    }

    internal static class DesktopTheme
    {
        private static readonly ResourceDictionary tokens = new ResourceDictionary();
        private static readonly Dictionary<string, SolidColorBrush> sources = new Dictionary<string, SolidColorBrush>();
        internal static event Action Changed;
        internal static string Preference { get; private set; }
        internal static string Effective { get; private set; }
        internal static string SkinId { get; private set; }
        internal static ISkinDefinition ActiveSkin { get; private set; }
        private static bool highContrast;

        static DesktopTheme()
        {
            Preference = "light";
            SkinId = SkinRegistry.DefaultSkinId;
            ActiveSkin = SkinRegistry.DefaultSkin;
            Apply(new SkinnedDesktopTheme(false, ActiveSkin));
        }

        internal static void Start(Application app)
        {
            Select(ReadPreference(), ReadSkinPreference());
            if (!app.Resources.MergedDictionaries.Contains(tokens))
                app.Resources.MergedDictionaries.Add(tokens);
        }

        internal static void Attach(Window window)
        {
            var app = Application.Current;
            if ((app == null || !app.Resources.MergedDictionaries.Contains(tokens)) &&
                !window.Resources.MergedDictionaries.Contains(tokens))
                window.Resources.MergedDictionaries.Add(tokens);
            window.SetResourceReference(Window.BackgroundProperty, "Canvas");
            window.SetResourceReference(Window.ForegroundProperty, "Ink");
            if (window.FindName("ThemeSelector") != null)
            {
                window.SourceInitialized += delegate
                {
                    var source = HwndSource.FromHwnd(new WindowInteropHelper(window).Handle);
                    if (source != null) source.AddHook(OnWindowMessage);
                };
            }
        }

        private static IntPtr OnWindowMessage(IntPtr hwnd, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            const int WM_SETTINGCHANGE = 0x001A, WM_THEMECHANGED = 0x031A;
            if (message == WM_SETTINGCHANGE || message == WM_THEMECHANGED)
                Select(Preference);
            return IntPtr.Zero;
        }

        internal static SolidColorBrush Brush(string key) { return (SolidColorBrush)tokens[key]; }
        internal static bool TryBrush(string key, out SolidColorBrush brush)
        {
            brush = tokens.Contains(key) ? tokens[key] as SolidColorBrush : null;
            return brush != null;
        }
        internal static SolidColorBrush GetBrushOrFallback(string key, string fallbackHex)
        {
            SolidColorBrush brush;
            if (TryBrush(key, out brush)) return brush;
            var fallback = new SolidColorBrush((Color)ColorConverter.ConvertFromString(fallbackHex));
            fallback.Freeze();
            return fallback;
        }
        internal static Color ColorOf(string key) { return Brush(key).Color; }
        internal static CornerRadius Radius(string key) { return (CornerRadius)tokens[key]; }
        internal static Thickness Space(string key) { return (Thickness)tokens[key]; }

        // Keep brush identity stable. Procedural controls retain references to the same
        // brushes as DynamicResource templates, including when an open dialog is visible.
        private static void Apply(IDesktopTheme theme)
        {
            foreach (var entry in theme.Colors)
            {
                SolidColorBrush source;
                if (sources.TryGetValue(entry.Key, out source))
                    source.Color = entry.Value;
                else
                {
                    source = new SolidColorBrush(entry.Value);
                    sources.Add(entry.Key, source);
                    var live = new SolidColorBrush(entry.Value);
                    BindingOperations.SetBinding(live, SolidColorBrush.ColorProperty,
                        new Binding("Color") { Source = source, Mode = BindingMode.OneWay });
                    tokens.Add(entry.Key, live);
                }
            }
            foreach (var entry in theme.Radii) tokens[entry.Key] = entry.Value;
            foreach (var entry in theme.Spacing) tokens[entry.Key] = entry.Value;
            Effective = theme.Id;
            highContrast = SystemParameters.HighContrast;
            var refresh = Changed;
            if (refresh != null) refresh();
        }

        internal static void Select(string preference)
        {
            Select(preference, SkinId);
        }

        internal static void SelectSkin(string skinId)
        {
            Select(Preference, skinId);
        }

        internal static void Select(string preference, string skinId)
        {
            Preference = preference == "dark" || preference == "system" ? preference : "light";
            ISkinDefinition resolved = SkinRegistry.Resolve(skinId);
            bool dark = Preference == "dark" || (Preference == "system" && SystemIsDark());
            string targetEffective = dark ? "dark" : "light";
            if (Effective != targetEffective || SkinId != resolved.Id || highContrast != SystemParameters.HighContrast)
            {
                SkinId = resolved.Id;
                ActiveSkin = resolved;
                Apply(new SkinnedDesktopTheme(dark, resolved));
            }
        }

        internal static void ReapplyIfUsing(string removedSkinId)
        {
            if (string.Equals(SkinId, removedSkinId, StringComparison.Ordinal))
                Select(Preference, SkinRegistry.DefaultSkinId);
        }

        private static bool SystemIsDark()
        {
            try
            {
                var value = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                                              "AppsUseLightTheme", 1);
                return value is int && (int)value == 0;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (SecurityException) { return false; }
        }

        private static string SkinPreferencePath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "ui-skin.txt");
        }

        internal static string ReadSkinPreference()
        {
            try
            {
                var info = new FileInfo(SkinPreferencePath());
                if (info.Exists && info.Length <= 64)
                {
                    string raw = File.ReadAllText(info.FullName, new UTF8Encoding(false)).Trim();
                    if (SkinRegistry.IsValidSkinId(raw)) return raw;
                }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (SecurityException) { }
            return SkinRegistry.DefaultSkinId;
        }

        internal static bool SaveSkinPreference(string value)
        {
            if (!SkinRegistry.IsSafeSkinSlug(value) || !SkinRegistry.IsValidSkinId(value)) return false;
            try
            {
                string target = SkinPreferencePath();
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                string temporary = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllText(temporary, value, new UTF8Encoding(false));
                    if (File.Exists(target)) File.Replace(temporary, target, null);
                    else File.Move(temporary, target);
                }
                finally
                {
                    if (File.Exists(temporary)) File.Delete(temporary);
                }
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (SecurityException) { return false; }
        }

        private static string PreferencePath()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "ui-theme.txt");
        }

        private static string ReadPreference()
        {
            try
            {
                var info = new FileInfo(PreferencePath());
                if (info.Exists && info.Length <= 32) return File.ReadAllText(info.FullName).Trim();
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (SecurityException) { }
            return "light";
        }

        internal static bool SavePreference(string value)
        {
            if (value != "light" && value != "dark" && value != "system") return false;
            try
            {
                string target = PreferencePath();
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                string temporary = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllText(temporary, value, new UTF8Encoding(false));
                    if (File.Exists(target)) File.Replace(temporary, target, null);
                    else File.Move(temporary, target);
                }
                finally
                {
                    if (File.Exists(temporary)) File.Delete(temporary);
                }
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (SecurityException) { return false; }
        }
    }
}
