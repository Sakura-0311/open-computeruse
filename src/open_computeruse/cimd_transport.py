"""Public HTTPS-only CIMD retrieval, with validated DNS pinning and no redirects."""
from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

MAX_CIMD_BYTES = 65536
CIMD_TIMEOUT_SECONDS = 8.0
MAX_CIMD_DNS_ANSWERS = 64
_HOST_LABEL = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
_TRANSITION = tuple(ipaddress.ip_network(net) for net in (
    "64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16",
))


def public_ip(value: str):
    """Reject special-use addresses, including IPv6 transition and mapped forms."""
    if "%" in value:
        raise ValueError("Scoped CIMD address refused.")
    ip = ipaddress.ip_address(value)
    if (
        not ip.is_global or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip.is_private
        or isinstance(ip, ipaddress.IPv6Address) and (
            ip.ipv4_mapped is not None or ip.is_site_local
            or any(ip in net for net in _TRANSITION)
        )
    ):
        raise ValueError("Non-public CIMD address refused.")
    return ip


def parse_cimd_url(url: str):
    if (
        not isinstance(url, str) or not 1 <= len(url) <= 2048 or not url.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 for c in url)
        or "\\" in url or "#" in url
    ):
        raise ValueError("Invalid CIMD URL.")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
        or parsed.username is not None or parsed.password is not None
        or parsed.path in ("", "/")
    ):
        raise ValueError("CIMD requires a public HTTPS URL on port 443.")
    host = parsed.hostname
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        if (
            len(host) > 253 or "." not in host or host.endswith(".")
            or any(not _HOST_LABEL.fullmatch(label) for label in host.split("."))
            or host.endswith((".localhost", ".local"))
            or all(label.isdigit() for label in host.split("."))
        ):
            raise ValueError("Invalid CIMD DNS hostname.") from None
    else:
        public_ip(str(literal))
    # Empty port, percent-encoded hostname, noncanonical netloc etc. are refused.
    netloc = f"[{host}]" if ":" in host else host
    if parsed.netloc.lower() not in {netloc.lower(), f"{netloc.lower()}:443"}:
        raise ValueError("Invalid CIMD authority.")
    return parsed


def resolve_public_addresses(host: str):
    """Check every returned A/AAAA record before allowing any connection."""
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        records = socket.getaddrinfo(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    else:
        literal = public_ip(str(literal))
        if literal.version == 4:
            records = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (str(literal), 443))]
        else:
            records = [(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (str(literal), 443, 0, 0))]
    if not records or len(records) > MAX_CIMD_DNS_ANSWERS:
        raise ValueError("Invalid CIMD DNS result count.")
    addresses = []
    for family, socktype, proto, _, addr in records:
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or socktype != socket.SOCK_STREAM or proto not in (0, socket.IPPROTO_TCP)
            or len(addr) != (2 if family == socket.AF_INET else 4) or addr[1] != 443
            or family == socket.AF_INET6 and (addr[2] or addr[3])
        ):
            raise ValueError("Invalid CIMD DNS result.")
        ip = public_ip(addr[0])
        if ip.version != (4 if family == socket.AF_INET else 6):
            raise ValueError("CIMD address family mismatch.")
        pinned = (str(ip), 443) if ip.version == 4 else (str(ip), 443, 0, 0)
        if (family, pinned) not in addresses:
            addresses.append((family, pinned))
    return addresses


def fetch_cimd_document(url: str) -> dict:
    parsed = parse_cimd_url(url)
    host = parsed.hostname
    deadline = time.monotonic() + CIMD_TIMEOUT_SECONDS
    active_socket = None
    response = None
    timer = None

    def remaining():
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise TimeoutError("CIMD deadline exceeded.")
        return timeout

    def interrupt():
        # SSL shutdown tears down the underlying transport even if the HTTP
        # parser is currently reading a slow-drip header/body.
        sock = active_socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    try:
        records = resolve_public_addresses(host)
        remaining()
        # Refuse the entire answer set if any record is private; choose a
        # validated numeric address without any second DNS lookup.
        timer = threading.Timer(remaining(), interrupt)
        timer.daemon = True
        timer.start()
        for family, addr in records:
            raw = active_socket = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            try:
                raw.settimeout(min(remaining(), 2.0))
                raw.connect(addr)
            except OSError:
                raw.close()
                active_socket = None
                remaining()
                continue
            peer = raw.getpeername()
            if public_ip(peer[0]) != public_ip(addr[0]) or peer[1] != 443:
                raise ValueError("CIMD peer address mismatch.")
            break
        else:
            raise ValueError("Could not connect to a validated CIMD address.")
        tls_context = ssl.create_default_context()
        # SNI/certificate validation uses the *original* DNS hostname, not the
        # pinned IP. Python verifies IP SAN instead when the URL is an IP.
        tls_sock = tls_context.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False)
        active_socket = tls_sock
        tls_sock.settimeout(remaining())
        tls_sock.do_handshake()
        tls_sock.settimeout(remaining())
        authority = f"[{host}]" if ":" in host else host
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {authority}\r\n"
            "Accept: application/json\r\nAccept-Encoding: identity\r\n"
            "User-Agent: Open-Computer-Use-OAuth/1.0\r\nConnection: close\r\n\r\n"
        )
        tls_sock.sendall(request.encode("ascii"))
        response = http.client.HTTPResponse(tls_sock)
        response.begin()
        if response.status != 200:
            # All redirects are rejected, with no Location processing.
            raise ValueError("CIMD response did not return HTTP 200.")
        if response.getheader("Content-Encoding", "identity").strip().lower() != "identity":
            raise ValueError("Compressed CIMD response refused.")
        content_length = response.getheader("Content-Length")
        if content_length is not None and (not content_length.isdigit() or int(content_length) > MAX_CIMD_BYTES):
            raise ValueError("Invalid CIMD response size.")
        raw_doc = response.read(MAX_CIMD_BYTES + 1)
        remaining()
        if len(raw_doc) > MAX_CIMD_BYTES:
            raise ValueError("CIMD metadata document exceeds size limit.")
        data = json.loads(raw_doc.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("CIMD metadata must be a JSON object.")
        return data
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        raise ValueError("Failed to fetch CIMD metadata document.") from exc
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        if active_socket is not None:
            active_socket.close()
