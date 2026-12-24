"""Offline assertions for the pinned Registry and independent verification."""
import copy
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_registry_release", ROOT / "scripts/verify_registry_release.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class RegistryVerificationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((ROOT/"server.json").read_text(encoding="utf-8"))
        self.version = self.manifest["version"]
        self.response = {"server": copy.deepcopy(self.manifest), "_meta": {
            "io.modelcontextprotocol.registry/official": {"status": "active"}}}

    def test_exact_public_get(self):
        with patch.object(checker, "urlopen", return_value=io.BytesIO(json.dumps(self.response).encode())) as read:
            checker.verify(self.manifest, self.version)
            read.assert_called_once_with(
                "https://registry.modelcontextprotocol.io/v0.1/servers/io.github.Sakura-0311%2Fopen-computeruse/versions/" + self.version,
                timeout=15)

    def test_reject_wrong_service_version_package_and_status(self):
        cases = [("name", "wrong"), ("version", "0.0.0"), ("packages", [])]
        for key, value in cases:
            with self.subTest(key=key):
                data = copy.deepcopy(self.response)
                data["server"][key] = value
                with self.assertRaises(ValueError):
                    checker.verify_response(data, checker.expected_identity(self.manifest, self.version))
        data = copy.deepcopy(self.response)
        data["server"]["packages"][0]["version"] = "0.0.0"
        with self.assertRaises(ValueError):
            checker.verify_response(data, checker.expected_identity(self.manifest, self.version))
        data = copy.deepcopy(self.response)
        data["_meta"]["io.modelcontextprotocol.registry/official"]["status"] = "deleted"
        with self.assertRaises(ValueError):
            checker.verify_response(data, checker.expected_identity(self.manifest, self.version))
        with self.assertRaises(ValueError):
            checker.expected_identity(self.manifest, "latest")

    def test_retry_and_fail_closed(self):
        with patch.object(checker, "urlopen", side_effect=OSError("offline")) as read, patch.object(checker.time, "sleep"):
            with self.assertRaises(RuntimeError):
                checker.verify(self.manifest, self.version, attempts=3)
            self.assertEqual(read.call_count, 3)

    def test_pin_checked_before_extraction_and_login(self):
        workflow = (ROOT/".github/workflows/release.yml").read_text(encoding="utf-8").split("  publish-mcp-registry:", 1)[1]
        self.assertNotIn("releases/latest", workflow)
        self.assertIn("releases/download/v1.8.41/mcp-publisher_linux_amd64.tar.gz", workflow)
        self.assertIn("19c312e8ca959461cdcd66dd64439a0cbfba0ba0ad546faf9ab2b69d66955821", workflow)
        self.assertLess(workflow.index("sha256sum --check --strict"), workflow.index("tar -xzf"))
        self.assertLess(workflow.index("mcp-publisher publish"), workflow.rindex("verify_registry_release.py"))
        self.assertLess(workflow.index("--manifest-only"), workflow.index("mcp-publisher login"))
