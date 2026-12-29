using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    // Extensible skin contract for built-in palettes and future custom skin plugins.
    // Skins supply color, radius and spacing tokens only; views own layout and state.
    internal interface ISkinDefinition
    {
        string Id { get; }
        string DisplayNameKey { get; }
        string FallbackDisplayName { get; }
        string PreviewPrimaryHex { get; }
        string PreviewSecondaryHex { get; }
        string PreviewSoftHex { get; }
        string PreviewCanvasHex { get; }
        bool IsBuiltIn { get; }
        string Author { get; }
        string Version { get; }
        IDictionary<string, Color> GetPalette(bool dark);
        IDictionary<string, CornerRadius> GetRadii();
        IDictionary<string, Thickness> GetSpacing();
    }

    // Plugin extension point reserved for loading external skin definitions.
    internal interface ISkinProvider
    {
        string ProviderId { get; }
        IEnumerable<ISkinDefinition> LoadSkins();
    }

    internal sealed class SkinImportResult
    {
        internal bool Ok { get; private set; }
        internal bool Supported { get; private set; }
        internal string ErrorCode { get; private set; }
        internal string SkinId { get; private set; }

        private SkinImportResult(bool ok, bool supported, string errorCode, string skinId)
        {
            Ok = ok;
            Supported = supported;
            ErrorCode = errorCode ?? "";
            SkinId = skinId ?? "";
        }

        internal static SkinImportResult NotSupported(string errorCode)
        {
            return new SkinImportResult(false, false, errorCode, "");
        }

        internal static SkinImportResult Success(string skinId)
        {
            return new SkinImportResult(true, true, "", skinId);
        }

        internal static SkinImportResult Failure(string errorCode)
        {
            return new SkinImportResult(false, true, errorCode, "");
        }
    }

    internal sealed class SkinPaletteSpec
    {
        internal string Canvas;
        internal string Paper;
        internal string Inset;
        internal string Hover;
        internal string Pressed;
        internal string Line;
        internal string LineStrong;
        internal string Ink;
        internal string Muted;
        internal string Faint;
        internal string Primary;
        internal string PrimaryHover;
        internal string PrimaryPressed;
        internal string PrimaryInk;
        internal string AccentSoft;
        internal string AccentSoftBorder;
        internal string AccentSoftInk;
        internal string NavRailBg;
        internal string NavItemActiveBg;
        internal string NavItemActiveBorder;
        internal string NavIndicator;
        internal string ToggleTrackOff;
        internal string ToggleTrackOn;
        internal string ToggleThumb;
        internal string BottomBarBg;
        internal string ModeTrack;
        internal string AddressSurface;
        internal string ThumbBg;
        internal string ThumbLine;
        internal string BtnHoverTint;
        internal string BtnPressedTint;
        internal string StatusOk;
        internal string StatusOkBg;
        internal string StatusOkBorder;
        internal string StatusOkInk;
        internal string StatusWarn;
        internal string StatusWarnBg;
        internal string StatusWarnBorder;
        internal string StatusWarnInk;
        internal string StatusDanger;
        internal string StatusDangerBg;
        internal string StatusDangerBorder;
        internal string StatusDangerInk;
        internal string StatusInfo;
        internal string StatusInfoBg;
        internal string StatusInfoBorder;
        internal string StatusInfoInk;
        internal string StatusGold;
    }

    internal sealed class BuiltInSkinDefinition : ISkinDefinition
    {
        private readonly SkinPaletteSpec lightSpec;
        private readonly SkinPaletteSpec darkSpec;

        public string Id { get; private set; }
        public string DisplayNameKey { get; private set; }
        public string FallbackDisplayName { get; private set; }
        public string PreviewPrimaryHex { get; private set; }
        public string PreviewSecondaryHex { get; private set; }
        public string PreviewSoftHex { get; private set; }
        public string PreviewCanvasHex { get; private set; }
        public bool IsBuiltIn { get { return true; } }
        public string Author { get { return "open-computeruse"; } }
        public string Version { get { return "1.0.0"; } }

        internal BuiltInSkinDefinition(
            string id,
            string displayNameKey,
            string fallbackDisplayName,
            string previewPrimaryHex,
            string previewSecondaryHex,
            string previewSoftHex,
            string previewCanvasHex,
            SkinPaletteSpec lightSpec,
            SkinPaletteSpec darkSpec)
        {
            Id = id;
            DisplayNameKey = displayNameKey;
            FallbackDisplayName = fallbackDisplayName;
            PreviewPrimaryHex = previewPrimaryHex;
            PreviewSecondaryHex = previewSecondaryHex;
            PreviewSoftHex = previewSoftHex;
            PreviewCanvasHex = previewCanvasHex;
            this.lightSpec = lightSpec;
            this.darkSpec = darkSpec;
        }

        public IDictionary<string, Color> GetPalette(bool dark)
        {
            return BuildPaletteDictionary(dark ? darkSpec : lightSpec);
        }

        public IDictionary<string, CornerRadius> GetRadii()
        {
            return null;
        }

        public IDictionary<string, Thickness> GetSpacing()
        {
            return null;
        }

        private static Color ParseHex(string hex)
        {
            return (Color)ColorConverter.ConvertFromString(hex);
        }

        private static void Assign(IDictionary<string, Color> map, string hex, params string[] keys)
        {
            Color color = ParseHex(hex);
            for (int i = 0; i < keys.Length; i++)
                map[keys[i]] = color;
        }

        internal static IDictionary<string, Color> BuildPaletteDictionary(SkinPaletteSpec s)
        {
            var map = new Dictionary<string, Color>(StringComparer.Ordinal);

            Assign(map, s.Canvas, "Canvas", "NavStripBg", "StatusStripBg");
            Assign(map, s.Paper,
                "Paper", "Surface", "CardBg", "HeroSurface", "SecondaryBg",
                "UpdateSoftBg", "SegBg", "DsSurface", "DsField", "DsBtnBg");
            Assign(map, s.Inset,
                "Inset", "InsetBg", "RowBgToken", "HeroBadgeBg", "HeroModeBg", "BubbleOtherBg");
            Assign(map, s.Hover,
                "Hover", "DsHover", "DsBtnHover", "BubbleSystemBg");
            Assign(map, s.Pressed,
                "Pressed", "DsPressed", "DsBtnPressed");
            Assign(map, s.Line,
                "Line", "LineToken", "CardBorder", "DsLine", "HeroBorderToken",
                "HeroBadgeLine", "HeroModeLine", "SegLine");
            Assign(map, s.LineStrong,
                "LineStrong", "LineStrongToken", "DsLineStrong", "DsBtnLine");
            Assign(map, s.Ink,
                "Ink", "TextInkToken", "DsInk", "HeroTitleInk", "CodeInk",
                "DeepTeal", "BubbleOtherFg", "ThumbInkActive");
            Assign(map, s.Muted,
                "Muted", "DsMuted", "HeroDescInk", "IconInk", "BubbleSystemFg");
            Assign(map, s.Faint, "Faint");

            Assign(map, s.Primary,
                "Accent", "PrimaryBg", "DsPrimaryBg", "DsPrimaryLine", "DsAccent",
                "TabActiveBg", "SegActiveBg", "SegActiveLine", "HeroCtaIdleBg",
                "HeroCtaFullIdleBg", "HeroCtaStopBg", "HeroCtaLine",
                "FocusRingBrush", "FocusRingToken", "DsFocus", "BubbleOwnBg");
            Assign(map, s.PrimaryInk,
                "AccentInk", "DsPrimaryFg", "TabActiveFg", "HeroCtaIdleInk",
                "HeroCtaStopInk", "BubbleOwnFg");
            Assign(map, s.PrimaryHover, "TabActiveHoverBg", "DsPrimaryHover");
            Assign(map, s.PrimaryPressed, "TabActivePressedBg", "DsPrimaryPressed");

            Assign(map, s.AccentSoft, "AccentSoft");
            Assign(map, s.AccentSoftBorder, "AccentSoftBorder");
            Assign(map, s.AccentSoftInk, "AccentSoftInk");

            Assign(map, s.NavRailBg, "NavRailBg");
            Assign(map, s.NavItemActiveBg, "NavItemActiveBg");
            Assign(map, s.NavItemActiveBorder, "NavItemActiveBorder");
            Assign(map, s.NavIndicator, "NavIndicator");
            Assign(map, s.ToggleTrackOff, "ToggleTrackOff");
            Assign(map, s.ToggleTrackOn, "ToggleTrackOn");
            Assign(map, s.ToggleThumb, "ToggleThumb");
            Assign(map, s.BottomBarBg, "BottomBarBg");

            Assign(map, s.ModeTrack, "ModeTrack");
            Assign(map, s.AddressSurface, "AddressSurface");
            Assign(map, s.ThumbBg, "ThumbBg", "ThumbLine");
            Assign(map, s.BtnHoverTint, "BtnHoverTint");
            Assign(map, s.BtnPressedTint, "BtnPressedTint");

            Assign(map, s.StatusOk, "StatusOk");
            Assign(map, s.StatusOkBg, "StatusOkBg", "VerifiedSurface", "QuotaOkBg");
            Assign(map, s.StatusOkBorder, "StatusOkBorder");
            Assign(map, s.StatusOkInk, "StatusOkInk", "HeroModeFgSafe", "QuotaOkFg");

            Assign(map, s.StatusWarn, "StatusWarn", "StatusProgress");
            Assign(map, s.StatusWarnBg, "StatusWarnBg", "WarnSoft", "QuotaWarnBg");
            Assign(map, s.StatusWarnBorder, "StatusWarnBorder", "WarnLine");
            Assign(map, s.StatusWarnInk, "StatusWarnInk", "WarnInk", "HeroModeFgWarn", "ThumbInkWarn", "QuotaWarnFg");

            Assign(map, s.StatusDanger, "StatusDanger", "StatusError", "DsError");
            Assign(map, s.StatusDangerBg, "StatusDangerBg", "DangerBg", "DsDangerBg", "QuotaDangerBg");
            Assign(map, s.StatusDangerBorder, "StatusDangerBorder", "DangerBorder", "DsDangerLine");
            Assign(map, s.StatusDangerInk, "StatusDangerInk", "DangerFg", "DsDangerFg", "QuotaDangerFg");
            Assign(map, s.Hover, "DsDangerHover");
            Assign(map, s.Pressed, "DsDangerPressed");

            Assign(map, s.StatusInfo, "StatusInfo");
            Assign(map, s.StatusInfoBg, "StatusInfoBg");
            Assign(map, s.StatusInfoBorder, "StatusInfoBorder");
            Assign(map, s.StatusInfoInk, "StatusInfoInk");

            Assign(map, s.StatusGold, "StatusGold");
            Assign(map, s.Inset, "QuotaMutedBg");
            Assign(map, s.Muted, "QuotaMutedFg");

            // Semantic maps used by status pills, route nodes and header badges.
            ApplySemanticState(map, "Ok", map["StatusOk"], map["StatusOkInk"], map["Ink"], map["StatusOkBg"], map["StatusOkBorder"]);
            ApplySemanticState(map, "Warn", map["StatusWarn"], map["StatusWarnInk"], map["Ink"], map["StatusWarnBg"], map["StatusWarnBorder"]);
            ApplySemanticState(map, "Progress", map["StatusInfo"], map["StatusInfoInk"], map["Ink"], map["StatusInfoBg"], map["StatusInfoBorder"]);
            ApplySemanticState(map, "Neutral", map["Faint"], map["Muted"], map["Ink"], map["Inset"], map["Line"]);
            ApplySemanticState(map, "Error", map["StatusDanger"], map["StatusDangerInk"], map["Ink"], map["StatusDangerBg"], map["StatusDangerBorder"]);

            return map;
        }

        private static void ApplySemanticState(
            IDictionary<string, Color> map,
            string state,
            Color dot,
            Color fg,
            Color heroFg,
            Color bg,
            Color border)
        {
            map["SemanticDot_" + state] = dot;
            map["SemanticDotHero_" + state] = dot;
            map["SemanticFg_" + state] = fg;
            map["HeroFg_" + state] = heroFg;
            map["SemanticBg_" + state] = bg;
            map["SemanticBorder_" + state] = border;
        }
    }

    internal sealed class SkinnedDesktopTheme : IDesktopTheme
    {
        public string Id { get; private set; }
        public string SkinId { get; private set; }
        public IDictionary<string, Color> Colors { get; private set; }
        public IDictionary<string, CornerRadius> Radii { get; private set; }
        public IDictionary<string, Thickness> Spacing { get; private set; }

        internal SkinnedDesktopTheme(bool dark, ISkinDefinition skin)
        {
            var baseTheme = new BuiltInTheme(dark);
            Id = baseTheme.Id;
            SkinId = skin != null ? skin.Id : SkinRegistry.DefaultSkinId;
            Colors = new Dictionary<string, Color>(baseTheme.Colors, StringComparer.Ordinal);
            Radii = new Dictionary<string, CornerRadius>(baseTheme.Radii, StringComparer.Ordinal);
            Spacing = new Dictionary<string, Thickness>(baseTheme.Spacing, StringComparer.Ordinal);

            // Ensure every extended token exists even under HighContrast mode.
            EnsureExtendedFallbacks();

            if (!SystemParameters.HighContrast && skin != null)
            {
                IDictionary<string, Color> palette = skin.GetPalette(dark);
                if (palette != null)
                {
                    foreach (var entry in palette)
                        Colors[entry.Key] = entry.Value;
                }
                IDictionary<string, CornerRadius> skinRadii = skin.GetRadii();
                if (skinRadii != null)
                {
                    foreach (var entry in skinRadii)
                        Radii[entry.Key] = entry.Value;
                }
                IDictionary<string, Thickness> skinSpacing = skin.GetSpacing();
                if (skinSpacing != null)
                {
                    foreach (var entry in skinSpacing)
                        Spacing[entry.Key] = entry.Value;
                }
            }
        }

        private void EnsureExtendedFallbacks()
        {
            CopyFallback("CardBg", "Paper");
            CopyFallback("CardBorder", "Line");
            CopyFallback("NavRailBg", "Canvas");
            CopyFallback("NavItemActiveBg", "Paper");
            CopyFallback("NavItemActiveBorder", "LineStrong");
            CopyFallback("NavIndicator", "Accent");
            CopyFallback("BottomBarBg", "Canvas");
            CopyFallback("AccentSoftBorder", "LineStrong");
            CopyFallback("AccentSoftInk", "Ink");
            CopyFallback("ToggleTrackOff", "LineStrong");
            CopyFallback("ToggleTrackOn", "Accent");
            CopyFallback("ToggleThumb", "AccentInk");
            CopyFallback("StatusOkBg", "Inset");
            CopyFallback("StatusOkBorder", "Line");
            CopyFallback("StatusOkInk", "Ink");
            CopyFallback("StatusWarnBg", "Inset");
            CopyFallback("StatusWarnBorder", "Line");
            CopyFallback("StatusWarnInk", "Ink");
            CopyFallback("StatusDanger", "StatusWarn");
            CopyFallback("StatusDangerBg", "Inset");
            CopyFallback("StatusDangerBorder", "Line");
            CopyFallback("StatusDangerInk", "Ink");
            CopyFallback("StatusInfo", "Accent");
            CopyFallback("StatusInfoBg", "Inset");
            CopyFallback("StatusInfoBorder", "Line");
            CopyFallback("StatusInfoInk", "Ink");
            CopyFallback("QuotaOkBg", "Inset");
            CopyFallback("QuotaOkFg", "Ink");
            CopyFallback("QuotaWarnBg", "Inset");
            CopyFallback("QuotaWarnFg", "Ink");
            CopyFallback("QuotaDangerBg", "Inset");
            CopyFallback("QuotaDangerFg", "Ink");
            CopyFallback("QuotaMutedBg", "Inset");
            CopyFallback("QuotaMutedFg", "Muted");
            CopyFallback("BubbleOwnBg", "Accent");
            CopyFallback("BubbleOwnFg", "AccentInk");
            CopyFallback("BubbleOtherBg", "Inset");
            CopyFallback("BubbleOtherFg", "Ink");
            CopyFallback("BubbleSystemBg", "Hover");
            CopyFallback("BubbleSystemFg", "Muted");
        }

        private void CopyFallback(string targetKey, string sourceKey)
        {
            if (!Colors.ContainsKey(targetKey) && Colors.ContainsKey(sourceKey))
                Colors[targetKey] = Colors[sourceKey];
        }
    }

    internal static class SkinRegistry
    {
        internal const string DefaultSkinId = "forest";

        private static readonly Regex SafeSlugRegex = new Regex("\\A[a-z0-9][a-z0-9_-]{0,47}\\z", RegexOptions.Compiled);
        private static readonly object RegistryLock = new object();
        private static readonly List<ISkinDefinition> BuiltInSkins = new List<ISkinDefinition>();
        private static readonly Dictionary<string, ISkinDefinition> BuiltInById = new Dictionary<string, ISkinDefinition>(StringComparer.Ordinal);
        private static readonly List<ISkinDefinition> PluginSkins = new List<ISkinDefinition>();
        private static readonly Dictionary<string, ISkinDefinition> PluginById = new Dictionary<string, ISkinDefinition>(StringComparer.Ordinal);

        static SkinRegistry()
        {
            RegisterBuiltIn(CreateForestSkin());
            RegisterBuiltIn(CreateSlateSkin());
            RegisterBuiltIn(CreateSeaSaltSkin());
            RegisterBuiltIn(CreateWarmSandSkin());
        }

        internal static ISkinDefinition DefaultSkin
        {
            get { return BuiltInById[DefaultSkinId]; }
        }

        private static void RegisterBuiltIn(ISkinDefinition skin)
        {
            BuiltInSkins.Add(skin);
            BuiltInById[skin.Id] = skin;
        }

        internal static bool IsSafeSkinSlug(string id)
        {
            if (string.IsNullOrEmpty(id)) return false;
            return SafeSlugRegex.IsMatch(id);
        }

        internal static bool IsValidSkinId(string id)
        {
            if (string.IsNullOrEmpty(id)) return false;
            lock (RegistryLock)
            {
                return BuiltInById.ContainsKey(id) || PluginById.ContainsKey(id);
            }
        }

        internal static IList<ISkinDefinition> GetAll()
        {
            lock (RegistryLock)
            {
                var list = new List<ISkinDefinition>(BuiltInSkins.Count + PluginSkins.Count);
                list.AddRange(BuiltInSkins);
                list.AddRange(PluginSkins);
                return list;
            }
        }

        internal static ISkinDefinition Find(string id)
        {
            if (string.IsNullOrEmpty(id)) return null;
            lock (RegistryLock)
            {
                ISkinDefinition found;
                if (BuiltInById.TryGetValue(id, out found)) return found;
                if (PluginById.TryGetValue(id, out found)) return found;
                return null;
            }
        }

        internal static ISkinDefinition Resolve(string id)
        {
            ISkinDefinition found = Find(id);
            return found ?? DefaultSkin;
        }

        internal static bool RegisterSkin(ISkinDefinition skin)
        {
            if (skin == null || !IsSafeSkinSlug(skin.Id)) return false;
            lock (RegistryLock)
            {
                if (BuiltInById.ContainsKey(skin.Id)) return false;
                if (PluginById.ContainsKey(skin.Id))
                {
                    for (int i = 0; i < PluginSkins.Count; i++)
                    {
                        if (string.Equals(PluginSkins[i].Id, skin.Id, StringComparison.Ordinal))
                        {
                            PluginSkins[i] = skin;
                            break;
                        }
                    }
                    PluginById[skin.Id] = skin;
                }
                else
                {
                    PluginSkins.Add(skin);
                    PluginById[skin.Id] = skin;
                }
                return true;
            }
        }

        internal static int RegisterProvider(ISkinProvider provider)
        {
            if (provider == null) return 0;
            IEnumerable<ISkinDefinition> loaded = provider.LoadSkins();
            if (loaded == null) return 0;
            int count = 0;
            foreach (ISkinDefinition skin in loaded)
            {
                if (RegisterSkin(skin)) count++;
            }
            return count;
        }

        internal static bool UnregisterSkin(string id)
        {
            if (string.IsNullOrEmpty(id)) return false;
            bool removed = false;
            lock (RegistryLock)
            {
                if (BuiltInById.ContainsKey(id)) return false;
                if (PluginById.Remove(id))
                {
                    for (int i = PluginSkins.Count - 1; i >= 0; i--)
                    {
                        if (string.Equals(PluginSkins[i].Id, id, StringComparison.Ordinal))
                        {
                            PluginSkins.RemoveAt(i);
                            break;
                        }
                    }
                    removed = true;
                }
            }
            if (removed) DesktopTheme.ReapplyIfUsing(id);
            return removed;
        }

        // Reserved interface for custom skin package import (.ocuskin).
        // Import parsing is intentionally deferred in this round.
        internal static SkinImportResult TryImportSkinPackage(string packagePath)
        {
            return SkinImportResult.NotSupported("SKIN_IMPORT_NOT_IMPLEMENTED");
        }

        private static SkinPaletteSpec LightSemanticBase()
        {
            return new SkinPaletteSpec
            {
                BtnHoverTint = "#10000000",
                BtnPressedTint = "#20000000",
                StatusOk = "#22A06B",
                StatusOkBg = "#E8F6EE",
                StatusOkBorder = "#BCE3CC",
                StatusOkInk = "#146C43",
                StatusWarn = "#D98A1A",
                StatusWarnBg = "#FEF4E5",
                StatusWarnBorder = "#F5D6A7",
                StatusWarnInk = "#8C5308",
                StatusDanger = "#D64545",
                StatusDangerBg = "#FDF0F0",
                StatusDangerBorder = "#F3C4C4",
                StatusDangerInk = "#B42318",
                StatusInfo = "#2B6CB0",
                StatusInfoBg = "#EAF3FC",
                StatusInfoBorder = "#BCD9F5",
                StatusInfoInk = "#1D4F85",
                StatusGold = "#C9A227"
            };
        }

        private static SkinPaletteSpec DarkSemanticBase()
        {
            return new SkinPaletteSpec
            {
                BtnHoverTint = "#16FFFFFF",
                BtnPressedTint = "#28FFFFFF",
                StatusOk = "#4CD18E",
                StatusOkBg = "#173225",
                StatusOkBorder = "#295A42",
                StatusOkInk = "#8CE0B3",
                StatusWarn = "#F5B454",
                StatusWarnBg = "#332613",
                StatusWarnBorder = "#61471F",
                StatusWarnInk = "#FAD28E",
                StatusDanger = "#F27474",
                StatusDangerBg = "#361B1D",
                StatusDangerBorder = "#663338",
                StatusDangerInk = "#F9A8A8",
                StatusInfo = "#6AA9F0",
                StatusInfoBg = "#18293D",
                StatusInfoBorder = "#2B4B70",
                StatusInfoInk = "#A5CCFA",
                StatusGold = "#E6C151"
            };
        }

        private static ISkinDefinition CreateForestSkin()
        {
            var light = LightSemanticBase();
            light.Canvas = "#F5F6F5";
            light.Paper = "#FFFFFF";
            light.Inset = "#F4F7F5";
            light.Hover = "#EAF1EC";
            light.Pressed = "#DCE8E0";
            light.Line = "#E4EAE6";
            light.LineStrong = "#C6D2CB";
            light.Ink = "#18211C";
            light.Muted = "#69766F";
            light.Faint = "#8E9691";
            light.Primary = "#1F6E43";
            light.PrimaryHover = "#185935";
            light.PrimaryPressed = "#124529";
            light.PrimaryInk = "#FFFFFF";
            light.AccentSoft = "#E8F5EE";
            light.AccentSoftBorder = "#B8DEC8";
            light.AccentSoftInk = "#165232";
            light.NavRailBg = "#F7F8F7";
            light.NavItemActiveBg = "#FFFFFF";
            light.NavItemActiveBorder = "#DDE6E0";
            light.NavIndicator = "#1F6E43";
            light.ToggleTrackOff = "#D4DCD7";
            light.ToggleTrackOn = "#1F6E43";
            light.ToggleThumb = "#FFFFFF";
            light.BottomBarBg = "#F7F8F7";
            light.ModeTrack = "#EDF1EE";
            light.AddressSurface = "#F8FAF8";
            light.ThumbBg = "#FFFFFF";
            light.ThumbLine = "#DCE6E0";

            var dark = DarkSemanticBase();
            dark.Canvas = "#111614";
            dark.Paper = "#19201D";
            dark.Inset = "#141B18";
            dark.Hover = "#222D28";
            dark.Pressed = "#2C3B34";
            dark.Line = "#2A3530";
            dark.LineStrong = "#3E4F47";
            dark.Ink = "#EFF5F1";
            dark.Muted = "#A6B5AC";
            dark.Faint = "#7E8782";
            dark.Primary = "#3BB273";
            dark.PrimaryHover = "#4EC485";
            dark.PrimaryPressed = "#2E965F";
            dark.PrimaryInk = "#0B1A12";
            dark.AccentSoft = "#173225";
            dark.AccentSoftBorder = "#295A42";
            dark.AccentSoftInk = "#8CE0B3";
            dark.NavRailBg = "#141A17";
            dark.NavItemActiveBg = "#1F2924";
            dark.NavItemActiveBorder = "#2F4138";
            dark.NavIndicator = "#3BB273";
            dark.ToggleTrackOff = "#34423B";
            dark.ToggleTrackOn = "#3BB273";
            dark.ToggleThumb = "#F5FAF7";
            dark.BottomBarBg = "#131816";
            dark.ModeTrack = "#141B18";
            dark.AddressSurface = "#141B18";
            dark.ThumbBg = "#2D3C34";
            dark.ThumbLine = "#3E4F47";

            return new BuiltInSkinDefinition(
                "forest", "skin.forest", "森绿经典",
                "#1F6E43", "#14532D", "#CBEAD8", "#F5F6F5",
                light, dark);
        }

        private static ISkinDefinition CreateSlateSkin()
        {
            var light = LightSemanticBase();
            light.Canvas = "#F4F5F7";
            light.Paper = "#FFFFFF";
            light.Inset = "#F2F4F7";
            light.Hover = "#E9EEF4";
            light.Pressed = "#DCE3EC";
            light.Line = "#E2E6EC";
            light.LineStrong = "#C4CCD6";
            light.Ink = "#1B2028";
            light.Muted = "#677281";
            light.Faint = "#8C939D";
            light.Primary = "#475569";
            light.PrimaryHover = "#334155";
            light.PrimaryPressed = "#1E293B";
            light.PrimaryInk = "#FFFFFF";
            light.AccentSoft = "#E9EEF5";
            light.AccentSoftBorder = "#C7D2E0";
            light.AccentSoftInk = "#334155";
            light.NavRailBg = "#F5F7FA";
            light.NavItemActiveBg = "#FFFFFF";
            light.NavItemActiveBorder = "#DCE3EC";
            light.NavIndicator = "#475569";
            light.ToggleTrackOff = "#D1D7E0";
            light.ToggleTrackOn = "#475569";
            light.ToggleThumb = "#FFFFFF";
            light.BottomBarBg = "#F5F7FA";
            light.ModeTrack = "#EAEFF5";
            light.AddressSurface = "#F7F9FB";
            light.ThumbBg = "#FFFFFF";
            light.ThumbLine = "#DCE3EC";

            var dark = DarkSemanticBase();
            dark.Canvas = "#12151A";
            dark.Paper = "#1A1F27";
            dark.Inset = "#151920";
            dark.Hover = "#232A35";
            dark.Pressed = "#2D3644";
            dark.Line = "#2B323D";
            dark.LineStrong = "#414C5C";
            dark.Ink = "#F1F5F9";
            dark.Muted = "#9AA5B4";
            dark.Faint = "#7C8490";
            dark.Primary = "#94A3B8";
            dark.PrimaryHover = "#CBD5E1";
            dark.PrimaryPressed = "#64748B";
            dark.PrimaryInk = "#0F172A";
            dark.AccentSoft = "#232B36";
            dark.AccentSoftBorder = "#3B4859";
            dark.AccentSoftInk = "#CBD5E1";
            dark.NavRailBg = "#14181E";
            dark.NavItemActiveBg = "#202731";
            dark.NavItemActiveBorder = "#344052";
            dark.NavIndicator = "#94A3B8";
            dark.ToggleTrackOff = "#333C4A";
            dark.ToggleTrackOn = "#94A3B8";
            dark.ToggleThumb = "#0F172A";
            dark.BottomBarBg = "#14181E";
            dark.ModeTrack = "#151920";
            dark.AddressSurface = "#151920";
            dark.ThumbBg = "#2D3644";
            dark.ThumbLine = "#414C5C";

            return new BuiltInSkinDefinition(
                "slate", "skin.slate", "石板冷灰",
                "#475569", "#64748B", "#CBD5E1", "#F4F5F7",
                light, dark);
        }

        private static ISkinDefinition CreateSeaSaltSkin()
        {
            var light = LightSemanticBase();
            light.Canvas = "#F3F7FA";
            light.Paper = "#FFFFFF";
            light.Inset = "#EEF5FA";
            light.Hover = "#E4F0F8";
            light.Pressed = "#D3E6F4";
            light.Line = "#DCE7F0";
            light.LineStrong = "#BAD0E2";
            light.Ink = "#162330";
            light.Muted = "#617485";
            light.Faint = "#8C97A1";
            light.Primary = "#2472A4";
            light.PrimaryHover = "#1C5C85";
            light.PrimaryPressed = "#154666";
            light.PrimaryInk = "#FFFFFF";
            light.AccentSoft = "#E5F2FB";
            light.AccentSoftBorder = "#B4D7F0";
            light.AccentSoftInk = "#1A5680";
            light.NavRailBg = "#F4F8FB";
            light.NavItemActiveBg = "#FFFFFF";
            light.NavItemActiveBorder = "#D6E6F2";
            light.NavIndicator = "#2472A4";
            light.ToggleTrackOff = "#CCDCE8";
            light.ToggleTrackOn = "#2472A4";
            light.ToggleThumb = "#FFFFFF";
            light.BottomBarBg = "#F4F8FB";
            light.ModeTrack = "#E8F1F8";
            light.AddressSurface = "#F6FAFD";
            light.ThumbBg = "#FFFFFF";
            light.ThumbLine = "#D6E6F2";

            var dark = DarkSemanticBase();
            dark.Canvas = "#10171F";
            dark.Paper = "#17222E";
            dark.Inset = "#131C26";
            dark.Hover = "#1F2F40";
            dark.Pressed = "#283C52";
            dark.Line = "#26374A";
            dark.LineStrong = "#3B526B";
            dark.Ink = "#ECF4FB";
            dark.Muted = "#98AFC4";
            dark.Faint = "#7A858F";
            dark.Primary = "#63B3ED";
            dark.PrimaryHover = "#81C4F2";
            dark.PrimaryPressed = "#4299E1";
            dark.PrimaryInk = "#0B1926";
            dark.AccentSoft = "#172D40";
            dark.AccentSoftBorder = "#2B4E6E";
            dark.AccentSoftInk = "#A3D4F7";
            dark.NavRailBg = "#121B24";
            dark.NavItemActiveBg = "#1D2C3B";
            dark.NavItemActiveBorder = "#2E465E";
            dark.NavIndicator = "#63B3ED";
            dark.ToggleTrackOff = "#2B3E52";
            dark.ToggleTrackOn = "#63B3ED";
            dark.ToggleThumb = "#0B1926";
            dark.BottomBarBg = "#121B24";
            dark.ModeTrack = "#131C26";
            dark.AddressSurface = "#131C26";
            dark.ThumbBg = "#25384C";
            dark.ThumbLine = "#3B526B";

            return new BuiltInSkinDefinition(
                "sea_salt", "skin.sea_salt", "海盐浅蓝",
                "#2472A4", "#7CB8E4", "#D8EEFA", "#F3F7FA",
                light, dark);
        }

        private static ISkinDefinition CreateWarmSandSkin()
        {
            var light = LightSemanticBase();
            light.Canvas = "#F8F5F0";
            light.Paper = "#FFFDF9";
            light.Inset = "#F4EFE6";
            light.Hover = "#EDE5D8";
            light.Pressed = "#E2D6C3";
            light.Line = "#E8E0D4";
            light.LineStrong = "#D1C4B0";
            light.Ink = "#261F18";
            light.Muted = "#7A6E61";
            light.Faint = "#9A9288";
            light.Primary = "#8F5E32";
            light.PrimaryHover = "#754B27";
            light.PrimaryPressed = "#5C3A1D";
            light.PrimaryInk = "#FFFFFF";
            light.AccentSoft = "#F5EBDC";
            light.AccentSoftBorder = "#DFC9AA";
            light.AccentSoftInk = "#6E4A28";
            light.NavRailBg = "#F7F3EC";
            light.NavItemActiveBg = "#FFFDF9";
            light.NavItemActiveBorder = "#E4DACB";
            light.NavIndicator = "#8F5E32";
            light.ToggleTrackOff = "#DDD3C4";
            light.ToggleTrackOn = "#8F5E32";
            light.ToggleThumb = "#FFFDF9";
            light.BottomBarBg = "#F7F3EC";
            light.ModeTrack = "#F1EBE1";
            light.AddressSurface = "#FAF7F2";
            light.ThumbBg = "#FFFDF9";
            light.ThumbLine = "#E4DACB";

            var dark = DarkSemanticBase();
            dark.Canvas = "#181410";
            dark.Paper = "#221D17";
            dark.Inset = "#1C1813";
            dark.Hover = "#2C261E";
            dark.Pressed = "#383026";
            dark.Line = "#383027";
            dark.LineStrong = "#52463A";
            dark.Ink = "#F7F2EA";
            dark.Muted = "#B7A999";
            dark.Faint = "#8F867C";
            dark.Primary = "#D9A773";
            dark.PrimaryHover = "#E5BA8C";
            dark.PrimaryPressed = "#C18D58";
            dark.PrimaryInk = "#1B130B";
            dark.AccentSoft = "#33271B";
            dark.AccentSoftBorder = "#57422D";
            dark.AccentSoftInk = "#F0CFA8";
            dark.NavRailBg = "#1B1712";
            dark.NavItemActiveBg = "#28221B";
            dark.NavItemActiveBorder = "#42372C";
            dark.NavIndicator = "#D9A773";
            dark.ToggleTrackOff = "#40362C";
            dark.ToggleTrackOn = "#D9A773";
            dark.ToggleThumb = "#1B130B";
            dark.BottomBarBg = "#1B1712";
            dark.ModeTrack = "#1C1813";
            dark.AddressSurface = "#1C1813";
            dark.ThumbBg = "#352D24";
            dark.ThumbLine = "#52463A";

            return new BuiltInSkinDefinition(
                "warm_sand", "skin.warm_sand", "暖砂米白",
                "#8F5E32", "#DFC9AA", "#F5EBDC", "#F8F5F0",
                light, dark);
        }
    }
}
