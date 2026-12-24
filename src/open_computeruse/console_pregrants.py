"""Read console-created role/action grants; Python can only revoke all rules.

Every resulting authorization still binds the exact existing Scope, verified
runtime source, explicit operation category, two revisions, and rule expiry.
The file is not a bearer credential or an alternative to hard policy gates.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from .oauth import _atomic_write_bytes
from .state import dpapi

MAX_BYTES = 128 * 1024
MAX_RULES = 256
ACTIONS = frozenset({"observe", "click", "input", "file_read", "file_write", "command", "launch",
                     "drag", "navigate", "window", "clipboard", "file_delete", "clipboard_read",
                     "clipboard_write", "browser_download"})
SOURCES = frozenset({"sidekick", "local_stdio", "spark-web", "gemini-windows",
                     "full-access-local_http", "full-access-public_tunnel", "full-access-oauth-local_http",
                     "full-access-oauth-public_tunnel"})
RISK = {"L1": 1, "L2": 2, "L3": 3}
DURATION = {"7d": 7 * 86400, "30d": 30 * 86400, "forever": None}
# An alias is selected only by the internal action dispatcher. Preserve its
# original exact Scope for legacy grants and native prompt translations.
ALIASES = {"file_write": frozenset({"file_delete", "browser_download"}),
           "clipboard": frozenset({"clipboard_read", "clipboard_write"})}
L3_ALIASES = {"file_write": frozenset({"click", "input"}), "click": frozenset({"input"})}
_HEX = re.compile(r"[a-f0-9]{32}\Z")
_RULE_KEYS = {"id", "action", "source", "max_risk", "duration", "created", "expires"}
_REPARSE = 0x400


def action_for(legacy, explicit=None, risk=None):
    if explicit is None:
        return legacy if isinstance(legacy, str) and legacy in ACTIONS else None
    if (not isinstance(explicit, str) or not isinstance(legacy, str)
            or explicit not in ACTIONS or (explicit != legacy and explicit not in ALIASES.get(legacy, ())
                and not (risk == "L3" and explicit in L3_ALIASES.get(legacy, ())))):
        return None
    return explicit


def _hex(value):
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate console grant field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("Invalid console grant constant")


def _validate(data, now):
    if (not isinstance(data, dict) or set(data) != {"version", "revision", "rules"}
            or type(data["version"]) is not int or data["version"] != 1
            or not _hex(data["revision"]) or not isinstance(data["rules"], list)
            or len(data["rules"]) > MAX_RULES):
        raise ValueError("Invalid console grant store")
    ids, pairs = set(), set()
    for row in data["rules"]:
        if (not isinstance(row, dict) or set(row) != _RULE_KEYS or not _hex(row["id"])
                or not isinstance(row["action"], str) or row["action"] not in ACTIONS
                or not isinstance(row["source"], str) or row["source"] not in SOURCES
                or not isinstance(row["max_risk"], str) or row["max_risk"] not in RISK
                or not isinstance(row["duration"], str) or row["duration"] not in DURATION
                or type(row["created"]) is not int or not 0 < row["created"] <= int(now)):
            raise ValueError("Invalid console grant rule")
        duration = DURATION[row["duration"]]
        expires = row["expires"]
        if ((duration is None and expires is not None) or (duration is not None and
                (type(expires) is not int or expires != row["created"] + duration))):
            raise ValueError("Invalid console grant expiry")
        pair = (row["action"], row["source"])
        if row["id"] in ids or pair in pairs:
            raise ValueError("Duplicate console grant rule")
        ids.add(row["id"])
        pairs.add(pair)
    return data


def _regular(info):
    return (stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & _REPARSE)
            and getattr(info, "st_nlink", 1) == 1)


def _same_file(path, handle):
    expected = path.lstat()
    actual = os.fstat(handle.fileno())
    return (_regular(expected) and _regular(actual)
            and (expected.st_dev, expected.st_ino) == (actual.st_dev, actual.st_ino))


class ConsolePregrants:
    _thread_lock = threading.RLock()

    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = self.folder / "console-pregrants.dpapi"
        self.lock_path = self.folder / "console-pregrants.lock"

    def _folder_check(self, *, allow_missing=False):
        # Check the lexical state root all the way to the drive root. Resolving
        # first would erase evidence of a junction or symlink ancestor.
        if not self.folder.is_absolute() or ".." in self.folder.parts or str(self.folder).startswith("\\\\"):
            raise OSError("Console grant directory unavailable")
        for folder in reversed((self.folder, *self.folder.parents)):
            try:
                info = folder.lstat()
            except FileNotFoundError:
                if allow_missing:
                    continue
                raise
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
                raise OSError("Console grant directory unavailable")

    def _check_existing(self, path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return
        if not _regular(info):
            raise OSError("Console grant file unavailable")

    @contextmanager
    def _locked(self):
        if os.name != "nt":
            raise OSError("Console grants require Windows DPAPI")
        import msvcrt
        self._folder_check(allow_missing=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._folder_check()
        self._check_existing(self.lock_path)
        with self._thread_lock, self.lock_path.open("a+b") as handle:
            self._folder_check()
            if not _same_file(self.lock_path, handle):
                raise OSError("Console grant lock changed")
            handle.seek(0)
            until = time.monotonic() + 0.75
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= until:
                        raise OSError("Console grant store busy")
                    time.sleep(.025)
            try:
                self._folder_check()
                if not _same_file(self.lock_path, handle):
                    raise OSError("Console grant lock changed")
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def read(self, now):
        """Invalid, absent, busy or unreadable is no grant, never approval."""
        try:
            # Missing is the default. Do not create a lock file or state folder
            # on each ordinary scoped action just to confirm absence.
            if not _regular(self.path.lstat()):
                return None
            with self._locked():
                self._check_existing(self.path)
                with self.path.open("rb") as handle:
                    if not _same_file(self.path, handle):
                        return None
                    raw = handle.read(MAX_BYTES + 1)
                if not raw or len(raw) > MAX_BYTES:
                    return None
                plain = dpapi(raw, protect=False)
                if not plain or len(plain) > MAX_BYTES:
                    return None
                return _validate(json.loads(plain.decode("utf-8"), object_pairs_hook=_unique_object,
                                            parse_constant=_reject_constant), now)
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            return None

    def clear(self):
        """Revocation-only operation. No backend path can create a rule."""
        with self._locked():
            self._check_existing(self.path)
            empty = {"version": 1, "revision": secrets.token_hex(16), "rules": []}
            _atomic_write_bytes(self.path, dpapi(json.dumps(empty, separators=(",", ":")).encode(), protect=True))

    def match(self, action, source, risk, now):
        if (not isinstance(source, str) or source not in SOURCES or not isinstance(action, str)
                or action not in ACTIONS or not isinstance(risk, str) or risk not in RISK):
            return None
        state = self.read(now)
        if state is None:
            return None
        for rule in state["rules"]:
            if (rule["action"] == action and rule["source"] == source and RISK[risk] <= RISK[rule["max_risk"]]
                    and (rule["expires"] is None or rule["expires"] > now)):
                return state["revision"], rule
        return None
