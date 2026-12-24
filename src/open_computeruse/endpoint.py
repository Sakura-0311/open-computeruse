"""The repository's single MCP listener and V2 reverse-forward definition."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

from .platform_compat import get_app_state_dir


_REPO_ROOT = Path(__file__).resolve().parents[2]
_REPO_CONFIG_PATH = _REPO_ROOT / "mcp-endpoint.json"
_REPO_EXAMPLE_PATH = _REPO_ROOT / "mcp-endpoint.example.json"
_PKG_CONFIG_PATH = Path(__file__).with_name("mcp-endpoint.json")


def _default_config_path() -> Path:
    if _REPO_CONFIG_PATH.is_file():
        return _REPO_CONFIG_PATH
    if _PKG_CONFIG_PATH.is_file():
        return _PKG_CONFIG_PATH
    if (_REPO_ROOT / "pyproject.toml").is_file() or _REPO_EXAMPLE_PATH.is_file():
        return _REPO_CONFIG_PATH
    return (get_app_state_dir() / "mcp-endpoint.json").resolve()


CONFIG_PATH = _default_config_path()
DEFAULT_ENDPOINT_CONFIG: dict[str, Any] = {
    "bind_host": "127.0.0.1",
    "bind_port": 8001,
    "tunnel_host": "127.0.0.1",
    "tunnel_port": 18001,
    "path": "/mcp",
}
_TS_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.ts\.net$")


def default_tunnel_extension_path() -> Path:
    return (get_app_state_dir() / "tunnel-extension.json").resolve()


def default_tunnel_extension_config() -> dict[str, Any]:
    return {
        "mode": "standard",
        "tailscale_funnel": {
            "enabled": False,
            "port": 443,
        },
    }


def load_tunnel_extension_config(path: Path | None = None) -> dict[str, Any]:
    target = path or default_tunnel_extension_path()
    default_cfg = default_tunnel_extension_config()
    if not target.is_file():
        return default_cfg
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return default_cfg
        mode = raw.get("mode")
        if mode not in {"standard", "tailscale_funnel"}:
            mode = "standard"
        ts_raw = raw.get("tailscale_funnel")
        ts_cfg = ts_raw if isinstance(ts_raw, dict) else {}
        enabled = bool(ts_cfg.get("enabled", False))
        port = ts_cfg.get("port", 443)
        if type(port) is not int or not (1 <= port <= 65535):
            port = 443
        return {
            "mode": mode,
            "tailscale_funnel": {
                "enabled": enabled,
                "port": port,
            },
        }
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return default_cfg


def save_tunnel_extension_config(config: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = path or default_tunnel_extension_path()
    mode = config.get("mode") if isinstance(config, dict) else "standard"
    if mode not in {"standard", "tailscale_funnel"}:
        mode = "standard"
    ts_raw = config.get("tailscale_funnel") if isinstance(config, dict) else {}
    ts_cfg = ts_raw if isinstance(ts_raw, dict) else {}
    port = ts_cfg.get("port", 443)
    if type(port) is not int or not (1 <= port <= 65535):
        port = 443
    normalized = {
        "mode": mode,
        "tailscale_funnel": {
            "enabled": bool(ts_cfg.get("enabled", mode == "tailscale_funnel")),
            "port": port,
        },
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return normalized


def validate_tailscale_public_base_url(url: str | None) -> str | None:
    if url is None:
        return None
    if not isinstance(url, str):
        raise ValueError("public_url must be a string or null.")
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        return None
    if cleaned.endswith("/mcp"):
        cleaned = cleaned[:-len("/mcp")].rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Tailscale Funnel public_url must be an exact https://<node>.<tailnet>.ts.net origin.")
    if parsed.username or parsed.password or "*" in parsed.netloc:
        raise ValueError("Tailscale Funnel public_url must not contain credentials or wildcards.")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not _TS_HOST_RE.fullmatch(host):
        raise ValueError("Tailscale Funnel public_url host must be a single exact *.ts.net hostname.")
    if parsed.port not in {None, 443}:
        raise ValueError("Tailscale Funnel public_url port must be 443.")
    return f"https://{host}"


@dataclass(frozen=True)
class Endpoint:
    bind_host: str
    bind_port: int
    tunnel_host: str
    tunnel_port: int
    path: str

    @property
    def loopback(self) -> tuple[str, int]:
        return self.bind_host, self.bind_port

    @property
    def forward(self) -> str:
        return f"{self.tunnel_host}:{self.tunnel_port}:{self.bind_host}:{self.bind_port}"

    @property
    def local_url(self) -> str:
        return f"http://{self.bind_host}:{self.bind_port}{self.path}"


def ensure_endpoint_config(target: Path | None = None) -> Path | None:
    """Create mcp-endpoint.json from example template or safe loopback defaults if missing."""
    dest = target or CONFIG_PATH
    if dest.is_file():
        return dest
    payload: dict[str, Any] = dict(DEFAULT_ENDPOINT_CONFIG)
    for candidate in (dest.with_name("mcp-endpoint.example.json"), _REPO_EXAMPLE_PATH):
        if candidate.is_file():
            try:
                loaded = json.loads(candidate.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    payload = loaded
                    break
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return dest
    except OSError:
        return None


def load_endpoint(path: Path = CONFIG_PATH) -> Endpoint:
    if not path.is_file():
        created = ensure_endpoint_config(path)
        if created is None or not path.is_file():
            return Endpoint(
                DEFAULT_ENDPOINT_CONFIG["bind_host"],
                DEFAULT_ENDPOINT_CONFIG["bind_port"],
                DEFAULT_ENDPOINT_CONFIG["tunnel_host"],
                DEFAULT_ENDPOINT_CONFIG["tunnel_port"],
                DEFAULT_ENDPOINT_CONFIG["path"],
            )
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError
        bind_host, tunnel_host = value["bind_host"], value["tunnel_host"]
        bind_port, tunnel_port, endpoint_path = value["bind_port"], value["tunnel_port"], value["path"]
        if (bind_host != "127.0.0.1" or tunnel_host != "127.0.0.1"
                or type(bind_port) is not int or not 1 <= bind_port <= 65535
                or type(tunnel_port) is not int or not 1 <= tunnel_port <= 65535
                or bind_port == tunnel_port or endpoint_path != "/mcp"):
            raise ValueError
        return Endpoint(bind_host, bind_port, tunnel_host, tunnel_port, endpoint_path)
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("mcp-endpoint.json must define one IPv4 loopback MCP endpoint and its V2 forward.") from error


ENDPOINT = load_endpoint()
