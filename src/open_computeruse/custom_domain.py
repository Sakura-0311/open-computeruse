"""自有域名模式配置、旧环境变量自动迁移、真实连通探测与精准报错分类。"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .endpoint import load_tunnel_extension_config
from .platform_compat import get_app_state_dir
from .tunnel_network import PROBE_TIMEOUT, proxy_settings

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TUNNEL_LOG_LOCK = threading.Lock()
_TUNNEL_LOG_MAX_BYTES = 256 * 1024

LEGACY_PUBLIC_URL_ENV_VARS = ("OPEN_COMPUTERUSE_PUBLIC_URL", "GEMINI_MCP_PUBLIC_URL")

ERROR_CATEGORIES = (
    "dns-failed",
    "connect-timeout",
    "proxy-blocked",
    "tls-failed",
    "backend-unresponsive",
    "remote-disabled",
)

DIAGNOSTICS_ZH = {
    "dns-failed": "DNS 解析失败：无法解析该域名，请检查域名拼写与 DNS 记录是否生效。",
    "connect-timeout": "连接超时：公网入口长时间无响应，请检查 Cloudflare Tunnel 或反向代理网络链路。",
    "proxy-blocked": "代理拦截：系统代理拦截或拒绝了连接，请将该自有域名加入代理直连规则或检查代理设置。",
    "tls-failed": "证书问题：HTTPS 证书校验失败（过期、不受信任或域名不匹配），请检查边缘 TLS 证书配置。",
    "backend-unresponsive": "后端未响应：已到达公网边缘但未连通本机 opencomputeruse 服务，请确认隧道进程已启动并指向本机端口。",
    "remote-disabled": "远程访问总开关已关闭或已到期：公网隧道已连通本机，但远程开关拦截了请求，请在控制台重新开启。",
}


def default_custom_domain_path() -> Path:
    return (get_app_state_dir() / "custom-domain.json").resolve()


def default_custom_domain_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "url": "",
        "migrated_from_env": False,
        "migrated_source": "",
    }


def _is_valid_custom_hostname(host: str) -> bool:
    if not host or len(host) > 253 or host in {"localhost", "localhost.localdomain"}:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2:
        return False
    return all(_LABEL_RE.fullmatch(label) is not None for label in labels)


def validate_custom_domain_url(url: str | None) -> tuple[str, str, str] | None:
    """校验并规范化自有域名 HTTPS 地址，返回 (mcp_url, base_url, host_header)。"""
    if url is None:
        return None
    if not isinstance(url, str):
        raise ValueError("自有域名地址必须是字符串。")
    cleaned = url.strip()
    if not cleaned:
        return None
    if len(cleaned) > 255 or not cleaned.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in cleaned):
        raise ValueError("自有域名地址包含非法字符或长度超限。")
    if "?" in cleaned or "#" in cleaned or "\\" in cleaned or "*" in cleaned:
        raise ValueError("自有域名地址不允许包含查询参数、锚点、反斜杠或通配符。")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("自有域名仅支持 https:// 开头的安全地址。")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("自有域名地址不允许包含账号密码信息。")
    if not parsed.hostname:
        raise ValueError("请填写完整的 HTTPS 域名（例如 https://mcp.example.com）。")
    host = parsed.hostname.rstrip(".").lower()
    if not _is_valid_custom_hostname(host):
        raise ValueError("请填写有效的公网域名（不支持裸 IP 或 localhost）。")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("自有域名端口号无效。") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("自有域名端口号必须在 1 到 65535 之间。")

    host_header = host if port in {None, 443} else f"{host}:{port}"
    origin = f"https://{host_header}"

    raw_path = (parsed.path or "").rstrip("/")
    if raw_path and "//" in raw_path:
        raise ValueError("自有域名路径格式无效。")
    if not raw_path:
        prefix = ""
        mcp_path = "/mcp"
    elif raw_path.endswith("/mcp"):
        prefix = raw_path[:-len("/mcp")].rstrip("/")
        mcp_path = raw_path
    else:
        prefix = raw_path
        mcp_path = f"{raw_path}/mcp"

    base_url = f"{origin}{prefix}"
    mcp_url = f"{origin}{mcp_path}"
    return mcp_url, base_url, host_header


def load_custom_domain_config(path: Path | None = None) -> dict[str, Any]:
    target = path or default_custom_domain_path()
    default_cfg = default_custom_domain_config()
    if not target.is_file():
        return default_cfg
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return default_cfg
        raw_url = raw.get("url")
        normalized_url = ""
        if isinstance(raw_url, str) and raw_url.strip():
            parsed = validate_custom_domain_url(raw_url)
            if parsed is not None:
                normalized_url = parsed[0]
        enabled = bool(raw.get("enabled", False)) and bool(normalized_url)
        migrated_from_env = bool(raw.get("migrated_from_env", False))
        migrated_source = str(raw.get("migrated_source") or "").strip()[:64]
        return {
            "enabled": enabled,
            "url": normalized_url,
            "migrated_from_env": migrated_from_env,
            "migrated_source": migrated_source,
        }
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return default_cfg


def save_custom_domain_config(config: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = path or default_custom_domain_path()
    raw_url = config.get("url") if isinstance(config, dict) else ""
    normalized_url = ""
    if isinstance(raw_url, str) and raw_url.strip():
        parsed = validate_custom_domain_url(raw_url)
        if parsed is not None:
            normalized_url = parsed[0]
    enabled = bool(config.get("enabled", False)) if isinstance(config, dict) else False
    if enabled and not normalized_url:
        raise ValueError("启用自有域名模式前请先填写有效的 HTTPS 域名。")
    normalized = {
        "enabled": enabled,
        "url": normalized_url,
        "migrated_from_env": bool(config.get("migrated_from_env", False)) if isinstance(config, dict) else False,
        "migrated_source": str((config.get("migrated_source") if isinstance(config, dict) else "") or "").strip()[:64],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return normalized


def log_custom_domain_event(message: str, root: Path | None = None) -> None:
    """将自有域名状态与人话诊断写入与隧道一致的 tunnel.log，不写任何令牌。"""
    base = root or Path(__file__).resolve().parents[2]
    log_path = base / ".state" / "ssh-v2" / "tunnel.log"
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    safe_msg = re.sub(r"[\r\n]+", " ", str(message or "")).strip()[:512]
    if not safe_msg:
        return
    line = f"[{timestamp}] [custom-domain] {safe_msg}\n"
    with _TUNNEL_LOG_LOCK, suppress(OSError, ValueError):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > _TUNNEL_LOG_MAX_BYTES:
            data = log_path.read_bytes()[-(_TUNNEL_LOG_MAX_BYTES // 2):]
            _, _, data = data.partition(b"\n")
            log_path.write_bytes(data)
        with log_path.open("a", encoding="utf-8", errors="replace") as stream:
            stream.write(line)


def migrate_legacy_public_url_env(
    path: Path | None = None,
    *,
    state_config: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
    tunnel_ext_path: Path | None = None,
    log_root: Path | None = None,
) -> dict[str, Any]:
    """若尚未保存过自有域名配置，自动从旧环境变量或 config.toml 迁移，不覆盖现有设置。"""
    target = path or default_custom_domain_path()
    if target.is_file():
        return load_custom_domain_config(target)

    # 若用户已显式开启 Tailscale Funnel，不抢占当前隧道模式
    ext_cfg = load_tunnel_extension_config(tunnel_ext_path)
    if ext_cfg.get("mode") == "tailscale_funnel" and ext_cfg.get("tailscale_funnel", {}).get("enabled"):
        return default_custom_domain_config()

    env = environ if environ is not None else os.environ
    candidates: list[tuple[str, str]] = []
    for key in LEGACY_PUBLIC_URL_ENV_VARS:
        raw = str(env.get(key) or "").strip()
        if raw:
            candidates.append((key, raw))
    if state_config is not None:
        raw_cfg = state_config.get("public_url")
        if isinstance(raw_cfg, str) and raw_cfg.strip():
            candidates.append(("config.toml:public_url", raw_cfg.strip()))

    for source_name, raw_url in candidates:
        try:
            parsed = validate_custom_domain_url(raw_url)
        except ValueError:
            continue
        if parsed is None:
            continue
        mcp_url, _base_url, host_header = parsed
        # *.ts.net 属于 Tailscale Funnel 域名，不误迁入自有域名模式
        if host_header.split(":", 1)[0].endswith(".ts.net"):
            continue
        migrated = save_custom_domain_config(
            {
                "enabled": True,
                "url": mcp_url,
                "migrated_from_env": True,
                "migrated_source": source_name,
            },
            target,
        )
        log_custom_domain_event(
            f"已自动从旧配置 {source_name} 迁移自有域名入口：{mcp_url}",
            root=log_root,
        )
        return migrated

    return default_custom_domain_config()


def diagnostic_message(category: str) -> str:
    return DIAGNOSTICS_ZH.get(category, DIAGNOSTICS_ZH["backend-unresponsive"])


def classify_custom_domain_error(
    error: object = None,
    *,
    http_status: int | None = None,
    response_body: str = "",
    proxy_detected: bool = False,
) -> str:
    """将自有域名掉线原因归类为 5 类核心故障或远程开关拦截。"""
    body_lower = (response_body or "").lower()
    if http_status == 403 and (
        "remote_access_disabled" in body_lower or "remote_access_expired" in body_lower
    ):
        return "remote-disabled"

    if http_status is not None:
        if http_status in (407, 451):
            return "proxy-blocked"
        if http_status in (525, 526):
            return "tls-failed"
        if http_status in (408, 504, 522, 524):
            return "connect-timeout"
        # Cloudflare Tunnel 断连常见返回 530 (1033) / 502 / 503 / 521 / 523
        if http_status in (500, 502, 503, 520, 521, 523, 530) or http_status >= 500:
            return "backend-unresponsive"
        if http_status == 403 and proxy_detected and any(k in body_lower for k in ("proxy", "blocked", "denied")):
            return "proxy-blocked"
        return "backend-unresponsive"

    if error is None:
        return "backend-unresponsive"

    if isinstance(error, URLError):
        return classify_custom_domain_error(error.reason, proxy_detected=proxy_detected)
    if isinstance(error, ssl.SSLError):
        return "tls-failed"
    if isinstance(error, socket.gaierror):
        return "dns-failed"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "connect-timeout"
    if isinstance(error, (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "proxy-blocked" if proxy_detected else "backend-unresponsive"

    text = str(error).lower()
    if any(
        s in text
        for s in (
            "proxy authentication",
            "proxy-error",
            "proxy connect",
            "proxy denied",
            "proxy name resolution",
            "tunnel connection failed",
            "407 proxy",
            "cannot connect to proxy",
        )
    ):
        return "proxy-blocked"
    if any(
        s in text
        for s in (
            "certificate verify",
            "certificate_verify_failed",
            "ssl:",
            "tls handshake",
            "wrong version number",
            "certificate has expired",
            "hostname mismatch",
            "self-signed",
            "trustfailure",
            "securechannelfailure",
        )
    ):
        return "tls-failed"
    if any(
        s in text
        for s in (
            "getaddrinfo",
            "could not resolve",
            "name resolution",
            "name or service not known",
            "no such host",
            "nodename nor servname",
            "nameresolutionfailure",
            "enotfound",
        )
    ):
        return "dns-failed"
    if any(s in text for s in ("timed out", "timeout", "10060")):
        return "connect-timeout"
    if proxy_detected and any(s in text for s in ("connection refused", "10061", "proxy")):
        return "proxy-blocked"
    return "backend-unresponsive"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_custom_domain(
    url: str,
    *,
    timeout: float = PROBE_TIMEOUT + 1.0,
    opener=None,
    log_root: Path | None = None,
    proxies: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """不携带凭据探测自有域名 /mcp 入口，确认到达本机且返回 Bearer 质询。"""
    parsed = validate_custom_domain_url(url)
    if parsed is None:
        raise ValueError("自有域名未配置。")
    mcp_url, _base_url, host_header = parsed
    active_proxies = dict(proxies) if proxies is not None else proxy_settings()
    proxy_detected = bool(active_proxies.get("https") or active_proxies.get("all") or active_proxies.get("http"))
    http_opener = opener if opener is not None else build_opener(_NoRedirect)
    req = Request(
        mcp_url,
        method="GET",
        headers={
            "User-Agent": "Open-Computer-Use-Custom-Domain-Check/1.0",
            "Accept": "application/json",
            "Connection": "close",
        },
    )
    started = time.monotonic()
    status_code: int | None = None
    challenge = ""
    body_text = ""

    try:
        with http_opener.open(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", 200))
            challenge = str(resp.headers.get("WWW-Authenticate") or "")
            body_text = resp.read(2048).decode("utf-8", errors="replace")
    except HTTPError as err:
        status_code = int(err.code)
        challenge = str(err.headers.get("WWW-Authenticate") or "") if err.headers else ""
        with suppress(Exception):
            body_text = err.read(2048).decode("utf-8", errors="replace")
    except Exception as exc:
        latency_ms = round((time.monotonic() - started) * 1000)
        category = classify_custom_domain_error(exc, proxy_detected=proxy_detected)
        reason = diagnostic_message(category)
        log_custom_domain_event(f"探测失败 ({host_header}) [{category}] {reason}", root=log_root)
        return {
            "ok": False,
            "tunnel_connected": False,
            "entry_verified": False,
            "category": category,
            "reason": reason,
            "status_code": None,
            "latency_ms": latency_ms,
            "mcp_url": mcp_url,
            "proxy_detected": proxy_detected,
        }

    latency_ms = round((time.monotonic() - started) * 1000)
    if status_code == 401 and "bearer" in challenge.lower():
        return {
            "ok": True,
            "tunnel_connected": True,
            "entry_verified": True,
            "category": "ok",
            "reason": f"自有域名入口已连通并验证通过（{latency_ms} ms）。",
            "status_code": status_code,
            "latency_ms": latency_ms,
            "mcp_url": mcp_url,
            "proxy_detected": proxy_detected,
        }

    category = classify_custom_domain_error(
        http_status=status_code,
        response_body=body_text,
        proxy_detected=proxy_detected,
    )
    reason = diagnostic_message(category)
    tunnel_connected = category == "remote-disabled"
    log_custom_domain_event(
        f"探测异常 ({host_header}) HTTP {status_code} [{category}] {reason}",
        root=log_root,
    )
    return {
        "ok": False,
        "tunnel_connected": tunnel_connected,
        "entry_verified": False,
        "category": category,
        "reason": reason,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "mcp_url": mcp_url,
        "proxy_detected": proxy_detected,
    }
