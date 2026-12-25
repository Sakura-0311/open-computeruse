"""Inspect, back up, and auto-tighten V2 SSH identity file ACLs on Windows.

Never logs private key material, public URLs, or credentials.
"""
from __future__ import annotations

from collections.abc import Callable
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import stat

SYSTEM_SID = "S-1-5-18"
EVERYONE_SID = "S-1-1-0"
USERS_SID = "S-1-5-32-545"
AUTHENTICATED_USERS_SID = "S-1-5-11"
ADMINISTRATORS_SID = "S-1-5-32-544"

_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_GROUP_SECURITY_INFORMATION = 0x00000002
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_SE_DACL_PROTECTED = 0x1000
_SDDL_REVISION_1 = 1
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_ACL_SIZE_INFORMATION = 2
_ACCESS_ALLOWED_ACE_TYPE = 0
_ACCESS_DENIED_ACE_TYPE = 1
_INHERITED_ACE = 0x10
_FILE_GENERIC_READ = 0x00120089
_FILE_GENERIC_EXECUTE = 0x001200A0
_FILE_ALL_ACCESS = 0x001F01FF
_GENERIC_ALL = 0x10000000
_GENERIC_READ = 0x80000000


class _ACL_SIZE_INFO(ct.Structure):
    _fields_ = [
        ("AceCount", wt.DWORD),
        ("AclBytesInUse", wt.DWORD),
        ("AclBytesFree", wt.DWORD),
    ]


class _ACE_HEADER(ct.Structure):
    _fields_ = [
        ("AceType", ct.c_ubyte),
        ("AceFlags", ct.c_ubyte),
        ("AceSize", wt.WORD),
    ]


@dataclass(frozen=True)
class AclEntry:
    principal: str
    sid: str
    rights: str
    access_type: str
    inherited: bool

    def summary(self) -> str:
        flag = "I:" if self.inherited else ""
        return f"{self.principal}({flag}{self.rights})"


@dataclass(frozen=True)
class AclSnapshot:
    inheritance_enabled: bool
    sddl: str
    entries: tuple[AclEntry, ...]
    current_user_sid: str
    needs_tightening: bool
    broad_principals: tuple[str, ...]

    def principals_summary(self) -> str:
        if not self.entries:
            return "none"
        return ", ".join(entry.summary() for entry in self.entries)


@dataclass(frozen=True)
class AclEnsureResult:
    ok: bool
    changed: bool
    reason: str
    before: AclSnapshot | None = None
    after: AclSnapshot | None = None
    backup_path: Path | None = None
    error: str = ""


def manual_fix_command(identity_path: Path) -> str:
    """Return the exact Windows manual ACL repair command for the identity file."""
    return f'icacls "{identity_path}" /inheritance:r /grant:r "%USERNAME%:(F)" "SYSTEM:(R)"'


def _format_rights(mask: int) -> str:
    if (mask & _FILE_ALL_ACCESS) == _FILE_ALL_ACCESS or (mask & _GENERIC_ALL):
        return "FullControl"
    if (mask & 0x001200A9) == 0x001200A9:
        return "ReadAndExecute"
    if (mask & _FILE_GENERIC_READ) == _FILE_GENERIC_READ or (mask & _GENERIC_READ):
        return "Read"
    if mask & 0x00000001:
        return "ReadData"
    return f"0x{mask:08x}"


def _advapi32():
    dll = ct.WinDLL("advapi32", use_last_error=True)
    dll.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
    dll.OpenProcessToken.restype = wt.BOOL
    dll.GetTokenInformation.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)]
    dll.GetTokenInformation.restype = wt.BOOL
    dll.ConvertSidToStringSidW.argtypes = [ct.c_void_p, ct.POINTER(wt.LPWSTR)]
    dll.ConvertSidToStringSidW.restype = wt.BOOL
    dll.LookupAccountSidW.argtypes = [
        wt.LPCWSTR, ct.c_void_p, wt.LPWSTR, ct.POINTER(wt.DWORD),
        wt.LPWSTR, ct.POINTER(wt.DWORD), ct.POINTER(wt.DWORD),
    ]
    dll.LookupAccountSidW.restype = wt.BOOL
    dll.GetNamedSecurityInfoW.argtypes = [
        wt.LPCWSTR, wt.DWORD, wt.DWORD,
        ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_void_p),
        ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_void_p),
        ct.POINTER(ct.c_void_p),
    ]
    dll.GetNamedSecurityInfoW.restype = wt.DWORD
    dll.SetNamedSecurityInfoW.argtypes = [
        wt.LPCWSTR, wt.DWORD, wt.DWORD,
        ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p,
    ]
    dll.SetNamedSecurityInfoW.restype = wt.DWORD
    dll.GetSecurityDescriptorControl.argtypes = [ct.c_void_p, ct.POINTER(wt.WORD), ct.POINTER(wt.DWORD)]
    dll.GetSecurityDescriptorControl.restype = wt.BOOL
    dll.GetSecurityDescriptorDacl.argtypes = [
        ct.c_void_p, ct.POINTER(wt.BOOL), ct.POINTER(ct.c_void_p), ct.POINTER(wt.BOOL),
    ]
    dll.GetSecurityDescriptorDacl.restype = wt.BOOL
    dll.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ct.c_void_p, wt.DWORD, wt.DWORD, ct.POINTER(wt.LPWSTR), ct.POINTER(wt.DWORD),
    ]
    dll.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wt.BOOL
    dll.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.POINTER(wt.DWORD),
    ]
    dll.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wt.BOOL
    dll.GetAclInformation.argtypes = [ct.c_void_p, ct.c_void_p, wt.DWORD, wt.DWORD]
    dll.GetAclInformation.restype = wt.BOOL
    dll.GetAce.argtypes = [ct.c_void_p, wt.DWORD, ct.POINTER(ct.c_void_p)]
    dll.GetAce.restype = wt.BOOL
    return dll


def _kernel32():
    dll = ct.WinDLL("kernel32", use_last_error=True)
    dll.GetCurrentProcess.argtypes = []
    dll.GetCurrentProcess.restype = wt.HANDLE
    dll.CloseHandle.argtypes = [wt.HANDLE]
    dll.CloseHandle.restype = wt.BOOL
    dll.LocalFree.argtypes = [ct.c_void_p]
    dll.LocalFree.restype = ct.c_void_p
    return dll


def _sid_to_string(advapi, kernel, psid: ct.c_void_p) -> str:
    str_ptr = wt.LPWSTR()
    if not advapi.ConvertSidToStringSidW(psid, ct.byref(str_ptr)):
        raise OSError(ct.get_last_error(), "ConvertSidToStringSidW failed")
    try:
        return str_ptr.value or ""
    finally:
        kernel.LocalFree(str_ptr)


def _lookup_sid_name(advapi, psid: ct.c_void_p, sid_str: str) -> str:
    name_len = wt.DWORD(0)
    domain_len = wt.DWORD(0)
    use = wt.DWORD(0)
    advapi.LookupAccountSidW(None, psid, None, ct.byref(name_len), None, ct.byref(domain_len), ct.byref(use))
    if name_len.value == 0:
        return sid_str
    name_buf = ct.create_unicode_buffer(name_len.value)
    domain_buf = ct.create_unicode_buffer(max(1, domain_len.value))
    if not advapi.LookupAccountSidW(
        None, psid, name_buf, ct.byref(name_len), domain_buf, ct.byref(domain_len), ct.byref(use)
    ):
        return sid_str
    domain = domain_buf.value.strip()
    name = name_buf.value.strip()
    if domain and name:
        return f"{domain}\\{name}"
    return name or sid_str


def get_current_user_sid() -> str:
    advapi = _advapi32()
    kernel = _kernel32()
    token = wt.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), _TOKEN_QUERY, ct.byref(token)):
        raise OSError(ct.get_last_error(), "OpenProcessToken failed")
    try:
        needed = wt.DWORD(0)
        advapi.GetTokenInformation(token, _TOKEN_USER, None, 0, ct.byref(needed))
        if needed.value == 0:
            raise OSError(ct.get_last_error(), "GetTokenInformation size query failed")
        buf = ct.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, _TOKEN_USER, buf, needed.value, ct.byref(needed)):
            raise OSError(ct.get_last_error(), "GetTokenInformation failed")
        psid = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]
        return _sid_to_string(advapi, kernel, psid)
    finally:
        kernel.CloseHandle(token)


def inspect_identity_acl(path: Path) -> AclSnapshot:
    """Inspect the Windows NTFS ACL of an SSH identity file."""
    advapi = _advapi32()
    kernel = _kernel32()
    current_sid = get_current_user_sid()
    owner_sid = ct.c_void_p()
    group_sid = ct.c_void_p()
    dacl = ct.c_void_p()
    sd = ct.c_void_p()
    info_flags = _OWNER_SECURITY_INFORMATION | _GROUP_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION
    err = advapi.GetNamedSecurityInfoW(
        str(path), _SE_FILE_OBJECT, info_flags,
        ct.byref(owner_sid), ct.byref(group_sid), ct.byref(dacl), None, ct.byref(sd),
    )
    if err != 0:
        raise OSError(err, f"GetNamedSecurityInfoW failed (code={err})")
    try:
        sddl_ptr = wt.LPWSTR()
        sddl = ""
        if advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd, _SDDL_REVISION_1, info_flags, ct.byref(sddl_ptr), None
        ):
            try:
                sddl = sddl_ptr.value or ""
            finally:
                kernel.LocalFree(sddl_ptr)

        control = wt.WORD(0)
        revision = wt.DWORD(0)
        if not advapi.GetSecurityDescriptorControl(sd, ct.byref(control), ct.byref(revision)):
            raise OSError(ct.get_last_error(), "GetSecurityDescriptorControl failed")
        inheritance_enabled = not bool(control.value & _SE_DACL_PROTECTED)

        entries: list[AclEntry] = []
        if dacl.value:
            size_info = _ACL_SIZE_INFO()
            if not advapi.GetAclInformation(dacl, ct.byref(size_info), ct.sizeof(size_info), _ACL_SIZE_INFORMATION):
                raise OSError(ct.get_last_error(), "GetAclInformation failed")
            for idx in range(size_info.AceCount):
                ace_ptr = ct.c_void_p()
                if not advapi.GetAce(dacl, idx, ct.byref(ace_ptr)):
                    continue
                header = ct.cast(ace_ptr, ct.POINTER(_ACE_HEADER)).contents
                if header.AceType not in (_ACCESS_ALLOWED_ACE_TYPE, _ACCESS_DENIED_ACE_TYPE):
                    continue
                mask = ct.cast(ct.c_void_p(ace_ptr.value + 4), ct.POINTER(wt.DWORD)).contents.value
                psid = ct.c_void_p(ace_ptr.value + 8)
                sid_str = _sid_to_string(advapi, kernel, psid)
                principal = _lookup_sid_name(advapi, psid, sid_str)
                entries.append(
                    AclEntry(
                        principal=principal,
                        sid=sid_str,
                        rights=_format_rights(mask),
                        access_type="Allow" if header.AceType == _ACCESS_ALLOWED_ACE_TYPE else "Deny",
                        inherited=bool(header.AceFlags & _INHERITED_ACE),
                    )
                )

        allowed_sids = {current_sid, SYSTEM_SID}
        broad: list[str] = []
        owner_has_access = False
        for entry in entries:
            if entry.access_type != "Allow":
                continue
            if entry.sid == current_sid:
                owner_has_access = True
            elif entry.sid not in allowed_sids:
                broad.append(entry.principal)

        needs_tightening = inheritance_enabled or bool(broad) or not owner_has_access
        return AclSnapshot(
            inheritance_enabled=inheritance_enabled,
            sddl=sddl,
            entries=tuple(entries),
            current_user_sid=current_sid,
            needs_tightening=needs_tightening,
            broad_principals=tuple(dict.fromkeys(broad)),
        )
    finally:
        kernel.LocalFree(sd)


def backup_identity_acl(path: Path, snapshot: AclSnapshot, backup_dir: Path | None = None) -> Path:
    """Persist the pre-tightening ACL snapshot in the state directory."""
    target_dir = backup_dir or path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    backup_path = target_dir / f"{path.name}.acl-backup-{stamp}.json"
    counter = 1
    while backup_path.exists():
        backup_path = target_dir / f"{path.name}.acl-backup-{stamp}-{counter}.json"
        counter += 1
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat()
    except OSError:
        mtime = ""
    payload = {
        "captured_at": now.isoformat(),
        "file_name": path.name,
        "file_mtime": mtime,
        "inheritance_enabled": snapshot.inheritance_enabled,
        "sddl": snapshot.sddl,
        "principals": [
            {
                "principal": e.principal,
                "sid": e.sid,
                "rights": e.rights,
                "access_type": e.access_type,
                "inherited": e.inherited,
            }
            for e in snapshot.entries
        ],
    }
    tmp_path = backup_path.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(backup_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return backup_path


def tighten_identity_acl(path: Path, current_user_sid: str | None = None) -> None:
    """Disable inheritance and grant only current user FullControl + SYSTEM Read."""
    advapi = _advapi32()
    kernel = _kernel32()
    user_sid = current_user_sid or get_current_user_sid()
    sddl = f"D:PAI(A;;FA;;;{user_sid})(A;;FR;;;SY)"
    new_sd = ct.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ct.byref(new_sd), None
    ):
        raise OSError(ct.get_last_error(), "ConvertStringSecurityDescriptorToSecurityDescriptorW failed")
    try:
        dacl_present = wt.BOOL(0)
        new_dacl = ct.c_void_p()
        dacl_defaulted = wt.BOOL(0)
        if not advapi.GetSecurityDescriptorDacl(
            new_sd, ct.byref(dacl_present), ct.byref(new_dacl), ct.byref(dacl_defaulted)
        ) or not dacl_present.value:
            raise OSError(ct.get_last_error(), "GetSecurityDescriptorDacl failed")
        err = advapi.SetNamedSecurityInfoW(
            str(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            new_dacl,
            None,
        )
        if err != 0:
            raise OSError(err, f"SetNamedSecurityInfoW failed (code={err})")
    finally:
        kernel.LocalFree(new_sd)


def ensure_identity_acl(
    path: Path,
    *,
    backup_dir: Path | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> AclEnsureResult:
    """Ensure the SSH identity file has strict permissions before launching ssh.

    - If already tight, returns ok=True, changed=False silently.
    - If inheritance is enabled or broad principals (Users/Everyone/Authenticated Users/
      Administrators/etc.) can read the file, backs up the original ACL to the state
      directory, tightens to current user FullControl + SYSTEM Read (inheritance disabled),
      verifies the result, and logs `acl-auto-tightened` with before/after principals.
    - If backup or tightening fails, returns ok=False, reason='identity-acl-failed'.
    """
    if not path.exists() or not path.is_file():
        return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error="Identity file missing")
    if path.is_symlink():
        return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error="Refusing symlink identity file")
    for parent in path.parents:
        try:
            if parent.is_symlink():
                return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error="Refusing symlink parent directory")
            if os.name == "nt":
                st = os.lstat(parent)
                if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                    return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error="Refusing reparse point parent directory")
        except OSError:
            break

    if os.name != "nt":
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                os.chmod(path, 0o600)
                if log_fn:
                    log_fn(
                        f"Identity file permissions tightened automatically "
                        f"(reason=acl-auto-tightened, before=0o{mode:03o}, after=0o600)."
                    )
                return AclEnsureResult(ok=True, changed=True, reason="acl-auto-tightened")
            return AclEnsureResult(ok=True, changed=False, reason="ok")
        except OSError as exc:
            if log_fn:
                log_fn("Identity file permissions are too broad and automatic tightening failed (reason=identity-acl-failed).")
            return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error=str(exc))

    try:
        before = inspect_identity_acl(path)
    except OSError as exc:
        if log_fn:
            log_fn("Failed to inspect identity file ACL (reason=identity-acl-failed).")
        return AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error=str(exc))

    if not before.needs_tightening:
        return AclEnsureResult(ok=True, changed=False, reason="ok", before=before, after=before)

    backup_path: Path | None = None
    try:
        backup_path = backup_identity_acl(path, before, backup_dir=backup_dir)
        tighten_identity_acl(path, before.current_user_sid)
        after = inspect_identity_acl(path)
        if after.needs_tightening:
            if log_fn:
                log_fn(
                    f"Identity file ACL remained too broad after auto-tightening "
                    f"(reason=identity-acl-failed, before=[{before.principals_summary()}], "
                    f"after=[{after.principals_summary()}])."
                )
            return AclEnsureResult(
                ok=False, changed=False, reason="identity-acl-failed",
                before=before, after=after, backup_path=backup_path,
                error="ACL still broad after tightening",
            )
    except OSError as exc:
        if log_fn:
            log_fn(
                f"Identity file ACL is too broad and automatic tightening failed "
                f"(reason=identity-acl-failed, before=[{before.principals_summary()}])."
            )
        return AclEnsureResult(
            ok=False, changed=False, reason="identity-acl-failed",
            before=before, backup_path=backup_path, error=str(exc),
        )

    if log_fn:
        log_fn(
            f"Identity file ACL tightened automatically "
            f"(reason=acl-auto-tightened, before=[{before.principals_summary()}], "
            f"after=[{after.principals_summary()}], backup={backup_path.name})."
        )
    return AclEnsureResult(
        ok=True, changed=True, reason="acl-auto-tightened",
        before=before, after=after, backup_path=backup_path,
    )
