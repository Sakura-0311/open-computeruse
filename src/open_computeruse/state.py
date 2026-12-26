"""Local preferences, DPAPI-protected authentication and bounded audit storage."""

import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import threading
import tomllib
from types import MappingProxyType

from .phase_timing import PHASES
from .private_files import create_private_bytes, read_private_bytes

_AUDIT_DETAIL = re.compile(r"[A-Za-z0-9.,\-_:= /@+*()\[\]\u4e00-\u9fff（）→]{1,200}")
_AUDIT_CLIENT_ID = re.compile(
    r"^(?:local_user|full-access(?:-[a-z0-9_-]{1,32})?|fp_[0-9a-f]{8,32}|oauth-[a-z0-9_-]{1,48})$"
)
TRANSPORT_TRACE_LINE_BYTES = 1024
_EVENT_FILE_BYTES = 1024 * 1024
_AUDIT_FILE_BYTES = 4 * 1024 * 1024


class Blob(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ct.POINTER(ct.c_ubyte))]


if os.name == "nt":
    crypt32 = ct.WinDLL("crypt32", use_last_error=True)
    kernel32 = ct.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ct.POINTER(Blob), wt.LPCWSTR, ct.POINTER(Blob), ct.c_void_p,
        ct.c_void_p, wt.DWORD, ct.POINTER(Blob),
    ]
    crypt32.CryptUnprotectData.argtypes = [
        ct.POINTER(Blob), ct.c_void_p, ct.POINTER(Blob), ct.c_void_p,
        ct.c_void_p, wt.DWORD, ct.POINTER(Blob),
    ]
    crypt32.CryptProtectData.restype = wt.BOOL
    crypt32.CryptUnprotectData.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ct.c_void_p]
    kernel32.LocalFree.restype = ct.c_void_p
else:
    crypt32 = None
    kernel32 = None
CLIENT_CREDENTIALS = ("spark-web", "gemini-windows")


def dpapi(value: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        # Non-Windows POSIX fallback: store inside 0600-permissioned per-user state files.
        return value
    source_buffer = (ct.c_ubyte * len(value)).from_buffer_copy(value)
    source = Blob(len(value), source_buffer)
    result = Blob()
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    try:
        if not function(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
            raise OSError(ct.get_last_error(), "Windows DPAPI failed")
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(source_buffer, 0, len(value))
        if result.data:
            ct.memset(result.data, 0, result.size)
            kernel32.LocalFree(result.data)


class LocalState:
    def __init__(self, folder: Path, *, startup_config: dict | None = None):
        self.folder = folder
        self.token_path = folder / "token.dpapi"
        self.audit_path = folder / "audit.jsonl"
        self.transport_trace_path = folder / "transport-trace.jsonl"
        self.connector_status_path = folder / "connector-status.json"
        self._connector_request_id: str | None = None
        self.audit_lock = threading.Lock()
        self.operator_session_id = secrets.token_hex(8)
        config_path = folder / "config.toml"
        if startup_config is None:
            self.config = tomllib.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        else:
            self.config = MappingProxyType({
                name: tuple(value) if isinstance(value, list) else value for name, value in startup_config.items()
            })

    def initialize(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            if not self.token_path.exists():
                create_private_bytes(self.token_path, dpapi(secrets.token_urlsafe(32).encode("ascii"), protect=True))
            self.token()  # Fail closed on unsafe existing credentials.
            return
        if self.token_path.exists():
            return
        temporary = self.folder / f"token-{secrets.token_hex(8)}.tmp"
        temporary.write_bytes(dpapi(secrets.token_urlsafe(32).encode("ascii"), protect=True))
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        try:
            os.rename(temporary, self.token_path)
        except FileExistsError:
            pass
        finally:
            temporary.unlink(missing_ok=True)

    def token(self) -> str:
        return dpapi(read_private_bytes(self.token_path), protect=False).decode("ascii")

    def client_token_path(self, client: str) -> Path:
        if client not in CLIENT_CREDENTIALS:
            raise ValueError("Unsupported MCP client credential.")
        return self.folder / f"credential-{client}.dpapi"

    def client_token(self, client: str) -> str | None:
        try:
            value = read_private_bytes(self.client_token_path(client), limit=2049)
            if not 1 <= len(value) <= 2048:
                return None
            decoded = dpapi(value, protect=False).decode("ascii")
            return decoded if len(decoded) == 43 and all(c.isalnum() or c in "_-" for c in decoded) else None
        except (OSError, UnicodeError):
            return None

    def provision_client_token(self, client: str) -> str:
        path = self.client_token_path(client)
        self.folder.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            if not path.exists():
                create_private_bytes(path, dpapi(secrets.token_urlsafe(32).encode("ascii"), protect=True))
            value = self.client_token(client)
            if value is None:
                raise ValueError("Local MCP client credential cannot be read.")
            return value
        if not path.exists():
            temporary = self.folder / f"credential-{secrets.token_hex(8)}.tmp"
            temporary.write_bytes(dpapi(secrets.token_urlsafe(32).encode("ascii"), protect=True))
            try:
                os.rename(temporary, path)
            except FileExistsError:
                pass
            finally:
                temporary.unlink(missing_ok=True)
        value = self.client_token(client)
        if value is None:
            raise ValueError("Local MCP client credential cannot be read.")
        return value

    def list_setting(self, name: str) -> list[str]:
        values = self.config.get(name, [])
        if not isinstance(values, (list, tuple)) or any(not isinstance(value, str) for value in values):
            raise ValueError(f"{name} must be an array of strings")
        return list(values) if isinstance(values, tuple) else values

    def optional_path(self, name: str) -> Path | None:
        value = self.config.get(name)
        if value is None:
            return None
        path = Path(value)
        if not path.is_absolute():
            raise ValueError(f"{name} must be an absolute path")
        return path

    def audit(
        self, tool: str, risk: str, outcome: str, duration_ms: int, *,
        client_id: str | None = None, phases: dict[str, float] | None = None, detail: str | None = None,
    ) -> None:
        entry = {
            "tool": tool,
            "risk": risk,
            "result": outcome,
            "duration_ms": duration_ms,
        }
        if client_id is not None and (
            client_id in CLIENT_CREDENTIALS or _AUDIT_CLIENT_ID.fullmatch(str(client_id))
        ):
            entry["client_id"] = client_id
        if phases:
            entry.update({name: value for name, value in phases.items() if name in PHASES})
        if detail is not None:
            collapsed = " ".join(str(detail).split())
            if collapsed:
                try:
                    from .interop import scan_secret_morphology
                    secret_hits = scan_secret_morphology(collapsed)
                except Exception:
                    secret_hits = []
                if secret_hits:
                    cleaned = f"[redacted:{','.join(secret_hits)}]"[:200]
                else:
                    cleaned = collapsed[:200]
                if _AUDIT_DETAIL.fullmatch(cleaned):
                    entry["detail"] = cleaned
        self._write_event(self.audit_path, entry, max_bytes=_AUDIT_FILE_BYTES)

    def trace_transport(self, event: dict) -> None:
        self._write_event(self.transport_trace_path, {
            **event, "schema_version": 2,
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        }, line_limit=TRANSPORT_TRACE_LINE_BYTES)

    def update_connector_status(self, event: dict) -> None:
        """Keep the latest authorized connector attempt for the local console."""
        with self.audit_lock:
            stage = event["stage"]
            request_id = event.get("request_id")
            if stage in {"waiting", "ingress"}:
                self._connector_request_id = request_id
            elif request_id != self._connector_request_id:
                return
            record = self._event_record({"schema_version": 1, **event})
            temporary = self.folder / f".connector-status-{secrets.token_hex(8)}.tmp"
            output = temporary.open("x", encoding="utf-8")
            try:
                with output:
                    output.write(json.dumps(record) + "\n")
                temporary.replace(self.connector_status_path)
            finally:
                temporary.unlink(missing_ok=True)

    def _event_record(self, entry: dict) -> dict:
        return {
            "time": datetime.now(timezone.utc).isoformat(),
            "service_session": self.operator_session_id,
            **entry,
        }

    def _write_event(self, path: Path, entry: dict, *, line_limit: int | None = None, max_bytes: int | None = None) -> None:
        record = self._event_record(entry)
        line = json.dumps(record) + "\n"
        if line_limit is not None and len(line) > line_limit:
            return
        limit_bytes = _EVENT_FILE_BYTES if max_bytes is None else max_bytes
        with self.audit_lock:
            if path.exists():
                size = path.stat().st_size
                rotate = size >= limit_bytes if line_limit is None else size + len(line) > limit_bytes
                if rotate:
                    path.replace(path.with_suffix(".previous.jsonl"))
            with path.open("a", encoding="utf-8", newline="\n" if line_limit is not None else None) as output:
                output.write(line)

    def recent_audit(self, limit: int, *, client_id: str | None = None) -> list[dict]:
        with self.audit_lock:
            if not self.audit_path.exists():
                return []
            lines = [line for line in self.audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if client_id is None:
            return [json.loads(line) for line in lines[-limit:]]
        matches = []
        for line in reversed(lines):
            event = json.loads(line)
            if event.get("client_id") == client_id:
                matches.append(event)
                if len(matches) == limit:
                    break
        return list(reversed(matches))
