"""Private MCP checks for the compact profile's native interaction flow."""

import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from desktop_smoke import Client, FixtureObserver
from p0_rollback_smoke import stage
from open_computeruse.application_policy import load_registered_apps, remember_application
from open_computeruse.background_worker import BackgroundError
from open_computeruse.batch_control import BatchControl
from open_computeruse.local_tools import WorkspaceFiles


class InteractionTests(unittest.TestCase):
    def test_native_click_wait_terminal_ocr_and_lease_expiry(self):
        with TemporaryDirectory() as folder, socket.socket() as listener:
            root = Path(folder)
            fixture = FixtureObserver()
            fixture.edit.update(name="Draft tab", automation_id="", control_type="TabItem", enabled=True)
            fixture.point_path = [fixture.edit.copy()]
            guard = Mock(healthy=True, interrupted=Event(), changed=Event())
            guard_context = Mock()
            guard_context.__enter__ = Mock(return_value=guard)
            guard_context.__exit__ = Mock(return_value=False)
            app = fixture.application_identity(fixture.editor)
            preferences = root / "desktop-applications.json"
            revision, _ = load_registered_apps(preferences)
            remember_application(preferences, app, previous_revision=revision)
            (root / "policy.json").write_text(json.dumps({
                "version": 1, "local_approval_mode": "policy_auto", "auto_approve_processes": ["Notepad.exe"],
            }), encoding="utf-8")
            listener.bind(("127.0.0.1", 0))
            listener.listen()

            def provider(operation, request, check, *, commit=None):
                check()
                self.assertEqual(request["runtime_id"], fixture.edit["runtime_id"])
                if operation == "foreground_describe":
                    return {**fixture.edit, "native": True}
                self.assertEqual(operation, "foreground_click")
                self.assertIsNotNone(commit)
                commit(lambda: None)
                fixture.editor["title"] = "Draft tab - Notepad"
                return {"delivered": True, "method": "Select"}

            def ocr(observer, hwnd, *, region, cancelled):
                self.assertEqual(region, [0, 0, 64, 32])
                return {"words": [{"text": "MCP-OCR-140"}], "coordinate_space": "screen_physical_pixels"}

            with (
                patch.dict(os.environ, {"GEMINI_MCP_TOOL_PROFILE": "full"}),
                patch.object(FixtureObserver, "ocr_window", ocr, create=True),
                patch.object(BatchControl, "start"),
                patch("open_computeruse.desktop.ForegroundGuard", return_value=guard_context),
                patch("open_computeruse.desktop.PHYSICAL_INPUTS", set()),
                patch("desktop_smoke.FixtureObserver", return_value=fixture),
                patch("open_computeruse.desktop.request_background", side_effect=provider) as worker,
                patch("open_computeruse.desktop.send_input") as send_input,
                patch("open_computeruse.desktop.confirm_application") as popup,
                stage(root, listener) as (state, port),
            ):
                client = Client(port, state.token())
                selected = client.tool("select_window", window=client.tool("list_windows")["windows"][0]["window"])
                lease = selected["lease"]
                selector = {"name": "Draft tab", "control_type": "TabItem"}
                result = client.tool("batch_actions", lease=lease, steps=[
                    {"action": "click_element", "selector": selector},
                    {"action": "wait_for", "title_contains": "Draft tab", "settle_ms": 0},
                    {"action": "verify_action", "selector": selector},
                    {"action": "read_window_ocr", "ocr_region": [0, 0, 64, 32]},
                ], post_observation={"mode": "none"})
                self.assertIsNone(result["failed_index"])
                self.assertEqual(result["completed_steps"][-1]["ocr"]["words"][0]["text"], "MCP-OCR-140")
                self.assertEqual(worker.call_count, 2)
                popup.assert_not_called()

                result = client.tool("batch_actions", lease=lease, steps=[
                    {"action": "verify_action", "selector": selector},
                    {"action": "verify_action", "selector": {"name": "__MCP_140_MISSING__"}},
                    {"action": "press_keys", "key": "ctrl+home"},
                ])
                self.assertEqual(result["failed_index"], 1)
                send_input.assert_not_called()

                def failed_delivery(operation, request, check, *, commit=None):
                    if operation == "foreground_click":
                        commit(lambda: None)
                        raise BackgroundError("action_outcome_unknown", "The provider timed out.")
                    return provider(operation, request, check, commit=commit)

                worker.side_effect = failed_delivery
                unknown = client.tool("click_element", lease=lease, selector=selector, denied=True)
                self.assertIn('"outcome":"unknown"', unknown["content"][0]["text"])
                send_input.assert_not_called()

                # A generic native OK button under an explicitly sensitive
                # window root must reach the original L3 approval gate, not L2.
                from open_computeruse.desktop import ActionRejected, Desktop
                fixture.edit.update(name="OK", control_type="Button")
                worker.side_effect = provider
                for title, root_label, expected_scope in (
                    ("Confirm payment", "Ordinary dialog", "sensitive_actions"),
                    ("Ordinary dialog", "Delete account", "destructive_delete"),
                ):
                    fixture.editor["title"] = title
                    fixture.point_path = [fixture.edit.copy(), {"runtime_id":[99], "control_type":"Window",
                                                               "name":root_label, "automation_id":""}]
                    worker.reset_mock()
                    with patch.object(Desktop, "_approve_window_action", autospec=True,
                                      side_effect=ActionRejected("Denied", code="approval_denied")) as gate:
                        denied = client.tool("click_element", lease=lease, selector={"name":"OK","control_type":"Button"},
                                             denied=True)
                        self.assertIn("approval_denied", denied["content"][0]["text"])
                    gate.assert_called_once()
                    self.assertEqual(gate.call_args.kwargs["high_risk_scope"], expected_scope)
                    self.assertEqual([call.args[0] for call in worker.call_args_list], ["foreground_describe"])

                # Recognized sensitive contexts without an exact existing scope,
                # and saturated labels with possibly lost sensitive suffixes,
                # fail before approval or commit.
                for title, root_label, root_id in (
                    ("Payment confirmation", "Ordinary dialog", ""),
                    ("Bank transfer", "Ordinary dialog", ""),
                    ("Ordinary dialog", "Bank transfer", ""),
                    ("Ordinary dialog", ("a"*256 + " payment")[:256], ""),
                    ("Ordinary dialog", "Ordinary root", ("a"*128 + "Payment")[:128]),
                    (("a"*256 + " payment")[:256], "Ordinary dialog", ""),
                ):
                    fixture.editor["title"] = title
                    fixture.point_path = [fixture.edit.copy(), {"runtime_id":[99], "control_type":"Window",
                                                               "name":root_label, "automation_id":root_id}]
                    worker.reset_mock()
                    with patch.object(Desktop, "_approve_window_action", autospec=True, return_value=None) as gate:
                        denied = client.tool("click_element", lease=lease, selector={"name":"OK","control_type":"Button"},
                                             denied=True)
                        self.assertIn("unsupported_control", denied["content"][0]["text"])
                    gate.assert_not_called()
                    self.assertEqual([call.args[0] for call in worker.call_args_list], ["foreground_describe"])
                send_input.assert_not_called()
                client.tool("end_desktop_session", desktop_session=selected["desktop_session"])
                expired = client.tool("observe_window", lease=lease, denied=True)
                self.assertIn("[LEASE_EXPIRED]", expired["content"][0]["text"])
                self.assertNotIn(lease, expired["content"][0]["text"])

    def test_workspace_writes_only_to_the_explicit_mount(self):
        from open_computeruse.desktop import ActionRejected
        from open_computeruse.local_policy import LocalPolicy

        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            mount = root / "write"
            mount.mkdir()
            desktop = Mock()
            desktop.local_policy.return_value = LocalPolicy("policy_auto", allowed_write_dirs=frozenset({mount}))
            files = WorkspaceFiles(root / "state" / "workspace", desktop, mounts={"test": str(mount)})
            with patch("open_computeruse.local_tools._resolved_roots", return_value=(root, [mount], [], [])):
                files.write("test", "check.txt", "中文", "create", "task")
                files.write("test", "check.txt", " + ASCII", "append", "task")
                self.assertEqual((mount / "check.txt").read_text(encoding="utf-8"), "中文 + ASCII")
                files.write("test", "check.txt", "new", "overwrite", "task")
                self.assertEqual((mount / "check.txt").read_text(encoding="utf-8"), "new")
                with self.assertRaises(ActionRejected) as denied:
                    files.write("outside", "check.txt", "blocked", "create", "task")
                self.assertEqual(denied.exception.code, "FILE_PATH_DENIED")
                with self.assertRaises(ActionRejected):
                    files.write("test", "../check.txt", "blocked", "create", "task")
