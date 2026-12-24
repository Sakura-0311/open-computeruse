"""Connection diagnostics, proxy routing and local-only fallback control.
No endpoint URLs, credentials, or untrusted error text are emitted to logs.
"""
from __future__ import annotations

import base64
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import threading
import time
from urllib.error import URLError
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, getproxies_environment, proxy_bypass

PROBE_TIMEOUT = 3.0
MAX_RECONNECTS = 8
PROXY_KEY = "OCU_SSH_PROXY"


def fallback_enabled(path: Path | None = None) -> bool:
    from .platform_compat import get_app_state_dir
    target = path or (get_app_state_dir() / "tunnel-recovery.json")
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
        return isinstance(data, dict) and data.get("auto_fallback", True) is True
    except FileNotFoundError:
        return True
    except (OSError, ValueError, TypeError):
        return False  # Never expose a new route on unreadable preferences.


def proxy_settings() -> dict[str, str]:
    # urllib on Windows uses the registry only if there are no environment
    # proxies. Merge them (an explicit environment value takes precedence).
    system = {}
    if os.name == "nt":
        from urllib.request import getproxies_registry
        try:
            system = getproxies_registry()
        except OSError:
            pass
    try:
        return {**system, **getproxies(), **getproxies_environment()}
    except OSError:
        return system


def inherited_proxy_env() -> dict[str, str]:
    env = dict(os.environ)
    for name, value in proxy_settings().items():
        if name in {"http", "https", "all", "no"}:
            env.setdefault(name.upper() + "_PROXY", value)
    return env


def ssh_proxy(host: str, proxies: dict[str, str] | None = None) -> str | None:
    settings = proxies if proxies is not None else proxy_settings()
    try:
        # Respect NO_PROXY and the Windows bypass list; never route loopback.
        if proxy_bypass(host) or host in {"localhost", "127.0.0.1", "::1"}:
            return None
    except OSError:
        return None
    for source in ("all", "socks", "https", "http"):
        value = settings.get(source)
        if not value:
            continue
        try:
            parsed = urlsplit(value if "://" in value else "http://" + value)
            if (parsed.scheme in {"http", "https", "socks5", "socks5h"}
                    and parsed.hostname and parsed.port and parsed.path in {"", "/"}
                    and not parsed.query and not parsed.fragment):
                return parsed.geturl()
        except ValueError:
            continue
    return None


def classify_failure(error: object, *, proxy: bool = False) -> str:
    # Only typed/canonical categories are returned; never serialize the input.
    if isinstance(error, URLError):
        return classify_failure(error.reason, proxy=proxy)
    if isinstance(error, ssl.SSLError):
        return "tls-failed"
    if isinstance(error, socket.gaierror):
        return "dns-failed"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "connect-timeout"
    if isinstance(error, (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "proxy-blocked" if proxy else "node-refused"
    value = str(error).lower()
    if any(s in value for s in ("unprotected private key file", "bad permissions", "bad owner or permissions")):
        return "identity-acl-failed"
    if any(s in value for s in ("host key verification failed", "remote host identification has changed", "permission denied (publickey", "no matching host key")):
        return "ssh-security"
    if any(s in value for s in ("remote port forwarding failed", "cannot listen to port", "address already in use")):
        return "remote-port-busy"
    if any(s in value for s in ("proxy authentication", "proxy-error", "tunnel connection failed", "proxy connect", "proxy denied", "407 proxy")):
        return "proxy-blocked"
    if any(s in value for s in ("could not resolve hostname", "getaddrinfo", "name resolution", "name or service not known", "no such host", "nodename nor servname")):
        return "dns-failed"
    if any(s in value for s in ("certificate verify", "ssl:", "tls handshake", "wrong version number", "certificate has expired")):
        return "tls-failed"
    if any(s in value for s in ("timed out", "timeout", "10060")):
        return "connect-timeout"
    if any(s in value for s in ("connection refused", "administratively prohibited", "connection reset", "connection closed", "remote end closed connection", "10061", "10054", "kex_exchange_identification")):
        return "node-refused"
    return "proxy-blocked" if proxy else "ssh-failed"


def http_failure(code: int) -> str:
    if code in (407, 451):
        return "proxy-blocked"
    if code in (408, 504):
        return "connect-timeout"
    if code in (403, 429, 502, 503):
        return "node-refused"
    return "gateway-check"


def hub_funnel_call(action: str, access_mode: str) -> dict:
    """Only the existing loopback authenticated admin channel; no proxy."""
    from .endpoint import ENDPOINT
    from .hub_daemon import read_hub_runtime, probe_hub_daemon
    if action not in {"fallback-start", "fallback-stop", "status"}:
        raise ValueError("Invalid fallback action")
    desc = read_hub_runtime()
    if (not desc or desc.get("host") != "127.0.0.1"
            or desc.get("port") != ENDPOINT.bind_port
            or desc.get("access_mode") != access_mode
            or not probe_hub_daemon(desc, timeout_s=PROBE_TIMEOUT)):
        return {"ok": False, "error": "hub-unavailable"}
    conn = HTTPConnection("127.0.0.1", int(desc["port"]), timeout=15)
    try:
        conn.request("GET" if action == "status" else "POST",
                     "/_hub/admin/tunnel-extension/" + action,
                     headers={"Authorization": "Bearer " + desc["local_token"],
                              "Accept": "application/json", "Connection": "close"})
        response = conn.getresponse()
        value = json.loads(response.read(65537))
        return value if isinstance(value, dict) else {"ok": False, "error": "funnel-failed"}
    except (OSError, HTTPException, ValueError, TypeError):
        return {"ok": False, "error": "hub-unavailable"}
    finally:
        conn.close()


def _read_exact(sock, n: int, deadline: float | None = None) -> bytes:
    result = bytearray()
    while len(result) < n:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("proxy-error: handshake timeout")
            sock.settimeout(remaining)
        part = sock.recv(n - len(result))
        if not part:
            raise OSError("proxy-error: truncated response")
        result.extend(part)
    return bytes(result)


def connect_via_proxy(proxy_url: str, host: str, port: int):
    """Open a CONNECT/SOCKS5 byte stream. SSH still checks the pinned host key."""
    p = urlsplit(proxy_url)
    deadline = time.monotonic() + PROBE_TIMEOUT
    stream = socket.create_connection((p.hostname, p.port), timeout=PROBE_TIMEOUT)
    try:
        stream.settimeout(max(.001, deadline-time.monotonic()))
        if p.scheme == "https":
            stream = ssl.create_default_context().wrap_socket(stream, server_hostname=p.hostname)
        if p.scheme in ("http", "https"):
            authority = f"{host}:{port}"
            head = f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n"
            if p.username is not None:
                creds = f"{unquote(p.username)}:{unquote(p.password or '')}".encode("utf-8")
                head += "Proxy-Authorization: Basic " + base64.b64encode(creds).decode("ascii") + "\r\n"
            stream.sendall((head + "\r\n").encode("ascii"))
            response = bytearray()
            # Byte-by-byte avoids consuming any SSH banner beyond the headers.
            while not response.endswith(b"\r\n\r\n"):
                response.extend(_read_exact(stream, 1, deadline))
                if len(response) > 16384:
                    raise OSError("proxy-error: oversized CONNECT headers")
            if not re.match(rb"HTTP/1\.[01] 200(?: |\r)", response):
                raise OSError("proxy-error: CONNECT refused")
        elif p.scheme in ("socks5", "socks5h"):
            auth = p.username is not None
            stream.sendall(b"\x05\x01" + (b"\x02" if auth else b"\x00"))
            if _read_exact(stream, 2, deadline) != (b"\x05\x02" if auth else b"\x05\x00"):
                raise OSError("proxy-error: SOCKS5 method refused")
            if auth:
                user = unquote(p.username).encode("utf-8")
                password = unquote(p.password or "").encode("utf-8")
                if not 0 < len(user) <= 255 or len(password) > 255:
                    raise OSError("proxy-error: SOCKS5 credentials invalid")
                stream.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
                if _read_exact(stream, 2, deadline) != b"\x01\x00":
                    raise OSError("proxy-error: SOCKS5 authentication refused")
            raw_host = host.encode("idna")
            if p.scheme == "socks5":  # Local DNS for socks5, remote DNS for socks5h.
                address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
                family, _, _, _, sockaddr = address
                destination = (b"\x01" if family == socket.AF_INET else b"\x04") + socket.inet_pton(family, sockaddr[0])
            else:
                if len(raw_host) > 255:
                    raise OSError("proxy-error: hostname too long")
                destination = b"\x03" + bytes([len(raw_host)]) + raw_host
            stream.sendall(b"\x05\x01\x00" + destination + int(port).to_bytes(2, "big"))
            ver, status, _, atype = _read_exact(stream, 4, deadline)
            if ver != 5 or status != 0:
                raise OSError("proxy-error: SOCKS5 connection refused")
            size = {1: 4, 4: 16}.get(atype)
            if atype == 3:
                size = _read_exact(stream, 1, deadline)[0]
            if size is None:
                raise OSError("proxy-error: SOCKS5 invalid address")
            _read_exact(stream, size + 2, deadline)
        else:
            raise OSError("proxy-error: unsupported proxy scheme")
        stream.settimeout(None)
        return stream
    except BaseException:
        stream.close()
        raise


def proxy_command() -> int:
    # OpenSSH invokes this fixed helper only. Never print the proxy URL.
    try:
        if len(sys.argv) != 3 or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", sys.argv[1]):
            return 2
        port = int(sys.argv[2])
        if not 1 <= port <= 65535:
            return 2
        # A peer may close while OpenSSH still holds this pipe open. A daemon
        # blocked in BufferedReader can retain its lock during interpreter
        # finalization (fatal _enter_buffered_busy on Windows). Read the raw
        # descriptor instead so shutdown never waits on the buffered lock.
        stdin_fd = sys.stdin.fileno()
        if os.name == "nt":
            import msvcrt
            msvcrt.setmode(stdin_fd, os.O_BINARY)
            msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        stream = connect_via_proxy(os.environ[PROXY_KEY], sys.argv[1], port)
        def upload():
            try:
                while True:
                    chunk = os.read(stdin_fd, 65536)
                    if not chunk:
                        break
                    stream.sendall(chunk)
            except OSError:
                pass
            finally:
                try:
                    stream.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        threading.Thread(target=upload, daemon=True).start()
        with stream:
            while True:
                chunk = stream.recv(65536)
                if not chunk:
                    break
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
        return 0
    except (OSError, ValueError, KeyError, TypeError, UnicodeError):
        print("proxy-error: unable to open configured proxy stream", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(proxy_command())
