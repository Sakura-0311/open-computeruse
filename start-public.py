"""Start a local MCP mode and its pinned V2 SSH tunnel."""

import argparse
import base64
from collections.abc import Callable
from contextlib import contextmanager, suppress
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies


APP_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIRECTORY / "src"))
from open_computeruse.endpoint import ENDPOINT, validate_tailscale_public_base_url
from open_computeruse.update_recovery import RECOVERY_MESSAGE, UPDATE_RECOVERY_EXIT, update_recovery_pending
from open_computeruse.identity_acl import ensure_identity_acl, manual_fix_command
from open_computeruse.tunnel_network import (
    MAX_RECONNECTS, PROBE_TIMEOUT, PROXY_KEY, classify_failure, connect_via_proxy,
    fallback_enabled, http_failure, hub_funnel_call, proxy_settings, ssh_proxy,
)
getproxies = proxy_settings


FORWARD = ENDPOINT.forward
LOOPBACK = ENDPOINT.loopback
TUNNEL_MUTEX = r"Local\OpenComputerUseTunnel"
# A lock holder that answers the public entry is trusted; one that does not gets
# this long to release before the launcher reports tunnel-blocked and exits.
TUNNEL_RECLAIM_SECONDS = 90.0
TUNNEL_RECHECK_SECONDS = 3.0
TUNNEL_RETRY_SECONDS = 2.0
BACKEND_PROBE_TIMEOUT_SECONDS = PROBE_TIMEOUT
BACKEND_MISS_LIMIT = 3
SSH_CONFIRM_TIMEOUT_SECONDS = 20.0
GATEWAY_PROBE_OK_SECONDS = 30.0
GATEWAY_PROBE_FAIL_SECONDS = 10.0
GATEWAY_MISS_REPORT = 3
GATEWAY_MISS_RECONNECT = 3
GATEWAY_RECONNECT_WINDOW_SECONDS = 10.0
GATEWAY_REFRESH_COOLDOWN_SECONDS = 10.0
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_MAX_SECONDS = 30.0
BACKOFF_JITTER_RATIO = 0.25
REMOTE_PORT_BUSY_MIN_BACKOFF_SECONDS = 5.0
OBSERVE_FAIL_RECLAIM_LIMIT = 3
TUNNEL_LOG_MAX_BYTES = 256 * 1024
BACKEND_PROBE_INTERVAL = 10.0
FALLBACK_START_PROBES = 6
RECOVERY_WAIT_SECONDS = 60.0
WAKE_GAP_SECONDS = 30.0
_PROBE_RESULT = threading.local()
_PORT_BUSY_PATTERNS = (
    "remote port forwarding failed",
    "cannot listen to port",
    "address already in use",
)
_CONTROL_ACTIVITY = {"idle", "active", "pausing", "paused", "emergency"}
_CONTROL_TARGET = re.compile(r"[a-z0-9][a-z0-9._ -]{0,59}\.exe", re.ASCII)
_GUI_OUTPUT_LOCK = threading.Lock()
_TUNNEL_LOG_LOCK = threading.Lock()


class LauncherError(RuntimeError):
    def __init__(self, message: str, reason: str = "start-failed") -> None:
        super().__init__(message)
        self.reason = reason


def _log_tunnel(message: str) -> None:
    log_path = APP_DIRECTORY / ".state" / "ssh-v2" / "tunnel.log"
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    line = f"[{timestamp}] {message}\n"
    with _TUNNEL_LOG_LOCK, suppress(OSError, ValueError):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > TUNNEL_LOG_MAX_BYTES:
            data = log_path.read_bytes()[-(TUNNEL_LOG_MAX_BYTES // 2):]
            _, _, data = data.partition(b"\n")
            log_path.write_bytes(data)
        with log_path.open("a", encoding="utf-8", errors="replace") as stream:
            stream.write(line)


def compute_backoff(attempt: int, *, min_delay: float = 0.0) -> float:
    """Compute bounded exponential backoff with symmetric jitter."""
    step = min(20, max(0, int(attempt) - 1))
    base = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** step))
    jitter = random.uniform(-BACKOFF_JITTER_RATIO, BACKOFF_JITTER_RATIO)
    delay = base * (1.0 + jitter)
    return max(min_delay, delay)


def report(gui: bool, state: str, reason: str = "", attempt: int = 0) -> None:
    if gui:
        with _GUI_OUTPUT_LOCK, suppress(OSError, ValueError):
            if attempt > 0:
                print(f"MCP_GUI\t{state}\t{reason}\t{attempt}", flush=True)
            else:
                print(f"MCP_GUI\t{state}\t{reason}", flush=True)


def watch_gui_input(stop: threading.Event, backend: Callable[[], subprocess.Popen | None]) -> None:
    try:
        for line in sys.stdin:
            command = line.rstrip("\r\n")
            if command == "STOP":
                break
            if command in {"PAUSE", "RESUME"}:
                process = backend()
                if process and process.stdin is not None:
                    with suppress(OSError, ValueError):
                        process.stdin.write(command + "\n")
                        process.stdin.flush()
    except (OSError, ValueError):
        pass
    finally:
        stop.set()


def observe_backend_activity(backend: subprocess.Popen) -> None:
    if backend.stdout is None:
        return
    with backend.stdout:
        for line in backend.stdout:
            prefix, _, remainder = line.rstrip("\r\n").partition("\t")
            activity, _, target = remainder.partition("\t")
            if prefix != "MCP_CONTROL" or activity not in _CONTROL_ACTIVITY:
                continue
            report(True, "control-activity", activity)
            target = target if activity in {"active", "pausing"} and _CONTROL_TARGET.fullmatch(target) else ""
            report(True, "control-target", target)


class JobLimits(ct.Structure):
    _fields_ = [
        ("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
        ("minimum_working_set", ct.c_size_t), ("maximum_working_set", ct.c_size_t),
        ("active_limit", wt.DWORD), ("affinity", ct.c_size_t), ("priority", wt.DWORD),
        ("scheduling_class", wt.DWORD),
    ]


class JobInformation(ct.Structure):
    _fields_ = [
        ("limits", JobLimits), ("io", ct.c_uint64 * 6),
        ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
        ("peak_process_memory", ct.c_size_t), ("peak_job_memory", ct.c_size_t),
    ]


@dataclass(frozen=True)
class Gateway:
    host: str
    port: int
    origin: str
    account: str
    identity: Path
    known_hosts: Path


def valid_host(value: str) -> bool:
    return (
        len(value) <= 253
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label, re.I | re.ASCII)
                for label in value.split("."))
    )


def load_gateway(state_dir: Path) -> Gateway:
    try:
        settings = json.loads((state_dir / "gateway.json").read_text(encoding="utf-8-sig"))
        host, port = settings["host"], settings["port"]
        origin, account = settings["origin"], settings["account"]
        fingerprint = settings["fingerprint"]
        if not isinstance(host, str) or not valid_host(host) or type(port) is not int or not 1 <= port <= 65535:
            raise LauncherError("gateway.json requires a valid SSH host and port.")
        if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", account):
            raise LauncherError("gateway.json requires a valid SSH account name.")
        if not isinstance(fingerprint, str) or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint):
            raise LauncherError("gateway.json requires a pinned ED25519 SHA-256 fingerprint.")
        if not isinstance(origin, str) or not origin.isascii() or any(char.isspace() for char in origin):
            raise LauncherError("gateway.json requires an exact HTTPS origin.")
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme != "https" or not parsed_origin.hostname or not valid_host(parsed_origin.hostname)
            or parsed_origin.username is not None or parsed_origin.path not in ("", "/")
            or parsed_origin.query or parsed_origin.fragment or "?" in origin or "#" in origin
            or (parsed_origin.port is not None and not 1 <= parsed_origin.port <= 65535)
        ):
            raise LauncherError("gateway.json requires an exact HTTPS origin.")
    except FileNotFoundError as exc:
        raise LauncherError("Missing .state/ssh-v2/gateway.json.") from exc
    except (ValueError, TypeError, KeyError) as exc:
        raise LauncherError("gateway.json is invalid.") from exc

    known_hosts = state_dir / "known_hosts"
    identity = state_dir / "id_ed25519"
    if not identity.is_file() or not known_hosts.is_file():
        raise LauncherError("The dedicated V2 SSH identity or pinned known_hosts file is missing.")
    try:
        pins = [line.split() for line in known_hosts.read_text(encoding="ascii").splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
        host_field = host if port == 22 else f"[{host}]:{port}"
        if len(pins) != 1 or len(pins[0]) < 3 or pins[0][:2] != [host_field, "ssh-ed25519"]:
            raise LauncherError("The V2 known_hosts file must contain the gateway's single ED25519 pin.")
        wire_key = base64.b64decode(pins[0][2], validate=True)
        expected_prefix = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
        if not wire_key.startswith(expected_prefix) or len(wire_key) != len(expected_prefix) + 32:
            raise LauncherError("The V2 ED25519 pin is malformed.")
        observed = "SHA256:" + base64.b64encode(sha256(wire_key).digest()).decode("ascii").rstrip("=")
        if observed != fingerprint:
            raise LauncherError("The V2 ED25519 pin does not match gateway.json.")
    except ValueError as exc:
        raise LauncherError("The V2 known_hosts pin is malformed.") from exc
    return Gateway(host, port, origin.rstrip("/"), account, identity, known_hosts)


def ssh_args(gateway: Gateway) -> list[str]:
    ssh = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH" / "ssh.exe"
    return [
        str(ssh), "-F", "NUL", "-p", str(gateway.port), "-i", str(gateway.identity),
        "-v", "-N", "-T",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
        "-o", "PreferredAuthentications=publickey", "-o", "ForwardAgent=no",
        "-o", "ExitOnForwardFailure=yes", "-o", "TCPKeepAlive=yes",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
        "-o", "CheckHostIP=no", "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "GlobalKnownHostsFile=NUL",
        "-o", f'UserKnownHostsFile="{gateway.known_hosts.as_posix()}"',
        "-R", FORWARD, f"{gateway.account}@{gateway.host}",
    ]


def kernel_call(kernel, name, result, *arguments):
    function = getattr(kernel, name)
    function.restype = result
    function.argtypes = arguments
    return function


@contextmanager
def single_launcher(kernel):
    create = kernel_call(kernel, "CreateMutexW", wt.HANDLE, ct.c_void_p, wt.BOOL, wt.LPCWSTR)
    close = kernel_call(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    ct.set_last_error(0)
    handle = create(None, False, TUNNEL_MUTEX)
    if not handle:
        raise ct.WinError(ct.get_last_error())
    try:
        if ct.get_last_error() == 183:
            raise LauncherError("The V2 tunnel supervisor is already running.", "already-running")
        yield
    finally:
        close(handle)


def attach_cleanup_job(kernel) -> None:
    create = kernel_call(kernel, "CreateJobObjectW", wt.HANDLE, ct.c_void_p, wt.LPCWSTR)
    update = kernel_call(kernel, "SetInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
    get_self = kernel_call(kernel, "GetCurrentProcess", wt.HANDLE)
    assign = kernel_call(kernel, "AssignProcessToJobObject", wt.BOOL, wt.HANDLE, wt.HANDLE)
    close = kernel_call(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    handle = create(None, None)
    if not handle:
        raise ct.WinError(ct.get_last_error())
    limits = JobInformation()
    limits.limits.flags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not update(handle, 9, ct.byref(limits), ct.sizeof(limits)) or not assign(handle, get_self()):
        error = ct.get_last_error()
        close(handle)
        raise LauncherError(f"Windows could not enable the child-process cleanup guard (error {error}).")
    # The non-inherited handle lives until interpreter exit. Abruptly closing
    # this console releases the handle and terminates any remaining descendants.


def port_is_open() -> bool:
    with suppress(OSError), socket.create_connection(LOOPBACK, timeout=0.3):
        return True
    return False


def backend_is_ready() -> bool:
    connection = HTTPConnection(*LOOPBACK, timeout=BACKEND_PROBE_TIMEOUT_SECONDS)
    try:
        connection.request("GET", ENDPOINT.path)
        response = connection.getresponse()
        challenge = response.getheader("WWW-Authenticate") or ""
        return response.status == 401 and (challenge == "Bearer" or challenge.startswith("Bearer "))
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def wait_for_backend(backend: subprocess.Popen | None, stop: threading.Event) -> None:
    deadline = time.monotonic() + 15
    while not stop.is_set():
        if backend is not None and backend.poll() is not None:
            if backend.returncode == 23:  # emergency-stop registration failed
                raise LauncherError("Emergency stop Ctrl+Alt+F11 is unavailable; release the shortcut and restart.", "emergency-hotkey-unavailable")
            if backend.returncode == UPDATE_RECOVERY_EXIT:
                raise LauncherError(RECOVERY_MESSAGE, "update-recovery")
            raise LauncherError("The local V2 service stopped before becoming ready.", "backend-exited")
        if backend_is_ready():
            return
        if time.monotonic() >= deadline:
            raise LauncherError(
                f"The authenticated V2 listener is not ready on {ENDPOINT.bind_host}:{ENDPOINT.bind_port}."
            )
        stop.wait(0.2)


def stop_process(process: subprocess.Popen, *, graceful: bool = False, pipe_control: bool = False) -> bool:
    if process.poll() is not None:
        return True
    if graceful:
        if pipe_control and process.stdin is not None:
            with suppress(OSError):
                process.stdin.close()
        else:
            with suppress(OSError):
                process.send_signal(signal.CTRL_BREAK_EVENT)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=8)
            return True
    with suppress(OSError):
        process.terminate()
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=3)
        return not graceful
    if process.poll() is None:
        _log_tunnel("Previous process did not exit after terminate; forcing kill.")
        with suppress(OSError):
            process.kill()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=2)
    return not graceful and process.poll() is not None


def finish_backend_shutdown(backend: subprocess.Popen, *, gui: bool, stop_requested: bool) -> None:
    # Forced retirement cannot attest to durable emergency-stop completion.
    # Likewise, an explicit unsafe exit must not be hidden by the supervisor.
    graceful = stop_process(backend, graceful=True, pipe_control=gui)
    code = backend.poll()
    if not graceful or code is None or code in {25, 26} or (stop_requested and code != 0):
        raise LauncherError(
            "Backend shutdown could not be confirmed. Verify emergency shutdown and credential storage before restarting.",
            "emergency-restart-blocked",
        )


def start_backend(gui: bool = False) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": str(APP_DIRECTORY / "src"), "PYTHONUTF8": "1"}
    browser_path = APP_DIRECTORY / ".state" / "playwright"
    if browser_path.is_dir():
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browser_path)
    command = [sys.executable, "-m", "open_computeruse", "serve", "--access-mode", "safe"]
    options = {}
    if gui:
        command.append("--stop-on-stdin")
        options = {
            "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL,
            "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1,
        }
    return subprocess.Popen(
        command, cwd=APP_DIRECTORY, env=env, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **options,
    )


def observe_ssh_lines(
    process: subprocess.Popen,
    confirmed: threading.Event,
    gui: bool,
    *,
    port_busy: threading.Event | None = None,
    stderr_tail: list[str] | None = None,
) -> None:
    if process.stderr is None:
        return
    with process.stderr:
        for line in process.stderr:
            text = line.rstrip("\r\n")
            if stderr_tail is not None:
                stderr_tail.append(text)
                if len(stderr_tail) > 20:
                    del stderr_tail[0]
            lowered = text.lower()
            if port_busy is not None and any(pattern in lowered for pattern in _PORT_BUSY_PATTERNS):
                port_busy.set()
                _log_tunnel("Remote forward port busy on gateway (reason=remote-port-busy).")
            if f"remote forward success for: listen {ENDPOINT.tunnel_host}:{ENDPOINT.tunnel_port}" in line:
                confirmed.set()
                _log_tunnel(f"SSH gateway confirmed reverse forward {ENDPOINT.tunnel_host}:{ENDPOINT.tunnel_port}.")
                if not gui:
                    print("The V2 SSH gateway confirmed its loopback listener.", flush=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


def _response_is_oauth_challenge(response) -> bool:
    challenge = response.headers.get("WWW-Authenticate", "") if getattr(response, "headers", None) else ""
    return getattr(response, "code", None) == 401 and "bearer" in challenge.lower()


def _oauth_metadata_candidates(endpoint: str) -> list[str]:
    parsed = urlsplit(endpoint)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    candidates = []
    if path:
        candidates.append(f"{origin}/.well-known/oauth-protected-resource{path}")
    candidates.append(f"{origin}/.well-known/oauth-protected-resource")
    return candidates


def _probe_oauth_protected_resource(opener, endpoint: str, deadline: float | None = None) -> bool:
    for metadata_url in _oauth_metadata_candidates(endpoint):
        remaining = PROBE_TIMEOUT if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            return False
        request = Request(metadata_url, method="GET", headers={"Accept": "application/json"})
        try:
            with opener.open(request, timeout=min(PROBE_TIMEOUT, remaining)) as response:
                if getattr(response, "status", getattr(response, "code", None)) != 200:
                    continue
                raw = response.read(65_537)
            if len(raw) > 65_536:
                continue
            payload = json.loads(raw)
            if isinstance(payload, dict) and "resource" in payload:
                return True
        except (OSError, HTTPException, ValueError, TypeError):
            continue
    return False


def gateway_is_ready(endpoint: str, access_mode: str = "safe") -> bool:
    _PROBE_RESULT.reason = "gateway-check"
    proxies = getproxies()
    routes = [(build_opener(ProxyHandler({}), NoRedirect), False)]
    proxy_url = proxies.get("https") or proxies.get("http") or proxies.get("all")
    if proxy_url and ("://" not in proxy_url or proxy_url.lower().startswith(("http://", "https://"))):
        routes.append((build_opener(ProxyHandler({**proxies, "https": proxy_url}), NoRedirect), True))
    reasons = []
    version = "2026-07-28"
    if access_mode == "full":
        request = Request(endpoint, method="GET", headers={"Accept": "application/json"})
    else:
        payload = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
        }}}
        request = Request(endpoint, data=json.dumps(payload).encode("ascii"), headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "Mcp-Protocol-Version": version, "Mcp-Method": "server/discover",
        })
    for opener, via_proxy in routes:
        deadline = time.monotonic() + PROBE_TIMEOUT
        response = None
        try:
            response = opener.open(request, timeout=PROBE_TIMEOUT)
            if _response_is_oauth_challenge(response):
                return True
            if access_mode != "full":
                data = response.read(65_537)
                if len(data) <= 65_536:
                    for line in data.splitlines():
                        if line.startswith(b"data: "):
                            data = line[6:]
                            break
                    reply = json.loads(data)
                    if reply["id"] == 1 and version in reply["result"]["supportedVersions"]:
                        return True
            reasons.append(http_failure(getattr(response, "code", 200)))
        except HTTPError as error:
            try:
                if _response_is_oauth_challenge(error):
                    return True
                if error.code == 403 and access_mode == "full":
                    try:
                        payload = json.loads(error.read(4096))
                        if payload.get("error") in {"remote_access_disabled", "remote_access_expired"}:
                            _PROBE_RESULT.reason = "remote-disabled"
                            return False
                    except (OSError, ValueError, AttributeError):
                        pass
                if access_mode != "full" and error.code in {401, 404, 405} and _probe_oauth_protected_resource(opener, endpoint, deadline):
                    return True
                reasons.append(http_failure(error.code))
            finally:
                error.close()
        except (OSError, HTTPException, KeyError, TypeError, ValueError) as error:
            reasons.append(classify_failure(error, proxy=via_proxy))
        finally:
            if response is not None:
                response.close()
    _PROBE_RESULT.reason = next((r for r in reasons if r in {"proxy-blocked", "tls-failed"}), reasons[0] if reasons else "gateway-check")
    if any(proxies.get(k) for k in ("http", "https", "all", "socks")) and _PROBE_RESULT.reason in {"dns-failed", "connect-timeout", "node-refused", "ssh-failed"}:
        _log_tunnel(f"Proxy is configured; direct public probe failed (reason={_PROBE_RESULT.reason}); proxy rules may block the tunnel host.")
    return False


def _public_probe(endpoint: str, access_mode: str) -> tuple[bool, str]:
    _PROBE_RESULT.reason = "gateway-check"
    ready = gateway_is_ready(endpoint) if access_mode == "safe" else gateway_is_ready(endpoint, access_mode)
    return ready, "" if ready else _PROBE_RESULT.reason


def observe_existing_service(endpoint: str, stop: threading.Event, access_mode: str = "safe", *, fallback: bool = False) -> str:
    """Observe another supervisor, without treating a single miss as a disconnect."""
    report(True, "external")
    previous = None
    misses = 0
    backend_misses = 0
    while not stop.is_set():
        if backend_is_ready():
            backend_misses = 0
        else:
            backend_misses += 1
            if backend_misses >= BACKEND_MISS_LIMIT:
                break
        ready, reason = _public_probe(endpoint, access_mode)
        if stop.is_set():
            break
        if ready:
            misses = 0
            if previous is not True:
                report(True, "fallback-online", endpoint) if fallback else report(True, "online")
                previous = True
        else:
            misses += 1
            _log_tunnel(f"External public probe failed ({misses}/{OBSERVE_FAIL_RECLAIM_LIMIT}, reason={reason}).")
            if misses >= OBSERVE_FAIL_RECLAIM_LIMIT:
                report(True, "reclaiming")
                return "reclaim"
        stop.wait(GATEWAY_PROBE_OK_SECONDS if ready else GATEWAY_PROBE_FAIL_SECONDS)
    return "stopped"


def confirm_gateway(
    endpoint: str, ssh: subprocess.Popen, stop: threading.Event, attempt_done: threading.Event,
    reconnect: threading.Event, refresh_allowed_at: float, *, gui: bool, access_mode: str = "safe",
    healthy: threading.Event | None = None,
) -> None:
    last_ready = False
    misses = 0
    first_miss = None
    while not stop.is_set() and not attempt_done.is_set() and ssh.poll() is None:
        ready, reason = _public_probe(endpoint, access_mode)
        if stop.is_set() or attempt_done.is_set() or ssh.poll() is not None:
            return
        if ready:
            misses, first_miss = 0, None
            if healthy is not None:
                healthy.set()
            if not last_ready:
                _log_tunnel("Public HTTPS entry probe succeeded (reason=online).")
                report(gui, "online")
                last_ready = True
        else:
            misses += 1
            now = time.monotonic()
            if first_miss is None:
                first_miss = now
            _log_tunnel(f"Public HTTPS entry probe failed ({misses}/{GATEWAY_MISS_RECONNECT}, reason={reason}).")
            if misses >= GATEWAY_MISS_REPORT and last_ready:
                last_ready = False
            if misses >= GATEWAY_MISS_RECONNECT and now - first_miss >= GATEWAY_RECONNECT_WINDOW_SECONDS and now >= refresh_allowed_at:
                if backend_is_ready():
                    reconnect.reason = reason
                    _log_tunnel(f"Public HTTPS entry stayed down; restarting SSH forward (reason={reason}).")
                    reconnect.set()
                    return
        attempt_done.wait(GATEWAY_PROBE_OK_SECONDS if ready else GATEWAY_PROBE_FAIL_SECONDS)


_DEFAULT_OBSERVE_SSH_LINES = observe_ssh_lines
_DEFAULT_CONFIRM_GATEWAY = confirm_gateway


def _console_advice(reason: str) -> str:
    return {
        "dns-failed": "DNS lookup failed; try another network or check proxy/domain rules and TUN.",
        "connect-timeout": "Connection timed out; try another network or check proxy/TUN.",
        "tls-failed": "TLS handshake failed; verify system time, certificates and HTTPS inspection; never disable validation.",
        "proxy-blocked": "Proxy blocked the connection; check proxy domain/port rules or TUN.",
        "node-refused": "Gateway refused/reset the connection; try another network or Funnel.",
        "identity-acl-failed": "身份文件权限过宽且自动修复失败。手动修复命令：" + manual_fix_command(APP_DIRECTORY / ".state" / "ssh-v2" / "id_ed25519"),
        "ssh-security": "SSH authentication or host-key verification failed; inspect the pinned gateway, never bypass verification.",
        "remote-disabled": "Remote access is disabled or expired; enable locally only when intended.",
        "remote-port-busy": "Gateway port is busy; wait for the prior tunnel to release.",
        "fallback-disabled": "Automatic Funnel backup is disabled.",
        "fallback-not-installed": "Install Tailscale and authorize Funnel first.",
        "fallback-not-logged-in": "Sign in to Tailscale and enable MagicDNS/HTTPS.",
        "fallback-busy": "Another Tailscale service is using Funnel; no existing configuration changed.",
        "fallback-failed": "Funnel did not answer; check its authorization and network.",
        "fallback-unavailable": "Authenticated local Hub is unavailable.",
        "resume": "System resumed; reconnecting.",
    }.get(reason, "Public entry did not respond; inspect tunnel.log and network settings.")


def _funnel_reason(result: dict) -> str:
    return {
        "TAILSCALE_NOT_INSTALLED": "fallback-not-installed",
        "TAILSCALE_NOT_LOGGED_IN": "fallback-not-logged-in",
        "TAILSCALE_FUNNEL_DISABLED": "fallback-disabled",
        "fallback-disabled": "fallback-disabled",
        "remote-disabled": "remote-disabled",
        "emergency-stopped": "remote-disabled",
        "funnel-busy": "fallback-busy",
        "hub-unavailable": "fallback-unavailable",
    }.get(result.get("error"), "fallback-failed")


def supervise_fallback(stop: threading.Event, access_mode: str, *, gui: bool, backend=None) -> str:
    if not fallback_enabled():
        _log_tunnel("Automatic Funnel disabled in advanced settings (reason=fallback-disabled).")
        return "fallback-disabled"
    report(gui, "reconnecting", "fallback-trying", MAX_RECONNECTS)
    _log_tunnel("Starting automatic Tailscale Funnel fallback (reason=fallback-trying).")
    if stop.is_set():
        return "stopped"
    result = hub_funnel_call("fallback-start", access_mode)
    if not result.get("ok"):
        reason = _funnel_reason(result)
        _log_tunnel(f"Funnel preflight/start failed (reason={reason}).")
        if result.get("error") == "hub-unavailable":
            # A timed-out local start has unknown outcome. Cleanup is scoped to
            # an automatically owned Funnel only; do not leave a route behind.
            hub_funnel_call("fallback-stop", access_mode)
        return reason
    ext = result.get("tunnel_extension", {})
    owned = ext.get("fallback_owned") is True
    try:
        # The backend accepts only an exact *.ts.net host. Check again before
        # emitting the owner-local UI address or probing it.
        base = validate_tailscale_public_base_url(ext.get("public_url"))
        if not base or ext.get("mcp_url") != base + "/mcp":
            return "fallback-failed"
        endpoint = base + "/mcp"
        online = False
        misses = 0
        reason = "gateway-check"
        while not stop.is_set():
            if backend is not None and backend.poll() is not None:
                return "backend-exited"
            if not fallback_enabled():
                _log_tunnel("Automatic Funnel was turned off (reason=fallback-disabled).")
                return "fallback-lost" if online else "fallback-disabled"
            status = hub_funnel_call("status", access_mode)
            current = status.get("tunnel_extension", {})
            if status.get("emergency_stopped") or status.get("remote_allowed") is False:
                return "remote-disabled"
            if status.get("ok") and (not current.get("funnel_running") or current.get("public_url") != base):
                _log_tunnel("Funnel process stopped or address changed (reason=fallback-lost).")
                return "fallback-lost" if online else "fallback-failed"
            ready, reason = _public_probe(endpoint, access_mode)
            if stop.is_set():
                break
            if ready and status.get("ok"):
                misses = 0
                if not online:
                    _log_tunnel("Funnel HTTPS entry verified; public address switched (reason=fallback-online).")
                    if gui:
                        report(True, "fallback-online", endpoint)
                    else:
                        print(f"Public address switched to {endpoint}. Reconnect your client with the new address.", flush=True)
                    online = True
            else:
                misses += 1
                _log_tunnel(f"Funnel probe failed ({misses}, reason={reason or 'hub-unavailable'}).")
                if reason == "remote-disabled":
                    return reason
                if misses >= (GATEWAY_MISS_RECONNECT if online else FALLBACK_START_PROBES):
                    return "fallback-lost" if online else (reason or "fallback-failed")
            stop.wait(GATEWAY_PROBE_OK_SECONDS if ready else GATEWAY_PROBE_FAIL_SECONDS)
        return "stopped"
    except (TypeError, ValueError):
        return "fallback-failed"
    finally:
        if owned:
            cleanup = hub_funnel_call("fallback-stop", access_mode)
            _log_tunnel("Automatic Funnel stopped." if cleanup.get("ok") else "Automatic Funnel stop not confirmed; backend cleanup remains responsible.")


def _network_available(gateway: Gateway) -> bool:
    try:
        with socket.create_connection((gateway.host, gateway.port), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        proxy = ssh_proxy(gateway.host)
        if proxy:
            try:
                with connect_via_proxy(proxy, gateway.host, gateway.port):
                    return True
            except (OSError, ValueError):
                pass
        return False


def wait_for_recovery(gateway: Gateway, backend, stop: threading.Event, *, gui: bool, reason: str, fallback_reason: str, access_mode: str = "safe") -> bool:
    # Eight attempts per outage, then display failure and stay available locally.
    # A known down-to-up TCP transition or resume begins a new recovery episode.
    _log_tunnel(f"Recovery budget exhausted (primary={reason}, fallback={fallback_reason}); monitoring for network recovery.")
    report(gui, "fallback-result", fallback_reason)
    report(gui, "failed-waiting", reason, MAX_RECONNECTS)
    if not gui:
        print(f"Tunnel unavailable: {_console_advice(reason)} Backup: {_console_advice(fallback_reason)} Waiting for network recovery.", flush=True)
    if reason in {"ssh-security", "identity-acl-failed", "remote-disabled"}:
        while not stop.wait(RECOVERY_WAIT_SECONDS):
            if backend is not None and backend.poll() is not None:
                raise LauncherError("The local service stopped.", "backend-exited")
            if reason == "remote-disabled":
                current = hub_funnel_call("status", access_mode)
                if current.get("remote_allowed") is True and not current.get("emergency_stopped"):
                    _log_tunnel("Remote access was re-enabled locally; starting a fresh connection.")
                    return True
        return False
    saw_down = not _network_available(gateway)
    while not stop.is_set():
        before = time.monotonic()
        if stop.wait(RECOVERY_WAIT_SECONDS):
            break
        if backend is not None and backend.poll() is not None:
            raise LauncherError("The local service stopped.", "backend-exited")
        current = _network_available(gateway)
        if (saw_down and current) or time.monotonic() - before > RECOVERY_WAIT_SECONDS + WAKE_GAP_SECONDS:
            _log_tunnel("Network recovered or system resumed; opening a fresh retry budget.")
            return True
        saw_down |= not current
    return False


def supervise_tunnel(
    gateway: Gateway, backend: subprocess.Popen | None, stop: threading.Event, endpoint: str | None = None,
    *, initial_ssh: subprocess.Popen | None = None, access_mode: str = "safe",
) -> None:
    gui = endpoint is not None
    if not gui:
        with suppress(LauncherError, OSError):
            endpoint = read_public_url(APP_DIRECTORY / ".state" / "ssh-v2", gateway.origin)
    reconnect_attempt = 0
    first_attempt = True
    refresh_allowed_at = 0.0
    last_reason = "ssh-failed"
    while not stop.is_set():
        if backend is not None and backend.poll() is not None:
            _log_tunnel("Local backend process exited; closing tunnel supervisor.")
            raise LauncherError("The local V2 service stopped. The tunnel is closed.", "backend-exited")
        if first_attempt and not backend_is_ready():
            _log_tunnel("Local backend not ready on initial tunnel startup; closing tunnel supervisor.")
            raise LauncherError("The local V2 service stopped. The tunnel is closed.", "backend-exited")
        if first_attempt:
            report(gui, "connecting")
            proxy_present = any(getproxies().get(k) for k in ("http", "https", "all", "socks"))
            report(gui, "proxy-config", "proxy-configured" if proxy_present else "proxy-none")
            _log_tunnel(f"Starting public SSH tunnel (proxy_detected={proxy_present}).")
        if not gui:
            print("Connecting the dedicated V2 SSH tunnel…", flush=True)
        first_attempt = False
        started = time.monotonic()
        via_proxy = bool(reconnect_attempt % 2 and last_reason in {"dns-failed", "connect-timeout", "node-refused", "proxy-blocked", "ssh-failed", "gateway-check"} and getattr(gateway, "host", None) and ssh_proxy(gateway.host))
        if initial_ssh is not None:
            ssh, initial_ssh = initial_ssh, None
        else:
            identity_path = getattr(gateway, "identity", None)
            if isinstance(identity_path, Path) and identity_path.exists():
                acl_result = ensure_identity_acl(identity_path, backup_dir=identity_path.parent, log_fn=_log_tunnel)
                if not acl_result.ok:
                    last_reason = "identity-acl-failed"
                    if not wait_for_recovery(
                        gateway, backend, stop, gui=gui,
                        reason="identity-acl-failed", fallback_reason="fallback-disabled",
                        access_mode=access_mode,
                    ):
                        return
                    reconnect_attempt = 0
                    refresh_allowed_at = 0.0
                    report(gui, "connecting")
                    continue
            try:
                ssh = start_ssh(gateway, use_proxy=True) if via_proxy and start_ssh is _DEFAULT_START_SSH else start_ssh(gateway)
            except OSError as error:
                # Process creation failures participate in the same retry budget.
                last_reason = classify_failure(error)
                _log_tunnel(f"SSH launch failed (reason={last_reason}).")
                if reconnect_attempt >= MAX_RECONNECTS:
                    backup = supervise_fallback(stop, access_mode, gui=gui, backend=backend)
                    if backup == "stopped" or not wait_for_recovery(gateway, backend, stop, gui=gui, reason=last_reason, fallback_reason=backup, access_mode=access_mode):
                        return
                    reconnect_attempt = 0
                    continue
                reconnect_attempt += 1
                report(gui, "reconnecting", last_reason, reconnect_attempt)
                if stop.wait(compute_backoff(reconnect_attempt)):
                    return
                continue
        _log_tunnel(f"SSH connection attempt started (retry={reconnect_attempt}, route={'proxy' if via_proxy else 'direct'}).")
        confirmed = threading.Event()
        port_busy = threading.Event()
        attempt_done = threading.Event()
        reconnect = threading.Event()
        healthy = threading.Event()
        stderr_tail: list[str] = []
        observer_kwargs = (
            {"port_busy": port_busy, "stderr_tail": stderr_tail}
            if observe_ssh_lines is _DEFAULT_OBSERVE_SSH_LINES
            else {}
        )
        observer = threading.Thread(
            target=observe_ssh_lines,
            args=(ssh, confirmed, gui),
            kwargs=observer_kwargs,
            daemon=True,
        )
        observer.start()
        next_probe = started + BACKEND_PROBE_INTERVAL
        backend_misses = 0
        gateway_probe_started = False
        confirm_timed_out = False
        resumed = False
        previous_tick = started
        previous_wall = datetime.now().timestamp()
        try:
            while not stop.wait(0.2) and ssh.poll() is None:
                if backend is not None and backend.poll() is not None:
                    _log_tunnel("Local backend process exited during active tunnel.")
                    raise LauncherError("The local V2 service stopped. The tunnel is closed.", "backend-exited")
                now = time.monotonic()
                wall = datetime.now().timestamp()
                if now - previous_tick > WAKE_GAP_SECONDS or wall - previous_wall > WAKE_GAP_SECONDS:
                    resumed = True
                    _log_tunnel("System resume detected; re-establishing SSH tunnel (reason=resume).")
                    break
                previous_tick = now
                previous_wall = wall
                if backend is None and now >= next_probe:
                    if backend_is_ready():
                        backend_misses = 0
                    else:
                        backend_misses += 1
                        _log_tunnel(f"Local backend probe failed ({backend_misses}/{BACKEND_MISS_LIMIT}).")
                        if backend_misses >= BACKEND_MISS_LIMIT:
                            raise LauncherError("The local V2 service stopped. The tunnel is closed.", "backend-exited")
                    next_probe = now + BACKEND_PROBE_INTERVAL
                if not confirmed.is_set() and now - started >= SSH_CONFIRM_TIMEOUT_SECONDS:
                    confirm_timed_out = True
                    _log_tunnel("SSH tunnel did not confirm reverse forward before timeout; treating connection as half-open.")
                    break
                if endpoint is not None and confirmed.is_set() and not gateway_probe_started:
                    gateway_probe_started = True
                    probe_options = {"gui": gui}
                    if confirm_gateway is _DEFAULT_CONFIRM_GATEWAY:
                        probe_options["healthy"] = healthy
                    if access_mode != "safe":
                        probe_options["access_mode"] = access_mode
                    threading.Thread(
                        target=confirm_gateway, args=(endpoint, ssh, stop, attempt_done, reconnect, refresh_allowed_at),
                        kwargs=probe_options, daemon=True,
                    ).start()
                if reconnect.is_set():
                    refresh_allowed_at = time.monotonic() + GATEWAY_REFRESH_COOLDOWN_SECONDS
                    if not gui:
                        print("Protected HTTPS probes failed repeatedly. Refreshing only the SSH forward.", flush=True)
                    break
        finally:
            attempt_done.set()
            stop_process(ssh)
            if ssh.poll() is None:
                _log_tunnel("Previous SSH session still reports alive after stop_process.")
            observer.join(timeout=1)
        if stop.is_set():
            return
        if resumed or (healthy.is_set() and confirmed.is_set() and time.monotonic() - started > 60):
            reconnect_attempt = 0
        if port_busy.is_set():
            reason = "remote-port-busy"
            min_delay = REMOTE_PORT_BUSY_MIN_BACKOFF_SECONDS
        elif resumed:
            reason = "resume"
            min_delay = 0.0
        elif reconnect.is_set() or confirm_timed_out:
            reason = getattr(reconnect, "reason", "gateway-check")
            min_delay = 0.0
        else:
            found = [classify_failure(line) for line in stderr_tail]
            if "identity-acl-failed" in found:
                reason = "identity-acl-failed"
            elif "ssh-security" in found:
                reason = "ssh-security"
            else:
                reason = next((r for r in reversed(found) if r != "ssh-failed"), "ssh-failed")
            min_delay = 0.0
            _log_tunnel(f"SSH process disconnected (code={ssh.poll()}, reason={reason}).")
        last_reason = reason
        if any(getproxies().get(k) for k in ("http", "https", "all", "socks")) and not via_proxy and reason in {"dns-failed", "connect-timeout", "node-refused", "ssh-failed"}:
            _log_tunnel(f"Proxy detected; direct tunnel failed (reason={reason}); proxy rules may block the tunnel hostname or SSH port.")
        if reconnect_attempt >= MAX_RECONNECTS or reason in {"ssh-security", "identity-acl-failed", "remote-disabled"}:
            backup = "fallback-disabled" if reason in {"ssh-security", "identity-acl-failed", "remote-disabled"} else supervise_fallback(stop, access_mode, gui=gui, backend=backend)
            if backup == "fallback-lost":
                # Backup was previously verified; a later outage is a new
                # recovery episode, not an exhausted initial startup.
                reconnect_attempt = 0
                refresh_allowed_at = 0.0
                report(gui, "connecting")
                _log_tunnel("Verified backup was lost; reconnecting primary with a fresh retry budget.")
                continue
            if backup == "remote-disabled":
                reason = "remote-disabled"
            if stop.is_set() or backup == "stopped":
                return
            if backup == "backend-exited":
                raise LauncherError("The local service stopped.", "backend-exited")
            if not wait_for_recovery(gateway, backend, stop, gui=gui, reason=reason, fallback_reason=backup, access_mode=access_mode):
                return
            reconnect_attempt = 0
            refresh_allowed_at = 0.0
            report(gui, "connecting")
            continue
        reconnect_attempt += 1
        delay = compute_backoff(reconnect_attempt, min_delay=min_delay)
        _log_tunnel(
            f"Scheduling tunnel reconnect attempt {reconnect_attempt} in {delay:.2f}s (reason={reason})."
        )
        if gui:
            report(True, "reconnecting", reason, reconnect_attempt)
        else:
            print(f"Reconnecting (attempt {reconnect_attempt}/{MAX_RECONNECTS}) in {delay:.1f}s: {_console_advice(reason)}", flush=True)
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if stop.wait(min(0.2, max(0.01, remaining))):
                return
            if backend is not None and backend.poll() is not None:
                raise LauncherError("The local V2 service stopped. The tunnel is closed.", "backend-exited")


def start_ssh(gateway: Gateway, *, use_proxy: bool = False) -> subprocess.Popen:
    args = ssh_args(gateway)
    env = dict(os.environ)
    env.pop(PROXY_KEY, None)
    # Inherit explicit environment and system proxy values without changing OS settings.
    for name, value in getproxies().items():
        if name in {"http", "https", "all", "no"}:
            env.setdefault(name.upper() + "_PROXY", value)
    if use_proxy:
        proxy = ssh_proxy(gateway.host)
        if proxy and not any(c in sys.executable for c in ('"', '%', '\\r', '\\n')):
            env[PROXY_KEY] = proxy
            env["PYTHONPATH"] = str(APP_DIRECTORY / "src")
            args[1:1] = ["-o", f'ProxyCommand="{sys.executable}" -B -m open_computeruse.tunnel_network %h %p']
    return subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env,
        text=True, errors="replace", creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )


_DEFAULT_START_SSH = start_ssh


def validate_public_url(value: str, origin: str) -> str:
    unsafe = not value.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in value)
    if unsafe or "\\" in value or "#" in value:
        raise LauncherError("The stored V2 URL is invalid.")
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.netloc != urlsplit(origin).netloc or parsed.path in ("", "/"):
            raise LauncherError("The stored V2 URL is outside its approved HTTPS origin or has no endpoint path.")
    except ValueError as exc:
        raise LauncherError("The stored V2 URL is invalid.") from exc
    return value


def read_public_url(state_dir: Path, origin: str) -> str:
    sys.path.insert(0, str(APP_DIRECTORY / "src"))
    from open_computeruse.state import dpapi

    try:
        encrypted = (state_dir / "public-url.dpapi").read_bytes()
        value = dpapi(encrypted, protect=False).decode("ascii")
    except (OSError, ValueError) as exc:
        raise LauncherError("The V2 URL cannot be opened with this Windows user's DPAPI credentials.") from exc
    return validate_public_url(value, origin)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tunnel-only", action="store_true", help="Use an already-running local V2 service.")
    mode.add_argument("--plan-only", action="store_true", help="Show the local tunnel plan without starting anything.")
    mode.add_argument("--show-url", action="store_true", help="Show the protected owner-only URL in this terminal.")
    parser.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--access-mode", choices=("safe", "full"), default="safe",
                        help="Select the local service mode; full requires an already-running, locally confirmed service.")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.access_mode == "full" and not args.tunnel_only:
        raise LauncherError("Full access must be started in its visible local console before attaching the V2 tunnel.")
    if args.plan_only:
        print(f"V2 account and HTTPS origin come from local .state/ssh-v2/gateway.json; reverse forward {FORWARD}, pinned ED25519, no connection.")
        return 0
    if os.name != "nt":
        raise LauncherError("The public launcher requires Windows.")

    if update_recovery_pending(APP_DIRECTORY):
        raise LauncherError(RECOVERY_MESSAGE, "update-recovery")
    state_dir = APP_DIRECTORY / ".state" / "ssh-v2"
    if args.show_url and not sys.stdout.isatty():
        raise LauncherError("Print the V2 URL only in a local interactive terminal.")
    report(args.gui, "starting")
    try:
        gateway = load_gateway(state_dir)
        endpoint = read_public_url(state_dir, gateway.origin) if args.gui or args.show_url else None
    except (LauncherError, OSError) as error:
        raise LauncherError(str(error), "missing-config") from error
    if args.show_url:
        print(endpoint, flush=True)
        return 0
    if not args.gui:
        print(f"Public MCP gateway origin: {gateway.origin}. Stop with Ctrl+C.", flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGBREAK, lambda *_: stop.set())
    backend = None
    if args.gui:
        threading.Thread(target=watch_gui_input, args=(stop, lambda: backend), daemon=True).start()
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    attach_cleanup_job(kernel)
    reclaim_deadline = time.monotonic() + TUNNEL_RECLAIM_SECONDS
    while True:
        try:
            with single_launcher(kernel):
                try:
                    if not args.tunnel_only and not stop.is_set():
                        if port_is_open():
                            raise LauncherError(
                                f"Stop the existing {ENDPOINT.bind_host}:{ENDPOINT.bind_port} listener before using this launcher.",
                                "port-busy",
                            )
                        backend = start_backend(args.gui)
                        if args.gui:
                            threading.Thread(target=observe_backend_activity, args=(backend,), daemon=True).start()
                    wait_for_backend(backend, stop)
                    if not stop.is_set():
                        report(args.gui, "local-ready")
                        # Reclaim only a previously *automatic* backup. This does
                        # not affect any manually enabled Funnel.
                        if args.gui:
                            with suppress(Exception):
                                active = hub_funnel_call("status", args.access_mode)
                                if active.get("tunnel_extension", {}).get("fallback_owned") is True:
                                    hub_funnel_call("fallback-stop", args.access_mode)
                        supervise_tunnel(gateway, backend, stop, endpoint, access_mode=args.access_mode)
                finally:
                    if stop.is_set():
                        report(args.gui, "stopping")
                    if backend is not None:
                        finish_backend_shutdown(backend, gui=args.gui, stop_requested=stop.is_set())
            break
        except LauncherError as error:
            if error.reason != "already-running" or not args.gui or not backend_is_ready():
                raise
            # Another supervisor owns the lock. Trust it only while its public
            # entry actually answers; a lock holder with a dead tunnel must not
            # leave this launcher silently observing forever.
            observed_endpoint = endpoint
            observed_fallback = False
            serving = False
            for attempt in range(OBSERVE_FAIL_RECLAIM_LIMIT):
                if stop.is_set():
                    break
                status = hub_funnel_call("status", args.access_mode).get("tunnel_extension", {})
                if status.get("fallback_owned") and status.get("funnel_running"):
                    with suppress(ValueError, TypeError):
                        base_url = validate_tailscale_public_base_url(status.get("public_url"))
                        if base_url and status.get("mcp_url") == base_url + "/mcp":
                            observed_endpoint = base_url + "/mcp"
                            observed_fallback = True
                else:
                    observed_endpoint, observed_fallback = endpoint, False
                serving = gateway_is_ready(observed_endpoint, args.access_mode)
                if serving:
                    break
                _log_tunnel(f"Existing supervisor probe missed ({attempt + 1}/{OBSERVE_FAIL_RECLAIM_LIMIT}).")
                if attempt + 1 < OBSERVE_FAIL_RECLAIM_LIMIT:
                    stop.wait(TUNNEL_RECHECK_SECONDS)
            if serving:
                outcome = observe_existing_service(observed_endpoint, stop, args.access_mode, fallback=observed_fallback)
                if outcome == "reclaim" and not stop.is_set():
                    reclaim_deadline = time.monotonic() + TUNNEL_RECLAIM_SECONDS
                    continue
                break
            report(True, "reclaiming")
            if time.monotonic() >= reclaim_deadline:
                report(True, "error", "tunnel-blocked")
                raise LauncherError(
                    "Another tunnel supervisor holds the lock but its public entry is down.",
                    "tunnel-blocked",
                ) from error
            if stop.wait(TUNNEL_RETRY_SECONDS):
                break
    _log_tunnel("Public tunnel supervisor stopped (reason=stopped).")
    report(args.gui, "stopped")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (LauncherError, OSError) as error:
        if "--gui" in sys.argv[1:]:
            report(True, "error", getattr(error, "reason", "start-failed"))
        else:
            print(f"V2 public launcher: {error}", file=sys.stderr)
        raise SystemExit(26 if getattr(error, "reason", "") == "emergency-restart-blocked" else 1)
