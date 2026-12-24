"""Ensure bounded Windows cleanup never converts a permanent error to a pass."""
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from fixture_cleanup import RetiringTemporaryDirectory


class RetiringTemporaryDirectoryTests(TestCase):
    def test_transient_sharing_violation_retries_but_permanent_failure_surfaces(self):
        if os.name != "nt":
            # No retry on POSIX: the Windows-only exception must surface.
            with RetiringTemporaryDirectory() as root:
                fixture = RetiringTemporaryDirectory(dir=root)
                with patch.object(tempfile.TemporaryDirectory, "cleanup", side_effect=PermissionError("fixture")):
                    with self.assertRaises(PermissionError):
                        fixture.cleanup()
                fixture.cleanup()
            return

        original = tempfile.TemporaryDirectory.cleanup
        def sharing_error():
            exc = PermissionError("synthetic sharing violation")
            exc.winerror = 32
            return exc

        with RetiringTemporaryDirectory() as root:
            fixture = RetiringTemporaryDirectory(dir=root)
            path = Path(fixture.name)
            calls = []
            def transient(self):
                calls.append(self.name)
                if len(calls) == 1:
                    raise sharing_error()
                return original(self)

            with patch.object(tempfile.TemporaryDirectory, "cleanup", new=transient):
                fixture.cleanup()
            self.assertEqual(len(calls), 2)
            self.assertFalse(path.exists())

            fixture = RetiringTemporaryDirectory(dir=root)
            path = Path(fixture.name)
            with patch.object(tempfile.TemporaryDirectory, "cleanup", side_effect=sharing_error()), patch(
                "fixture_cleanup.time.monotonic", side_effect=[0.0, 0.1, 5.1]
            ), patch("fixture_cleanup.time.sleep"):
                with self.assertRaises(PermissionError):
                    fixture.cleanup()
            self.assertTrue(path.exists())
            fixture.cleanup()
            self.assertFalse(path.exists())
