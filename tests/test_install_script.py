"""Tests for install.ps1 failure logging and non-flash-crash pause guard."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_fixture_install(root):
    fake_bin = root / "bin"
    fake_bin.mkdir(exist_ok=True)
    if not (fake_bin / "uv.cmd").exists():
        (fake_bin / "uv.cmd").write_text('@echo invoked > "%~dp0called.txt"\r\n@exit /b 42\r\n', encoding="ascii")
    if not (fake_bin / "uvx.cmd").exists():
        (fake_bin / "uvx.cmd").write_text('@echo fake uvx warmup >> "%~dp0uvx-called.txt"\r\n@exit /b 0\r\n', encoding="ascii")
    env = os.environ.copy()
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env["UV_CACHE_DIR"] = str(root / "uv-cache")
    env["GEMINI_MCP_STATE_DIR"] = str(root / "appdata-state")
    env["LOCALAPPDATA"] = str(root / "appdata-local")
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(root / "install.ps1"), "-NoPause"], cwd=root, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)


def make_junction(path, outside):
    env = dict(os.environ, OCU_FIXTURE_LINK=str(path), OCU_FIXTURE_TARGET=str(outside))
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
        "New-Item -ItemType Junction -Path $env:OCU_FIXTURE_LINK -Target $env:OCU_FIXTURE_TARGET -ErrorAction Stop | Out-Null"],
        env=env, capture_output=True, timeout=15)
    if result.returncode:
        raise AssertionError(result.stderr.decode(errors="replace"))


class InstallScriptTests(unittest.TestCase):
    def test_pause_guard_present_in_script(self):
        script = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$NoPause", script)
        self.assertIn("install.log", script)
        self.assertIn("Read-Host", script)

    @unittest.skipUnless(os.name == "nt", "Requires Windows PowerShell")
    def test_failure_writes_install_log_and_exits_nonzero(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy2(REPO_ROOT / "install.ps1", root / "install.ps1")
            # Put a fake uv.cmd on PATH that fails deterministically so we never touch the network.
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "uv.cmd").write_text("@echo simulated uv failure 1>&2\r\n@exit /b 42\r\n", encoding="utf-8")
            (fake_bin / "uvx.cmd").write_text('@exit /b 0\r\n', encoding="ascii")
            env = os.environ.copy()
            env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
            env["UV_CACHE_DIR"] = str(root / "uv-cache")
            env["GEMINI_MCP_STATE_DIR"] = str(root / "appdata-state")
            env["LOCALAPPDATA"] = str(root / "appdata-local")
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(root / "install.ps1"), "-NoPause"],
                cwd=str(root),
                env=env,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            log_path = root / ".state" / "install.log"
            self.assertTrue(log_path.is_file(), "install.log must be written on failure")
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertIn("simulated uv failure", log_text)
            self.assertIn("[EXIT]", log_text)

    @unittest.skipUnless(os.name == "nt", "Requires Windows junction and hardlink fixtures")
    def test_unsafe_existing_destinations_refused_before_any_write(self):
        variants = ("state-junction", "state-dangling-junction", "browser-junction", "browser-child-junction",
                    "venv-junction", "log-hardlink", "marker-hardlink", "browser-hardlink", "venv-hardlink",
                    "state-file", "browser-file", "log-directory", "marker-directory", "unsafe-python-home")
        for kind in variants:
            with self.subTest(kind=kind), TemporaryDirectory(prefix="ocu-install-path-") as temp:
                base = Path(temp); root = base / "app"; root.mkdir(); outside = base / "outside"; outside.mkdir()
                sentinel = outside / "sentinel.txt"; sentinel.write_bytes(b"synthetic outside data")
                shutil.copy2(REPO_ROOT / "install.ps1", root / "install.ps1")
                state = root / ".state"; browser = state / "playwright"; venv = root / ".venv"
                links = []
                existing = []
                try:
                    if kind == "state-junction":
                        make_junction(state, outside); links.append(state)
                    elif kind == "state-dangling-junction":
                        dead = base / "dead"; dead.mkdir(); make_junction(state, dead); links.append(state); dead.rmdir()
                    elif kind == "state-file":
                        state.write_bytes(b"synthetic state file"); existing.append(state)
                    elif kind == "venv-junction":
                        make_junction(venv, outside); links.append(venv)
                    elif kind == "unsafe-python-home":
                        venv.mkdir(); cfg=venv/"pyvenv.cfg"; cfg.write_text("home = C:\\\n"); existing.append(cfg)
                    elif kind == "venv-hardlink":
                        venv.mkdir(); path=venv/"existing.txt";os.link(sentinel,path);existing.append(path)
                    else:
                        state.mkdir()
                        if kind == "browser-junction":
                            make_junction(browser,outside);links.append(browser)
                        elif kind == "browser-child-junction":
                            browser.mkdir();nested=browser/"nested";make_junction(nested,outside);links.append(nested)
                        elif kind == "browser-file":
                            browser.write_bytes(b"synthetic browser file");existing.append(browser)
                        elif kind == "browser-hardlink":
                            browser.mkdir();path=browser/"existing.txt";os.link(sentinel,path);existing.append(path)
                        elif kind == "log-hardlink":
                            path=state/"install.log";os.link(sentinel,path);existing.append(path)
                        elif kind == "marker-hardlink":
                            path=state/"install-incomplete";os.link(sentinel,path);existing.append(path)
                        elif kind == "log-directory":
                            path=state/"install.log";path.mkdir();existing.append(path)
                        elif kind == "marker-directory":
                            path=state/"install-incomplete";path.mkdir();existing.append(path)
                    snapshots={p:(p.read_bytes() if p.is_file() else None) for p in existing}
                    result=run_fixture_install(root)
                    self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertFalse((root/"bin"/"called.txt").exists(),result.stdout+result.stderr)
                    self.assertEqual(sentinel.read_bytes(), b"synthetic outside data")
                    self.assertEqual(sorted(p.name for p in outside.iterdir()),["sentinel.txt"])
                    for p,data in snapshots.items():
                        self.assertTrue(p.exists())
                        if data is not None:self.assertEqual(p.read_bytes(),data)
                        else:self.assertTrue(p.is_dir())
                    for filename in ("install.log","install-incomplete"):
                        path=state/filename
                        if path not in existing:
                            self.assertFalse(path.exists(),result.stdout+result.stderr)
                finally:
                    # Only remove junction entries created inside this synthetic root;
                    # os.rmdir unlinks a Windows junction without traversing the target.
                    for link in reversed(links): os.rmdir(link)

    @unittest.skipUnless(os.name == "nt", "Requires Windows junction fixture")
    def test_rechecks_playwright_destination_after_uv_subprocess(self):
        with TemporaryDirectory(prefix="ocu-install-after-sync-") as temp:
            base=Path(temp);root=base/"app";root.mkdir();outside=base/"outside";outside.mkdir()
            sentinel=outside/"sentinel.txt";sentinel.write_bytes(b"unchanged")
            shutil.copy2(REPO_ROOT/"install.ps1", root/"install.ps1")
            fake=root/"bin";fake.mkdir()
            # This is an isolated fake uv, not a real dependency installation.
            helper=fake/"make-link.ps1"
            helper.write_text("$ErrorActionPreference='Stop'\nNew-Item -ItemType Junction -Path (Join-Path (Split-Path $PSScriptRoot) '.state/playwright') -Target (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'outside') | Out-Null\n",encoding="utf-8-sig")
            (fake/"uv.cmd").write_text('@echo invoked > "%~dp0called.txt"\r\n@powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0make-link.ps1"\r\n@exit /b %ERRORLEVEL%\r\n',encoding="ascii")
            link=root/".state"/"playwright"
            try:
                result=run_fixture_install(root)
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertTrue((fake/"called.txt").exists(),result.stdout+result.stderr)
                self.assertTrue(link.exists(),result.stdout+result.stderr)
                self.assertTrue((root/".state"/"install-incomplete").is_file())
                self.assertIn("Redirected",(root/".state"/"install.log").read_text(encoding="utf-8",errors="replace"))
                self.assertEqual(sentinel.read_bytes(),b"unchanged")
                self.assertEqual(sorted(p.name for p in outside.iterdir()),["sentinel.txt"])
            finally:
                if link.exists():os.rmdir(link)

    @unittest.skipUnless(os.name == "nt", "Requires Windows PowerShell and .NET compiler")
    def test_normal_existing_state_and_mock_browser_install_complete(self):
        with TemporaryDirectory(prefix="ocu-install-ok-") as temp:
            root=Path(temp);state=root/".state";browser=state/"playwright";browser.mkdir(parents=True)
            (state/"install-incomplete").write_text("previous incomplete install")
            (state/"install.log").write_text("previous log")
            venv=root/".venv";scripts=venv/"Scripts";scripts.mkdir(parents=True)
            (venv/"pyvenv.cfg").write_text(f"home = {root/'synthetic-python'}\n")
            source=root/"Fixture.cs"
            source.write_text('using System; using System.IO; class Fixture { static int Main(string[] args) { if (args.Length != 4 || args[0] != "-m" || args[1] != "playwright" || args[2] != "install" || args[3] != "chromium") return 73; string p=Environment.GetEnvironmentVariable("PLAYWRIGHT_BROWSERS_PATH"); if (String.IsNullOrEmpty(p) || !p.EndsWith(@".state\\playwright")) return 74; File.WriteAllText(Path.Combine(p,"fixture-browser.txt"),"fixture only"); Console.WriteLine("synthetic playwright success"); return 0; } }',encoding="utf-8")
            csc=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
            build=subprocess.run([str(csc),"/nologo","/target:exe",f"/out:{scripts/'python.exe'}",str(source)],capture_output=True,timeout=30)
            self.assertEqual(build.returncode,0,build.stdout+build.stderr)
            shutil.copy2(REPO_ROOT/"install.ps1",root/"install.ps1")
            fake=root/"bin";fake.mkdir();(fake/"uv.cmd").write_text('@echo synthetic uv success\r\n@exit /b 0\r\n',encoding="ascii")
            result=run_fixture_install(root)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse((state/"install-incomplete").exists())
            self.assertEqual((browser/"fixture-browser.txt").read_text(),"fixture only")
            log=(state/"install.log").read_text(encoding="utf-8",errors="replace")
            self.assertIn("synthetic uv success",log);self.assertIn("synthetic playwright success",log)
            self.assertNotIn("previous log",log)

    @unittest.skipUnless(os.name == "nt", "Requires Windows hardlink fixture")
    def test_subprocess_log_replacement_never_writes_through_link(self):
        with TemporaryDirectory(prefix="ocu-install-log-swap-") as temp:
            base=Path(temp);root=base/"app";root.mkdir();outside=base/"outside.txt";outside.write_bytes(b"outside fixture")
            shutil.copy2(REPO_ROOT/"install.ps1",root/"install.ps1")
            fake=root/"bin";fake.mkdir();helper=fake/"swap-log.ps1"
            helper.write_text("$ErrorActionPreference='Stop'\n$log=Join-Path (Split-Path $PSScriptRoot) '.state/install.log'\nRemove-Item -LiteralPath $log\nNew-Item -ItemType HardLink -Path $log -Target (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'outside.txt') | Out-Null\nWrite-Output 'synthetic output after replacement'\n",encoding="utf-8-sig")
            (fake/"uv.cmd").write_text('@powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0swap-log.ps1"\r\n@exit /b %ERRORLEVEL%\r\n',encoding="ascii")
            result=run_fixture_install(root)
            self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual(outside.read_bytes(),b"outside fixture")
            self.assertEqual((root/".state"/"install.log").read_bytes(),b"outside fixture")
            self.assertTrue((root/".state"/"install-incomplete").exists())
            self.assertIn("no longer safe",result.stdout+result.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows desktop uv discovery only")
    def test_uv_available_in_checks_winget_and_registry_paths(self):
        exe = Path(os.environ.get("OCU_TEST_UPDATER_EXE", str(REPO_ROOT / "opencomputeruse.exe")))
        with TemporaryDirectory(prefix="ocu-uv-detect-") as temp:
            base = Path(temp)
            winget_dir = base / "localapp" / "Microsoft" / "WinGet" / "Links"
            winget_dir.mkdir(parents=True)
            (winget_dir / "uv.exe").write_bytes(b"")
            user_bin = base / "userbin"
            user_bin.mkdir()
            (user_bin / "uv.exe").write_bytes(b"")
            mach_bin = base / "machbin"
            mach_bin.mkdir()
            (mach_bin / "uv.exe").write_bytes(b"")
            empty_dir = base / "empty"
            empty_dir.mkdir()
            ps = base / "test_uv.ps1"
            ps.write_text(r"""
param([string]$Assembly,[string]$BaseDir)
$ErrorActionPreference = 'Stop'
$asm = [Reflection.Assembly]::LoadFile($Assembly)
$type = $asm.GetType('OpenComputerUseDesktop.DesktopView')
$static = [Reflection.BindingFlags]'Static,NonPublic'
$fn = $type.GetMethod('IsUvAvailableIn', $static)
if ($null -eq $fn) { throw 'IsUvAvailableIn not found' }
$empty = [string](Join-Path $BaseDir 'empty')
$localApp = [string](Join-Path $BaseDir 'localapp')
$userBin = [string](Join-Path $BaseDir 'userbin')
$machBin = [string](Join-Path $BaseDir 'machbin')
if ($fn.Invoke($null, [object[]]@($empty, $empty, '', '', ''))) { throw 'Expected false when absent' }
if (-not $fn.Invoke($null, [object[]]@($empty, $localApp, '', '', ''))) { throw 'Expected true for WinGet\Links' }
if (-not $fn.Invoke($null, [object[]]@($empty, $empty, '', $userBin, ''))) { throw 'Expected true for User PATH' }
if (-not $fn.Invoke($null, [object[]]@($empty, $empty, '', '', $machBin))) { throw 'Expected true for Machine PATH' }
Write-Output 'OK'
""", encoding="utf-8")
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(ps), str(exe.resolve()), str(base)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("OK", proc.stdout)

    def test_start_public_proxy_path_check_allows_backslash_r_and_n(self):
        import importlib.util
        from unittest.mock import MagicMock, patch
        spec = importlib.util.spec_from_file_location("start_public_mod", REPO_ROOT / "start-public.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        gw = mod.Gateway(
            host="gw.example.com",
            port=22,
            origin="https://gw.example.com",
            account="u",
            identity=Path("k"),
            known_hosts=Path("kh"),
        )
        for exe_path, expect_proxy in [
            (r"C:\Users\ryan\python.exe", True),
            (r"D:\new\python.exe", True),
            ("C:\\bad\rpath\\python.exe", False),
            ("C:\\bad\npath\\python.exe", False),
            ('C:\\bad"path\\python.exe', False),
            ("C:\\bad%path\\python.exe", False),
        ]:
            with self.subTest(exe_path=exe_path), \
                 patch.object(mod.sys, "executable", exe_path), \
                 patch.object(mod, "ssh_proxy", return_value="http://127.0.0.1:7890"), \
                 patch.object(mod.subprocess, "Popen", return_value=MagicMock()) as popen:
                mod.start_ssh(gw, use_proxy=True)
                args = popen.call_args.args[0]
                env = popen.call_args.kwargs["env"]
                has_proxy = mod.PROXY_KEY in env and any("ProxyCommand=" in str(a) for a in args)
                self.assertEqual(has_proxy, expect_proxy)
