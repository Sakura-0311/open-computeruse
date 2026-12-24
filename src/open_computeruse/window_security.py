"""Check Windows process tokens before exposing or starting a desktop application."""

import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
import os


def _bind(dll, name, result, *arguments):
    api = getattr(dll, name)
    api.argtypes, api.restype = arguments, result
    return api


if os.name == "nt":
    _kernel = ct.WinDLL("kernel32", use_last_error=True)
    _security = ct.WinDLL("advapi32", use_last_error=True)
    _current = _bind(_kernel, "GetCurrentProcess", wt.HANDLE)
    _process = _bind(_kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    _close = _bind(_kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    _token = _bind(_security, "OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE))
    _info = _bind(_security, "GetTokenInformation", wt.BOOL, wt.HANDLE, wt.DWORD, ct.c_void_p, wt.DWORD,
                  ct.POINTER(wt.DWORD))
    _sid_length = _bind(_security, "GetLengthSid", wt.DWORD, ct.c_void_p)
    _sub_count = _bind(_security, "GetSidSubAuthorityCount", ct.POINTER(ct.c_ubyte), ct.c_void_p)
    _sub_authority = _bind(_security, "GetSidSubAuthority", ct.POINTER(wt.DWORD), ct.c_void_p, wt.DWORD)
else:
    _kernel = _security = None
    _current = _process = _close = _token = _info = _sid_length = _sub_count = _sub_authority = None


def _token_info(token, category):
    length = wt.DWORD()
    _info(token, category, None, 0, ct.byref(length))
    if not 0 < length.value <= 65536:
        raise OSError("Windows could not resolve the process token.")
    data = ct.create_string_buffer(length.value)
    if not _info(token, category, data, len(data), ct.byref(length)):
        raise OSError("Windows could not read the process token.")
    return data


def _token_facts(process):
    token = wt.HANDLE()
    if not _token(process, 0x0008, ct.byref(token)):  # TOKEN_QUERY
        raise OSError("Windows could not open the process token.")
    try:
        user = _token_info(token, 1)  # TokenUser
        integrity = _token_info(token, 25)  # TokenIntegrityLevel
        user_sid = ct.cast(user, ct.POINTER(ct.c_void_p))[0]
        integrity_sid = ct.cast(integrity, ct.POINTER(ct.c_void_p))[0]
        index = _sub_count(integrity_sid)[0] - 1
        level = _sub_authority(integrity_sid, index)[0]
        elevated = wt.DWORD.from_buffer(_token_info(token, 20)).value
        ui_access = wt.DWORD.from_buffer(_token_info(token, 26)).value
        return ct.string_at(user_sid, _sid_length(user_sid)), level, bool(elevated or ui_access)
    finally:
        _close(token)


def uia_target_code(pid: int, operator_pid: int, *, worker_pid: int | None = None) -> str | None:
    """Return a structured denial code for a UIA target, otherwise None.

    SELF_TARGET_BLOCKED protects the operator service and its disposable worker.
    UIPI_BLOCKED covers processes Windows will not let a lower-integrity operator drive.
    """
    if type(pid) is not int or pid <= 0:
        return "UIPI_BLOCKED"
    if pid == operator_pid or (worker_pid is not None and pid == worker_pid):
        return "SELF_TARGET_BLOCKED"
    if not ordinary_user_process(pid):
        return "UIPI_BLOCKED"
    return None


@lru_cache(maxsize=1)
def _operator():
    return _token_facts(_current())


def unelevated_operator() -> bool:
    _, level, privileged = _operator()
    return not privileged and 0x2000 <= level < 0x3000


def elevated_full_access_allowed() -> bool:
    """True only for an actually elevated operator whose owner opted in.

    The opt-in is the GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS environment
    variable (1/true/yes), following the GEMINI_MCP_ALLOW_CDP_ATTACH
    precedent. It never makes a normal token count as elevated; it only
    stops the full-access gates from rejecting an elevated one.
    """
    flag = os.environ.get("GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS", "").strip().lower()
    if flag not in {"1", "true", "yes"}:
        return False
    try:
        _, level, privileged = _operator()
    except Exception:
        return False
    return privileged or level >= 0x3000


def operator_token_accepted() -> bool:
    """Gate shared by full-access startup, shell and app launch.

    Unelevated operators always pass. Elevated operators pass only with
    the explicit opt-in above; every other token state fails closed.
    """
    return unelevated_operator() or elevated_full_access_allowed()


def ordinary_user_process(pid: int) -> bool:
    process = _process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return False
    try:
        sid, level, privileged = _token_facts(process)
        local_sid, local_level, _ = _operator()
        return sid == local_sid and not privileged and level <= local_level and level < 0x3000
    except OSError:
        return False
    finally:
        _close(process)
