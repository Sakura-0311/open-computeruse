"""Tests for 9-language UI localization, documentation, workflow YAML, and per-locale packaging."""

from __future__ import annotations

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tomllib
from tempfile import TemporaryDirectory
import unittest
import zipfile

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
PLACEHOLDER_RE = re.compile(r"\{\d+\}")


class I18nAndPackagingTests(unittest.TestCase):
    def test_release_version_consistency(self):
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version = pyproject["project"]["version"]
        self.assertEqual(pyproject["project"]["license"], "LicenseRef-MITNC-1.0")
        self.assertEqual(pyproject["project"]["license-files"], ["LICENSE"])
        license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT + NO CLAUDE License (MITNC-1.0)", license_text)
        self.assertIn("Copyright (c) 2026 Sakura-0311", license_text)
        self.assertIn("Upstream & Third-Party Notices", license_text)
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        registry = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(registry["version"], version)
        self.assertTrue(registry["packages"])
        self.assertTrue(all(p["version"] == version for p in registry["packages"]))
        lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
        locked = [p["version"] for p in lock["package"] if p["name"] == "open-computeruse"]
        self.assertEqual(locked, [version])
        from open_computeruse import VERSION
        self.assertEqual(VERSION, version)
        assembly = (REPO_ROOT / "desktop" / "AssemblyInfo.cs").read_text(encoding="utf-8")
        self.assertIn(f'AssemblyVersion("{version}.0")', assembly)
        self.assertIn(f'AssemblyFileVersion("{version}.0")', assembly)
        updater = (REPO_ROOT / "desktop" / "UpdateManager.cs").read_text(encoding="utf-8")
        # The console version must come from its own assembly, not an
        # independently updated Python backend or a hardcoded fallback.
        local_version = updater.split("private string GetLocalVersion()", 1)[1].split("internal static bool TryClassifyRunningEntry", 1)[0]
        self.assertIn("typeof(UpdateManager).Assembly.GetName().Version", local_version)
        self.assertIn("version.ToString(3)", local_version)
        self.assertNotIn("File.ReadAllText", local_version)
        probe = (REPO_ROOT / "desktop" / "LocalAgentConnector.cs").read_text(encoding="utf-8")
        self.assertEqual(probe.count(r'\"version\":\"' + version + r'\"'), 2)
        workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
        self.assertEqual(workflow["jobs"]["publish-pypi"]["needs"], ["publish-github-release", "build-windows-and-wheel"])
        self.assertIn("verify_frozen_release.py", "\n".join(step.get("run", "") for step in workflow["jobs"]["publish-pypi"]["steps"]))
        hosted = next(step for step in workflow["jobs"]["build-windows-and-wheel"]["steps"] if step.get("name") == "Run hosted Windows reproducible tests")
        self.assertIn("--deselect=tests/test_full_access_phase_two.py::NativeShellTests", hosted["run"])
        self.assertIn("--deselect=tests/test_p2_runtime.py::RollbackTests::test_p2_and_pinned_p1_share_a_private_listener_and_state", hosted["run"])
        self.assertEqual(workflow["jobs"]["publish-github-release"]["if"], "github.ref_type == 'tag'")
        self.assertIn("Run macOS platform tests", [step.get("name") for step in workflow["jobs"]["build-macos"]["steps"]])
        for name in ("README.md", "README.zh-CN.md"):
            readme = (REPO_ROOT / name).read_text(encoding="utf-8")
            for suffix in (*[f"win64-{locale}" for locale in LOCALES], "win64", "macOS-Beta"):
                self.assertIn(f"/releases/download/v{version}/Open-Computer-Use-v{version}-{suffix}.zip", readme)

    def test_locale_json_dictionaries_parity_and_placeholders(self):
        locales_dir = REPO_ROOT / "desktop" / "locales"
        loaded: dict[str, dict[str, str]] = {}
        for loc in LOCALES:
            path = locales_dir / f"{loc}.json"
            self.assertTrue(path.is_file(), f"Missing locale file: {path}")
            raw = path.read_text(encoding="utf-8")
            self.assertFalse(raw.startswith("\ufeff"), f"Unexpected BOM in {path}")
            data = json.loads(raw)
            self.assertIsInstance(data, dict)
            loaded[loc] = data

        ref_keys = set(loaded["zh-CN"].keys())
        self.assertGreaterEqual(len(ref_keys), 250)
        for loc, data in loaded.items():
            self.assertEqual(set(data.keys()), ref_keys, f"Key mismatch for {loc}")
            for key, value in data.items():
                self.assertIsInstance(value, str)
                self.assertTrue(value.strip(), f"Empty string in {loc}:{key}")
                self.assertEqual(
                    sorted(PLACEHOLDER_RE.findall(value)),
                    sorted(PLACEHOLDER_RE.findall(loaded["zh-CN"][key])),
                    f"Placeholder mismatch in {loc}:{key}",
                )

        # Gate against newly added UI sentences left untranslated (identical to en-US).
        en_map = loaded["en-US"]
        allow_identical = {
            "navigation.shortcut_hint",
            "cd.mode_tailscale",
            "model_connection.endpoint",
            "provider.bailian",
            "update.title",
        }
        untranslated: list[str] = []
        for loc in LOCALES:
            if loc == "en-US":
                continue
            for key, value in loaded[loc].items():
                if key in allow_identical:
                    continue
                en_val = en_map.get(key, "")
                if len(en_val) >= 15 and " " in en_val and value == en_val:
                    untranslated.append(f"{loc}:{key}")
        self.assertEqual(untranslated, [], f"Untranslated UI strings identical to en-US: {untranslated}")

    def test_locale_onboarding_docs_present_and_utf8(self):
        docs_dir = REPO_ROOT / "docs" / "locales"
        for loc in LOCALES:
            doc_path = docs_dir / f"README.{loc}.md"
            self.assertTrue(doc_path.is_file(), f"Missing doc for {loc}: {doc_path}")
            text = doc_path.read_text(encoding="utf-8")
            self.assertIn(loc, text)
            self.assertIn("--stdio", text)
            self.assertIn("OpenComputerUse", text)

    def test_release_workflow_yaml_and_readme_registry_marker(self):
        workflow_path = REPO_ROOT / ".github" / "workflows" / "release.yml"
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        jobs = workflow["jobs"]
        self.assertIn("publish-pypi", jobs)
        self.assertIn("publish-mcp-registry", jobs)
        self.assertEqual(jobs["publish-pypi"]["environment"], "pypi")
        self.assertEqual(jobs["publish-pypi"]["permissions"]["id-token"], "write")
        pypi_step_with = jobs["publish-pypi"]["steps"][-1].get("with", {})
        self.assertNotIn("password", pypi_step_with)
        self.assertEqual(
            jobs["publish-mcp-registry"]["needs"],
            ["publish-github-release", "publish-pypi"],
        )

        release_body = next(step["env"]["RELEASE_BODY"] for step in jobs["publish-github-release"]["steps"] if "RELEASE_BODY" in step.get("env", {}))
        for loc in LOCALES:
            self.assertIn(f"-win64-{loc}.zip", release_body)

        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("<!-- mcp-name: io.github.Sakura-0311/open-computeruse -->", readme_text)
        for loc in LOCALES:
            self.assertIn(loc, readme_text)
            self.assertIn(f"docs/locales/README.{loc}.md", readme_text)

    def test_compiled_exe_embeds_all_locales_and_loads_xaml(self):
        exe_path = REPO_ROOT / "opencomputeruse.exe"
        self.assertTrue(exe_path.is_file(), "opencomputeruse.exe must be built before running smoke check.")
        version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        ps_script = f"""
$ErrorActionPreference = 'Stop'
$asm = [Reflection.Assembly]::LoadFile('{str(exe_path).replace("'", "''")}')
if ($asm.GetName().Version.ToString() -ne '{version}.0') {{ throw 'Compiled EXE version mismatch' }}
$resources = $asm.GetManifestResourceNames()
foreach ($loc in @({", ".join("'" + l + "'" for l in LOCALES)})) {{
    $expected = "OpenComputerUseDesktop.locales.$loc.json"
    if ($resources -notcontains $expected) {{
        throw "Missing embedded resource: $expected"
    }}
}}
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
$stream = $asm.GetManifestResourceStream('OpenComputerUseDesktop.View.xaml')
$win = [System.Windows.Markup.XamlReader]::Load($stream)
$stream.Dispose()
if ($null -eq $win.FindName('LanguageSelector')) {{
    throw 'Missing LanguageSelector control in View.xaml'
}}
$win.Close()

$i18n = $asm.GetType('OpenComputerUseDesktop.I18n')
$resolveCulture = $i18n.GetMethod('ResolveFromCulture', [Reflection.BindingFlags]'Static,NonPublic')
if ($resolveCulture.Invoke($null, @([System.Globalization.CultureInfo]::GetCultureInfo('de-AT'))) -ne 'de-DE') {{
    throw 'de-AT should fall back to de-DE'
}}
if ($resolveCulture.Invoke($null, @([System.Globalization.CultureInfo]::GetCultureInfo('zh-HK'))) -ne 'zh-TW') {{
    throw 'zh-HK should map to zh-TW'
}}
if ($resolveCulture.Invoke($null, @([System.Globalization.CultureInfo]::GetCultureInfo('fr-CA'))) -ne 'fr-FR') {{
    throw 'fr-CA should fall back to fr-FR'
}}
$env:GEMINI_MCP_GITHUB_REPO = 'Sakura-0311/open-computeruse'
$payloadJson = @'
{{
  "tag_name": "v1.9.0",
  "html_url": "https://github.com/Sakura-0311/Gemini-computeruse/releases/tag/v1.9.0",
  "assets": [
    {{"name": "Gemini-Computer-Use-MCP-v1.9.0-win64-en-US.zip", "browser_download_url": "https://github.com/Sakura-0311/open-computeruse/releases/download/v1.9.0/Gemini-Computer-Use-MCP-v1.9.0-win64-en-US.zip"}},
    {{"name": "Gemini-Computer-Use-MCP-v1.9.0-win64-de-DE.zip", "browser_download_url": "https://github.com/Sakura-0311/open-computeruse/releases/download/v1.9.0/Gemini-Computer-Use-MCP-v1.9.0-win64-de-DE.zip"}},
    {{"name": "Gemini-Computer-Use-MCP-v1.9.0-win64-zh-CN.zip", "browser_download_url": "https://github.com/Sakura-0311/open-computeruse/releases/download/v1.9.0/Gemini-Computer-Use-MCP-v1.9.0-win64-zh-CN.zip"}},
    {{"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/Sakura-0311/open-computeruse/releases/download/v1.9.0/SHA256SUMS.txt"}}
  ]
}}
'@
$umType = $asm.GetType('OpenComputerUseDesktop.UpdateManager')
$umCtor = $umType.GetConstructor([Reflection.BindingFlags]'Instance,NonPublic', $null, @([string]), $null)
$um = $umCtor.Invoke(@([string]'{str(REPO_ROOT).replace("'", "''")}'))
$parseMethod = $umType.GetMethod('ParseReleaseResponse', [Reflection.BindingFlags]'Instance,NonPublic')
$snapDe = $parseMethod.Invoke($um, @($payloadJson, '"e1"', [int64]100, 'de-DE'))
if ($snapDe.ZipName -ne 'Gemini-Computer-Use-MCP-v1.9.0-win64-de-DE.zip') {{
    throw "C# UpdateManager picked wrong asset for de-DE: $($snapDe.ZipName)"
}}
$snapFallback = $parseMethod.Invoke($um, @($payloadJson, '"e2"', [int64]100, 'ru-RU'))
if ($snapFallback.ZipName -ne 'Gemini-Computer-Use-MCP-v1.9.0-win64-en-US.zip') {{
    throw "C# UpdateManager fallback failed for missing ru-RU: $($snapFallback.ZipName)"
}}
Write-Output 'OK'
"""
        with TemporaryDirectory() as tmp:
            ps_file = Path(tmp) / "smoke.ps1"
            ps_file.write_text(ps_script, encoding="utf-8-sig")
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(ps_file)],
                text=True,
                capture_output=True,
                timeout=30,
                env={key: value for key, value in os.environ.items() if key != "PSModulePath"},
            )
            self.assertEqual(proc.returncode, 0, msg=f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertIn("OK", proc.stdout)

    def test_build_release_zip_per_locale_isolated_output(self):
        script_path = REPO_ROOT / "scripts" / "build_release_zip.ps1"
        version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        plugin = json.loads((REPO_ROOT / "dsh_host" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["version"], version)
        self.assertEqual(plugin["name"], "dsh-sidekick")
        self.assertEqual(plugin["homepage"], "https://github.com/Sakura-0311/open-computeruse")
        self.assertEqual(plugin["license"], "SEE LICENSE IN LICENSE")
        self.assertEqual(plugin["bin"]["dsh-sidekick-setup"], "./setup.mjs")
        self.assertEqual(plugin["exports"]["./client"], "./client.js")
        self.assertFalse(set(plugin.get("scripts", {})) & {"preinstall", "install", "postinstall", "prepare"})
        tar_name = f"{plugin['name'].lstrip('@').replace('/', '-')}-{version}.tgz"
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-Version",
                    version,
                    "-OutputDir",
                    str(out_dir),
                    "-Locales",
                    "en-US,ru-RU",
                ],
                text=True,
                capture_output=True,
                timeout=120,
                env={key: value for key, value in os.environ.items() if key != "PSModulePath"},
            )
            self.assertEqual(proc.returncode, 0, msg=f"stdout={proc.stdout}\nstderr={proc.stderr}")

            sums_path = out_dir / "SHA256SUMS.txt"
            self.assertTrue(sums_path.is_file())
            sums_text = sums_path.read_text(encoding="utf-8")

            for loc, expected_marker in (("en-US", "English Quick Start"), ("ru-RU", "Краткое руководство")):
                zip_name = f"Open-Computer-Use-v{version}-win64-{loc}.zip"
                zip_path = out_dir / zip_name
                self.assertTrue(zip_path.is_file())
                digest = sha256(zip_path.read_bytes()).hexdigest().lower()
                self.assertIn(f"{digest}  {zip_name}", sums_text)

                prefix = f"Open-Computer-Use-v{version}-win64-{loc}/"
                with zipfile.ZipFile(zip_path, "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn(f"{prefix}opencomputeruse.exe", names)
                    self.assertEqual(zf.read(f"{prefix}LICENSE"), (REPO_ROOT / "LICENSE").read_bytes())
                    self.assertNotIn(f"{prefix}Open Computer Use.exe", names)
                    self.assertNotIn(f"{prefix}Gemini MCP.exe", names)
                    self.assertFalse(any(n.lower().endswith(".lnk") for n in names))
                    self.assertIn(f"{prefix}package-locale.json", names)
                    self.assertIn(f"{prefix}README.md", names)
                    self.assertIn(f"{prefix}QuickStart.txt", names)
                    self.assertFalse(any(
                        n.endswith("/.env")
                        or "/.state/" in n
                        or "oauth-clients.json" in n
                        or "oauth-access-tokens.json" in n
                        or "tunnel-extension.json" in n
                        for n in names
                    ))

                    nested_path = f"{prefix}dsh_host/{tar_name}"
                    plugin_bytes = zf.read(nested_path)
                    self.assertEqual(zf.read(nested_path + ".sha256").decode("utf-8").strip(),
                                     f"{sha256(plugin_bytes).hexdigest()}  {tar_name}")
                    with tarfile.open(fileobj=io.BytesIO(plugin_bytes), mode="r:gz") as tf:
                        tnames = set(tf.getnames())
                        packaged_plugin = json.load(tf.extractfile("package/package.json"))
                        self.assertEqual(packaged_plugin["name"], plugin["name"])
                        self.assertEqual(packaged_plugin["version"], version)
                        self.assertTrue({"package/client.js", "package/Install-OCU.cmd",
                                         "package/setup.mjs", "package/install-ocu.ps1",
                                         "package/ocu-install.psm1"}.issubset(tnames))
                        self.assertEqual(tf.extractfile("package/LICENSE").read(),
                                         (REPO_ROOT / "LICENSE").read_bytes())
                        self.assertFalse(any(re.search(r"(^|/)(?:[.]state|[.]git|node_modules|tests?|fixtures?)(?:/|$)", n)
                                             for n in tnames))
                    pkg_loc = json.loads(zf.read(f"{prefix}package-locale.json").decode("utf-8"))
                    self.assertEqual(pkg_loc["locale"], loc)
                    self.assertIn(expected_marker, zf.read(f"{prefix}README.md").decode("utf-8"))
                    self.assertIn(expected_marker, zf.read(f"{prefix}QuickStart.txt").decode("utf-8-sig"))

    def test_package_refuses_mismatched_dsh_version(self):
        with TemporaryDirectory() as tmp:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(REPO_ROOT / "scripts" / "build_release_zip.ps1"),
                 "-Version", "9.9.9", "-OutputDir", str(Path(tmp) / "dist"), "-Locales", "en-US"],
                capture_output=True, timeout=120,
                env={key: value for key, value in os.environ.items() if key != "PSModulePath"},
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"DSH Host package version mismatch", proc.stderr)
            self.assertFalse(list((Path(tmp) / "dist").glob("*.zip")))

    def test_load_error_prompt_brand_consistent_across_nine_locales(self):
        for loc in LOCALES:
            with self.subTest(locale=loc):
                raw = (REPO_ROOT / "desktop" / "locales" / f"{loc}.json").read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"Unexpected BOM in {loc}")
                data = json.loads(raw.decode("utf-8"))
                self.assertEqual(data["app.load_error_title"], "opencomputeruse")
                body = data["app.load_error_body"]
                self.assertIn("opencomputeruse", body, f"Missing canonical brand in {loc} load_error_body")
                self.assertNotIn("gemini", body.lower(), f"Legacy self-brand leaked in {loc} load_error_body")

    def test_build_release_zip_refuses_missing_console_binary(self):
        import shutil
        version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        with TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "repo"
            (fake_repo / "scripts").mkdir(parents=True)
            (fake_repo / "dsh_host").mkdir()
            shutil.copyfile(REPO_ROOT / "scripts" / "build_release_zip.ps1",
                            fake_repo / "scripts" / "build_release_zip.ps1")
            (fake_repo / "dsh_host" / "package.json").write_text(
                json.dumps({"name": "dsh-sidekick", "version": version, "files": ["client.js"]}),
                encoding="utf-8",
            )
            (fake_repo / "dsh_host" / "client.js").write_text("export {};\n", encoding="utf-8")
            (fake_repo / "docs" / "locales").mkdir(parents=True)
            (fake_repo / "docs" / "locales" / "README.en-US.md").write_text(
                f"# Open Computer Use MCP (v{version})\n\nQuick start.\n", encoding="utf-8"
            )
            # Deliberately omit opencomputeruse.exe from fake_repo root.
            out_dir = Path(tmp) / "dist"
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(fake_repo / "scripts" / "build_release_zip.ps1"),
                    "-Version",
                    version,
                    "-OutputDir",
                    str(out_dir),
                    "-Locales",
                    "en-US",
                ],
                capture_output=True,
                timeout=60,
                env={key: value for key, value in os.environ.items() if key != "PSModulePath"},
            )
            # Bytes mode avoids locale-dependent decode crashes on the subprocess reader
            # thread when an earlier test changes the shared console code page (CP936/CP65001).
            combined = (proc.stderr or b"") + b"\n" + (proc.stdout or b"")
            self.assertIsInstance(proc.returncode, int)
            self.assertNotEqual(proc.returncode, 0, msg=combined.decode("utf-8", errors="replace"))
            self.assertIn(b"Missing required console binary", combined)
            self.assertIn(b"opencomputeruse.exe", combined)
            self.assertFalse(list(out_dir.glob("*.zip")))


if __name__ == "__main__":
    unittest.main()
