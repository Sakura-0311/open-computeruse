"""Bounded unelevated Shell processes for a locally activated instance."""

import base64
from contextlib import ExitStack, suppress
import codecs
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
import os
import errno
import select
import signal
try:
    import msvcrt
except ImportError:
    msvcrt = None
from pathlib import Path
import re
import subprocess
from subprocess import list2cmdline
import tempfile
from threading import Event, Lock, Thread
import time

from .input_devices import ActionRejected
from .platform_compat import is_protected_directory
from .powershell_sandbox import _ProcessInfo, _StartupInfoEx, _check
from .window_security import operator_token_accepted
from .windows import _kernel, _winapi
from .worker_job import WorkerJob


_PTR = ct.c_void_p
_SIZE = ct.c_size_t
_OUTPUT_BYTES = 128 * 1024
_PS_ENCODED_LIMIT_BYTES = 24 * 1024
_PS_SCRIPT_MAX_CHARS = 128 * 1024
_PS_UTF8_PREAMBLE = (
    "$OutputEncoding = [Console]::InputEncoding = [Console]::OutputEncoding = "
    "[System.Text.UTF8Encoding]::new($false); "
    "try { chcp 65001 | Out-Null } catch {}\n"
    "$ProgressPreference = 'SilentlyContinue';\n"
)
if os.name == "nt" and _kernel is not None:
    _initialize = _winapi(_kernel, "InitializeProcThreadAttributeList", wt.BOOL, _PTR, wt.DWORD, wt.DWORD,
                          ct.POINTER(_SIZE))
    _update = _winapi(_kernel, "UpdateProcThreadAttribute", wt.BOOL, _PTR, wt.DWORD, _SIZE, _PTR, _SIZE, _PTR, _PTR)
    _delete = _winapi(_kernel, "DeleteProcThreadAttributeList", None, _PTR)
    _create = _winapi(_kernel, "CreateProcessW", wt.BOOL, wt.LPCWSTR, wt.LPWSTR, _PTR, _PTR, wt.BOOL, wt.DWORD,
                      _PTR, wt.LPCWSTR, ct.POINTER(_StartupInfoEx), ct.POINTER(_ProcessInfo))
    _wait = _winapi(_kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    _resume = _winapi(_kernel, "ResumeThread", wt.DWORD, wt.HANDLE)
    _exit_code = _winapi(_kernel, "GetExitCodeProcess", wt.BOOL, wt.HANDLE, ct.POINTER(wt.DWORD))
    _terminate = _winapi(_kernel, "TerminateProcess", wt.BOOL, wt.HANDLE, wt.UINT)
    _close = _winapi(_kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    _open_thread = _winapi(_kernel, "OpenThread", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    _cancel_read = _winapi(_kernel, "CancelSynchronousIo", wt.BOOL, wt.HANDLE)
else:
    _initialize = _update = _delete = _create = _wait = _resume = None
    _exit_code = _terminate = _close = _open_thread = _cancel_read = None

_DESTRUCTIVE = re.compile(
    r"(?<![\w.-])(?:format(?:-volume)?|diskpart|(?:clear|initialize|set)-disk|"
    r"shutdown|(?:stop|restart)-computer|runas)(?:\.exe)?(?![\w.-])", re.IGNORECASE,
)
_DESTRUCTIVE_UNIX = re.compile(
    r"(?:rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(?:\s|$)|"
    r"\b(?:shutdown|reboot|halt|poweroff|mkfs(?:\.[a-z0-9]+)?|diskutil\s+(?:erase|zero|partition))\b)",
    re.IGNORECASE,
)


class _MacOutput:
    """Read only a fixed-size chunk at a time and retain the same cap as Windows."""

    def __init__(self):
        self.data = bytearray()
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        remaining = _OUTPUT_BYTES - len(self.data)
        self.data.extend(chunk[:remaining])
        self.truncated |= len(chunk) > remaining

    def text(self) -> str:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        return decoder.decode(self.data, final=not self.truncated)


class _MacProcessMonitor:
    """Darwin kqueue observes exit without reaping the group leader.

    Keep the unreaped leader PID pinned until the last group signal is sent.
    No POSIX signal is sent after wait() frees that PID for reuse.
    """

    def __init__(self, proc):
        self.queue = select.kqueue()
        self.outputs = {}
        self.exited = False
        try:
            for stream in (proc.stdout, proc.stderr):
                fd = stream.fileno()
                os.set_blocking(fd, False)
                self.queue.control([select.kevent(fd, filter=select.KQ_FILTER_READ,
                                                  flags=select.KQ_EV_ADD)], 0)
                self.outputs[fd] = _MacOutput()
            try:
                self.queue.control([select.kevent(proc.pid, filter=select.KQ_FILTER_PROC,
                                                  flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                                  fflags=select.KQ_NOTE_EXIT)], 0)
            except OSError as error:
                # The freshly spawned, still unreaped child may have exited
                # before registration. No other PID can have replaced it.
                if error.errno != errno.ESRCH:
                    raise
                self.exited = True
            self.open_fds = set(self.outputs)
        except BaseException:
            self.queue.close()
            raise

    def poll(self, timeout: float) -> None:
        for event in self.queue.control(None, 3, max(timeout, 0.0)):
            if event.flags & select.KQ_EV_ERROR:
                raise OSError(int(event.data), "Shell process monitoring failed")
            if event.filter == select.KQ_FILTER_PROC:
                self.exited = True
                continue
            fd = event.ident
            if fd not in self.open_fds:
                continue
            try:
                chunk = os.read(fd, 16384)
            except BlockingIOError:
                continue
            if chunk:
                self.outputs[fd].append(chunk)
            else:
                self.open_fds.remove(fd)
                self.queue.control([select.kevent(fd, filter=select.KQ_FILTER_READ,
                                                  flags=select.KQ_EV_DELETE)], 0)

    def close(self) -> None:
        self.queue.close()


@dataclass
class _MacRunning:
    task: str
    proc: object
    aborted: Event
    signal_sent: bool = False
    signal_failed: bool = False


class MacShellPool:
    """One authorized macOS command, with a revocable, registered session.

    POSIX process groups do not provide the non-breakaway guarantees of the
    Windows Job API; this manages only the dedicated group OCU launched.
    """

    def __init__(self, protected: tuple[Path, ...], *, memory_mib: int, process_limit: int,
                 default_timeout: int, max_timeout: int):
        self.protected = protected
        self.default_timeout = default_timeout
        self.max_timeout = max_timeout
        self._gate = Lock()
        self._current: _MacRunning | None = None
        self._stopped = False

    def _signal(self, active: _MacRunning) -> None:
        if active.signal_sent:
            return
        try:
            os.killpg(active.proc.pid, signal.SIGKILL)
            active.signal_sent = True
            active.signal_failed = False
        except ProcessLookupError:
            # No such process group. The leader is still unreaped by us.
            active.signal_sent = True
            active.signal_failed = False
        except OSError:
            active.signal_failed = True

    def _abort(self, active: _MacRunning) -> None:
        active.aborted.set()
        self._signal(active)

    def stop(self) -> None:
        with self._gate:
            self._stopped = True
            if self._current:
                self._abort(self._current)

    def end_task(self, task: str) -> None:
        with self._gate:
            if self._current and self._current.task == task:
                self._abort(self._current)

    def contains(self, pid: int) -> bool:
        with self._gate:
            if self._current is None or self._current.signal_sent:
                return False
            try:
                return os.getpgid(pid) == self._current.proc.pid
            except OSError:
                return False

    def run(self, task: str, engine: str, command: str, cwd: Path, timeout_s: int | None, live) -> dict:
        if engine != "zsh" or not command.strip() or "\0" in command or len(command) > _PS_SCRIPT_MAX_CHARS:
            raise ActionRejected("Supply a supported Shell engine and nonempty command.", code="shell_input_invalid")
        if _DESTRUCTIVE_UNIX.search(command):
            raise ActionRejected("Destructive shell commands are not permitted.", code="shell_command_denied")
        resolved_cwd = cwd.resolve()
        if not resolved_cwd.is_dir() or is_protected_directory(resolved_cwd) or any(
            resolved_cwd == p or resolved_cwd.is_relative_to(p) for p in self.protected
        ):
            raise ActionRejected("The Shell working directory is protected or unavailable.", code="shell_cwd_denied")
        timeout = self.default_timeout if timeout_s is None else timeout_s
        if not 1 <= timeout <= self.max_timeout:
            raise ActionRejected("The request exceeds the configured Shell timeout limit.", code="shell_input_invalid")
        # Refuse on a platform lacking the required exit-observation primitive.
        if not hasattr(select, "kqueue") or not hasattr(os, "killpg"):
            raise ActionRejected("Shell process monitoring is unavailable.", code="shell_input_invalid")
        # The shell retains its existing local-account behavior, but does not
        # receive arbitrary secrets inherited from the OCU parent.
        env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "TERM")
               if key in os.environ}
        env.update(LC_ALL="en_US.UTF-8", LANG="en_US.UTF-8", PYTHONUTF8="1")
        started = time.monotonic()
        deadline = started + timeout
        with self._gate:
            if self._stopped or not live():
                raise ActionRejected("The Shell task is no longer active.", code="operation_cancelled")
            if self._current:
                raise ActionRejected("A Shell command is already active.", code="operation_busy")
            proc = subprocess.Popen(
                ["/bin/zsh", "-lc", command], cwd=str(resolved_cwd), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                shell=False, start_new_session=True,
            )
            active = self._current = _MacRunning(task, proc, Event())
        monitor = None
        status = "completed"
        error = None
        try:
            if active.aborted.is_set() or not live():
                with self._gate:
                    self._abort(active)
            monitor = _MacProcessMonitor(proc)
            while True:
                if active.aborted.is_set() or not live():
                    raise ActionRejected("The Shell command was interrupted after dispatch.",
                                         code="action_outcome_unknown", outcome_unknown=True)
                if time.monotonic() >= deadline:
                    status = "timed_out"
                    break
                if monitor.exited:
                    break
                monitor.poll(min(0.025, deadline - time.monotonic()))
        except BaseException as exc:
            error = exc
        finally:
            # Send the final group signal before reaping its leader, under
            # the same gate as stop/end_task; thereafter stop cannot signal
            # a reused PID. Include descendants even if the leader exited.
            with self._gate:
                self._signal(active)
                if not active.signal_sent:
                    self._signal(active)  # one bounded retry before PID release
                # Stop/end_task may still mark the request aborted while we
                # drain, but they must never signal this PID after wait().
                active.signal_sent = True
            confirmed = False
            try:
                proc.wait(timeout=2.0)
                # The signal alone is not proof that descendants are gone.
                until = time.monotonic() + 2.0
                while time.monotonic() < until:
                    try:
                        os.killpg(proc.pid, 0)  # observation only, never signal
                    except ProcessLookupError:
                        confirmed = not active.signal_failed
                        break
                    except OSError:
                        break
                    if monitor is not None:
                        monitor.poll(0.025)
                    else:
                        time.sleep(0.025)
                if monitor is not None:
                    while monitor.open_fds and time.monotonic() < until:
                        monitor.poll(0.025)
                    confirmed &= not monitor.open_fds
                else:
                    confirmed = False
            except Exception:
                confirmed = False
            finally:
                try:
                    if monitor is not None:
                        monitor.close()
                    for stream in (proc.stdout, proc.stderr):
                        if stream is not None:
                            stream.close()
                except Exception:
                    confirmed = False
                with self._gate:
                    if not confirmed:
                        # Fail closed; prevent dispatch after uncertain cleanup.
                        self._stopped = True
                    self._current = None
            if not confirmed:
                raise ActionRejected("Shell tree or output cleanup could not be confirmed.",
                                     code="action_outcome_unknown", outcome_unknown=True)
        if active.aborted.is_set() or not live():
            raise ActionRejected("The Shell command was interrupted after dispatch.",
                                 code="action_outcome_unknown", outcome_unknown=True)
        if error is not None:
            if isinstance(error, ActionRejected):
                raise error
            raise ActionRejected("Shell monitoring failed after dispatch.",
                                 code="action_outcome_unknown", outcome_unknown=True) from error
        if status == "timed_out":
            raise ActionRejected("The Shell command timed out.", code="shell_timeout", outcome_unknown=True)
        stdout, stderr = monitor.outputs.values()
        return {"engine": "zsh", "exit_code": int(proc.returncode or 0),
                "stdout": stdout.text(), "stderr": stderr.text(),
                "truncated": stdout.truncated or stderr.truncated}


_ENVIRONMENT = {
    "APPDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH",
    "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE",
    "TEMP", "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE",
}


def _prepare_command(engine: str, command: str, system: Path) -> tuple[Path, str, Path | None]:
    if not command.strip() or "\0" in command or engine not in {"cmd", "powershell"}:
        raise ActionRejected("Supply a supported Shell engine and nonempty command.", code="shell_input_invalid")
    if engine == "cmd":
        image = system / "System32/cmd.exe"
        line = list2cmdline([str(image)]) + ' /d /s /c "chcp 65001>nul & ' + command + '"'
        if len(line.encode("utf-16-le")) // 2 > 8191:
            raise ActionRejected("The Shell command exceeds the engine limit.", code="shell_input_invalid")
        return image, line, None

    image = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = _PS_UTF8_PREAMBLE + command
    if len(script) > _PS_SCRIPT_MAX_CHARS:
        raise ActionRejected("The Shell command exceeds the engine limit.", code="shell_input_invalid")
    encoded_bytes = base64.b64encode(script.encode("utf-16-le"))
    if len(encoded_bytes) < _PS_ENCODED_LIMIT_BYTES:
        line = list2cmdline([
            str(image), "-NoLogo", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded_bytes.decode("ascii"),
        ])
        if len(line.encode("utf-16-le")) // 2 <= 32766:
            return image, line, None

    fd, raw_path = tempfile.mkstemp(prefix="gcu-ps-", suffix=".ps1")
    temp_script = Path(raw_path)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"\xef\xbb\xbf" + script.encode("utf-8"))
    except BaseException:
        temp_script.unlink(missing_ok=True)
        raise
    line = list2cmdline([
        str(image), "-NoLogo", "-NoProfile", "-NonInteractive",
        "-ExecutionPolicy", "Bypass", "-File", str(temp_script),
    ])
    return image, line, temp_script


def _taskkill_tree(pid: int, system: Path) -> None:
    if pid <= 0 or os.name != "nt":
        return
    with suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            [str(system / "System32/taskkill.exe"), "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )


def _environment(system: Path) -> ct.Array:
    values = {key: value for key, value in os.environ.items() if key.upper() in _ENVIRONMENT}
    values.update(SystemRoot=str(system), WINDIR=str(system), ComSpec=str(system / "System32/cmd.exe"),
                  PYTHONUTF8="1")
    return ct.create_unicode_buffer("\0".join(f"{key}={value}" for key, value in sorted(values.items())) + "\0\0")


class _Drain:
    def __init__(self, source):
        self.source = source
        self.data = bytearray()
        self.truncated = False
        self.failed = False
        self.stopping = Event()
        self.thread = Thread(target=self._read, name="shell-output")

    def _read(self) -> None:
        try:
            while not self.stopping.is_set() and (chunk := self.source.read(16384)):
                remaining = _OUTPUT_BYTES - len(self.data)
                self.data.extend(chunk[:remaining])
                self.truncated |= len(chunk) > remaining
        except OSError:
            self.failed = True

    def text(self) -> str:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        return decoder.decode(self.data, final=not self.truncated)

    def finish(self) -> bool:
        if self.thread.ident is None:
            return True
        self.thread.join(0.5)
        if not self.thread.is_alive():
            return True
        self.failed = True
        self.stopping.set()
        handle = _open_thread(1, False, self.thread.native_id)  # THREAD_TERMINATE
        if handle:
            try:
                until = time.monotonic() + 1.5
                while self.thread.is_alive() and time.monotonic() < until:
                    _cancel_read(handle)
                    self.thread.join(0.025)
            finally:
                _close(handle)
        return not self.thread.is_alive()


@dataclass
class _Running:
    task: str
    job: WorkerJob
    aborted: Event


class ShellPool:
    """One independent, non-breakaway Job, with one gate for resume and revocation."""

    def __init__(self, protected: tuple[Path, ...], *, memory_mib: int, process_limit: int,
                 default_timeout: int, max_timeout: int):
        self.protected = protected
        self.memory_mib = memory_mib
        self.process_limit = process_limit
        self.default_timeout = default_timeout
        self.max_timeout = max_timeout
        self._gate = Lock()
        self._current: _Running | None = None
        self._stopped = False

    def _abort(self, active: _Running) -> None:
        active.aborted.set()
        try:
            active.job.terminate()
        except OSError:
            active.job.stop()

    def stop(self) -> None:
        with self._gate:
            self._stopped = True
            if self._current:
                self._abort(self._current)

    def end_task(self, task: str) -> None:
        with self._gate:
            if self._current and self._current.task == task:
                self._abort(self._current)

    def contains(self, pid: int) -> bool:
        with self._gate:
            return bool(self._current and self._current.job.contains(pid))

    def run(self, task: str, engine: str, command: str, cwd: Path, timeout_s: int | None, live) -> dict:
        from .state_migration import migration_artifact_path
        if migration_artifact_path(cwd):
            raise ActionRejected("The Shell working directory is protected.", code="shell_cwd_denied")
        normalized = command.casefold().replace("/", "\\").replace('"', "").replace("'", "")
        direct_paths = {str(path).casefold() for path in self.protected}
        direct_paths.update(str(path.relative_to(cwd)).casefold() for path in self.protected
                            if path != cwd and path.is_relative_to(cwd))
        if (_DESTRUCTIVE.search(command) or re.search(r"-verb\s+runas\b", normalized)
                or re.search(r"\\\\\.\\|\\\\\?\\(?:physicaldrive|globalroot|volume\{)|\\device\\harddisk", normalized)
                or re.search(r"(?<![\w.])(?:\.state|desktop-authorization\.json|plugin-control\.json|console-pregrants\.(?:dpapi|lock)|scope-grants\.(?:dpapi|lock|jsonl)|dsh-bridge|credential-[\w-]+\.dpapi)(?![\w.])",
                             normalized)
                or re.search(r"(?:geminicomputerusemcp|geminicomputeruse-fullaccess)\.migration-backup-|opencomputeruse(?:-fullaccess)?\.migrating-", normalized)
                or any(path in normalized for path in direct_paths)):
            raise ActionRejected("The command explicitly targets a protected system or control-plane operation.",
                                 code="shell_policy_denied")
        timeout = self.default_timeout if timeout_s is None else timeout_s
        if not 1 <= timeout <= self.max_timeout:
            raise ActionRejected("The request exceeds the configured Shell timeout limit.", code="shell_input_invalid")
        if not operator_token_accepted():
            raise ActionRejected("Shell execution requires an unelevated Windows operator token.",
                                 code="shell_token_denied")
        system = Path(os.environ["SystemRoot"])
        image, line, temp_script = _prepare_command(engine, command, system)
        try:
            with self._gate:
                if self._stopped or not live():
                    raise ActionRejected("The Shell task is no longer active.", code="operation_cancelled")
                if self._current:
                    raise ActionRejected("A Shell command is already active.", code="operation_busy")
                active = _Running(task, WorkerJob(memory_mib=self.memory_mib, process_limit=self.process_limit), Event())
                self._current = active
            try:
                return self._execute(active, image, line, cwd, system, timeout, live)
            finally:
                with self._gate:
                    try:
                        active.job.stop()
                    finally:
                        self._current = None
        finally:
            if temp_script is not None:
                temp_script.unlink(missing_ok=True)

    def _execute(self, active: _Running, image: Path, line: str, cwd: Path, system: Path, timeout: int, live) -> dict:
        started = time.monotonic()
        deadline = started + timeout
        info = _ProcessInfo()
        with ExitStack() as cleanup:
            stdin = cleanup.enter_context(open(os.devnull, "rb", buffering=0))
            writers, drains = [], []
            for _ in range(2):
                reader, writer = os.pipe()
                drains.append(_Drain(cleanup.enter_context(os.fdopen(reader, "rb", buffering=0))))
                writers.append(cleanup.enter_context(os.fdopen(writer, "wb", buffering=0)))
            handles = (wt.HANDLE * 3)(*(msvcrt.get_osfhandle(stream.fileno()) for stream in (stdin, *writers)))
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            size = _SIZE()
            _initialize(None, 1, 0, ct.byref(size))
            attributes = ct.create_string_buffer(size.value)
            _check(_initialize(attributes, 1, 0, ct.byref(size)))
            cleanup.callback(_delete, attributes)
            _check(_update(attributes, 0, 0x00020002, handles, ct.sizeof(handles), None, None))
            startup = _StartupInfoEx()
            startup.startup.cb = ct.sizeof(startup)
            startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = handles
            startup.attributes = ct.addressof(attributes)
            environment = _environment(system)
            # Extended startup attributes, suspended primary thread, Unicode environment, no console window.
            _check(_create(str(image), ct.create_unicode_buffer(line), None, None, True, 0x08080404,
                           environment, str(cwd), ct.byref(startup), ct.byref(info)))
            cleanup.callback(_close, info.process)
            cleanup.callback(_close, info.thread)
            assigned = False
            code = wt.DWORD()
            status = "completed"
            try:
                for writer in writers:
                    writer.close()
                with self._gate:
                    if active.aborted.is_set() or not live():
                        raise ActionRejected("The Shell task was cancelled before execution.", code="operation_cancelled")
                    active.job.add_handle(info.process)
                    assigned = True
                for drain in drains:
                    drain.thread.start()
                with self._gate:
                    if active.aborted.is_set() or not live():
                        raise ActionRejected("The Shell task was cancelled before execution.", code="operation_cancelled")
                    if time.monotonic() >= deadline:
                        raise ActionRejected("The Shell timed out before execution.", code="shell_start_timeout")
                    if _resume(info.thread) == 0xFFFFFFFF:
                        raise ct.WinError(ct.get_last_error())
                while True:
                    if active.aborted.is_set() or not live():
                        raise ActionRejected("The Shell command was interrupted after dispatch.",
                                             code="action_outcome_unknown", outcome_unknown=True)
                    if time.monotonic() >= deadline:
                        status = "timed_out"
                        break
                    waiting = _wait(info.process, 25)
                    if waiting == 0:
                        if active.aborted.is_set() or not live():
                            raise ActionRejected("The Shell command was interrupted after dispatch.",
                                                 code="action_outcome_unknown", outcome_unknown=True)
                        _check(_exit_code(info.process, ct.byref(code)))
                        break
                    if waiting != 258:
                        raise ct.WinError(ct.get_last_error())
            finally:
                confirmed = False
                if not assigned:
                    if status == "timed_out":
                        _taskkill_tree(info.pid, system)
                    _terminate(info.process, 1)
                    confirmed = _wait(info.process, 2000) == 0
                else:
                    if status == "timed_out":
                        _taskkill_tree(info.pid, system)
                    try:
                        active.job.terminate()
                        confirmed = active.job.wait_for_exit(2)
                    except OSError:
                        pass
                    if not confirmed:
                        _taskkill_tree(info.pid, system)
                        active.job.stop()
                drained = [drain.finish() for drain in drains]
                if not all(drained):
                    raise ActionRejected("Shell output cleanup could not be confirmed.",
                                         code="action_outcome_unknown", outcome_unknown=True)
                if not confirmed:
                    raise ActionRejected("Shell tree exit could not be confirmed.",
                                         code="action_outcome_unknown", outcome_unknown=True)
            if active.aborted.is_set() or not live():
                raise ActionRejected("The Shell command was interrupted after dispatch.",
                                     code="action_outcome_unknown", outcome_unknown=True)
            if any(drain.failed for drain in drains):
                raise ActionRejected("Windows could not drain Shell output.",
                                     code="action_outcome_unknown", outcome_unknown=True)
            stdout, stderr = drains
            return {"status": status, "exit_code": code.value if status == "completed" else None,
                    "outcome": "completed" if status == "completed" else "unknown",
                    "elapsed_ms": round((time.monotonic() - started) * 1000),
                    "stdout": stdout.text(), "stderr": stderr.text(),
                    "stdout_truncated": stdout.truncated, "stderr_truncated": stderr.truncated}
