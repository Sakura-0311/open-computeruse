"""Contract checks for the local browser-backend controls; no user browser is opened."""
from pathlib import Path
import json
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
NAME = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"


class BackendControlUiTests(unittest.TestCase):
    def test_defaults_and_local_controls(self):
        tree = ET.parse(DESKTOP / "View.xaml")
        named = {node.attrib[NAME]: node for node in tree.iter() if NAME in node.attrib}
        for key in ("TabEnabled", "TabFullEnabled", "TabConfirmation", "EgoExternalOption"):
            self.assertEqual(named[key].attrib["IsEnabled"], "False")
        self.assertEqual(named["EgoBackend"].attrib["SelectedIndex"], "0")
        self.assertEqual(named["TabConfirmation"].attrib["SelectedIndex"], "0")
        self.assertEqual([el.attrib[NAME] for el in named["TabConfirmation"]],
                         ["TabLocalConfirmation", "TabDenyConfirmation"])

    def test_locale_contract_and_protected_preferences(self):
        locales = list((DESKTOP / "locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        expected = {"tabs.master", "tabs.full", "tabs.full_warning", "tabs.confirmation_label",
                    "tabs.confirmation_local", "tabs.confirmation_deny", "tabs.host_ready",
                    "ego.title", "ego.help", "ego.warning", "ego.missing", "ego.install",
                    "ego.enabled_feedback", "ego.disabled_feedback"}
        for p in locales:
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertTrue(expected <= data.keys(), p.name)
            self.assertIn("CDP", data["ego.warning"])
            self.assertIn("OCU", data["ego.warning"])
            self.assertEqual(data["ego.help"].count("ocu://ego-probe"), 1)
            self.assertNotIn("ocu://ego-manual-read/", data["ego.help"])
        src = (DESKTOP / "EgoBackendSettings.cs").read_text(encoding="utf-8")
        self.assertIn("MessageBoxResult.No", src)
        self.assertIn("File.Replace(tmp, path, null)", src)
        self.assertIn("Guid.NewGuid()", src)
        self.assertIn("enabled && acknowledged", src)
        plugin = (DESKTOP / "BrowserTabs.cs").read_text(encoding="utf-8")
        self.assertIn('LoadTabs("set_switches", enabled, fullEnabled, confirmed,', plugin)
        self.assertIn('? "deny" : "local"', plugin)
        self.assertIn('Tabs(full, "auto", value, browser)', plugin)
        self.assertIn('MessageBoxResult.No', plugin)

    def test_optional_site_button_labels(self):
        actual = {"en-US": ("en", "Allow this site"), "zh-CN": ("zh_CN", "允许此网站"),
                  "zh-TW": ("zh_TW", "允許此網站"), "ja-JP": ("ja", "このサイトを許可"),
                  "ko-KR": ("ko", "이 사이트 허용"), "fr-FR": ("fr", "Autoriser ce site"),
                  "de-DE": ("de", "Diese Website erlauben"), "it-IT": ("it", "Consenti questo sito"),
                  "ru-RU": ("ru", "Разрешить этот сайт")}
        for locale, (extension_locale, expected) in actual.items():
            desktop = json.loads((DESKTOP / "locales" / (locale + ".json")).read_text(encoding="utf-8"))
            self.assertIn(expected, desktop["tabs.optional_site"])
            extension = json.loads((ROOT / "extension" / "_locales" / extension_locale / "messages.json").read_text(encoding="utf-8"))
            # UI-only branch can precede the extension commit. In merged candidate check exact message.
            if "allowSite" in extension:
                self.assertEqual(extension["allowSite"]["message"], expected)
