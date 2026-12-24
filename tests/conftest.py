"""Session-scoped test state isolation (no product code or security gate changes).

Prevents pytest runs on a developer machine from reading or writing the user's real
OpenComputerUse authorization store (%LOCALAPPDATA%\\OpenComputerUse\\scope-grants.*)
or being affected by whether the user has scopes enabled on the host machine.

Runs at module import time, before test modules import open_computeruse, so module-level
path caches observe the isolated directory. Leaves security gates and assertions untouched.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import uuid

_TRACKED_ENV = ("GEMINI_MCP_STATE_DIR", "LOCALAPPDATA", "APPDATA")
_ORIGINAL_ENV = {key: os.environ.get(key) for key in _TRACKED_ENV}

_outer_sandbox = os.environ.get("OCU_TEST_SANDBOX_ROOT")
if _outer_sandbox:
    # Stay strictly inside caller-provided sandbox so external isolation guards also pass.
    _SESSION_ROOT = Path(_outer_sandbox) / f"pytest-session-{uuid.uuid4().hex[:12]}"
else:
    _SESSION_ROOT = Path(tempfile.mkdtemp(prefix="ocu-pytest-session-"))

_STATE_DIR = _SESSION_ROOT / "state" / "OpenComputerUse"
_LOCALAPPDATA = _SESSION_ROOT / "localappdata"
_APPDATA = _SESSION_ROOT / "roamingappdata"
for _folder in (_STATE_DIR, _LOCALAPPDATA, _APPDATA):
    _folder.mkdir(parents=True, exist_ok=True)

os.environ["GEMINI_MCP_STATE_DIR"] = str(_STATE_DIR)
os.environ["LOCALAPPDATA"] = str(_LOCALAPPDATA)
os.environ["APPDATA"] = str(_APPDATA)


def pytest_sessionfinish(session, exitstatus):
    # Restore caller environment best-effort and clean only our own session folder.
    # Never raise or alter exitstatus: cleanup problems must not mask test results.
    for key, value in _ORIGINAL_ENV.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        shutil.rmtree(_SESSION_ROOT, ignore_errors=True)
    except Exception:
        pass
