"""Local service lifecycle."""

import argparse
import ctypes
from ctypes import wintypes
import errno
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

import uvicorn

from . import BRAND_NAME, SERVER_NAME, VERSION, instance_identity
from .approval import FULL_ACCESS_STOP_HOTKEY_LABEL, STOP_HOTKEY_LABEL, StopHotkey, confirm
from .capture_worker import wgc_status
from .core import Controls
from .endpoint import ENDPOINT
from .full_access import FullAccess, apply_tab_settings, load_settings, make_state_directory
from .hub_daemon import (
    build_hub_runtime_info,
    clear_hub_runtime,
    default_hub_runtime_path,
    ensure_hub_daemon,
    probe_hub_daemon,
    read_hub_runtime,
    write_hub_runtime,
)
from .local_policy import initialize_policy, service_policy_path
from .macos_backend import MacOSEscapeMonitor, build_mac_doctor_report, format_mac_doctor_report
from .oauth import default_user_data_dir
from .platform_compat import get_app_state_dir, is_macos, is_windows
from .server import create_app, create_stdio_server
from .state import CLIENT_CREDENTIALS, LocalState
from .stdio_bridge import run_stdio_bridge
from .update_recovery import RECOVERY_MESSAGE, UPDATE_RECOVERY_EXIT, update_recovery_pending
from .updater import (
    can_trigger_update,
    check_release_with_etag,
    download_and_stage_release,
    fetch_latest_release,
    is_newer_version,
    spawn_detached_updater,
    update_runtime_status,
)
from .windows import WindowsObserver, enable_per_monitor_dpi
from .window_security import operator_token_accepted, unelevated_operator


# Fixed, non-secret exit code consumed by tunnel launcher and desktop UI.
EMERGENCY_HOTKEY_UNAVAILABLE_EXIT = 23
EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT = 26
# Non-secret Full Access startup exit codes consumed by the desktop console
# so failures report their true cause instead of blaming Windows Console Host.
FULL_ACCESS_CONSOLE_HOST_EXIT = 27
FULL_ACCESS_CANCELLED_EXIT = 28
FULL_ACCESS_ELEVATED_EXIT = 29
FULL_ACCESS_PORT_BUSY_EXIT = 30
FULL_ACCESS_STARTUP_ERROR_EXIT = 31


class _FullAccessStartupError(ValueError):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def require_emergency_hotkey(controls: Controls, hotkey, label: str | None = None) -> bool:
    controls.hotkey_registered = hotkey.start()
    if controls.hotkey_registered:
        return True
    controls.latch_stop()
    if (
        getattr(controls, "full_access", None) is not None
        and isinstance(getattr(controls, "_emergency_durable_listeners", None), dict)
        and not controls._emergency_durable_listeners
    ):
        controls.stop()
    else:
        _confirm_stopped_before_shutdown(controls)
    label = label or ("Esc (CGEventTap)" if is_macos() else STOP_HOTKEY_LABEL)
    print(f"Emergency stop {label} is unavailable. MCP was not started; free the shortcut or grant Accessibility and retry.",
          file=sys.stderr, flush=True)
    return False


def default_state_dir() -> Path:
    override = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[2]
    if (repo_root / "pyproject.toml").is_file() or (repo_root / ".state").is_dir():
        return repo_root / ".state"
    return default_user_data_dir()


def listen(endpoint: tuple[str, int] = ENDPOINT.loopback) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if is_windows() and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(endpoint)
        listener.listen()
        return listener
    except OSError:
        listener.close()
        raise


def _warn_unconfirmed_emergency_stop() -> None:
    print("Emergency stop is active locally, but persistent credentials could not be confirmed revoked. "
          "Do not restart; retry emergency stop until confirmed.", file=sys.stderr, flush=True)


def _confirm_stopped_before_shutdown(controls: Controls, *, timeout: float = 8.0) -> bool:
    # A durable callback itself can block on a failing OS store or worker.
    # Wait at most the advertised budget, not just a bounded number of calls.
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        done = threading.Event()
        results = []
        def retry():
            try:
                results.append(controls.stop())
            except Exception:
                pass  # an absent receipt is explicitly unconfirmed
            finally:
                done.set()
        threading.Thread(target=retry, name="ocu-stop-receipt", daemon=True).start()
        if not done.wait(remaining):
            break  # no second writer is started while this attempt is pending
        if results and results[0]["durable_confirmed"]:
            return True
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.2, remaining))
    _warn_unconfirmed_emergency_stop()
    return False


def _close_full_access_hotkey(controls: Controls, hotkey) -> bool:
    # First prevent future callback admission and synchronize any admitted Esc.
    # If thread exit is uncertain, conservatively latch even if the callback
    # has not yet reached Controls.stop(). Do not infer a successful shutdown.
    closed = hotkey.close()
    accepted = hotkey.accepted_stop
    if accepted or not closed:
        controls.latch_stop()
    confirmed = True
    if controls.stopped.is_set() and (controls.hotkey_registered or accepted or not closed):
        confirmed = _confirm_stopped_before_shutdown(controls)
    if not closed:
        # Durable retry may have let the original callback finish. Recheck
        # with one more bounded join; never wait indefinitely for an audit.
        closed = hotkey.close()
        if not closed:
            print("Emergency stop hotkey callback did not finish before shutdown.", file=sys.stderr, flush=True)
            _warn_unconfirmed_emergency_stop()
    return bool(closed and confirmed)


def _close_safe_mode_hotkey(controls: Controls, hotkey) -> bool:
    if not is_macos():
        return _close_full_access_hotkey(controls, hotkey)

    # The macOS monitor currently has no close receipt. Its event callback
    # runs on the monitor thread, so only a retired thread proves closure.
    def close_monitor() -> bool:
        hotkey.close()
        thread = hotkey._thread
        return thread is None or not thread.is_alive()

    closed = close_monitor()
    if not closed:
        controls.latch_stop()
    confirmed = True
    if controls.stopped.is_set():
        confirmed = _confirm_stopped_before_shutdown(controls)
    if not closed:
        closed = close_monitor()
        if not closed:
            print("Emergency stop hotkey callback did not finish before shutdown.", file=sys.stderr, flush=True)
            _warn_unconfirmed_emergency_stop()
    return bool(closed and confirmed)


def _finish_launcher_stop(server: uvicorn.Server, controls: Controls) -> None:
    # A lost launcher pipe cannot receive another STOP. Keep the instance
    # latched and retry only its incomplete durable operations. Never voluntarily
    # exit on an unconfirmed receipt. An external forced exit remains unknowable.
    while not server.should_exit:
        receipt = controls.stop()
        if receipt["durable_confirmed"]:
            server.should_exit = True
            return
        _warn_unconfirmed_emergency_stop()
        time.sleep(1.0)


def watch_launcher_input(server: uvicorn.Server, controls: Controls) -> None:
    """Read fixed commands from the local launcher's private input pipe."""
    try:
        for line in sys.stdin:
            command = line.rstrip("\r\n")
            if command == "STOP":
                controls.mark_launcher_stop()
                receipt = controls.stop()
                if receipt["durable_confirmed"]:
                    server.should_exit = True
                    return
                _warn_unconfirmed_emergency_stop()
                continue  # A still-open launcher pipe may send STOP again.
            if command in {"PAUSE", "RESUME"}:
                controls.set_paused(command == "PAUSE")
    except (OSError, ValueError):
        pass
    if not server.should_exit:
        _finish_launcher_stop(server, controls)


def record_local_emergency_stop(controls: Controls, state: LocalState) -> dict:
    receipt = controls.stop()
    if not receipt["durable_confirmed"]:
        _warn_unconfirmed_emergency_stop()
    if receipt.get("in_progress") is True:
        return {**receipt, "audit_confirmed": False, "audit_deferred": True}
    try:
        state.audit("local_hotkey_stop", "L0", "success" if receipt["ok"] else "error", 0)
        receipt["audit_confirmed"] = True
    except Exception:
        receipt["audit_confirmed"] = False
        receipt["ok"] = False
        print("Emergency stop audit write failed.", file=sys.stderr, flush=True)
    return receipt


def report_control_activity(controls: Controls) -> None:
    display = None
    try:
        while True:
            display = controls.wait_for_control_display(display)
            activity, target = display
            print(f"MCP_CONTROL\t{activity}\t{target}", flush=True)
    except (OSError, ValueError):
        pass


def default_access_mode() -> str:
    value = os.environ.get("GEMINI_MCP_ACCESS_MODE", "safe").strip().lower()
    return value if value in {"safe", "full"} else "safe"


def show_full_access_credential(activation: FullAccess) -> bool:
    """Give the local operator the ephemeral credential without writing it to stdout."""
    message = ctypes.WinDLL("user32", use_last_error=True).MessageBoxW
    message.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
    message.restype = ctypes.c_int
    text = "仅用于本次完全访问服务。请保存凭据后选择确定，取消则不启动。\n\n" + activation.local_credential()
    ok_cancel_default_cancel = 0x0001 | 0x0100
    topmost_information = 0x40000 | 0x0040
    return message(None, text, f"{BRAND_NAME} 本机凭据", ok_cancel_default_cancel | topmost_information) == 1


def _full_access_interrupt_confirmed(server: uvicorn.Server) -> bool:
    """Accept Uvicorn's replayed Ctrl+C only after a complete graceful shutdown."""
    lifespan = getattr(server, "lifespan", None)
    state = getattr(server, "server_state", None)
    listeners = getattr(server, "servers", None)
    finished = getattr(lifespan, "shutdown_event", None)
    return (
        server.started is True and server.should_exit is True and server.force_exit is False
        and finished is not None and finished.is_set() is True
        and getattr(lifespan, "shutdown_failed", None) is False
        and getattr(lifespan, "error_occurred", None) is False
        and bool(listeners) and all(listener.is_serving() is False for listener in listeners)
        and getattr(state, "connections", None) == set() and getattr(state, "tasks", None) == set()
    )


def serve_full_access(settings_path: Path | None) -> int:
    if not operator_token_accepted():
        raise _FullAccessStartupError(
            "Full access requires a local interactive, unelevated Windows operator "
            "(or set GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS=1 to explicitly allow an elevated operator).",
            FULL_ACCESS_ELEVATED_EXIT,
        )
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise _FullAccessStartupError(
            "Full access requires a local interactive, unelevated Windows operator "
            "(or set GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS=1 to explicitly allow an elevated operator).",
            FULL_ACCESS_STARTUP_ERROR_EXIT,
        )
    elevated = not unelevated_operator()
    if elevated:
        print("警告：完全访问以提权（管理员）令牌启动，Shell 与应用启动将继承管理员权限。"
              "此放行由 GEMINI_MCP_ALLOW_ELEVATED_FULL_ACCESS 显式开启。", flush=True)
    observer = WindowsObserver()
    if not observer.is_interactive():
        raise _FullAccessStartupError(
            "Full access requires the interactive input desktop.",
            FULL_ACCESS_STARTUP_ERROR_EXIT,
        )
    console_hwnd = observer.local_control_console()
    if not console_hwnd:
        raise _FullAccessStartupError(
            "Full access requires a visible Windows Console Host control console.",
            FULL_ACCESS_CONSOLE_HOST_EXIT,
        )
    settings_path = settings_path.resolve(strict=True) if settings_path is not None else None
    settings = load_settings(settings_path, default_state_dir())
    if settings_path is None:
        apply_tab_settings(settings, get_app_state_dir("OpenComputerUse-FullAccess") / "tabs.toml")
    shell_label = "非隔离提权 Shell" if elevated else "非隔离同用户 Shell"
    if not confirm("启动完全访问实例", BRAND_NAME,
                   f"共享回环端口 {ENDPOINT.bind_host}:{ENDPOINT.bind_port} · 窗口控制 · {shell_label}（默认每条命令单次风险确认；仅明确保存并匹配的未过期控制台 L3 Shell 预授权免重复弹窗；非操作系统沙箱，data_roots 不限制 Shell）· {len(settings['data_roots'])} 个文件工具数据根", "L3"):
        raise _FullAccessStartupError(
            "Full access was not confirmed locally.",
            FULL_ACCESS_CANCELLED_EXIT,
        )
    activation = FullAccess.issue(console_hwnd=console_hwnd, settings_path=settings_path)
    folder = make_state_directory(get_app_state_dir("OpenComputerUse-FullAccess"),
                                  activation, default_state_dir())
    state = LocalState(folder, startup_config=settings)
    controls = Controls(state, full_access=activation, enable_update_monitor=True)
    from .stop_hotkey_config import resolve_stop_hotkey_kwargs
    _fa_hk_kw = resolve_stop_hotkey_kwargs(default_user_data_dir(), full_access=True)
    if _fa_hk_kw is not None:
        hotkey = StopHotkey(lambda: record_local_emergency_stop(controls, state), **_fa_hk_kw)
        _fa_hk_label = _fa_hk_kw["label"]
    else:
        hotkey = StopHotkey(
            lambda: record_local_emergency_stop(controls, state),
            modifiers=0x4000, virtual_key=0x1B, label=FULL_ACCESS_STOP_HOTKEY_LABEL,
        )
        _fa_hk_label = FULL_ACCESS_STOP_HOTKEY_LABEL
    endpoint = ENDPOINT.loopback
    hub_local_token = secrets.token_urlsafe(32)
    runtime_path = default_hub_runtime_path()
    shutdown_confirmed = True
    server_stop_confirmed = True
    try:
        from .full_access_tokens import FullAccessTokenStore, TokenStorageError

        # Register the emergency stop hotkey before create_app so server setup
        # sees controls.hotkey_registered == True, while keeping credential
        # display, listener binding, runtime publication, and serving blocked
        # until both hotkey registration and durable stop wiring succeed.
        if not require_emergency_hotkey(controls, hotkey, _fa_hk_label):
            return EMERGENCY_HOTKEY_UNAVAILABLE_EXIT
        controls.active_stop_hotkey_label = _fa_hk_label
        controls.expect_emergency_durable("remote_close")
        token_store = FullAccessTokenStore(state_dir=default_user_data_dir(), audit_fn=state.audit)
        app = create_app(
            state, controls, port=ENDPOINT.bind_port,
            hub_local_token=hub_local_token, full_access_tokens=token_store,
        )
        if controls.stopped.is_set():
            raise _FullAccessStartupError("Full access was cancelled before listening.", FULL_ACCESS_CANCELLED_EXIT)
        try:
            token_store.ensure_tokens()
        except TokenStorageError:
            if controls.stopped.is_set():
                raise _FullAccessStartupError("Full access was cancelled before listening.", FULL_ACCESS_CANCELLED_EXIT) from None
            print("token_storage_unavailable: repair local credential storage before restarting Full Access.", file=sys.stderr, flush=True)
            return 25
        if controls.stopped.is_set() or not show_full_access_credential(activation) or controls.stopped.is_set():
            raise _FullAccessStartupError("Full access was cancelled before listening.", FULL_ACCESS_CANCELLED_EXIT)
        try:
            listener_sock = listen(endpoint)
        except OSError as exc:
            if exc.errno in {errno.EADDRINUSE, 10048, 10013}:
                raise _FullAccessStartupError(
                    f"Port {endpoint[0]}:{endpoint[1]} is already in use.",
                    FULL_ACCESS_PORT_BUSY_EXIT,
                ) from None
            raise
        with listener_sock as listener:
            actual_port = listener.getsockname()[1]
            controls.warm_capture()
            controls.warm_ocr()
            if controls.stopped.is_set():
                raise _FullAccessStartupError("Full access was cancelled before serving.", FULL_ACCESS_CANCELLED_EXIT)
            info = build_hub_runtime_info(
                port=actual_port,
                local_token=hub_local_token,
                access_mode="full",
                state_dir=state.folder,
                db_path=controls.hub.db_path,
            )
            write_hub_runtime(info, runtime_path)
            print(f"{SERVER_NAME} · {ENDPOINT.local_url} · {hotkey.label}", flush=True)
            server = uvicorn.Server(uvicorn.Config(
                app, host=ENDPOINT.bind_host, port=actual_port, proxy_headers=False, access_log=False,
                server_header=False, timeout_keep_alive=75, timeout_graceful_shutdown=8,
            ))
            try:
                server.run(sockets=[listener])
                server_stop_confirmed = server.force_exit is not True
            except KeyboardInterrupt:
                # Uvicorn replays SIGINT after it restores the original handler.
                # A forced or incomplete stop must still block automatic restart.
                server_stop_confirmed = _full_access_interrupt_confirmed(server)
    finally:
        try:
            clear_hub_runtime(runtime_path, pid=os.getpid(), local_token=hub_local_token)
        finally:
            # A late Esc during runtime cleanup still has its admission
            # recorded. Inspect stop state only after admission is closed.
            shutdown_confirmed = _close_full_access_hotkey(controls, hotkey)
            controls.shutdown()
    return 0 if shutdown_confirmed and server_stop_confirmed else EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_hub_port() -> int | None:
    raw = os.environ.get("GEMINI_MCP_HUB_PORT", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def serve_stdio(*, no_bridge: bool = False, hub_port: int | None = None, instance_secret_file: str | None = None) -> int:
    if instance_secret_file:
        try:
            payload = instance_identity.load_secret_file(instance_secret_file)
        except ValueError as exc:
            print(f"Invalid --instance-secret-file: {exc}", file=sys.stderr)
            return 2
        # Inject before LocalState, StopHotkey, Controls or hub-bridge discovery touch state.
        os.environ.pop("OCU_AG_PROFILE", None)
        os.environ.pop("OCU_AG_CREDENTIAL", None)
        os.environ["GEMINI_MCP_STATE_DIR"] = payload["state_dir"]
        os.environ["GEMINI_MCP_COORDINATION_DB"] = payload["coordination_db"]
        os.environ["OCU_AGENT_KIND"] = payload["kind"]
        os.environ["OCU_INSTANCE_PROFILE"] = payload["profile"]
        os.environ["OCU_INSTANCE_CREDENTIAL"] = payload["credential"]
        no_bridge = True
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=False)
    if not no_bridge and not _env_truthy("GEMINI_MCP_NO_HUB_BRIDGE"):
        existing = read_hub_runtime()
        # Full Access uses ephemeral one-time Bearer credentials on /mcp and must
        # never be bridged by local stdio agents; fall back to an isolated safe-mode
        # stdio instance instead of failing with HTTP 401.
        full_access_active = (
            existing is not None
            and str(existing.get("access_mode") or "").strip().lower() == "full"
            and probe_hub_daemon(existing) is not None
        )
        if not full_access_active:
            port = hub_port if hub_port is not None else _env_hub_port()
            runtime_info = ensure_hub_daemon(port=port)
            if str(runtime_info.get("access_mode") or "").strip().lower() != "full":
                # If the hub later dies or rotates its token, the bridge re-runs
                # ensure (re-read runtime, restart if needed) and retries once.
                return run_stdio_bridge(runtime_info, recover_runtime=lambda: ensure_hub_daemon(port=port))
    state = LocalState(default_state_dir())
    state.initialize()
    policy_path = service_policy_path(state.folder)
    initialize_policy(policy_path)
    controls = Controls(state, enable_update_monitor=True)
    controls.desktop.local_policy_path = policy_path
    from .stop_hotkey_config import resolve_stop_hotkey_kwargs
    _stdio_hk_kw = resolve_stop_hotkey_kwargs(default_user_data_dir()) or resolve_stop_hotkey_kwargs(state.folder)
    hotkey = (
        MacOSEscapeMonitor(lambda: record_local_emergency_stop(controls, state))
        if is_macos()
        else (
            StopHotkey(lambda: record_local_emergency_stop(controls, state), **_stdio_hk_kw)
            if _stdio_hk_kw is not None
            else StopHotkey(lambda: record_local_emergency_stop(controls, state))
        )
    )
    registered = False
    shutdown_confirmed = True
    try:
        registered = require_emergency_hotkey(controls, hotkey, _stdio_hk_kw["label"] if _stdio_hk_kw is not None else None)
        if not registered:
            return EMERGENCY_HOTKEY_UNAVAILABLE_EXIT
        controls.active_stop_hotkey_label = (
            "Esc (CGEventTap)" if is_macos() else (_stdio_hk_kw["label"] if _stdio_hk_kw is not None else STOP_HOTKEY_LABEL)
        )
        create_stdio_server(state, controls).run("stdio")
    finally:
        try:
            if registered:
                shutdown_confirmed = _close_safe_mode_hotkey(controls, hotkey)
            else:
                hotkey.close()
        finally:
            controls.shutdown()
    return 0 if shutdown_confirmed else EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT


def oauth_consent_terminal() -> int:
    """Explicitly approve or deny one currently displayed request from a local TTY."""
    import http.client
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("OAuth consent requires a local interactive terminal.", file=sys.stderr)
        return 2
    info = read_hub_runtime()
    if not info or info.get("host") != "127.0.0.1":
        print("No local OCU service is available.", file=sys.stderr)
        return 2
    try:
        port, token = int(info["port"]), info["local_token"]
        if not (1 <= port <= 65535 and isinstance(token, str) and token.isascii() and token):
            raise ValueError
        def call(method, command=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
            try:
                conn.request(method, "/_hub/admin/oauth-consent", body=json.dumps(command) if command else None,
                             headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                resp = conn.getresponse()
                raw = resp.read(32769)
                if resp.status != 200 or len(raw) > 32768:
                    raise ValueError
                result = json.loads(raw)
                if not isinstance(result, dict): raise ValueError
                return result
            finally:
                conn.close()
        pending = call("GET").get("pending")
        if not isinstance(pending, dict) or pending.get("approved"):
            print("No unapproved OAuth request is available. Start authorization again if needed.")
            return 2
        print("Verify the request. The claimed client name is not verified; approve only if you initiated it:")
        if pending.get("access_mode") == "full":
            print("Full Access: a non-isolated shell can run with your user privileges. OCU's separate authorization gates still apply.")
        for key in ("client_name", "client_id", "redirect_uri", "issuer", "resource", "source", "access_mode"):
            # repr escapes controls/bidi format characters rather than allowing forged labels.
            print(f"  {key}: {str(pending[key])!r}")
        answer = input("Type APPROVE or DENY (anything else cancels): ").strip()
        if answer not in {"APPROVE", "DENY"}:
            print("Cancelled; no approval was sent.")
            return 2
        result = call("POST", {"req_id": pending["req_id"], "nonce": pending["nonce"], "action": answer.lower()})
        if result.get("ok") is not True:
            raise ValueError
        if answer == "DENY":
            print("Request denied.")
            return 0
        code = result.get("local_code")
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            raise ValueError
        print("Approved. Enter this one-time code on the consent page: " + code)
        return 0
    except (OSError, ValueError, TypeError, KeyError, EOFError, http.client.HTTPException):
        print("OAuth request unavailable, denied or expired. Start authorization again.", file=sys.stderr)
        return 2


def main() -> int:
    enable_per_monitor_dpi()
    parser = argparse.ArgumentParser(prog=SERVER_NAME)
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=("serve", "doctor", "token", "client-token", "revoke-client", "check-update", "update", "oauth-consent"),
    )
    parser.add_argument("--stdio", action="store_true", help="Run local MCP server over stdio instead of HTTP.")
    parser.add_argument("--mac-doctor", action="store_true", help="Run macOS permission, Retina, OCR, and Tailscale diagnostics.")
    parser.add_argument("--no-bridge", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--hub-daemon", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--hub-port", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--client", choices=CLIENT_CREDENTIALS)
    parser.add_argument("--stop-on-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--access-mode", choices=("safe", "full"),
                        default=default_access_mode())
    parser.add_argument("--full-access-settings", type=Path)
    parser.add_argument("--repo", help="Explicitly trust a GitHub repository (owner/repo) for release checks and updates.")
    parser.add_argument("--release-url", help=argparse.SUPPRESS)
    parser.add_argument("--install-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--restart-exe", help=argparse.SUPPRESS)
    parser.add_argument("--restart-arg", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--instance-secret-file", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--control-activity", default="idle", help=argparse.SUPPRESS)
    parser.add_argument("--yes", action="store_true", help="Apply update without interactive prompt.")
    args = parser.parse_args()
    if args.mac_doctor:
        report = build_mac_doctor_report()
        print(format_mac_doctor_report(report))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if args.command == "serve" and update_recovery_pending(Path(__file__).resolve().parents[2]):
        print(RECOVERY_MESSAGE, file=sys.stderr)
        return UPDATE_RECOVERY_EXIT
    if args.instance_secret_file and not args.stdio:
        parser.error("--instance-secret-file requires --stdio.")
    if args.stdio:
        if (
            args.command != "serve"
            or args.access_mode == "full"
            or args.stop_on_stdin
            or args.client
            or args.hub_daemon
        ):
            parser.error("--stdio requires standard safe-mode serve without HTTP/full-access flags.")
        return serve_stdio(
            no_bridge=args.no_bridge, hub_port=args.hub_port, instance_secret_file=args.instance_secret_file
        )
    if args.hub_daemon and (args.command != "serve" or args.access_mode == "full" or args.stop_on_stdin or args.client):
        parser.error("--hub-daemon requires standard safe-mode serve.")
    if args.command == "check-update":
        info = check_release_with_etag(repo=args.repo, release_api_url=args.release_url)
        print(json.dumps({
            "current_version": VERSION,
            "latest_version": info.get("latest_version"),
            "update_available": bool(info.get("update_available", False)),
            "release_url": info.get("release_url"),
            "zip_url": info.get("zip_url"),
            "sha256_url": info.get("sha256_url"),
            "not_modified": bool(info.get("not_modified", False)),
        }, ensure_ascii=False, indent=2))
        return 0
    if args.command == "update":
        allowed, reason = can_trigger_update(args.control_activity)
        if not allowed:
            print(reason, file=sys.stderr)
            return 2
        install_dir = (args.install_dir or Path(__file__).resolve().parents[2]).resolve()
        if update_runtime_status(install_dir) != "stopped":
            print("Stop OCU services and close OCU consoles before updating; "
                  "the updater could not verify that the runtime is stopped.", file=sys.stderr)
            return 2
        release = fetch_latest_release(repo=args.repo, release_api_url=args.release_url)
        if not is_newer_version(release.version, VERSION):
            print(f"Already up to date (current={VERSION}, latest={release.version}).")
            return 0
        if not args.yes:
            if not sys.stdin.isatty():
                parser.error("Use --yes to apply updates non-interactively.")
            answer = input(f"Update {SERVER_NAME} from {VERSION} to {release.version}? [y/N]: ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Update cancelled.")
                return 0
        if update_runtime_status(install_dir) != "stopped":
            print("Stop OCU services and close OCU consoles before updating; "
                  "the updater could not verify that the runtime is stopped.", file=sys.stderr)
            return 2
        staging_dir, payload_dir = download_and_stage_release(release)
        spawn_detached_updater(
            install_dir=install_dir,
            staging_dir=staging_dir,
            payload_dir=payload_dir,
            target_pid=os.getpid(),
            restart_exe=args.restart_exe,
            restart_args=args.restart_arg,
        )
        print(f"Staged update {release.version}; exiting for safe replacement...")
        return 0
    if args.command == "oauth-consent":
        return oauth_consent_terminal()
    if args.access_mode == "full":
        if args.command != "serve" or args.client or args.stop_on_stdin:
            parser.error("Full access requires local serve and no legacy launcher options.")
        try:
            return serve_full_access(args.full_access_settings)
        except (OSError, ValueError) as error:
            # OS/TOML errors can include local paths and raw user configuration.
            if isinstance(error, _FullAccessStartupError):
                print(f"{SERVER_NAME}: error: {error}", file=sys.stderr, flush=True)
                return error.exit_code
            if type(error) is ValueError:
                print(f"{SERVER_NAME}: error: {error}", file=sys.stderr, flush=True)
                return FULL_ACCESS_STARTUP_ERROR_EXIT
            print(f"{SERVER_NAME}: error: The Full Access mode could not start.", file=sys.stderr, flush=True)
            return FULL_ACCESS_STARTUP_ERROR_EXIT
    if args.full_access_settings is not None:
        parser.error("Full-access settings require --access-mode full.")
    if (args.command in {"client-token", "revoke-client"}) != (args.client is not None):
        parser.error("Use --client with client-token or revoke-client only.")
    state = LocalState(default_state_dir())
    if args.command == "client-token":
        if not sys.stdout.isatty():
            parser.error("Print an individual credential only in a local interactive terminal.")
        print(state.provision_client_token(args.client))
        return 0
    if args.command == "revoke-client":
        state.client_token_path(args.client).unlink(missing_ok=True)
        return 0
    if args.command == "doctor":
        try:
            with listen():
                available = True
        except OSError:
            available = False
        result = {
            "endpoint": ENDPOINT.local_url,
            "port_available": available,
            "interactive_desktop": WindowsObserver().is_interactive(),
            "token_initialized": state.token_path.is_file(),
            "browser_hosts_configured": bool(state.list_setting("browser_allowed_hosts")),
        }
        print(json.dumps(result, indent=2))
        return 0
    if args.command == "token":
        if not sys.stdout.isatty():
            parser.error("Print the token only in a local interactive terminal.")
        state.initialize()
        print(state.token())
        return 0

    state.initialize()
    requested_port = args.hub_port if args.hub_port is not None else _env_hub_port()
    bind_port = ENDPOINT.bind_port if requested_port is None else int(requested_port)
    try:
        listener = listen((ENDPOINT.bind_host, bind_port))
    except OSError as exc:
        if args.hub_daemon and requested_port is None:
            listener = listen((ENDPOINT.bind_host, 0))
        else:
            diag = {
                "ok": False,
                "error_code": "PORT_IN_USE",
                "host": ENDPOINT.bind_host,
                "port": bind_port,
                "errno": exc.errno,
                "detail": str(exc),
                "hint": f"Stop the existing listener on {ENDPOINT.bind_host}:{bind_port} or choose a different --hub-port.",
            }
            print(json.dumps(diag, ensure_ascii=False), file=sys.stderr)
            return 24

    hub_local_token = secrets.token_urlsafe(32)
    runtime_path = default_hub_runtime_path()
    with listener:
        actual_port = listener.getsockname()[1]
        policy_path = service_policy_path(state.folder)
        initialize_policy(policy_path)
        controls = Controls(state, enable_update_monitor=True)
        controls.desktop.local_policy_path = policy_path
        controls.warm_capture()
        if is_windows():
            wgc_ok, wgc_err = wgc_status()
            if not wgc_ok and wgc_err:
                logging.getLogger(__name__).warning("WGC background capture unavailable: %s", wgc_err)
        controls.warm_ocr()
        from .stop_hotkey_config import resolve_stop_hotkey_kwargs
        _srv_hk_kw = resolve_stop_hotkey_kwargs(default_user_data_dir()) or resolve_stop_hotkey_kwargs(state.folder)
        hotkey = (
            MacOSEscapeMonitor(lambda: record_local_emergency_stop(controls, state))
            if is_macos()
            else (
                StopHotkey(lambda: record_local_emergency_stop(controls, state), **_srv_hk_kw)
                if _srv_hk_kw is not None
                else StopHotkey(lambda: record_local_emergency_stop(controls, state))
            )
        )
        registered = False
        shutdown_confirmed = True
        try:
            registered = require_emergency_hotkey(controls, hotkey, _srv_hk_kw["label"] if _srv_hk_kw is not None else None)
            if not registered:
                return EMERGENCY_HOTKEY_UNAVAILABLE_EXIT
            status = "Esc (CGEventTap)" if is_macos() else (_srv_hk_kw["label"] if _srv_hk_kw is not None else STOP_HOTKEY_LABEL)
            controls.active_stop_hotkey_label = status
            app = create_app(state, controls, port=actual_port, hub_local_token=hub_local_token)
            info = build_hub_runtime_info(
                port=actual_port,
                local_token=hub_local_token,
                access_mode="safe",
                state_dir=state.folder,
                db_path=controls.hub.db_path,
            )
            write_hub_runtime(info, runtime_path)
            print(f"{SERVER_NAME} · http://{ENDPOINT.bind_host}:{actual_port}{ENDPOINT.path} · emergency stop {status}", flush=True)
            server = uvicorn.Server(uvicorn.Config(
                app,
                host=ENDPOINT.bind_host, port=actual_port, proxy_headers=False, access_log=False,
                server_header=False, timeout_keep_alive=75, timeout_graceful_shutdown=8,
            ))
            if args.stop_on_stdin:
                threading.Thread(target=report_control_activity, args=(controls,), daemon=True).start()
                threading.Thread(target=watch_launcher_input, args=(server, controls), daemon=True).start()
            server.run(sockets=[listener])
        finally:
            try:
                clear_hub_runtime(runtime_path, pid=os.getpid(), local_token=hub_local_token)
            finally:
                try:
                    if registered:
                        shutdown_confirmed = _close_safe_mode_hotkey(controls, hotkey)
                    else:
                        hotkey.close()
                finally:
                    controls.shutdown()
    return 0 if shutdown_confirmed else EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT


if __name__ == "__main__":
    if sys.platform not in {"win32", "darwin"}:
        sys.exit(f"{SERVER_NAME} requires Windows or macOS.")
    sys.exit(main())
