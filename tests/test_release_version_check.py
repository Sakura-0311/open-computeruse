"""Release version check is intentionally read-only and rejects independent drift."""
import importlib.util
from pathlib import Path
import plistlib
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_release_version", ROOT / "scripts/check_release_version.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
EXPECTED = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
OTHER = "99.99.99"


class ReleaseVersionTest(unittest.TestCase):
    def test_current_checkout(self):
        self.assertEqual(gate.VersionCheck(ROOT, EXPECTED).source(), [])
        self.assertTrue(gate.VersionCheck(ROOT, OTHER).source())

    def test_each_independent_release_version_rejected(self):
        fields = {
            "pyproject.toml": f'version = "{EXPECTED}"',
            "uv.lock": f'version = "{EXPECTED}"',
            "server.json": f'"version": "{EXPECTED}"',
            "src/open_computeruse/__init__.py": f'VERSION = "{EXPECTED}"',
            "desktop/AssemblyInfo.cs": f'AssemblyFileVersion("{EXPECTED}.0")',
            "desktop/application.manifest": f'version="{EXPECTED}.0"',
            "desktop/AcpAgentClient.cs": f'"version","{EXPECTED}"',
            "desktop/LocalAgentConnector.cs": f'\\"version\\":\\"{EXPECTED}\\"',
            "desktop/TextPlanner.cs": f'version = "{EXPECTED}"',
            "dsh_host/package.json": f'"version": "{EXPECTED}"',
            "dsh_host/ocu-install.psm1": f'UserAgent.ParseAdd(\'OpenComputerUse-DSH-Installer/{EXPECTED}\')',
            "dsh_host/locale/en-US.json": f'v{EXPECTED}',
            "dsh_host/README.md": f'dsh-sidekick@{EXPECTED}',
            "docs/dsh-host-companion.md": f'dsh-sidekick-{EXPECTED}.tgz',
            "dsh_host/test/installer.fixture.ps1": f'Open-Computer-Use-v{EXPECTED}',
            "README.md": f'/releases/download/v{EXPECTED}/',
            "README.zh-CN.md": f'/Open-Computer-Use-v{EXPECTED}-',
            "docs/locales/README.zh-TW.md": f'(v{EXPECTED})',
            ".github/workflows/release.yml": f"What's new in v{EXPECTED}",
        }
        for path, fragment in fields.items():
            with self.subTest(path=path):
                check = gate.VersionCheck(ROOT, EXPECTED)
                real = check.text
                self.assertIn(fragment, real(path))
                with patch.object(check, "text", side_effect=lambda query, path=path, fragment=fragment:
                                  real(query).replace(fragment, fragment.replace(EXPECTED, OTHER), 1)
                                  if query == path else real(query)):
                    self.assertTrue(check.source(), path)

    def test_missing_hardcoded_version_fails_not_silently_ignored(self):
        check = gate.VersionCheck(ROOT, EXPECTED)
        real = check.text
        with patch.object(check, "text", side_effect=lambda query: "" if query == "desktop/AcpAgentClient.cs" else real(query)):
            self.assertTrue(check.source())

    def test_optional_npm_lock_is_checked_when_present(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dsh_host").mkdir()
            (root / "dsh_host/package-lock.json").write_text(
                '{"lockfileVersion":3,"version":"' + EXPECTED + '","packages":{"":{"version":"' + OTHER + '"}}}',
                encoding="utf-8")
            check = gate.VersionCheck(root, EXPECTED)
            reference = gate.VersionCheck(ROOT, EXPECTED)
            real = check.text
            with patch.object(check, "text", side_effect=lambda query:
                              real(query) if query == "dsh_host/package-lock.json" else reference.text(query)):
                self.assertEqual(len(check.source()), 1)
                self.assertIn("packages[''].version", check.errors[0])

    def test_macos_artifact_bundle_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            name = "Open-Computer-Use-v" + EXPECTED + "-macOS-Beta"
            path = Path(directory) / (name + ".zip")
            for value, should_pass in ((EXPECTED, True), (OTHER, False)):
                with ZipFile(path, "w") as archive:
                    archive.writestr(name + "/Open Computer Use.app/Contents/Info.plist", plistlib.dumps({
                        "CFBundleShortVersionString": EXPECTED, "CFBundleVersion": value,
                    }))
                check = gate.VersionCheck(ROOT, EXPECTED)
                check.macos_zip(path)
                self.assertEqual(not check.errors, should_pass)
    def test_canonical_product_name_constant_and_source(self):
        self.assertEqual(gate.PRODUCT_NAME, "opencomputeruse Console")
        self.assertEqual(gate.VersionCheck(ROOT, EXPECTED).source(), [])

    def test_assembly_product_and_installer_product_name_strict(self):
        product_literal = 'AssemblyProduct("' + gate.PRODUCT_NAME + '")'
        installer_literal = "$ver.ProductName -cne '" + gate.PRODUCT_NAME + "'"
        for field, fragment, replacement in (
            ("desktop/AssemblyInfo.cs", product_literal, 'AssemblyProduct("Open Computer Use Console")'),
            (
                "dsh_host/ocu-install.psm1",
                installer_literal,
                "($ver.ProductName -cne 'opencomputeruse Console' -or $ver.ProductName -cne 'Open Computer Use Console')",
            ),
            (
                "dsh_host/ocu-install.psm1",
                installer_literal,
                "$ver.ProductName -cne 'Open Computer Use Console'",
            ),
        ):
            with self.subTest(field=field, replacement=replacement):
                check = gate.VersionCheck(ROOT, EXPECTED)
                real = check.text
                self.assertIn(fragment, real(field))
                with patch.object(check, "text", side_effect=lambda query, field=field, replacement=replacement:
                                  real(query).replace(fragment, replacement, 1)
                                  if query == field else real(query)):
                    self.assertTrue(check.source(), field)
                    self.assertTrue(any("ProductName" in error or "AssemblyProduct" in error for error in check.errors))

    def test_windows_exe_gate_rejects_legacy_or_empty_product_name(self):
        import json
        import sys
        from types import SimpleNamespace
        if sys.platform != "win32":
            self.skipTest("--windows-exe gate requires Windows")
        with tempfile.TemporaryDirectory() as directory:
            dummy = Path(directory) / "opencomputeruse.exe"
            dummy.write_bytes(b"MZ")
            for product_name, expected_ok in (
                (gate.PRODUCT_NAME, True),
                ("Open Computer Use Console", False),
                ("", False),
            ):
                check = gate.VersionCheck(ROOT, EXPECTED)
                payload = json.dumps({"product": EXPECTED + ".0", "file": EXPECTED + ".0", "name": product_name})
                with patch.object(gate.subprocess, "run", return_value=SimpleNamespace(stdout=payload)):
                    check.windows_exe(dummy)
                self.assertEqual(not check.errors, expected_ok, product_name)


if __name__ == "__main__":
    unittest.main()
