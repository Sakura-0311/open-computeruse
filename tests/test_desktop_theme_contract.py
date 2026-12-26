"""Source-only tests for the visual theme contract; no desktop service or user state."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
XAML_NAME = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"


class DesktopThemeContractTests(unittest.TestCase):
    def setUp(self):
        self.theme = (DESKTOP / "DesktopTheme.cs").read_text(encoding="utf-8-sig")
        self.tree = ET.parse(DESKTOP / "View.xaml")
        self.named = {
            element.attrib[XAML_NAME]: element
            for element in self.tree.iter()
            if XAML_NAME in element.attrib
        }

    def test_light_theme_palette_and_radius_contract(self):
        palette = {}
        for color, aliases in re.findall(
            r'Define\("([^"]+)",\s*"[^"]+",\s*[^,]+,\s*(.*?)\);',
            self.theme,
            flags=re.S,
        ):
            for alias in re.findall(r'"([^"]+)"', aliases):
                self.assertNotIn(alias, palette)
                palette[alias] = color.upper()
        expected = {
            "Canvas": "#F7F7F5",
            "Paper": "#FFFFFF",
            "Line": "#E9E9E3",
            "Ink": "#1A1A18",
            "Muted": "#8A8A84",
            "PrimaryBg": "#1A1A18",
            "StatusOk": "#22A06B",
            "VerifiedSurface": "#EEFAF3",
            "StatusWarn": "#E8A13A",
            "StatusGold": "#C9A227",
            "ModeTrack": "#F0F0EC",
            "AddressSurface": "#FAFAF8",
        }
        for key, color in expected.items():
            self.assertEqual(palette.get(key), color, key)
        radii = dict(re.findall(
            r'\{\s*"([^"]+)"\s*,\s*new CornerRadius\((\d+)\)\s*\}',
            self.theme,
        ))
        for key, value in {
            "CardRadius": "20", "StatusCardRadius": "14",
            "PillRadius": "999", "ControlRadius": "12", "LogoRadius": "10",
        }.items():
            self.assertEqual(radii.get(key), value, key)

    def test_home_visual_structure(self):
        for name in (
            "BarLocalValue", "BarTunnelValue", "BarEntryValue", "BarSidekickValue",
            "HeroGrid", "HeroContent", "RoutePanel", "RouteLocalNode",
            "RouteTunnelNode", "RouteEntryNode", "ModeSwitchHost", "AddressCard",
        ):
            self.assertIn(name, self.named)
        self.assertTrue(self.named["ThemeSelector"].tag.endswith("}ComboBox"))
        self.assertIn("IDesktopTheme", self.theme)
        self.assertIn("CornerRadius", self.theme)
        self.assertIn("Thickness", self.theme)

    def test_route_labels_wrap_without_overlap(self):
        canvases = [node for node in self.tree.iter()
                    if node.tag.endswith("}Canvas") and node.attrib.get("Width") == "340"]
        route = next(node for node in canvases if any(
            child.attrib.get(XAML_NAME) == "RouteLocalNode" for child in node))
        for name in ("Local", "Tunnel", "Entry"):
            labels = [child for child in route
                      if f"ElementName=Bar{name}Label" in child.attrib.get("Text", "")]
            values = [child for child in route
                      if f"ElementName=Bar{name}Value" in child.attrib.get("Text", "")]
            self.assertEqual(len(labels), 1)
            self.assertEqual(len(values), 1)
            self.assertEqual(labels[0].attrib.get("TextWrapping"), "Wrap")
            self.assertEqual(values[0].attrib.get("TextWrapping"), "Wrap")
            self.assertGreaterEqual(float(values[0].attrib["Canvas.Top"]) -
                                    float(labels[0].attrib["Canvas.Top"]), 34)
            self.assertGreaterEqual(float(route.attrib["Height"]) -
                                    float(values[0].attrib["Canvas.Top"]), 40)

    def test_early_created_primary_style_uses_window_resource(self):
        design = (DESKTOP / "DesignSystem.cs").read_text(encoding="utf-8-sig")
        body = design.split("internal static void StyleAction", 1)[1].split(
            "internal static void StyleTertiary", 1)[0]
        self.assertIn('button.SetResourceReference(FrameworkElement.StyleProperty, "DsPrimaryButton")', body)
        self.assertIn('button.SetResourceReference(FrameworkElement.StyleProperty, "DsDangerButton")', body)
        self.assertNotIn("currentTheme", body)

    def test_nine_locale_theme_labels(self):
        files = sorted((DESKTOP / "locales").glob("*.json"))
        self.assertEqual(len(files), 9)
        keys = {"theme.title", "theme.light", "theme.dark", "theme.system", "theme.save_failed"}
        reference = json.loads((DESKTOP / "locales" / "en-US.json").read_text(encoding="utf-8-sig"))
        for file in files:
            locale = json.loads(file.read_text(encoding="utf-8-sig"))
            self.assertEqual(set(locale), set(reference), file.name)
            for key in keys:
                self.assertIsInstance(locale[key], str, (file.name, key))
                self.assertTrue(locale[key].strip(), (file.name, key))


if __name__ == "__main__":
    unittest.main()
