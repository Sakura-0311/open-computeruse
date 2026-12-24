"""Bounded cleanup for isolated Windows test fixtures, never user directories."""
import os
import tempfile
import time


class RetiringTemporaryDirectory(tempfile.TemporaryDirectory):
    """Await transient sharing/access errors after owned processes have exited.

    On Windows a process image or directory can remain temporarily locked
    (for example by a scanner). Do not ignore any error: retry only the two
    Windows sharing/access codes, and fail the test if the fixture remains
    undeletable at the deadline.
    """
    def cleanup(self):
        deadline = time.monotonic() + 5.0
        while True:
            try:
                super().cleanup()
                return
            except PermissionError as exc:
                if (os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32}
                        or time.monotonic() >= deadline):
                    raise
                time.sleep(0.05)
