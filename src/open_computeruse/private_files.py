"""Atomically publish local secrets with only the owner allowed to read them."""
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path


def _check_private_stat(info) -> None:
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_nlink != 1):
        raise PermissionError("Unsafe private credential file; secure or rotate it before retrying")


def _same_inode(first, second) -> bool:
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def _private_named_stat(parent_fd: int, name: str):
    # Portable no-replace publication uses link+unlink. During that tiny
    # interval the complete inode has two names. Never read it while linked;
    # wait briefly for publication to finish; a persistent hard link still fails.
    deadline = time.monotonic() + 0.25
    while True:
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                and info.st_uid == os.geteuid() and info.st_nlink == 2
                and time.monotonic() < deadline):
            time.sleep(0.005)
            continue
        _check_private_stat(info)
        return info


def _check_private_directory(info) -> None:
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise PermissionError("Unsafe private credential directory; owner-only writes required")


def _open_parent(path: Path) -> int:
    # Anchor path operations to a verified owner-controlled directory handle;
    # never follow a final directory symlink or open an attacker-owned directory.
    parent = path.parent
    named = parent.lstat()
    _check_private_directory(named)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        _check_private_directory(opened)
        if not _same_inode(named, opened):
            raise PermissionError("Private credential directory changed during open")
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_private_bytes(path: Path, *, limit: int | None = None) -> bytes:
    """Never read a POSIX credential through a link or with unsafe permissions."""
    if os.name == "nt":
        with path.open("rb") as stream:
            return stream.read() if limit is None else stream.read(limit)
    parent_fd = _open_parent(path)
    try:
        named = _private_named_stat(parent_fd, path.name)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=parent_fd), "rb") as stream:
            actual = os.fstat(stream.fileno())
            _check_private_stat(actual)
            if not _same_inode(named, actual):
                raise PermissionError("Private credential changed during open")
            data = stream.read() if limit is None else stream.read(limit)
            final = os.fstat(stream.fileno())
            _check_private_stat(final)
            if not _same_inode(actual, final) or not _same_inode(final, _private_named_stat(parent_fd, path.name)):
                raise PermissionError("Private credential changed during read")
            return data
    finally:
        os.close(parent_fd)


def write_private_bytes_posix(path: Path, data: bytes, *, replace: bool) -> None:
    """Publish restrictive credentials from birth, atomically and directory-relative."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent_fd = _open_parent(path)
    pending = f".{path.name}.{secrets.token_hex(16)}.tmp"
    created = False
    try:
        try:
            existing = _private_named_stat(parent_fd, path.name)
        except FileNotFoundError:
            existing = None
        else:
            if not replace:
                return
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        created = True
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            staged = os.fstat(stream.fileno())
            _check_private_stat(staged)
            if not _same_inode(staged, _private_named_stat(parent_fd, pending)):
                raise PermissionError("Private staging file changed during write")
        if replace:
            try:
                current = _private_named_stat(parent_fd, path.name)
            except FileNotFoundError:
                current = None
            if (existing is None) != (current is None) or (
                    existing is not None and not _same_inode(existing, current)):
                raise PermissionError("Private destination changed during write")
            os.replace(pending, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        else:
            try:
                os.link(pending, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
            except FileExistsError:
                _private_named_stat(parent_fd, path.name)
        # File publication survives restart, and no temporary inode is left behind.
    finally:
        try:
            if created:
                try:
                    os.unlink(pending, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
                os.fsync(parent_fd)
        finally:
            os.close(parent_fd)


def create_private_bytes(path: Path, data: bytes) -> None:
    """Publish a new POSIX credential atomically, never replacing a winner."""
    write_private_bytes_posix(path, data, replace=False)


def restrict_to_user(path: Path) -> None:
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    import win32api
    import win32con
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;;FA;;;{win32security.ConvertSidToStringSid(user)})", 1)
    win32security.SetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, descriptor.GetSecurityDescriptorDacl(), None)


def write_private_text(path: Path, text: str) -> None:
    path = Path(path)
    if os.name != "nt":
        write_private_bytes_posix(path, text.encode("utf-8"), replace=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        restrict_to_user(temp)
        with temp.open("w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def filtered_child_env() -> dict[str, str]:
    """Native CLIs use their own login; never inherit provider API credentials."""
    deny = {"OPENAI_API_KEY", "OPENAI_ACCESS_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
            "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
            "DEEPSEEK_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
            "GEMINI_MCP_LOCAL_TOKEN", "GEMINI_MCP_TOKEN", "OCU_TOKEN"}
    return {k: v for k, v in os.environ.items()
            if k.upper() not in deny and not k.upper().endswith(("_API_KEY", "_API_TOKEN"))}
