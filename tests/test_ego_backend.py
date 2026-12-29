import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import uuid
import re

from open_computeruse.browser import BrowserError
from open_computeruse.ego_backend import EgoReadOnlyBrowser, enabled_generation, SETTINGS_FILE, PROBE_URL, MANUAL_PREFIX, FIXTURE_TEXT, signed_vendor_cli, verified_fixture_receipt, FRAME, CLOSE_FRAME
import test_isolated_browser_flow as fixtures


def setting(folder, enabled=True, generation=None):
    generation = generation or str(uuid.uuid4())
    (folder / SETTINGS_FILE).write_text(json.dumps({"schema": 1, "enabled": enabled, "risk_acknowledged": enabled, "generation": generation}), encoding="utf-8")
    return generation


def receipt_lines(name, sid=17):
    read = FRAME + json.dumps({"fixture": True, "space_id": sid, "space_name": name}, separators=(",", ":"))
    close = CLOSE_FRAME + json.dumps({"space_id": sid, "space_name": name, "closed": True,
        "closed_labels": ["p1"], "kept_labels": [], "preserved_unmanaged": 0}, separators=(",", ":"))
    footer = f'[{sid} {json.dumps(name)} closed]'
    return read,close,footer


def vendor_receipt(script):
    match = re.search(r'createTaskSpace\(("OCU synthetic probe [0-9a-f]+")\)', script)
    name = json.loads(match.group(1))
    return ('\n'.join(receipt_lines(name)), '')


class EgoReceiptTests(TestCase):
    def test_exact_order_identity_and_structured_close(self):
        name = "OCU synthetic probe 123"
        read, closed, footer = receipt_lines(name)
        valid = '\n'.join([read, closed, footer])
        verified_fixture_receipt((valid, ''), name)
        verified_fixture_receipt(('', valid), name)
        verified_fixture_receipt(('', '\n'.join([read, closed])), name)
        for streams in ((valid, valid), (read, '\n'.join([closed,footer])), (valid, 'prefix '+read), ('', ''), (valid,footer.replace('closed','finished')), ('\n'.join([read,closed]), footer)):
            with self.subTest(streams=streams), self.assertRaises(BrowserError):
                verified_fixture_receipt(streams,name)
        for lines in ([read], [read, closed, footer.replace('closed','finished')],
                      [read, closed, footer.replace('17','18')], [read, closed, footer.replace('123','456')],
                      [closed, read, footer], [read, read, closed, footer], [read, closed, closed, footer], [read, closed, 'prefix '+read,footer], [read,footer,closed],
                      ['prefix '+read, closed, footer], [read+' extra', closed, footer],
                      [read, closed.replace('true','false'), footer], [read, closed.replace('"p1"','"p2"'), footer],
                      [read, closed.replace('"kept_labels":[]','"kept_labels":["p2"]'), footer],
                      [read, closed.replace('"preserved_unmanaged":0','"preserved_unmanaged":1'), footer],
                      [read, closed.replace('"space_id":17','"space_id":18'), footer],
                      [read, closed.replace('probe 123','probe 456'), footer],
                      [read.replace('probe 123','probe 456'),closed,footer]):
            with self.subTest(case=lines), self.assertRaises(BrowserError):
                verified_fixture_receipt(('\n'.join(lines), ''),name)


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

    def test_full_access_instance_resolves_parent_and_rejects_zero_generation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "OpenComputerUse-FullAccess"
            instance = root / uuid.uuid4().hex
            instance.mkdir(parents=True)
            self.assertEqual(setting(root), enabled_generation(instance))
            setting(instance)
            setting(root, False)
            self.assertIsNone(enabled_generation(instance))
            (root / SETTINGS_FILE).write_text(json.dumps({
                "schema": 1, "enabled": True, "risk_acknowledged": True,
                "generation": str(uuid.UUID(int=0))}), encoding="utf-8")
            self.assertIsNone(enabled_generation(instance))
            self.assertIsNone(enabled_generation(root))

    def test_probe_exact_fixture_no_agent_input_and_immediate_revoke(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            gen = setting(path)
            probe = EgoReadOnlyBrowser(path, Mock(), gen)
            with patch.object(probe, "_run", side_effect=vendor_receipt) as runner:
                self.assertEqual(probe.start()["backend"], "egolite_synthetic_read_only")
                script = runner.call_args.args[0]
                self.assertIn("createTaskSpace", script)
                self.assertIn("task.finish", script)
                self.assertIn("page.openedBy !== 'agent'", script)
                self.assertIn("await task.pages()", script)
                self.assertIn("pages.length !== 1", script)
                self.assertNotIn("task.page('p1')", script)
                self.assertIn("page.targetId !== targetId", script)
                self.assertIn("typeof targetId !== 'string'", script)
                self.assertLess(script.index("verifyPage();"), script.index("page.goto("))
                self.assertIn("const snapshot = await page.snapshot();\n verifyPage();", script)
                self.assertLess(script.index(FRAME), script.index("task.finish"))
                self.assertLess(script.index("task.finish"), script.index(CLOSE_FRAME))
                self.assertIn("closed.closedSpace !== true", script)
                self.assertIn("closed.closedManagedLabels[0] !== 'p1'", script)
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
        with patch.object(EgoReadOnlyBrowser, "_run", side_effect=vendor_receipt) as runner:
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
            return vendor_receipt(args[0])
        with patch.object(self.controls, "_browser_observation", side_effect=lambda session, browser, **kwargs: events.append("observe")), \
             patch.object(EgoReadOnlyBrowser, "_run", side_effect=vendor):
            self.controls.start_browser(url=PROBE_URL, include_snapshot=True)
            self.assertEqual(events[:2], ["observe", "vendor"])
            self.controls._release_browser()
        setting(self.folder, False)
        self.assertIs(self.controls.browser, self.controls._builtin_browser)
        with patch.object(self.controls, "start_browser", side_effect=RuntimeError("builtin-path")):
            with self.assertRaisesRegex(RuntimeError, "builtin-path"):
                self.controls.browser_session_batch(None, [{"action": "snapshot"}])

    def test_manual_read_blocked_before_any_vendor_operation(self):
        route = MANUAL_PREFIX + "example.com"
        with patch.object(EgoReadOnlyBrowser, "_run") as runner:
            with self.assertRaisesRegex(BrowserError, "Enable EgoLite"):
                self.controls.start_browser(url=route)
            setting(self.folder)
            with self.assertRaisesRegex(BrowserError, "real website navigation and metadata are unavailable"):
                self.controls.start_browser(url=route)
            runner.assert_not_called()


class ManualGuardTests(TestCase):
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

    def test_cancel_cleanup_never_reattaches_by_name(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            gen = setting(path)
            probe = EgoReadOnlyBrowser(path, Mock(), gen)
            with patch.object(probe, "_run", side_effect=BrowserError("revoked")) as runner:
                with self.assertRaisesRegex(BrowserError, "revoked"):
                    probe.start()
                runner.assert_called_once()
                self.assertIsNone(probe._space)


class VendorSignatureTests(TestCase):
    @skipUnless(os.name == "nt", "Windows signature command")
    def test_explicit_trusted_system_security_module_and_fail_closed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = root / "Citro Labs" / "ego lite" / "Application" / "0.6.5.39" / "ego-browser.exe"
            cli.parent.mkdir(parents=True)
            cli.touch()
            with patch.dict(os.environ, {"ProgramW6432": str(root), "PSModulePath": "inherited-untrusted"}), \
                 patch("open_computeruse.ego_backend.subprocess.run") as run:
                run.return_value.returncode = 0
                self.assertEqual(signed_vendor_cli(), cli)
                args, kwargs = run.call_args
                ps = Path(args[0][0])
                modules = ps.parent / "Modules"
                self.assertEqual(kwargs["env"]["PSModulePath"], str(modules))
                self.assertEqual(kwargs["env"]["OCU_SECURITY_MODULE_PATH"], str(modules / "Microsoft.PowerShell.Security" / "Microsoft.PowerShell.Security.psd1"))
                command = args[0][-1]
                self.assertIn("$ErrorActionPreference='Stop'", command)
                self.assertIn("Import-Module $env:OCU_SECURITY_MODULE_PATH", command)
                self.assertIn(r"Microsoft.PowerShell.Security\Get-AuthenticodeSignature", command)
                self.assertIn("$s.Status -ne 'Valid'", command)
                self.assertIn(r"^CN=CITRO LABS PTE\. LIMITED(?:,|$)", command)
                run.return_value.returncode = 1
                with self.assertRaisesRegex(BrowserError, "signature was not verified"):
                    signed_vendor_cli()
                self.assertEqual(run.call_count, 2)  # no fallback validation

    @skipUnless(os.name == "nt", "Windows version gate")
    def test_accepts_0_6_5_39_plus_in_0_6_series_and_rejects_older(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            newer = root / "Citro Labs" / "ego lite" / "Application" / "0.6.6.28" / "ego-browser.exe"
            newer.parent.mkdir(parents=True)
            newer.touch()
            with patch.dict(os.environ, {"ProgramW6432": str(root)}), \
                 patch("open_computeruse.ego_backend.subprocess.run") as run:
                run.return_value.returncode = 0
                self.assertEqual(signed_vendor_cli(), newer)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            older = root / "Citro Labs" / "ego lite" / "Application" / "0.6.5.38" / "ego-browser.exe"
            older.parent.mkdir(parents=True)
            older.touch()
            with patch.dict(os.environ, {"ProgramW6432": str(root)}), \
                 patch("open_computeruse.ego_backend.subprocess.run") as run:
                with self.assertRaisesRegex(BrowserError, "not verified"):
                    signed_vendor_cli()
                run.assert_not_called()
