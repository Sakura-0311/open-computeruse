"""Guided-install tests use synthetic profile metadata; no browser or registry changes."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from open_computeruse.tab_settings import extension_installation, open_install_guide, extension_manager_url


ROOT = Path(__file__).resolve().parents[1]
ID = "mlpbfolfbhdcgikodafakfpgbcghgmgf"


class PluginGuideTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dir = self.root / "extension"
        self.dir.mkdir()
        self.write(self.dir / "manifest.json", {"version": "0.2.1"})
        self.profile = self.root / "Google/Chrome/User Data/Default"
        self.profile.mkdir(parents=True)
        self.write(self.profile.parent / "Local State", {"profile": {"last_used": "Default"}})
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def metadata(self, record=None, developer=False):
        entries = {"other-plugin": {"state": 1}}
        if record is not None:
            entries[ID] = record
        self.write(self.profile / "Preferences", {"extensions": {"ui": {"developer_mode": developer}, "settings": entries}})

    def test_steps_and_exact_id(self):
        self.metadata()
        self.assertEqual(extension_installation("chrome", self.dir), ("not_detected", False))
        self.metadata(developer=True)
        self.assertEqual(extension_installation("chrome", self.dir), ("not_detected", True))
        record = {"path": str(self.dir), "manifest": {"version": "0.2.1"}, "state": 1}
        self.write(self.profile / "Secure Preferences", {"extensions": {"settings": {ID: record}}})
        self.assertEqual(extension_installation("chrome", self.dir), ("record_detected", True))
        record["disable_reasons"] = [1]
        self.write(self.profile / "Secure Preferences", {"extensions": {"settings": {ID: record}}})
        self.assertEqual(extension_installation("chrome", self.dir), ("disabled", True))
        record["manifest"]["version"] = "0.2.0"
        self.write(self.profile / "Secure Preferences", {"extensions": {"settings": {ID: record}}})
        self.assertEqual(extension_installation("chrome", self.dir), ("update_required", True))

    def test_unknown_corrupt_and_untrusted_profile_name(self):
        self.assertEqual(extension_installation("chrome", self.dir), ("unverified", None))
        (self.profile / "Preferences").write_text("{", encoding="utf-8")
        self.assertEqual(extension_installation("chrome", self.dir), ("unverified", None))
        self.write(self.profile.parent / "Local State", {"profile": {"last_used": "../x"}})
        self.assertEqual(extension_installation("chrome", self.dir), ("unverified", None))

    def test_local_guide_launch_without_profile_or_policy_flags(self):
        guide = self.dir / "install-guide.html"
        guide.write_text("<title>guide</title>", encoding="utf-8")
        for browser, url in (("chrome", "chrome://extensions/"), ("edge", "edge://extensions/")):
            exe = self.root / (browser + ".exe")
            with patch("open_computeruse.tab_settings.browser_executable", return_value=exe), patch(
                    "open_computeruse.tab_settings.subprocess.Popen") as popen:
                self.assertTrue(open_install_guide(browser, self.dir, "zh-CN"))
                self.assertEqual(extension_manager_url(browser), url)
                self.assertEqual(popen.call_args.args[0], [str(exe), guide.as_uri()+"#"+browser+":zh-CN"])
                self.assertNotIn("shell", popen.call_args.kwargs)
        with patch("open_computeruse.tab_settings.browser_executable", return_value=None):
            self.assertFalse(open_install_guide("chrome", self.dir))
        with patch("open_computeruse.tab_settings.browser_executable", return_value=self.root/"chrome.exe"), patch(
                "open_computeruse.tab_settings.subprocess.Popen") as popen:
            self.assertFalse(open_install_guide("chrome", self.root))
            popen.assert_not_called()

    def test_desktop_cli_read_reports_synthetic_profile_without_activating(self):
        self.metadata({"path": str(ROOT / "extension"), "manifest": {"version": "0.2.1"}, "state": 1})
        exe = self.root / "Google/Chrome/Application/chrome.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        env = {**os.environ, "GEMINI_MCP_STATE_DIR": str(self.root / "state"), "ProgramFiles": str(self.root),
               "ProgramFiles(x86)": str(self.root)}
        out = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "desktop/approval_settings.py"), "tabs"],
            input=json.dumps({"action":"read","full":False,"browser":"chrome"}), env=env, text=True, capture_output=True,
            check=True, timeout=15)
        state = json.loads(out.stdout)
        self.assertEqual(state["extension_installation"], "record_detected")
        self.assertNotEqual(state["extension_status"], "connected")
        self.assertFalse(state["guide_launch_requested"])
        self.assertEqual(state["extension_manager_url"],"chrome://extensions/")
        self.assertTrue(state["guide_present"])
        self.assertFalse(state["enabled"])
        self.assertFalse(state["full_access_enabled"])
        self.assertFalse((self.root / "OpenComputerUse/plugin-control.json").exists())

    def test_ui_controls_and_nine_translation_contract(self):
        import xml.etree.ElementTree as ET
        source = (ROOT / "desktop/BrowserTabs.cs").read_text(encoding="utf-8")
        self.assertIn('action == "save" || action == "register"', source)
        self.assertIn("tabGuideOpened.Add(guideKey)", source)
        self.assertIn('action == "register" || action == "setup"', source)
        self.assertIn('LoadTabs("guide")', source)
        names = {e.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name") for e in ET.parse(ROOT / "desktop/View.xaml").iter()}
        self.assertTrue({"TabGuide", "TabCopyPath", "TabGuideStatus", "TabExtensionPath", "TabCopyAddress", "TabExtensionAddress"} <= names)
        keys = {"tabs."+k for k in ("guide","copypath","copy_failed","guide_failed","guide_opened","guide_browser",
                "guide_connected","guide_record","guide_disabled","guide_update","guide_load","guide_developer","guide_unknown",
                "copyaddress","guide_paste_address","guide_missing")}
        locales = list((ROOT / "desktop/locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for file in locales:
            self.assertTrue(keys <= json.loads(file.read_text(encoding="utf-8")).keys(), file.name)


    def test_explicit_environment_setup_entry_retries_busy_and_never_auto_opens_on_read(self):
        source = (ROOT / "desktop/BrowserTabs.cs").read_text(encoding="utf-8")
        app = (ROOT / "desktop/DesktopApp.cs").read_text(encoding="utf-8")
        self.assertIn('if (exitCode == 0 && runtime.HasLocalEnv) LoadTabs("setup");', app)
        self.assertIn('if (action == "setup") tabSetupPending = true;', source)
        self.assertIn('else if (tabSetupPending && !closing)', source)
        self.assertIn('tabSetupPending = false;', source)
        self.assertIn('LoadTabs("setup");', source)
        self.assertIn('(action == "verify" || action == "setup") ? "read" : action', source)
        self.assertIn('(action == "read" || action == "setup") && (!TabFlag(result, "host")', source)
        auto = next(l for l in source.splitlines() if 'if ((action == "save"' in l)
        self.assertIn('action == "setup"', auto)
        self.assertNotIn('action == "read"', auto)
        self.assertIn('tabGuideOpened.Add(guideKey)', source)


    def test_offline_page_has_all_nine_languages_and_no_external_content(self):
        html=(ROOT/"extension/install-guide.html").read_text(encoding="utf-8")
        payload=html.split("const translations=",1)[1].split(";\nconst [browser",1)[0]
        locales=json.loads(payload)
        self.assertEqual(set(locales), {p.stem for p in (ROOT/"desktop/locales").glob("*.json")})
        self.assertIn("chrome://extensions/",html)
        self.assertIn("edge://extensions/",html)
        self.assertNotIn("<script src=",html)
        self.assertNotIn("https://",html)
