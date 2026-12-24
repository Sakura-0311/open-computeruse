"""Real Desktop constructor and console-management path, isolated synthetic state."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from open_computeruse.desktop import Desktop
from open_computeruse.full_access import FullAccess
from open_computeruse.scope_store import Scope
from open_computeruse.state import dpapi
from open_computeruse.state_migration import NEW_APP_DIR_NAME, NEW_FULL_ACCESS_DIR_NAME

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows scope store and DPAPI")
class RuntimeScopeModeTests(unittest.TestCase):
    def test_full_console_manager_and_runtime_share_persistent_root_not_safe_override(self):
        with tempfile.TemporaryDirectory(prefix="ocu-mode-routing-") as tmp:
            root = Path(tmp).resolve()
            env = {"LOCALAPPDATA": str(root), "APPDATA": str(root),
                   "GEMINI_MCP_STATE_DIR": str(root / "safe-override")}
            with patch.dict(os.environ, env):
                safe_root = root / "safe-override"
                full_root = root / NEW_FULL_ACCESS_DIR_NAME
                instance_a = full_root / "fixture-a"
                instance_b = full_root / "fixture-b"
                def desktop(full=None, instance=None):
                    policy = (instance or safe_root) / "desktop-authorization.json"
                    return Desktop(Mock(), threading.Event(), threading.Event(), policy, full_access=full)

                def manage(folder, operation):
                    # Match ApprovalScopeSettings.GrantsForMode's child override.
                    result = subprocess.run([sys.executable, str(ROOT / "desktop" / "approval_settings.py"), "grants"],
                        input=json.dumps({"operation": operation, "id": None}),
                        env={**os.environ, "GEMINI_MCP_STATE_DIR": str(folder)},
                        capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    return json.loads(result.stdout)

                full_a = desktop(FullAccess("fixture-a", "synthetic"), instance_a)
                full_b = desktop(FullAccess("fixture-b", "synthetic"), instance_b)
                safe = desktop()
                self.assertEqual(safe.scopes.folder, safe_root)
                self.assertEqual(full_a.scopes.folder, full_root)
                self.assertEqual(full_b.scopes.folder, full_root)
                self.assertNotEqual(full_a.scopes.folder, instance_a)
                self.assertFalse(safe.scopes.enabled)
                self.assertFalse(full_a.scopes.enabled)
                self.assertTrue(manage(full_root, "enable")["enabled"])
                self.assertTrue(full_a.scopes.enabled)
                self.assertTrue(full_b.scopes.enabled)
                self.assertFalse(safe.scopes.enabled)

                now = int(time.time())
                rule = dict(id="a" * 32, action="command", source="full-access-local_http",
                            max_risk="L3", duration="forever", created=now, expires=None)
                full_a.scopes.console_pregrants.path.write_bytes(dpapi(json.dumps({
                    "version": 1, "revision": "b" * 32, "rules": [rule]}).encode(), protect=True))
                scope = Scope(str(Path(sys.executable).resolve()), "c" * 64, "command", "L3", "MCP synthetic fixture")
                prompt = Mock(return_value="once")
                receipt = full_b.scopes.resolve(scope, "fixture", prompt, Mock(), "synthetic command",
                                                console_source="full-access-local_http")
                self.assertEqual(receipt["duration"], "console_pregrant")
                prompt.assert_not_called()
                self.assertTrue(full_a.scopes.valid(receipt))
                self.assertTrue(manage(safe_root, "enable")["enabled"])
                self.assertIsNone(safe.scopes.console_pregrants.match("command", "full-access-local_http", "L3", time.time()))
                self.assertTrue(full_b.scopes.valid(receipt))
                self.assertFalse(manage(full_root, "disable")["enabled"])
                self.assertFalse(full_a.scopes.valid(receipt))
                self.assertTrue(safe.scopes.enabled)
                self.assertTrue(manage(full_root, "enable")["enabled"])
                self.assertIsNone(full_b.scopes.console_pregrants.match("command", "full-access-local_http", "L3", time.time()))
                self.assertFalse(full_b.scopes.valid(receipt))

            # No override remains: the ordinary Desktop chooses its standard root.
            env.pop("GEMINI_MCP_STATE_DIR")
            with patch.dict(os.environ, env):
                os.environ.pop("GEMINI_MCP_STATE_DIR", None)
                safe_default = Desktop(Mock(), threading.Event(), threading.Event(), root / "desktop-authorization.json")
                self.assertEqual(safe_default.scopes.folder, root / NEW_APP_DIR_NAME)
                self.assertNotEqual(safe_default.scopes.folder, full_root)
