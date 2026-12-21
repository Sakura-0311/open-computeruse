import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import uuid

from open_computeruse.browser import BrowserError
from open_computeruse.ego_backend import EgoReadOnlyBrowser, EgoManualReadBrowser, manual_host, enabled_generation, SETTINGS_FILE, PROBE_URL, MANUAL_PREFIX, FIXTURE_TEXT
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
        self.controls._builtin_browser = fixture.browser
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


    def test_observe_gate_before_vendor_operation_and_close_restores_builtin(self):
        setting(self.folder)
        events = []
        def vendor(*args, **kwargs):
            events.append("vendor")
            return 'OCU_EGO_RESULT:{"fixture":true}'
        with patch.object(self.controls, "_browser_observation", side_effect=lambda session: events.append("observe")), \
             patch.object(EgoReadOnlyBrowser, "_run", side_effect=vendor):
            self.controls.start_browser(url=PROBE_URL, include_snapshot=True)
            self.assertEqual(events[:2], ["observe", "vendor"])
            self.controls._release_browser()
        setting(self.folder, False)
        self.assertIs(self.controls.browser, self.controls._builtin_browser)
        with patch.object(self.controls, "start_browser", side_effect=RuntimeError("builtin-path")):
            with self.assertRaisesRegex(RuntimeError, "builtin-path"):
                self.controls.browser_session_batch(None, [{"action": "snapshot"}])

    def test_manual_receipt_is_preapproved_then_handed_off(self):
        setting(self.folder)
        route = MANUAL_PREFIX + "example.com"
        with patch("open_computeruse.ego_backend.validate_public_browser_host"), \
             patch.object(EgoManualReadBrowser, "_run", side_effect=[
                 'OCU_EGO_RESULT:{"space_id":123,"handed":true}',
                 'OCU_EGO_RESULT:{"origin":"https://example.com","title":"Example site"}',
             ]) as runner:
            result = self.controls.start_browser(url=route)
            self.assertTrue(result["paused"])
            self.assertTrue(result["metadata_only"])
            self.assertNotIn("snapshot", result)
            lease = result["lease"]
            with self.assertRaises(BrowserError):
                self.controls.browser_snapshot(lease, False, None)
            with patch.object(self.controls.desktop, "approve") as approve:
                outcome = self.controls.browser_handoff(lease, resume=True)
                self.assertEqual(approve.call_args.kwargs["risk"], "L3")
            self.assertEqual(outcome["snapshot"]["url"], "https://example.com")
            self.assertEqual(outcome["snapshot"]["title"], "Example site")
            self.assertEqual(outcome["snapshot"]["accessibility_tree"], "")
            self.assertEqual(outcome["snapshot"]["elements"], [])
            first, second = (call.args[0] for call in runner.call_args_list)
            self.assertIn("createTaskSpace", first)
            self.assertIn("takeOverTaskSpace", second)
            self.assertIn("task.spaceId !== 123", second)
            self.assertIn("location.hostname", second)
            self.assertIn("await task.handOff()", second)
            self.assertNotIn(".goto(", first + second)
            self.assertNotIn(".snapshot(", first + second)
            self.assertNotIn("listTaskSpaces", first + second)
            setting(self.folder, False)
            with self.assertRaises(BrowserError):
                self.controls.browser_snapshot(lease, False, None)
            self.assertIsNone(self.controls.browser_grant)
            self.assertEqual(runner.call_count, 2)  # disabling never reclaims a user-controlled Space


class ManualGuardTests(TestCase):
    def test_exact_host_input(self):
        self.assertEqual(manual_host(MANUAL_PREFIX + "example.com", ["example.com"]), "example.com")
        for bad in ("evil.example", "example.com/path", "example.com?token=hidden", "EXAMPLE.COM", "127.0.0.1"):
            with self.subTest(bad=bad), self.assertRaises(BrowserError):
                manual_host(MANUAL_PREFIX + bad, ["example.com"])

    def test_owner_cancelled_during_process_poll_terminates_client(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            gen = setting(path)
            calls = []
            def check():
                calls.append(1)
                if len(calls) >= 3:
                    raise BrowserError("revoked", code="ego_revoked")
            probe = EgoReadOnlyBrowser(path, Mock(), gen, check)
            probe._generation = gen
            proc = Mock()
            proc.poll.return_value = None
            proc.communicate.side_effect = [subprocess.TimeoutExpired("fixture", .25), (b"", None)]
            with patch("open_computeruse.ego_backend.signed_vendor_cli", return_value=Path("fixture.exe")), \
                 patch("open_computeruse.ego_backend.subprocess.Popen", return_value=proc):
                with self.assertRaisesRegex(BrowserError, "revoked"):
                    probe._run("fixed fixture")
            proc.kill.assert_called_once()
