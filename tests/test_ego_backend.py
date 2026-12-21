import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import uuid

from open_computeruse.browser import BrowserError
from open_computeruse.ego_backend import EgoReadOnlyBrowser, enabled_generation, SETTINGS_FILE, PROBE_URL, FIXTURE_TEXT
import test_isolated_browser_flow as fixtures


def setting(folder, enabled=True, generation=None):
    generation = generation or str(uuid.uuid4())
    (folder / SETTINGS_FILE).write_text(json.dumps({"schema": 1, "enabled": enabled, "risk_acknowledged": enabled, "generation": generation}), encoding="utf-8")
    return generation


class EgoSettingsTests(TestCase):
    def test_default_off_malformed_and_consent(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            self.assertIsNone(enabled_generation(path))
            for value in ({}, "wrong", {"schema": True, "enabled": True, "risk_acknowledged": True, "generation": str(uuid.uuid4())}):
                (path / SETTINGS_FILE).write_text(json.dumps(value), encoding="utf-8")
                self.assertIsNone(enabled_generation(path))
            self.assertEqual(setting(path), enabled_generation(path))
            setting(path, False)
            self.assertIsNone(enabled_generation(path))

    def test_probe_exact_fixture_no_agent_input_and_immediate_revoke(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            gen = setting(path)
            probe = EgoReadOnlyBrowser(path, Mock(), gen)
            with patch.object(probe, "_run", return_value='OCU_EGO_RESULT:{"fixture":true}') as runner:
                self.assertEqual(probe.start()["backend"], "egolite_synthetic_read_only")
                script = runner.call_args.args[0]
                self.assertIn("createTaskSpace", script)
                self.assertIn("task.finish", script)
                self.assertIn("data:text/html", script)
                self.assertNotIn("listTaskSpaces", script)
                self.assertIn(FIXTURE_TEXT, probe.snapshot()["accessibility_tree"])
                with self.assertRaises(BrowserError):
                    probe.navigate("https://example.com")
                setting(path, False)
                setting(path, True)
                self.assertFalse(probe.running)
                with self.assertRaises(BrowserError):
                    probe.snapshot()
                runner.assert_called_once()


class EgoLeaseTests(TestCase):
    # Reuse the existing real OCU authorization/session test fixture without inheriting its tests.
    def setUp(self):
        fixture = fixtures.IsolatedBrowserFlowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.controls = fixture.controls
        self.folder = fixture.folder
    def test_ego_explicit_probe_and_revoked_lease(self):
        with self.assertRaisesRegex(BrowserError, "Enable EgoLite"):
            self.controls.start_browser(url=PROBE_URL)
        setting(self.folder)
        with self.assertRaisesRegex(BrowserError, "explicit"):
            self.controls.start_browser(url="https://example.com")
        with patch.object(EgoReadOnlyBrowser, "_run", return_value='OCU_EGO_RESULT:{"fixture":true}') as runner:
            result = self.controls.start_browser(url=PROBE_URL, include_snapshot=True)
            self.assertTrue(result["synthetic_only"])
            self.assertEqual(result["snapshot"]["accessibility_tree"], FIXTURE_TEXT)
            lease = result["lease"]
            with self.assertRaises(BrowserError):
                self.controls.browser_url(lease, "https://example.com")
            setting(self.folder, False)
            setting(self.folder, True)
            with self.assertRaises(BrowserError):
                self.controls.browser_snapshot(lease, False, None)
            self.assertIsNone(self.controls.browser_grant)
            runner.assert_called_once()
