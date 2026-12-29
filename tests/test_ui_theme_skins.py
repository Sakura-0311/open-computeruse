"""Stage 1 UI unification tests: extensible skin registry, 4 built-in skins, dark/light/system, and DesignSystem styles."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def _strip_cs_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            out.append(text[i : min(j + 1, n)])
            i = j + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _srgb_to_lin(c: int) -> float:
    x = c / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def _rel_lum(hex_color: str) -> float:
    hx = hex_color.lstrip("#")
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return 0.2126 * _srgb_to_lin(r) + 0.7152 * _srgb_to_lin(g) + 0.0722 * _srgb_to_lin(b)


def _contrast_ratio(c1: str, c2: str) -> float:
    l1, l2 = _rel_lum(c1), _rel_lum(c2)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def _chroma(hex_color: str) -> int:
    hx = hex_color.lstrip("#")
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return max(r, g, b) - min(r, g, b)


def test_theme_skin_csharp5_syntax_contract():
    strict_zero_files = ("DesktopSkins.cs", "DesktopTheme.cs", "DesignSystem.cs", "UiTokens.cs")
    for name in strict_zero_files:
        text = (DESKTOP / name).read_text(encoding="utf-8-sig")
        for tok in ('$"', "nameof(", "?.", "=>"):
            assert tok not in text, f"forbidden C# 5 token {tok!r} in {name}"
        code_only = _strip_cs_comments(text)
        assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", code_only), f"auto-property initializer in {name}"

    ds_text = (DESKTOP / "DesignSystem.cs").read_text(encoding="utf-8-sig")
    xml = re.search(r'private const string Xaml = @"(.*?)";', ds_text, re.S).group(1)
    tree = ET.fromstring(xml)
    x_key = "{http://schemas.microsoft.com/winfx/2006/xaml}Key"
    keys = {el.attrib[x_key] for el in tree if x_key in el.attrib}
    expected_keys = {
        "DsCard",
        "DsCompactCard",
        "DsInsetBox",
        "DsToggleSwitch",
        "DsNavRailItem",
        "DsNavRailItemActive",
        "DsSoftButton",
        "DsGhostButton",
    }
    assert expected_keys <= keys, f"missing DesignSystem keys: {sorted(expected_keys - keys)}"


def test_skin_palette_wcag_and_neutral_chroma_contract():
    skins_text = (DESKTOP / "DesktopSkins.cs").read_text(encoding="utf-8-sig")
    # Confirm exact 4 built-in skin order and fallback labels.
    order = re.findall(
        r'new BuiltInSkinDefinition\(\s*"([^"]+)",\s*"([^"]+)",\s*"([^"]+)"',
        skins_text,
    )
    assert order == [
        ("forest", "skin.forest", "森绿经典"),
        ("slate", "skin.slate", "石板冷灰"),
        ("sea_salt", "skin.sea_salt", "海盐浅蓝"),
        ("warm_sand", "skin.warm_sand", "暖砂米白"),
    ]
    assert 'internal const string DefaultSkinId = "forest";' in skins_text

    # Check every light & dark spec's Primary/PrimaryInk contrast >= 4.5 and Faint chroma < 34.
    specs = re.findall(
        r'(light|dark)\.Faint = "(#[0-9A-Fa-f]{6})";\s*'
        r'\1\.Primary = "(#[0-9A-Fa-f]{6})";\s*'
        r'\1\.PrimaryHover = "(#[0-9A-Fa-f]{6})";\s*'
        r'\1\.PrimaryPressed = "(#[0-9A-Fa-f]{6})";\s*'
        r'\1\.PrimaryInk = "(#[0-9A-Fa-f]{6})";',
        skins_text,
    )
    assert len(specs) == 8, f"expected 8 specs (4 skins x 2 modes), got {len(specs)}"
    for mode, faint, primary, _hover, _pressed, primary_ink in specs:
        ratio = _contrast_ratio(primary, primary_ink)
        assert ratio >= 4.5, f"{mode} primary {primary}/{primary_ink} contrast {ratio:.2f} < 4.5"
        assert _chroma(faint) < 34, f"{mode} faint {faint} chroma {_chroma(faint)} >= 34"


@pytest.fixture(scope="module")
def skin_desktop_exe(tmp_path_factory):
    root_exe = ROOT / "opencomputeruse.exe"
    before_sha = hashlib.sha256(root_exe.read_bytes()).hexdigest() if root_exe.is_file() else None
    folder = tmp_path_factory.mktemp("ui_stage1_skin_desktop")
    out = folder / "opencomputeruse.exe"
    comp = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(DESKTOP / "build.ps1"),
            "-OutputPath", str(out),
        ],
        cwd=str(ROOT), capture_output=True, text=True, errors="replace", timeout=240,
    )
    assert comp.returncode == 0, comp.stdout[-5000:] + "\n" + comp.stderr[-2000:]
    assert out.is_file() and out.stat().st_size > 100000
    assert out.resolve() != root_exe.resolve()
    if before_sha is not None:
        assert hashlib.sha256(root_exe.read_bytes()).hexdigest() == before_sha
    return out


SKIN_RUNTIME_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Media;

static class SkinRuntimeFixture
{
    static readonly BindingFlags SF = BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public;

    static void Check(bool ok, string msg)
    {
        if (!ok) throw new Exception("CHECK FAILED: " + msg);
    }

    static string Hex(Color c)
    {
        return string.Format("#{0:X2}{1:X2}{2:X2}", c.R, c.G, c.B);
    }

    static string BrushHex(Type themeType, string key)
    {
        var b = (SolidColorBrush)themeType.GetMethod("Brush", SF).Invoke(null, new object[] { key });
        Check(b != null, "null brush for key: " + key);
        return Hex(b.Color);
    }

    static string GetPropString(Type t, string prop)
    {
        return Convert.ToString(t.GetProperty(prop, SF).GetValue(null, null));
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string asmPath = args[0];
            string stateDir = args[1];
            string viewXamlPath = args[2];
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", stateDir);

            var asm = Assembly.LoadFrom(asmPath);
            var app = Application.Current ?? new Application();

            var themeType = asm.GetType("OpenComputerUseDesktop.DesktopTheme", true);
            var regType = asm.GetType("OpenComputerUseDesktop.SkinRegistry", true);
            var dsType = asm.GetType("OpenComputerUseDesktop.DesignSystem", true);
            var dlgThemeType = asm.GetType("OpenComputerUseDesktop.DialogTheme", true);
            var uiTokensType = asm.GetType("OpenComputerUseDesktop.UiTokens", true);
            var skinDefIface = asm.GetType("OpenComputerUseDesktop.ISkinDefinition", true);
            var skinProvIface = asm.GetType("OpenComputerUseDesktop.ISkinProvider", true);

            // 1. Default startup: light + forest.
            themeType.GetMethod("Start", SF).Invoke(null, new object[] { app });
            Check(GetPropString(themeType, "Preference") == "light", "default preference light");
            Check(GetPropString(themeType, "Effective") == "light", "default effective light");
            Check(GetPropString(themeType, "SkinId") == "forest", "default skin forest");
            Check(BrushHex(themeType, "PrimaryBg") == "#1F6E43", "forest light PrimaryBg");
            Check(BrushHex(themeType, "Canvas") == "#F5F6F5", "forest light Canvas");
            Check(BrushHex(themeType, "CardBg") == "#FFFFFF", "forest light CardBg");
            Check(BrushHex(themeType, "NavIndicator") == "#1F6E43", "forest light NavIndicator");

            // 2. Built-in list order & import stub.
            var allSkins = regType.GetMethod("GetAll", SF).Invoke(null, null) as System.Collections.IList;
            Check(allSkins != null && allSkins.Count == 4, "4 built-in skins registered");
            string[] expectedIds = new string[] { "forest", "slate", "sea_salt", "warm_sand" };
            for (int i = 0; i < expectedIds.Length; i++)
            {
                string sid = Convert.ToString(skinDefIface.GetProperty("Id").GetValue(allSkins[i], null));
                Check(sid == expectedIds[i], "skin order mismatch at " + i + ": " + sid);
            }

            var importRes = regType.GetMethod("TryImportSkinPackage", SF).Invoke(null, new object[] { "sample.ocuskin" });
            var importType = importRes.GetType();
            Check(!(bool)importType.GetProperty("Ok", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(importRes, null), "import Ok=false");
            Check(!(bool)importType.GetProperty("Supported", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(importRes, null), "import Supported=false");
            Check(Convert.ToString(importType.GetProperty("ErrorCode", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(importRes, null)) == "SKIN_IMPORT_NOT_IMPLEMENTED", "import ErrorCode");

            // 3. Live brush identity preservation & Changed event discipline.
            var primaryBrush = (SolidColorBrush)themeType.GetMethod("Brush", SF).Invoke(null, new object[] { "PrimaryBg" });
            int changedCount = 0;
            Action onChanged = delegate { changedCount++; };
            var changedEvt = themeType.GetEvent("Changed", SF);
            changedEvt.GetAddMethod(true).Invoke(null, new object[] { onChanged });

            var selectPrefSkin = themeType.GetMethod("Select", SF, null, new Type[] { typeof(string), typeof(string) }, null);
            var selectSkin = themeType.GetMethod("SelectSkin", SF);

            // No-op re-selection must not fire Changed.
            selectPrefSkin.Invoke(null, new object[] { "light", "forest" });
            Check(changedCount == 0, "no-op selection fired Changed");

            string[][] expectations = new string[][] {
                new string[] { "light", "slate", "#475569", "#F4F5F7" },
                new string[] { "light", "sea_salt", "#2472A4", "#F3F7FA" },
                new string[] { "light", "warm_sand", "#8F5E32", "#F8F5F0" },
                new string[] { "dark", "forest", "#3BB273", "#111614" },
                new string[] { "dark", "slate", "#94A3B8", "#12151A" },
                new string[] { "dark", "sea_salt", "#63B3ED", "#10171F" },
                new string[] { "dark", "warm_sand", "#D9A773", "#181410" },
                new string[] { "light", "forest", "#1F6E43", "#F5F6F5" }
            };
            int expectedChanges = 0;
            foreach (var exp in expectations)
            {
                selectPrefSkin.Invoke(null, new object[] { exp[0], exp[1] });
                expectedChanges++;
                var afterBrush = (SolidColorBrush)themeType.GetMethod("Brush", SF).Invoke(null, new object[] { "PrimaryBg" });
                Check(ReferenceEquals(primaryBrush, afterBrush), "PrimaryBg brush identity lost on " + exp[0] + "/" + exp[1]);
                Check(Hex(primaryBrush.Color) == exp[2], "wrong PrimaryBg for " + exp[0] + "/" + exp[1] + ": " + Hex(primaryBrush.Color));
                Check(BrushHex(themeType, "Canvas") == exp[3], "wrong Canvas for " + exp[0] + "/" + exp[1]);
                Check(changedCount == expectedChanges, "Changed count mismatch: " + changedCount + " vs " + expectedChanges);
            }
            changedEvt.GetRemoveMethod(true).Invoke(null, new object[] { onChanged });

            // 4. Persistence round-trip + invalid/corrupt fallback.
            var saveSkin = themeType.GetMethod("SaveSkinPreference", SF);
            var readSkin = themeType.GetMethod("ReadSkinPreference", SF);
            var savePref = themeType.GetMethod("SavePreference", SF);
            var readPref = themeType.GetMethod("ReadPreference", SF);

            Check((bool)saveSkin.Invoke(null, new object[] { "sea_salt" }), "SaveSkinPreference sea_salt");
            Check(Convert.ToString(readSkin.Invoke(null, null)) == "sea_salt", "ReadSkinPreference sea_salt");
            Check((bool)savePref.Invoke(null, new object[] { "dark" }), "SavePreference dark");
            Check(Convert.ToString(readPref.Invoke(null, null)) == "dark", "ReadPreference dark");
            Check(!(bool)saveSkin.Invoke(null, new object[] { "../bad" }), "SaveSkinPreference rejects traversal");
            Check(!(bool)saveSkin.Invoke(null, new object[] { "unregistered_skin" }), "SaveSkinPreference rejects unregistered");

            File.WriteAllText(Path.Combine(stateDir, "ui-skin.txt"), "corrupt!!value");
            Check(Convert.ToString(readSkin.Invoke(null, null)) == "forest", "corrupt ui-skin.txt falls back to forest");
            File.WriteAllText(Path.Combine(stateDir, "ui-skin.txt"), "unknown_theme");
            Check(Convert.ToString(readSkin.Invoke(null, null)) == "forest", "unknown ui-skin.txt falls back to forest");

            // 5. Real View.xaml + DesignSystem.Apply + DialogTheme.Apply + UiTokens helpers.
            Window win;
            using (var fs = File.OpenRead(viewXamlPath))
            {
                win = (Window)System.Windows.Markup.XamlReader.Load(fs);
            }
            app.MainWindow = win;
            dsType.GetMethod("Apply", SF).Invoke(null, new object[] { win });

            string[] styleKeys = new string[] {
                "DsCard", "DsCompactCard", "DsInsetBox", "DsToggleSwitch",
                "DsNavRailItem", "DsNavRailItemActive", "DsSoftButton", "DsGhostButton"
            };
            foreach (string sk in styleKeys)
            {
                var st = win.TryFindResource(sk) as Style;
                Check(st != null, "missing Style resource: " + sk);
            }

            string[] tokenKeys = new string[] {
                "CardBg", "CardBorder", "NavRailBg", "NavItemActiveBg", "NavItemActiveBorder",
                "NavIndicator", "BottomBarBg", "AccentSoft", "AccentSoftBorder", "AccentSoftInk",
                "ToggleTrackOff", "ToggleTrackOn", "ToggleThumb",
                "StatusOkBg", "StatusOkBorder", "StatusOkInk",
                "StatusWarnBg", "StatusWarnBorder", "StatusWarnInk",
                "StatusDanger", "StatusDangerBg", "StatusDangerBorder", "StatusDangerInk",
                "StatusInfo", "StatusInfoBg", "StatusInfoBorder", "StatusInfoInk",
                "QuotaOkBg", "QuotaOkFg", "QuotaWarnBg", "QuotaWarnFg",
                "QuotaDangerBg", "QuotaDangerFg", "QuotaMutedBg", "QuotaMutedFg",
                "BubbleOwnBg", "BubbleOwnFg", "BubbleOtherBg", "BubbleOtherFg",
                "BubbleSystemBg", "BubbleSystemFg"
            };
            foreach (string tk in tokenKeys)
            {
                var b = uiTokensType.GetMethod("TryGet", SF).Invoke(null, new object[] { tk }) as Brush;
                Check(b != null, "missing token brush: " + tk);
            }
            Color fallbackColor = (Color)uiTokensType.GetMethod("Color", SF).Invoke(null, new object[] { "NoSuchTokenKey", "#123456" });
            Check(Hex(fallbackColor) == "#123456", "UiTokens.Color fallback");

            var dlg = new Window { Content = new System.Windows.Controls.TextBlock { Text = "Skin Dialog" } };
            dlgThemeType.GetMethod("Apply", SF).Invoke(null, new object[] { dlg, win, "Skin Test" });
            Check(dlg.Background is SolidColorBrush, "DialogTheme background brush");

            selectSkin.Invoke(null, new object[] { "warm_sand" });
            Check(Hex(((SolidColorBrush)win.TryFindResource("NavIndicator")).Color) == "#8F5E32", "View resource NavIndicator updates live");
            Check(Hex(((SolidColorBrush)dlg.Background).Color) == "#F8F5F0", "Dialog background updates live");

            // Reset to default forest light.
            selectPrefSkin.Invoke(null, new object[] { "light", "forest" });

            // 6. Verify plugin helper API via runtime dynamic checks (refuse overwriting built-in).
            Check(!(bool)regType.GetMethod("UnregisterSkin", SF).Invoke(null, new object[] { "forest" }), "cannot unregister built-in forest");
            Check(regType.GetMethod("RegisterSkin", SF).Invoke(null, new object[] { allSkins[0] }).Equals(false), "cannot overwrite built-in forest");
            Check(skinProvIface != null, "ISkinProvider interface exists");

            // 7. Compile a tiny plugin assembly/type implementing ISkinDefinition & ISkinProvider is tested via separate fixture.
            Console.WriteLine("PASS Stage 1 theme & skin runtime checks (4 skins x 2 modes, identity, persistence, View/Dialog styles)");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
'''


PLUGIN_PROVIDER_TEST_CS = r'''
using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Media;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop
{
    internal static class AppPaths
    {
        internal static string GetUserDataDir() { return Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR"); }
    }
}

sealed class CustomPlumSkin : ISkinDefinition
{
    public string Id { get { return "custom_plum"; } }
    public string DisplayNameKey { get { return "skin.custom_plum"; } }
    public string FallbackDisplayName { get { return "梅紫测试"; } }
    public string PreviewPrimaryHex { get { return "#6B21A8"; } }
    public string PreviewSecondaryHex { get { return "#9333EA"; } }
    public string PreviewSoftHex { get { return "#F3E8FF"; } }
    public string PreviewCanvasHex { get { return "#FAF5FF"; } }
    public bool IsBuiltIn { get { return false; } }
    public string Author { get { return "test-plugin"; } }
    public string Version { get { return "0.1.0"; } }

    public IDictionary<string, Color> GetPalette(bool dark)
    {
        var map = new Dictionary<string, Color>(StringComparer.Ordinal);
        map["PrimaryBg"] = (Color)ColorConverter.ConvertFromString(dark ? "#C084FC" : "#6B21A8");
        map["Accent"] = map["PrimaryBg"];
        map["NavIndicator"] = map["PrimaryBg"];
        return map;
    }

    public IDictionary<string, CornerRadius> GetRadii() { return null; }
    public IDictionary<string, Thickness> GetSpacing() { return null; }
}

sealed class CustomPlumProvider : ISkinProvider
{
    public string ProviderId { get { return "test-plum-provider"; } }
    public IEnumerable<ISkinDefinition> LoadSkins()
    {
        return new ISkinDefinition[] { new CustomPlumSkin() };
    }
}

static class PluginSkinFixture
{
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }
    static string Hex(Color c) { return string.Format("#{0:X2}{1:X2}{2:X2}", c.R, c.G, c.B); }

    [STAThread]
    static int Main()
    {
        try
        {
            // Refuse invalid slug or null.
            Check(!SkinRegistry.RegisterSkin(null), "reject null skin");
            Check(SkinRegistry.RegisterProvider(new CustomPlumProvider()) == 1, "register plugin provider count");
            Check(SkinRegistry.GetAll().Count == 5, "4 built-in + 1 plugin skin");
            Check(SkinRegistry.IsValidSkinId("custom_plum"), "custom_plum registered");

            DesktopTheme.Select("light", "custom_plum");
            Check(DesktopTheme.SkinId == "custom_plum", "active skin custom_plum");
            Check(Hex(DesktopTheme.Brush("PrimaryBg").Color) == "#6B21A8", "custom_plum light primary");
            DesktopTheme.Select("dark", "custom_plum");
            Check(Hex(DesktopTheme.Brush("PrimaryBg").Color) == "#C084FC", "custom_plum dark primary");

            // Cannot overwrite built-in forest.
            Check(!SkinRegistry.UnregisterSkin("forest"), "refuse unregister built-in");

            // Unregistering active plugin skin safely falls back to forest.
            Check(SkinRegistry.UnregisterSkin("custom_plum"), "unregister custom_plum");
            Check(DesktopTheme.SkinId == "forest", "fallback to forest on unregister");
            Check(Hex(DesktopTheme.Brush("PrimaryBg").Color) == "#3BB273", "forest dark restored on unregister");
            Check(SkinRegistry.GetAll().Count == 4, "back to 4 built-in skins");

            var stub = SkinRegistry.TryImportSkinPackage("foo.ocuskin");
            Check(!stub.Ok && !stub.Supported && stub.ErrorCode == "SKIN_IMPORT_NOT_IMPLEMENTED", "import stub contract");

            Console.WriteLine("PASS plugin skin provider registration, live switch and fallback");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
'''


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_temp_wpf_build_and_runtime_skin_switching_persistence_and_plugin_api(skin_desktop_exe, tmp_path):
    wpf = CSC.parent / "WPF"
    state_dir = tmp_path / "skin_state"
    state_dir.mkdir()

    # 1. Runtime harness against compiled temp opencomputeruse.exe
    cs1 = tmp_path / "SkinRuntimeFixture.cs"
    exe1 = tmp_path / "SkinRuntimeFixture.exe"
    cs1.write_text(SKIN_RUNTIME_HARNESS, encoding="utf-8")
    comp1 = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            f"/out:{exe1}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            str(cs1),
        ],
        capture_output=True, text=True, errors="replace", timeout=40,
    )
    assert comp1.returncode == 0, comp1.stdout + comp1.stderr
    run1 = subprocess.run(
        [str(exe1), str(skin_desktop_exe), str(state_dir), str(DESKTOP / "View.xaml")],
        capture_output=True, text=True, errors="replace", timeout=60,
        env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state_dir)),
    )
    assert run1.returncode == 0, run1.stdout + "\n" + run1.stderr
    assert "PASS Stage 1 theme & skin runtime checks" in run1.stdout

    # 2. Plugin provider harness compiling DesktopSkins.cs + DesktopTheme.cs directly under /langversion:5
    cs2 = tmp_path / "PluginSkinFixture.cs"
    exe2 = tmp_path / "PluginSkinFixture.exe"
    cs2.write_text(PLUGIN_PROVIDER_TEST_CS, encoding="utf-8")
    comp2 = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            f"/out:{exe2}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            str(DESKTOP / "DesktopSkins.cs"),
            str(DESKTOP / "DesktopTheme.cs"),
            str(cs2),
        ],
        capture_output=True, text=True, errors="replace", timeout=40,
    )
    assert comp2.returncode == 0, comp2.stdout + comp2.stderr
    run2 = subprocess.run(
        [str(exe2)],
        capture_output=True, text=True, errors="replace", timeout=30,
        env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state_dir)),
    )
    assert run2.returncode == 0, run2.stdout + "\n" + run2.stderr
    assert "PASS plugin skin provider registration, live switch and fallback" in run2.stdout
