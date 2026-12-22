"""Atomically publish local secrets with only the owner allowed to read them."""
import os
import tempfile
from pathlib import Path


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
