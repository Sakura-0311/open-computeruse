#!/usr/bin/env python3
"""Read-only release version gate.

Run BEFORE builds with --version X.Y.Z (the exact tag/candidate version), and
AFTER builds with --windows-exe or --macos-zip on the respective platform.
No version is automatically bumped, and no artifact is installed or executed.

Current release-coupled source is checked explicitly. Historical release notes,
compatibility fixtures (e.g. Swift 3.8.0 pinning), the extension's independently
versioned manifest, protocol versions, dependency versions and native PNG
experimental crate versions deliberately do not share the OCU release number.
macos/build_app.sh derives both bundle versions and names from --version;
DaemonLauncher.swift reads CFBundleShortVersionString instead of a literal.
The DSH npm lock is optional because this dependency-free package currently
does not track one; if present, both root versions must agree.
"""

import argparse
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tomllib
from zipfile import BadZipFile, ZipFile

VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
LOCALES = ("en-US", "zh-CN", "zh-TW", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
DSH_LOCALES = (*LOCALES, "en", "zh")
PRODUCT_NAME = "opencomputeruse Console"


class VersionCheck:
    def __init__(self, root, expected):
        self.root = Path(root)
        if not re.fullmatch(VERSION, expected):
            raise ValueError("expected exact X.Y.Z release version")
        self.expected = expected
        self.errors = []

    def equal(self, field, actual, expected=None):
        expected = self.expected if expected is None else expected
        if actual != expected:
            self.errors.append(f"{field}: expected {expected!r}, got {actual!r}")

    def text(self, path):
        try:
            return (self.root / path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            self.errors.append(f"{path}: unreadable ({type(error).__name__})")
            return ""

    def obj(self, path, parser):
        try:
            return parser(self.text(path))
        except (ValueError, TypeError):
            self.errors.append(f"{path}: invalid metadata")
            return {}

    def fields(self, path, pattern, count=1, expected=None):
        found = re.findall(pattern, self.text(path), re.MULTILINE)
        self.equal(path + " occurrence count for " + pattern, len(found), count)
        for idx, value in enumerate(found):
            self.equal(f"{path}[{idx + 1}] {pattern}", value, expected)

    def source(self):
        project = self.obj("pyproject.toml", tomllib.loads)
        self.equal("pyproject.toml project.version", project.get("project", {}).get("version"))
        lock = self.obj("uv.lock", tomllib.loads)
        rows = [p for p in lock.get("package", []) if p.get("name") == "open-computeruse"
                and p.get("source", {}).get("editable") == "."]
        self.equal("uv.lock editable OCU package count", len(rows), 1)
        for row in rows:
            self.equal("uv.lock editable OCU version", row.get("version"))
        manifest = self.obj("server.json", json.loads)
        self.equal("server.json version", manifest.get("version"))
        packages = manifest.get("packages", [])
        self.equal("server.json package count", len(packages), 1)
        for p in packages:
            self.equal("server.json package identifier", p.get("identifier"), "open-computeruse")
            self.equal("server.json package version", p.get("version"))
        self.fields("src/open_computeruse/__init__.py", r'^VERSION\s*=\s*"([^"]+)"\s*$')
        four = self.expected + ".0"
        for prop in ("AssemblyVersion", "AssemblyFileVersion"):
            self.fields("desktop/AssemblyInfo.cs", rf'\[assembly:\s*{prop}\("([^"]+)"\)\]', expected=four)
        self.fields("desktop/AssemblyInfo.cs", r'\[assembly:\s*AssemblyProduct\("([^"]+)"\)\]', expected=PRODUCT_NAME)
        self.fields("desktop/application.manifest", r'<assemblyIdentity\s+version="([^"]+)"', expected=four)
        self.fields("desktop/AcpAgentClient.cs", r'"clientInfo",Obj\("name","open-computeruse","version","([^"]+)"\)')
        self.fields("desktop/LocalAgentConnector.cs", r'\\"name\\":\\"ocu-console-probe\\",\\"version\\":\\"([^"\\]+)\\"', count=2)
        self.fields("desktop/TextPlanner.cs", r'clientInfo\s*=\s*new\s*\{[^}]*?version\s*=\s*"([^"]+)"')
        package = self.obj("dsh_host/package.json", json.loads)
        self.equal("dsh_host/package.json version", package.get("version"))
        for lock_path in ("dsh_host/package-lock.json", "dsh_host/npm-shrinkwrap.json"):
            if (self.root / lock_path).exists():
                npm_lock = self.obj(lock_path, json.loads)
                self.equal(lock_path + " version", npm_lock.get("version"))
                # npm lockfile v1 has no packages map; v2/v3 must bind root too.
                if npm_lock.get("lockfileVersion") != 1:
                    self.equal(lock_path + " packages[''].version", npm_lock.get("packages", {}).get("", {}).get("version"))
        installer = "dsh_host/ocu-install.psm1"
        self.fields(installer, r"\$script:Version='([^']+)'")
        self.fields(installer, r'\$script:Release="(https://github\.com/Sakura-0311/open-computeruse/releases/download/v\$script:Version/)"',
                    expected="https://github.com/Sakura-0311/open-computeruse/releases/download/v$script:Version/")
        self.fields(installer, r'UserAgent\.ParseAdd\("(OpenComputerUse-DSH-Installer/\$script:Version)"\)',
                    expected="OpenComputerUse-DSH-Installer/$script:Version")
        self.fields(installer, r'\$script:ExpectedFileVersion="(\$script:Version\.0)"',
                    expected="$script:Version.0")
        self.fields(installer, r"\$ver\.ProductVersion\s+-cne\s+(\$script:ExpectedFileVersion)",
                    expected="$script:ExpectedFileVersion")
        self.fields(installer, r"\$ver\.FileVersion\s+-cne\s+(\$script:ExpectedFileVersion)",
                    expected="$script:ExpectedFileVersion")
        self.fields(installer, r"\$script:ProductNames=@\('([^']+)'", expected=PRODUCT_NAME)
        self.fields(installer, r"\(\$ver\.ProductName\s+-cnotin\s+(\$script:ProductNames)\)",
                    expected="$script:ProductNames")
        for locale in DSH_LOCALES:
            path = f"dsh_host/locale/{locale}.json"
            item = self.obj(path, json.loads).get("install", {})
            for field in ("download", "version_invalid"):
                values = re.findall(VERSION, str(item.get(field, "")))
                self.equal(f"{path} {field} version values", values, [self.expected])
        doc = "docs/dsh-host-companion.md"
        self.fields(doc, r"dsh-sidekick-(" + VERSION + r")\.tgz", count=2)
        self.fields(doc, r"dsh-sidekick@(" + VERSION + r")")
        self.fields(doc, r"OCU Windows (" + VERSION + r")")
        self.fields(doc, r"未公开 (" + VERSION + r")")
        self.fields("dsh_host/README.md", r"pinned v(" + VERSION + r")")
        self.fields("dsh_host/README.md", r"releases/tag/v(" + VERSION + r")")
        self.fields("dsh_host/README.md", r"dsh-sidekick@(" + VERSION + r")", count=2)
        self.fields("dsh_host/test/installer.fixture.ps1", r"Open-Computer-Use-v(" + VERSION + r")-win64-zh-TW\.zip")
        self.fields("dsh_host/test/installer.fixture.ps1", r"releases/download/v(" + VERSION + r")/\$asset")
        assets = ["win64-" + locale for locale in LOCALES] + ["win64", "macOS-Beta"]
        for path in ("README.md", "README.zh-CN.md"):
            text = self.text(path)
            links = re.findall(r"https://github\.com/Sakura-0311/open-computeruse/releases/download/v(" + VERSION +
                               r")/Open-Computer-Use-v(" + VERSION + r")-([A-Za-z0-9-]+)\.zip", text)
            self.equal(path + " current ZIP asset list", sorted(a[2] for a in links), sorted(assets))
            for tag, filename, asset in links:
                self.equal(f"{path} {asset} release tag", tag)
                self.equal(f"{path} {asset} filename version", filename)
        for locale in LOCALES:
            self.fields(f"docs/locales/README.{locale}.md", r"^# Open Computer Use MCP \(v(" + VERSION + r")\)")
        self.fields(".github/workflows/release.yml", r"^\s*## .*?v(" + VERSION + r")", count=2)
        return self.errors

    def windows_exe(self, path):
        # Windows reads only the PE version resource. The target is never run.
        if sys.platform != "win32":
            self.errors.append("--windows-exe requires Windows to inspect the PE version resource")
            return
        try:
            path = Path(path).resolve(strict=True)
            # Pass the literal path in an environment variable rather than evaluating it.
            import os
            ps = "$v=(Get-Item -LiteralPath $env:OCU_VERSION_CHECK_EXE -ErrorAction Stop).VersionInfo; @{product=$v.ProductVersion;file=$v.FileVersion;name=$v.ProductName}|ConvertTo-Json -Compress"
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                                    env={**os.environ, "OCU_VERSION_CHECK_EXE": str(path)},
                                    check=True, capture_output=True, text=True, timeout=15)
            info = json.loads(result.stdout)
            self.equal(str(path) + " ProductVersion", info.get("product"), self.expected + ".0")
            self.equal(str(path) + " FileVersion", info.get("file"), self.expected + ".0")
            self.equal(str(path) + " ProductName", info.get("name"), PRODUCT_NAME)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.errors.append(f"{path}: PE version unavailable ({type(error).__name__})")

    def macos_zip(self, path):
        prefix = f"Open-Computer-Use-v{self.expected}-macOS-Beta"
        target = f"{prefix}/Open Computer Use.app/Contents/Info.plist"
        try:
            self.equal("macOS archive filename", Path(path).name, prefix + ".zip")
            with ZipFile(path) as archive:
                self.equal("macOS bundle plist count", archive.namelist().count(target), 1)
                if archive.getinfo(target).file_size > 256 * 1024:
                    raise ValueError("oversized Info.plist")
                info = plistlib.loads(archive.read(target))
            for field in ("CFBundleShortVersionString", "CFBundleVersion"):
                self.equal(f"macOS Info.plist {field}", info.get(field))
        except (OSError, ValueError, KeyError, BadZipFile) as error:
            self.errors.append(f"{path}: macOS plist unavailable ({type(error).__name__})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--windows-exe", type=Path)
    parser.add_argument("--macos-zip", type=Path)
    args = parser.parse_args()
    try:
        check = VersionCheck(args.root, args.version)
        check.source()
        if args.windows_exe:
            check.windows_exe(args.windows_exe)
        if args.macos_zip:
            check.macos_zip(args.macos_zip)
    except (TypeError, ValueError, AttributeError, KeyError) as error:
        parser.exit(1, f"Version check failed: malformed metadata ({type(error).__name__})\n")
    if check.errors:
        parser.exit(1, "Version check failed:\n" + "\n".join(check.errors) + "\n")
    print(f"Version consistency OK: {args.version} (checked source and explicitly requested artifacts only).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
