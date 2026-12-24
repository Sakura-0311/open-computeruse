"""Offline pure-logic and source checks; no native capture, shell, or daemon."""
import ast
import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]

def module(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))

def extract_method(tree, class_name, method):
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    return next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == method)

class MacPrivacyContractTests(unittest.TestCase):
    def test_cleanup_is_lease_local_and_does_not_return_protected_state(self):
        tree = module("src/open_computeruse/desktop.py")
        class PermissionDenied(RuntimeError):
            pass
        ns = {"MacOSPermissionError": PermissionDenied}
        nodes = [extract_method(tree, "Desktop", name) for name in
                 ("_discard_observation_cache", "_guard_mac_observation")]
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<pure-cache-methods>", "exec"), ns)
        for result in ({"password_protected": True}, PermissionDenied("denied")):
            grant = SimpleNamespace(observation="old", semantic_observation="old", uia_snapshot="old")
            other = SimpleNamespace(observation="other")
            cleared = []
            dummy = SimpleNamespace(authorizations=SimpleNamespace(lock=RLock(), grants={"a": grant, "b": other}),
                                    uia_delta_cache=SimpleNamespace(clear_lease=cleared.append))
            dummy._discard_observation_cache = lambda lease: ns["_discard_observation_cache"](dummy, lease)
            def observe():
                if isinstance(result, Exception):
                    raise result
                return result
            with self.assertRaises(PermissionDenied):
                ns["_guard_mac_observation"](dummy, "a", observe)
            self.assertEqual((grant.observation, grant.semantic_observation, grant.uia_snapshot), (None, None, None))
            self.assertEqual(cleared, ["a"])
            self.assertEqual(other.observation, "other")
            self.assertEqual(ns["_guard_mac_observation"](dummy, "a", lambda: {"safe": True}), {"safe": True})

    def test_process_environments_are_explicit_allowlists(self):
        shell = extract_method(module("src/open_computeruse/full_access_shell.py"), "MacShellPool", "run")
        capture = extract_method(module("src/open_computeruse/macos_backend.py"), "MacOSBackend", "screenshot")
        for node in (shell, capture):
            comprehensions = [n for n in ast.walk(node) if isinstance(n, ast.DictComp)
                              and isinstance(n.value, ast.Subscript)
                              and ast.unparse(n.value.value) == "os.environ"]
            self.assertEqual(len(comprehensions), 1)
            allowed = ast.literal_eval(comprehensions[0].generators[0].iter)
            self.assertTrue(set(allowed) <= {"HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "TERM", "LANG", "LC_ALL"})
            self.assertNotIn("os.environ.copy()", ast.unparse(node))

    def test_shutdown_is_unconfirmed_not_stopped(self):
        swift = ROOT / "macos/GeminiMCPApp/Sources"
        launcher = (swift / "GeminiMCPCore/DaemonLauncher.swift").read_text(encoding="utf-8")
        menu = (swift / "GeminiMCPApp/MenuBarView.swift").read_text(encoding="utf-8")
        self.assertIn("shutdownUnconfirmed = true", launcher)
        self.assertIn("&& !shutdownUnconfirmed", launcher)
        self.assertIn("guard st.ok else", launcher)
        self.assertIn("if launcher.quitNeedsWarning", menu)
        self.assertIn("guard warning.runModal() == .alertFirstButtonReturn else { return }", menu)
        self.assertIn('localization.string("mac.status.unknown")', menu)
        for f in (ROOT / "desktop/locales").glob("*.json"):
            data = json.loads(f.read_text(encoding="utf-8"))
            for key in ("mac.status.shutdown_unknown", "mac.status.shutdown_unconfirmed", "mac.status.unknown"):
                self.assertTrue(data[key])

if __name__ == "__main__":
    unittest.main()
