"""Local-only private-file contracts; test data is deliberately non-secret."""
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_computeruse import private_files


class PrivateFileContracts(unittest.TestCase):
    def test_posix_text_delegates_to_atomic_writer(self):
        path = Path("fixture.txt")
        with patch.object(private_files, "os", SimpleNamespace(name="posix")), \
                patch.object(private_files, "write_private_bytes_posix") as writer:
            private_files.write_private_text(path, "fixture 文本")
        writer.assert_called_once_with(path, "fixture 文本".encode("utf-8"), replace=True)

    def test_private_stat_requires_regular_owner_only_single_link(self):
        defaults = dict(st_mode=stat.S_IFREG | 0o600, st_uid=100, st_nlink=1)
        with patch.object(private_files, "os", SimpleNamespace(geteuid=lambda: 100)):
            private_files._check_private_stat(SimpleNamespace(**defaults))
            for changes in (
                {"st_mode": stat.S_IFREG | 0o644},
                {"st_mode": stat.S_IFDIR | 0o600},
                {"st_uid": 101},
                {"st_nlink": 2},
            ):
                with self.subTest(changes=changes), self.assertRaises(PermissionError):
                    private_files._check_private_stat(SimpleNamespace(**(defaults | changes)))

    def test_same_inode_requires_device_and_inode(self):
        first = SimpleNamespace(st_dev=1, st_ino=2)
        self.assertTrue(private_files._same_inode(first, SimpleNamespace(st_dev=1, st_ino=2)))
        self.assertFalse(private_files._same_inode(first, SimpleNamespace(st_dev=2, st_ino=2)))
        self.assertFalse(private_files._same_inode(first, SimpleNamespace(st_dev=1, st_ino=3)))

    @unittest.skipIf(os.name == "nt", "requires native POSIX file permissions")
    def test_posix_owner_only_roundtrip_and_explicit_removal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.txt"
            private_files.write_private_text(path, "first")
            self.assertEqual(private_files.read_private_bytes(path), b"first")
            private_files.write_private_text(path, "second")
            self.assertEqual(private_files.read_private_bytes(path), b"second")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(list(path.parent.iterdir()), [path])
            path.chmod(0o644)
            with self.assertRaises(PermissionError):
                private_files.write_private_text(path, "replacement")
            with self.assertRaises(PermissionError):
                private_files.read_private_bytes(path)
            self.assertEqual(path.read_text(encoding="utf-8"), "second")
            path.unlink()
            self.assertFalse(path.exists())

    def test_runtime_descriptor_roundtrip_with_explicit_fixture(self):
        from open_computeruse.hub_daemon import clear_hub_runtime, read_hub_runtime, write_hub_runtime

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.json"
            info = {"pid": 1, "port": 1, "local_token": "dummy-fixture"}
            write_hub_runtime(info, path)
            self.assertEqual(read_hub_runtime(path), info)
            self.assertFalse(clear_hub_runtime(path, pid=2))
            self.assertTrue(clear_hub_runtime(path, pid=1, local_token="dummy-fixture"))
            self.assertFalse(path.exists())

    @unittest.skipIf(os.name == "nt", "requires native POSIX file permissions")
    def test_posix_runtime_descriptor_private_io_and_explicit_clear(self):
        from open_computeruse.hub_daemon import clear_hub_runtime, read_hub_runtime, write_hub_runtime

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.json"
            info = {"pid": 1, "port": 1, "local_token": "dummy-fixture"}
            write_hub_runtime(info, path)
            self.assertEqual(read_hub_runtime(path), info)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            path.chmod(0o644)
            self.assertIsNone(read_hub_runtime(path))
            with self.assertRaises(PermissionError):
                write_hub_runtime(info, path)
            self.assertTrue(clear_hub_runtime(path))
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
