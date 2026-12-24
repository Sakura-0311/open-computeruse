"""Bound Windows accessibility calls in a disposable local process."""

from collections.abc import Callable
from contextlib import redirect_stdout, suppress
import json
import logging
import re
import subprocess
import sys
from threading import Event, Thread
import time

from .worker_job import WorkerJob, start_python_worker
from .phase_timing import BACKGROUND_CHILD_PHASES, capture_phase, capture_profile, current_capture_profile

_LOGGER = logging.getLogger(__name__)

_FOREGROUND_READS = {"foreground_inspect", "foreground_state", "foreground_controls"}
_FOREGROUND_CONTROL = {"foreground_describe", "foreground_click"}
_OPERATIONS = {"inspect", "describe", "perform"} | _FOREGROUND_READS | _FOREGROUND_CONTROL
_REQUEST_LIMIT = 32_768
_RESPONSE_LIMIT = 524_288
_TIMEOUT_SECONDS = 5.5
_FOREGROUND_TIMEOUT_SECONDS = 4
_CHECK_INTERVAL = 0.1
_READY = b"READY\n"
_COMMIT = b"COMMIT\n"
_UNKNOWN_ACTION = "The background action may have reached the app. Inspect the window before retrying."


class BackgroundError(RuntimeError):
    """A sanitized background UI Automation failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _encode(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _failure(operation: str, code: str, message: str) -> BackgroundError:
    if operation == "foreground_click":
        return BackgroundError("action_outcome_unknown", "The control may have received the action. Inspect before repeating it.")
    if operation == "perform":
        return BackgroundError("background_action_unknown", _UNKNOWN_ACTION)
    return BackgroundError(code, message)


def _check_cancelled(cancelled: Callable[[], bool | None] | None) -> None:
    if cancelled is not None and cancelled():
        raise BackgroundError("background_cancelled", "The background request was cancelled.")


def request_background(
    operation: str,
    request: dict,
    cancelled: Callable[[], bool | None] | None = None,
    *, commit: Callable[[Callable[[], None]], None] | None = None,
) -> dict:
    """Run one approved provider call with bounded I/O and a local deadline."""
    if not isinstance(operation, str) or operation not in _OPERATIONS or not isinstance(request, dict):
        raise BackgroundError("background_request", "The background request is invalid.")
    foreground_click = operation == "foreground_click"
    if foreground_click and commit is None:
        raise BackgroundError("background_request", "Foreground delivery requires a local commit gate.")
    try:
        payload = _encode({"operation": operation, "request": request})
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise BackgroundError("background_request", "The background request cannot be encoded.") from None
    if len(payload) > _REQUEST_LIMIT:
        raise BackgroundError("background_request", "The background request is too large.")

    _check_cancelled(cancelled)
    deadline = time.monotonic() + (_FOREGROUND_TIMEOUT_SECONDS if operation in _FOREGROUND_CONTROL else _TIMEOUT_SECONDS)
    profile = current_capture_profile.get()
    try:
        with capture_phase("background_start", profile):
            job = WorkerJob()
            process = start_python_worker("open_computeruse.background_worker", *(["--profile"] if profile is not None else []))
            try:
                job.add_process(process.pid)
            except OSError:
                with suppress(OSError):
                    process.kill()
                raise
    except OSError:
        raise BackgroundError("background_start", "The local background worker could not start.") from None

    finished = Event()
    prepared = Event()
    committed = False
    output = None

    def failure(code, message):
        if foreground_click and not committed:
            return BackgroundError(code, message)
        return _failure(operation, code, message)

    def send_commit():
        nonlocal committed
        if committed or not prepared.is_set() or time.monotonic() >= deadline:
            raise BackgroundError("background_cancelled", "Foreground commit is no longer available.")
        # Mark before writing: a partial write may have reached the child.
        committed = True
        process.stdin.write(_COMMIT)
        process.stdin.flush()

    def exchange() -> None:
        nonlocal output
        try:
            with capture_phase("background_request_write", profile):
                if foreground_click:
                    process.stdin.write(payload + b"\n")
                    process.stdin.flush()
                else:
                    with process.stdin as pipe:
                        pipe.write(payload)
        except OSError:
            pass
        try:
            with process.stdout as pipe:
                if foreground_click:
                    with capture_phase("background_ready_wait", profile):
                        prefix = pipe.readline(_RESPONSE_LIMIT + 1)
                    if prefix == _READY:
                        prepared.set()
                        prefix = b""
                    with capture_phase("background_reply_wait", profile):
                        output = prefix + pipe.read(_RESPONSE_LIMIT + 1 - len(prefix))
                else:
                    # Existing reads have no READY handshake. This wall time
                    # includes worker startup/provider work and EOF, not pure IPC.
                    with capture_phase("background_reply_wait", profile):
                        output = pipe.read(_RESPONSE_LIMIT + 1)
        except OSError:
            pass
        finally:
            finished.set()

    reader = Thread(target=exchange, name="background-worker-pipe", daemon=True)
    try:
        reader.start()
        while True:
            try:
                _check_cancelled(cancelled)
            except Exception:
                if operation == "perform" or committed:
                    raise failure("background_cancelled", "The worker was cancelled.") from None
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise failure("background_timeout", "The window did not answer in time.")
            if prepared.is_set() and not committed and not finished.is_set():
                try:
                    with capture_phase("background_commit_gate", profile):
                        commit(send_commit)
                    if not committed:
                        raise BackgroundError("background_cancelled", "Foreground commit was not granted.")
                except Exception:
                    if committed:
                        raise failure("background_cancelled", "Foreground commit was interrupted.") from None
                    raise
            if finished.wait(min(remaining, 0.01 if foreground_click else _CHECK_INTERVAL)):
                if output is not None and len(output) > _RESPONSE_LIMIT:
                    raise failure("background_response", "The window returned too much accessibility data.")
                if process.poll() is not None:
                    break
                with capture_phase("background_exit_wait", profile):
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=min(remaining, _CHECK_INTERVAL))
    finally:
        with capture_phase("background_retire", profile):
            try:
                if process.poll() is None:
                    # Ask the per-call Job to reap the process (and any descendant it may
                    # have spawned) and confirm the tree cleared before falling back to a
                    # direct kill, the same escalation ShellPool already uses for shell_run.
                    confirmed = False
                    with suppress(OSError):
                        job.terminate()
                    try:
                        confirmed = job.wait_for_exit(1.0)
                    except OSError:
                        confirmed = False
                    if not confirmed:
                        with suppress(OSError):
                            process.kill()
                        with suppress(subprocess.TimeoutExpired):
                            process.wait(timeout=1)
                        if process.poll() is None:
                            _LOGGER.warning("Background worker pid=%s did not confirm exit.", process.pid)
            finally:
                if foreground_click:
                    with suppress(OSError, ValueError):
                        process.stdin.close()
                # Always release the Job's own handle, confirmed or not -- terminate()
                # and wait_for_exit() never close it themselves, only stop() does.
                with suppress(OSError):
                    job.stop()

    try:
        if process.returncode != 0 or not output:
            raise ValueError
        envelope = json.loads(output)
        if profile is not None and isinstance(envelope, dict):
            sample = envelope.pop("profile_ns", None)
            if (isinstance(sample, dict) and set(sample) <= BACKGROUND_CHILD_PHASES
                    and all(type(v) is int and 0 <= v <= 60_000_000_000 for v in sample.values())):
                for phase, ns in sample.items():
                    profile.record(phase, ns)
        if set(envelope) == {"result"} and isinstance(envelope["result"], dict):
            if foreground_click and (not committed or envelope["result"].get("delivered") is not True):
                raise ValueError
            return envelope["result"]
        if set(envelope) == {"error"}:
            code, message = (envelope["error"][field] for field in ("code", "message"))
            if (isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,64}", code)
                    and isinstance(message, str) and 0 < len(message) <= 320 and message.isprintable()):
                if committed:
                    raise failure(code, message)
                raise BackgroundError(code, message)
        raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise failure("background_response", "The background worker returned an invalid response.") from None


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _child_request(payload: bytes, *, authorize=None) -> dict:
    try:
        if len(payload) > _REQUEST_LIMIT:
            raise ValueError
        envelope = json.loads(payload)
        operation, request = envelope["operation"], envelope["request"]
        if operation not in _OPERATIONS or not isinstance(request, dict):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        return _error("background_request", "The background request is invalid.")

    try:
        with capture_phase("background_child_import"):
            from .background_uia import dispatch
            from .windows import WindowsObservationError, WindowsObserver, _window_identity
    except Exception:
        return _error("background_start", "The local background worker could not initialize.")
    try:
        with capture_phase("background_child_provider"):
            if operation in _FOREGROUND_READS:
                observer = WindowsObserver()
                expected = request["window"]
                hwnd = expected["hwnd"]
                current = observer._target(hwnd)
                if _window_identity(current) != _window_identity(expected) or current["title"] != expected["title"]:
                    raise WindowsObservationError("window_changed", "The approved window changed before its state was read.")
                read = observer._inspect_ui_native if operation == "foreground_inspect" else observer._inspect_state_native
                options = {"include_offscreen": request.get("include_offscreen", False)}
                if operation == "foreground_controls":
                    options["include_document_text"] = False
                result = read(hwnd, request["max_nodes"], request["max_depth"], **options)
                if observer._target(hwnd) != current:
                    raise WindowsObservationError("window_changed", "The approved window changed while its state was read.")
            else:
                if operation == "foreground_click":
                    result = dispatch(operation, request, authorize=authorize)
                else:
                    result = dispatch(operation, request)
        if not isinstance(result, dict):
            raise TypeError
        return {"result": result}
    except WindowsObservationError as error:
        return _error(error.code, str(error))
    except Exception:
        failure = _failure(operation, "background_provider", "The window's accessibility provider did not respond.")
        return _error(failure.code, str(failure))


def _main() -> int:
    with capture_phase("background_child_init"):
        from .windows import enable_per_monitor_dpi
        enable_per_monitor_dpi()
    protocol_stdout = sys.stdout.buffer
    with redirect_stdout(sys.stderr):
        with capture_phase("background_child_request_read"):
            payload = sys.stdin.buffer.readline(_REQUEST_LIMIT + 2)
        granted = False

        def authorize():
            nonlocal granted
            if granted:
                raise RuntimeError("Duplicate foreground commit.")
            with capture_phase("background_child_commit_wait"):
                protocol_stdout.write(_READY)
                protocol_stdout.flush()
                if sys.stdin.buffer.readline(len(_COMMIT) + 1) != _COMMIT:
                    raise RuntimeError("Foreground commit was not received.")
            granted = True

        response = _child_request(payload.rstrip(b"\n"), authorize=authorize)
        if granted and "error" in response:
            failure = _failure("foreground_click", "background_provider", "")
            response = _error(failure.code, str(failure))
        try:
            encoded = _encode(response)
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return 2
        if len(encoded) > _RESPONSE_LIMIT:
            return 2
        profile = current_capture_profile.get()
        if profile is not None:
            # Optional measurements must not consume the existing response
            # budget or change an otherwise valid result/error into a failure.
            try:
                measured = _encode({**response, "profile_ns": profile.durations_ns})
                if len(measured) <= _RESPONSE_LIMIT:
                    encoded = measured
            except (TypeError, ValueError, UnicodeError, RecursionError):
                pass
    protocol_stdout.write(encoded)
    return 0


def main() -> int:
    # Profile only on the private worker command line. Existing payload and
    # READY/COMMIT protocol are identical; no tool-facing switch is added.
    if sys.argv[1:] == ["--profile"]:
        with capture_profile():
            return _main()
    return _main()


if __name__ == "__main__":
    raise SystemExit(main())
