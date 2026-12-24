from hashlib import sha256
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sys
import unittest
from open_computeruse.scope_store import Scope, ScopeStore
from unittest import TestCase
from unittest.mock import Mock, patch

from open_computeruse.local_tools import powershell, PS_COMMANDS
from open_computeruse.scope_auth import ScopedActions
from open_computeruse.input_devices import ActionRejected

class FixedDiagnosticScopeTests(TestCase):
    def fixture(self):
        desktop = Mock()
        desktop.authorize_mcp_action.return_value = "session"
        scoped = Mock()
        scoped.full_access = None
        scoped.existing_mcp_task.return_value = "session"
        return desktop, scoped

    def test_exact_typed_operations_are_script_bound_observations(self):
        desktop, scoped = self.fixture()
        with patch("open_computeruse.local_tools.run_fixed_diagnostic", return_value=(0, b"test")) as run:
            boundaries = []
            for operation in PS_COMMANDS:
                self.assertEqual(powershell(desktop, operation, True)["value"], "test")
                source, statement = run.call_args.args
                self.assertEqual(statement, PS_COMMANDS[operation].encode("ascii"))
                self.assertTrue(source.endswith(" -Operation " + operation))
                args, kwargs = desktop.authorize_mcp_action.call_args
                boundary = kwargs["boundary"]
                self.assertEqual(boundary, "fixed-diagnostic:" + operation + ":" +
                                 sha256(source.encode("utf8") + b"\0" + statement).hexdigest())
                ScopedActions._mcp_scope(scoped, *args, None, None, boundary, False)
                a, kw = scoped._authorize_scope.call_args
                self.assertEqual(a[0], "observe")
                self.assertEqual(kw["risk"], "L1")
                self.assertEqual(kw["boundary"], boundary)
                boundaries.append(boundary)
            self.assertNotEqual(*boundaries)

    def test_disallowed_inputs_never_approved_or_run(self):
        desktop, scoped = self.fixture()
        with patch("open_computeruse.local_tools.run_fixed_diagnostic") as run:
            for operation, kwargs in (("version; anything", {}), ("version", {"pid": 1}),
                                      ("utc_time", {"service": "a"}), ("unknown", {})):
                with self.subTest(operation=operation), self.assertRaises(ActionRejected):
                    powershell(desktop, operation, True, **kwargs)
            run.assert_not_called()
            desktop.authorize_mcp_action.assert_not_called()

    def test_unbound_or_wrong_operation_remains_l3(self):
        _, scoped = self.fixture()
        for capability, details, boundary, always in (
            ("powershell_diagnostics", "version", "", False),
            ("powershell_diagnostics", "version", "fixed-diagnostic:utc_time:" + "a"*64, False),
            ("powershell_diagnostics", "unknown", "fixed-diagnostic:unknown:"+"a"*64, False),
            ("powershell_diagnostics", "version", "fixed-diagnostic:version:"+"a"*64, True),
            ("app_launch", "version", "fixed-diagnostic:version:"+"a"*64, False),
            ("browser_download", "version", "fixed-diagnostic:version:"+"a"*64, False),
        ):
            with self.subTest(capability=capability, boundary=boundary):
                ScopedActions._mcp_scope(scoped, "session", capability, "action", "target", details,
                                         None, None, boundary, always)
                self.assertEqual(scoped._authorize_scope.call_args.kwargs["risk"], "L3")

    @unittest.skipUnless(os.name == "nt", "DPAPI store on Windows")
    def test_persistence_is_exact_and_revocable(self):
        with TemporaryDirectory() as tmp:
            store = ScopeStore(Path(tmp))
            store.manage("enable")
            scope = Scope(str(Path(sys.executable).resolve()), "a"*64, "observe", "L1",
                          "MCP synthetic verified generation", "fixed-diagnostic:version:"+"b"*64)
            def resolve(target, duration, target_store=store):
                return target_store.resolve(target, "session", lambda _: duration, lambda: None, "fixture")
            original = resolve(scope, "30d")
            self.assertEqual(original["id"], resolve(scope, None, ScopeStore(Path(tmp)))["id"])
            for changed in (replace(scope, boundary="fixed-diagnostic:utc_time:"+"b"*64),
                            replace(scope, boundary="fixed-diagnostic:version:"+"c"*64),
                            replace(scope, source="MCP different verified generation"),
                            replace(scope, risk="L3", action="command")):
                with self.assertRaises(PermissionError):
                    resolve(changed, None)
            store.manage("revoke", original["id"])
            with self.assertRaises(PermissionError):
                resolve(scope, None)
