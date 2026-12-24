import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_computeruse.update_recovery import update_recovery_pending


class RecoveryStartupTests(unittest.TestCase):
    def make_core_component(self, root):
        core = root / "src" / "file.py"
        core.parent.mkdir()
        core.write_bytes(b"installed component")
        return {"rel": "src/file.py", "newHash": hashlib.sha256(core.read_bytes()).hexdigest(), "attempted": True}

    def test_pending_marker_file_or_directory_blocks_service(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / ".state" / "update-recovery"
            directory.mkdir(parents=True)
            marker = directory / "journal.json"
            self.assertFalse(update_recovery_pending(root))
            marker.write_text("{}", encoding="utf-8")
            self.assertTrue(update_recovery_pending(root))
            marker.unlink()
            marker.mkdir()
            self.assertTrue(update_recovery_pending(root))

    def test_lock_and_atomic_verified_handoff(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / ".state" / "update-recovery"
            directory.mkdir(parents=True)
            lock = directory.parent / "update-recovery.lock"
            lock.touch()
            self.assertFalse(update_recovery_pending(root))
            with patch("open_computeruse.update_recovery._lock_state", return_value="busy"):
                self.assertTrue(update_recovery_pending(root))
                verified = directory / "journal-verified.json"
                verified.write_text("{}", encoding="utf-8")
                self.assertTrue(update_recovery_pending(root))
                verified.write_text(json.dumps([self.make_core_component(root)]), encoding="utf-8")
                self.assertFalse(update_recovery_pending(root))
                with patch("open_computeruse.update_recovery._lock_state", return_value="unknown"):
                    self.assertTrue(update_recovery_pending(root))
                (directory / "journal.json").touch()
                self.assertTrue(update_recovery_pending(root))

    def test_verified_install_and_named_desktop_have_distinct_target_identities(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "install"
            desktop = base / "desktop"
            desktop.mkdir()
            directory = root / ".state" / "update-recovery"
            directory.mkdir(parents=True)
            (directory.parent / "update-recovery.lock").touch()
            verified = directory / "journal-verified.json"
            canonical = root / "opencomputeruse.exe"
            binary = b"official finalized build"
            canonical.write_bytes(binary)
            digest = hashlib.sha256(binary).hexdigest()
            core = {"rel": canonical.name, "newHash": digest, "attempted": True}
            component = self.make_core_component(root)
            cases = ("opencomputeruse.exe", "Open Computer Use.exe", "Gemini MCP.exe")
            with patch("open_computeruse.update_recovery._lock_state", return_value="busy"), patch(
                "open_computeruse.update_recovery._desktop_directory", return_value=desktop
            ):
                def pending(*rows):
                    verified.write_text(json.dumps(rows), encoding="utf-8")
                    return update_recovery_pending(root)

                for name in cases:
                    with self.subTest(name=name):
                        external = desktop / name
                        external.write_bytes(binary)
                        row = {"rel": name, "desktopEntry": str(external), "newHash": digest,
                               "attempted": True, "existed": True}
                        self.assertFalse(pending(core, component, row))
                        self.assertTrue(pending(core, component, row, row))
                        self.assertTrue(pending(core, dict(core, rel=core["rel"].upper()), row))
                        self.assertTrue(pending(core, dict(component, rel="src/./file.py"), row))
                        self.assertTrue(pending(component, row))  # External entry requires its canonical source.
                        self.assertTrue(pending(core, component, dict(row, attempted=False)))
                        self.assertTrue(pending(core, component, dict(row, existed=False)))
                        other = base / name
                        other.write_bytes(binary)
                        self.assertTrue(pending(core, component, dict(row, desktopEntry=str(other))))
                        unsupported = desktop / "unnamed.exe"
                        unsupported.write_bytes(binary)
                        self.assertTrue(pending(core, component, dict(row, rel=unsupported.name, desktopEntry=str(unsupported))))
                        external.write_bytes(b"changed desktop")
                        self.assertTrue(pending(core, component, row))
                        external.write_bytes(binary)
                        linked = base / (name + ".hardlink")
                        try:
                            os.link(external, linked)
                        except OSError:
                            pass
                        else:
                            self.assertTrue(pending(core, component, row))
                            linked.unlink()
                        canonical.write_bytes(b"changed install")
                        self.assertTrue(pending(core, component, row))
                        canonical.unlink()
                        self.assertTrue(pending(core, component, row))
                        canonical.write_bytes(binary)
                        path = root / "src" / "file.py"
                        original = path.read_bytes()
                        path.unlink()
                        self.assertTrue(pending(core, component, row))
                        path.write_bytes(original)
                        self.assertFalse(pending(core, component, row))
                        (directory / "journal.json").touch()
                        self.assertTrue(pending(core, component, row))
                        (directory / "journal.json").unlink()

    @unittest.skipUnless(os.name == "nt", "Windows exclusive sharing semantics")
    def test_actual_windows_worker_lock(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_file = kernel.CreateFileW
        open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        open_file.restype = wintypes.HANDLE
        close_file = kernel.CloseHandle
        close_file.argtypes = (wintypes.HANDLE,)
        close_file.restype = wintypes.BOOL
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / ".state" / "update-recovery"
            directory.mkdir(parents=True)
            lock = directory.parent / "update-recovery.lock"
            lock.touch()
            handle = open_file(str(lock), 0xC0000000, 0, None, 3, 0x80, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                self.assertTrue(update_recovery_pending(root))
                (directory / "journal-verified.json").write_text(json.dumps([self.make_core_component(root)]), encoding="utf-8")
                self.assertFalse(update_recovery_pending(root))
                (directory / "journal.json").touch()
                self.assertTrue(update_recovery_pending(root))
            finally:
                close_file(handle)

    @unittest.skipUnless(os.name == "nt", "Requires Windows .NET Framework")
    def test_desktop_validator_checks_same_transaction_targets(self):
        csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not csc.is_file():
            self.skipTest("Windows csc.exe unavailable")
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            app = output / "console-under-test.exe"
            fixture = output / "fixture.exe"
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(repo / "desktop/build.ps1"), "-OutputPath", str(app)],
                cwd=repo, check=True, capture_output=True, timeout=90,
            )
            subprocess.run(
                [str(csc), "/nologo", "/target:exe", f"/out:{fixture}",
                 str(repo / "tests/fixtures/update_recovery_targets_fixture.cs")],
                check=True, capture_output=True, timeout=30,
            )
            # The fixture loads the assembly for the pure validator only. It
            # does not execute the console entry point or any worker.
            subprocess.run([str(fixture), str(app), str(output)], check=True, capture_output=True, timeout=30)

    def test_launcher_checks_recovery_before_starting(self):
        from open_computeruse import __main__ as entry
        with patch.object(entry, "enable_per_monitor_dpi"), patch.object(entry, "update_recovery_pending", return_value=True), \
             patch.object(entry, "serve_stdio") as stdio, patch.object(entry, "serve_full_access") as full:
            for argv in (["ocu", "serve"], ["ocu", "serve", "--stdio"], ["ocu", "serve", "--access-mode", "full"]):
                with patch("sys.argv", argv):
                    self.assertEqual(entry.main(), 24)
            stdio.assert_not_called()
            full.assert_not_called()
