"""Bind local Agent instances to separate, versioned collaboration identities."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Mapping

PROFILE = re.compile(r"[0-9a-f]{64}")

AG_HTTP_PREFIX = "gcu-fal.ag1."
IN_HTTP_PREFIX = "gcu-fal.in1."
AG_HTTP_HEADER = b"Bearer " + AG_HTTP_PREFIX.encode("ascii")
IN_HTTP_HEADER = b"Bearer " + IN_HTTP_PREFIX.encode("ascii")

AG_SCOPE = "antigravity:"
INSTANCE_HTTP_SCOPE_PREFIX = "instance-http:"
INSTANCE_STDIO_SCOPE_PREFIX = "instance-stdio:"

_SECRET_REL_DIR = "agent-secrets"
_SECRET_NAME_RE = re.compile(r"claude-code-([0-9a-f]{64})\.secret\Z")
_MAX_SECRET_BYTES = 2048
_MAX_PROFILE_META_BYTES = 16384

# Authoritative whitelist and mapping. Never derive a path segment from an
# unchecked caller-supplied kind string.
_KIND_CLIENT_PAIRS: tuple[tuple[str, str], ...] = (
    ("antigravity", "antigravity"),
    ("codex", "codex"),
    ("claude-code", "claude"),
    ("cursor", "cursor"),
    ("windsurf", "windsurf"),
    ("trae", "trae"),
    ("trae-cn", "trae_cn"),
    ("qoder", "qoder"),
    ("qoder-cn", "qoder_cn"),
    ("vscode", "vscode"),
    ("opencode", "opencode"),
    ("workbuddy", "workbuddy"),
    ("codebuddy", "codebuddy"),
    ("gemini-cli", "gemini"),
    ("kimi-code", "kimi_code"),
    ("continue", "continue"),
    ("zed", "zed"),
    ("cline", "cline"),
    ("roo-code", "roo_code"),
)

SUPPORTED_INSTANCE_KINDS: frozenset[str] = frozenset(kind for kind, _ in _KIND_CLIENT_PAIRS)
KIND_TO_CLIENT_TYPE: dict[str, str] = dict(_KIND_CLIENT_PAIRS)

_KIND_DISPLAY_NAMES: dict[str, str] = {
    "antigravity": "Antigravity",
    "codex": "Codex",
    "claude-code": "Claude Code",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
    "trae": "Trae",
    "trae-cn": "Trae CN",
    "qoder": "Qoder",
    "qoder-cn": "Qoder CN",
    "vscode": "VS Code",
    "opencode": "OpenCode",
    "workbuddy": "WorkBuddy",
    "codebuddy": "CodeBuddy",
    "gemini-cli": "Gemini CLI",
    "kimi-code": "Kimi Code",
    "continue": "Continue",
    "zed": "Zed",
    "cline": "Cline",
    "roo-code": "Roo Code",
}


@dataclass(frozen=True)
class StdioBinding:
    kind: str
    profile: str
    key: str

    @property
    def identity(self) -> str:
        return self.key

    @property
    def auth_scope(self) -> str:
        if self.kind == "antigravity":
            return AG_SCOPE + self.profile
        return f"{INSTANCE_STDIO_SCOPE_PREFIX}{self.kind}:{self.profile}"


def validate_kind(kind: str) -> str:
    if not isinstance(kind, str) or kind not in SUPPORTED_INSTANCE_KINDS:
        raise ValueError("Unsupported instance kind")
    return kind


def kind_display_name(kind: str) -> str:
    return _KIND_DISPLAY_NAMES.get(validate_kind(kind), kind)


def _validate_profile(profile: str) -> str:
    if not isinstance(profile, str) or not PROFILE.fullmatch(profile):
        raise ValueError("Invalid profile fingerprint")
    return profile


def _hmac_hex(token: str, message: str) -> str:
    if not isinstance(token, str) or not token:
        raise ValueError("Missing parent token")
    return hmac.new(token.encode("ascii"), message.encode("ascii"), sha256).hexdigest()


def _ag1_credential(token: str, profile: str) -> str:
    signature = _hmac_hex(token, "ocu/antigravity/v1/" + profile)
    return f"{AG_HTTP_PREFIX}{profile}.{signature}"


def _in1_credential(token: str, kind: str, profile: str) -> str:
    signature = _hmac_hex(token, f"ocu/instance/v1/{kind}/{profile}")
    return f"{IN_HTTP_PREFIX}{kind}.{profile}.{signature}"


def local_credential(token: str, kind: str, profile: str) -> str:
    """Derive a child HTTP credential bound to (kind, profile) and the parent token."""
    kind = validate_kind(kind)
    _validate_profile(profile)
    if kind == "antigravity":
        return _ag1_credential(token, profile)
    return _in1_credential(token, kind, profile)


def is_instance_http_header(presented: bytes | bytearray) -> bool:
    return bytes(presented).startswith((AG_HTTP_HEADER, IN_HTTP_HEADER))


def parse_http_credential(
    presented: bytes,
    token: str | None,
    *,
    request_scope: str = "local_http",
) -> tuple[str, str] | None:
    """Parse and verify an ag1/in1 bearer header.

    Returns ``None`` when the header belongs to an unrelated bearer namespace so
    callers can run their ordinary token checks. Once a reserved child prefix is
    matched, every failure raises ``ValueError`` (never falls back to parent/OAuth).
    """
    raw = bytes(presented)
    is_ag = raw.startswith(AG_HTTP_HEADER)
    is_in = raw.startswith(IN_HTTP_HEADER)
    if not is_ag and not is_in:
        return None
    if request_scope != "local_http" or not token:
        raise ValueError("scoped_token_inactive")
    if is_ag:
        match = re.fullmatch(rb"[0-9a-f]{64}\.[0-9a-f]{64}", raw[len(AG_HTTP_HEADER):])
        if not match:
            raise ValueError("scoped_token_inactive")
        profile = match.group(0)[:64].decode("ascii")
        kind = "antigravity"
        expected = _ag1_credential(token, profile)
    else:
        match = re.fullmatch(rb"([a-z0-9][a-z0-9_-]{0,31})\.[0-9a-f]{64}\.[0-9a-f]{64}", raw[len(IN_HTTP_HEADER):])
        if not match:
            raise ValueError("scoped_token_inactive")
        parts = raw[len(IN_HTTP_HEADER):].decode("ascii").split(".")
        kind, profile = parts[0], parts[1]
        if kind not in SUPPORTED_INSTANCE_KINDS:
            raise ValueError("scoped_token_inactive")
        expected = _in1_credential(token, kind, profile)
    if not hmac.compare_digest(raw, b"Bearer " + expected.encode("ascii")):
        raise ValueError("scoped_token_inactive")
    return kind, profile


def stdio_binding(env: Mapping[str, str]) -> StdioBinding | None:
    """Resolve the private stdio binding from process environment (never MCP args)."""
    ag_profile = env.get("OCU_AG_PROFILE") or ""
    ag_secret = env.get("OCU_AG_CREDENTIAL") or ""
    gen_kind = env.get("OCU_AGENT_KIND") or ""
    gen_profile = env.get("OCU_INSTANCE_PROFILE") or ""
    gen_secret = env.get("OCU_INSTANCE_CREDENTIAL") or ""

    if not (ag_profile or ag_secret or gen_kind or gen_profile or gen_secret):
        return None

    if ag_profile or ag_secret:
        if not PROFILE.fullmatch(ag_profile) or not PROFILE.fullmatch(ag_secret):
            raise ValueError("Incomplete Antigravity stdio binding")
        if gen_kind or gen_profile or gen_secret:
            if (
                (gen_kind and gen_kind != "antigravity")
                or (gen_profile and gen_profile != ag_profile)
                or (gen_secret and gen_secret != ag_secret)
            ):
                raise ValueError("Conflicting stdio bindings")
        digest = sha256(f"ocu/ag/stdio/v1/{ag_profile}/{ag_secret}".encode("ascii")).hexdigest()
        return StdioBinding("antigravity", ag_profile, "stdio:ag1:" + digest)

    if not (gen_kind and gen_profile and gen_secret):
        raise ValueError("Incomplete instance stdio binding")
    kind = validate_kind(gen_kind)
    if not PROFILE.fullmatch(gen_profile) or not PROFILE.fullmatch(gen_secret):
        raise ValueError("Invalid instance stdio binding")
    if kind == "antigravity":
        digest = sha256(f"ocu/ag/stdio/v1/{gen_profile}/{gen_secret}".encode("ascii")).hexdigest()
        return StdioBinding("antigravity", gen_profile, "stdio:ag1:" + digest)
    digest = sha256(
        f"ocu/instance/stdio/v1/{kind}/{gen_profile}/{gen_secret}".encode("ascii")
    ).hexdigest()
    return StdioBinding(kind, gen_profile, f"stdio:in1:{kind}:" + digest)


def instance_http_scope(kind: str, profile: str) -> str:
    kind = validate_kind(kind)
    _validate_profile(profile)
    return f"{INSTANCE_HTTP_SCOPE_PREFIX}{kind}:{profile}"


def instance_stdio_scope(kind: str, profile: str) -> str:
    kind = validate_kind(kind)
    _validate_profile(profile)
    return f"{INSTANCE_STDIO_SCOPE_PREFIX}{kind}:{profile}"


def parse_instance_scope(scope: str | None) -> tuple[str, str] | None:
    """Parse instance-http/instance-stdio summary into (kind, profile64), else None."""
    if not isinstance(scope, str):
        return None
    kind = ""
    rest = ""
    if scope.startswith(INSTANCE_HTTP_SCOPE_PREFIX):
        rest = scope[len(INSTANCE_HTTP_SCOPE_PREFIX):]
    elif scope.startswith(INSTANCE_STDIO_SCOPE_PREFIX):
        rest = scope[len(INSTANCE_STDIO_SCOPE_PREFIX):]
    else:
        return None
    parts = rest.split(":")
    if len(parts) != 2:
        return None
    kind, profile = parts
    if kind not in SUPPORTED_INSTANCE_KINDS or not PROFILE.fullmatch(profile):
        return None
    return kind, profile


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400))


def load_secret_file(
    path: str | Path,
    *,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Load a Claude Code private instance secret file with strict filesystem checks."""
    from .platform_compat import get_app_state_dir

    raw_path = Path(path)
    if not raw_path.is_absolute():
        raise ValueError("Instance secret file path must be absolute")
    if state_dir is not None:
        base = Path(state_dir)
        if not base.is_absolute():
            raise ValueError("State directory must be absolute")
    else:
        base = Path(get_app_state_dir())

    try:
        secrets_dir = base / _SECRET_REL_DIR
        secrets_lstat = secrets_dir.lstat()
        if secrets_dir.is_symlink() or _is_reparse(secrets_lstat):
            raise ValueError("Redirected agent-secrets directory is not allowed")
        if ".." in raw_path.parts or raw_path.parent != secrets_dir:
            raise ValueError("Secret file must be directly inside agent-secrets")

        name_match = _SECRET_NAME_RE.fullmatch(raw_path.name)
        if not name_match:
            raise ValueError("Unexpected instance secret filename")

        before = raw_path.lstat()
        if raw_path.is_symlink() or _is_reparse(before) or not stat.S_ISREG(before.st_mode):
            raise ValueError("Redirected secret file is not allowed")
        if before.st_nlink != 1:
            raise ValueError("Hard-linked secret file is not allowed")

        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(str(raw_path), flags)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or _is_reparse(info)
                or info.st_nlink != 1
                or info.st_size <= 0
                or info.st_size > _MAX_SECRET_BYTES
                or (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino)
            ):
                raise ValueError("Invalid secret file handle metadata")
            chunks = bytearray()
            while len(chunks) <= _MAX_SECRET_BYTES:
                block = os.read(fd, _MAX_SECRET_BYTES + 1 - len(chunks))
                if not block:
                    break
                chunks.extend(block)
            raw = bytes(chunks)
        finally:
            os.close(fd)
        if len(raw) > _MAX_SECRET_BYTES:
            raise ValueError("Secret file exceeds size limit")
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Unreadable or invalid instance secret file") from exc

    if not isinstance(data, dict):
        raise ValueError("Instance secret payload must be a JSON object")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported instance secret schema_version")
    if data.get("kind") != "claude-code":
        raise ValueError("Unsupported secret file kind")
    profile = data.get("profile")
    credential = data.get("credential")
    if not isinstance(profile, str) or not PROFILE.fullmatch(profile) or profile != name_match.group(1):
        raise ValueError("Secret file profile mismatch")
    if not isinstance(credential, str) or not PROFILE.fullmatch(credential):
        raise ValueError("Invalid secret file credential")

    cleaned: dict[str, Any] = {}
    for field_name in ("state_dir", "coordination_db"):
        value = data.get(field_name)
        if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
            raise ValueError(f"Secret file {field_name} must be an absolute path")
        cleaned[field_name] = str(Path(value))
    return {
        "schema_version": 1,
        "kind": "claude-code",
        "profile": profile,
        "credential": credential,
        "state_dir": cleaned["state_dir"],
        "coordination_db": cleaned["coordination_db"],
    }


def profile_name(directory: Path, kind: str, profile: str) -> str:
    """Read a local instance label only. Never expose isolation paths to peers."""
    kind = validate_kind(kind)
    _validate_profile(profile)
    label = _KIND_DISPLAY_NAMES.get(kind, kind)
    fallback = f"{label} {profile[:8]}"
    if kind == "antigravity":
        folder = Path(directory) / "antigravity-profiles"
        guard_root = folder
    else:
        folder = Path(directory) / "agent-profiles" / kind
        guard_root = Path(directory) / "agent-profiles"
    record = folder / (profile + ".json")
    try:
        if (
            guard_root.is_symlink()
            or guard_root.is_junction()
            or folder.is_symlink()
            or folder.is_junction()
            or record.is_symlink()
            or not record.is_file()
        ):
            return fallback
        with record.open("rb") as stream:
            raw = stream.read(_MAX_PROFILE_META_BYTES + 1)
        if len(raw) > _MAX_PROFILE_META_BYTES:
            return fallback
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict):
            if kind != "antigravity" and "kind" in data and data["kind"] != kind:
                return fallback
            name = data.get("alias") or data.get("display_name")
            if isinstance(name, str) and name.isprintable() and 0 < len(name.strip()) <= 64:
                return name.strip()
    except (OSError, ValueError, RecursionError):
        pass
    return fallback
