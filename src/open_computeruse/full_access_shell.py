"""Bounded unelevated Shell processes for a locally activated instance."""

import base64
import fnmatch
import ntpath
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


# Instance secrets/profiles metadata (Bug #14): expanded-path inspection.
_INSTANCE_ASSET_NAMES: tuple[str, ...] = (
    "agent-profiles", "antigravity-profiles", "agent-secrets",
    "agent-backups", "local-agent-verification.json",
)
_INSTANCE_ASSET_LITERAL_RE = re.compile(
    r"(?<![\w.])(?:agent-profiles|antigravity-profiles|agent-secrets|agent-backups|local-agent-verification\.json)(?![\w.])"
)
_ENV_DOLLAR_RE = re.compile(r"\$\{?env:([A-Za-z_][A-Za-z0-9_]*)\}?", re.IGNORECASE)
_ENV_CALL_RE = re.compile(
    r"\[\s*environment\s*\]\s*::\s*getenvironmentvariable\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
    re.IGNORECASE,
)
_ENV_PERCENT_RE = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")
_VAR_ASSIGN_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(?![=])[ \t]*([^\r\n;]+)")
_VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)(?![:\w])")


def _expand_shell_env(text: str) -> str:
    env_upper = {k.upper(): v for k, v in os.environ.items()}
    if "LOCALAPPDATA" not in env_upper and env_upper.get("USERPROFILE"):
        env_upper["LOCALAPPDATA"] = env_upper["USERPROFILE"] + r"\AppData\Local"

    def _lookup(name: str, default: str) -> str:
        val = env_upper.get(name.upper())
        return default if val is None else val

    text = _ENV_CALL_RE.sub(lambda m: _lookup(m.group(1), m.group(0)), text)
    text = _ENV_DOLLAR_RE.sub(lambda m: _lookup(m.group(1), ""), text)
    text = _ENV_PERCENT_RE.sub(lambda m: _lookup(m.group(1), m.group(0)), text)
    return text


def _subst_shell_vars(text: str, vars_map: dict[str, str]) -> str:
    if not vars_map:
        return text

    def _rep(m: re.Match[str]) -> str:
        name = (m.group(1) or m.group(2) or "").lower()
        return vars_map.get(name, m.group(0))

    return _VAR_REF_RE.sub(_rep, text)


def _strip_outer_parens(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        quote: str | None = None
        closes_last = True
        for i, ch in enumerate(expr):
            if quote == "'":
                if ch == "'":
                    quote = None
            elif quote == '"':
                if ch == '"':
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(expr) - 1:
                    closes_last = False
                    break
                if depth < 0:
                    return expr
        if not closes_last or depth != 0 or quote is not None:
            break
        expr = expr[1:-1].strip()
    return expr


def _split_concat_parts(expr: str) -> list[str] | None:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    depth = 0
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                if i + 1 < len(expr) and expr[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    quote = None
        elif quote == '"':
            buf.append(ch)
            if ch == '"':
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                if depth == 0:
                    return None
                depth -= 1
                buf.append(ch)
            elif ch == "+" and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        i += 1
    if quote is not None or depth != 0:
        return None
    parts.append("".join(buf).strip())
    return parts


def _eval_concat_expr(expr: str, vars_map: dict[str, str]) -> str | None:
    expr = _strip_outer_parens(expr)
    if not expr:
        return None
    parts = _split_concat_parts(expr)
    if not parts or any(not p for p in parts):
        return None
    values: list[str] = []
    for part in parts:
        if len(part) >= 2 and part[0] == "'" and part[-1] == "'":
            values.append(part[1:-1].replace("''", "'"))
        elif len(part) >= 2 and part[0] == '"' and part[-1] == '"':
            values.append(_subst_shell_vars(part[1:-1], vars_map))
        elif re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", part):
            known = vars_map.get(part[1:].lower())
            if known is None:
                return None
            values.append(known)
        elif (re.fullmatch(r"[^\s'\"();|&$]+", part)
              and (":" in part or "\\" in part or "*" in part or "?" in part)):
            values.append(part)
        else:
            return None
    return "".join(values)


# --- Round-2 hardening: additional string-assembly / encoding obfuscation coverage ---
# All helpers below are detection-only: they can add a positive match but never remove one.
_PS_ENCODED_ARG_RE = re.compile(
    r"-(?:enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|"
    r"encodedcomma|encodedcomman|encodedcommand)\s+([A-Za-z0-9+/]{16,}={0,2})",
    re.IGNORECASE,
)
_PS_CONCAT_RE = re.compile(r"\[\s*string\s*\]\s*::\s*concat\s*\(([^()]*)\)", re.IGNORECASE)
_PS_JOIN_CALL_RE = re.compile(r"\[\s*string\s*\]\s*::\s*join\s*\(([^()]*)\)", re.IGNORECASE)
_PS_JOIN_OP_RE = re.compile(
    r"(?:\(([^()]*)\)|((?:'[^'\r\n]*'|\"[^\"\r\n]*\")(?:\s*,\s*(?:'[^'\r\n]*'|\"[^\"\r\n]*\"))+))"
    r"\s*-join\s*('([^'\r\n]*)'|\"([^\"\r\n]*)\")",
    re.IGNORECASE,
)
_PS_JOIN_UNARY_RE = re.compile(r"-join\s*\(([^()]*)\)", re.IGNORECASE)
_PS_FORMAT_RE = re.compile(
    r"('([^'\r\n]*\{\d+\}[^'\r\n]*)'|\"([^\"\r\n]*\{\d+\}[^\"\r\n]*)\")\s*-f\s*"
    r"((?:'[^'\r\n]*'|\"[^\"\r\n]*\"|[^'\"\s();|&,]+)(?:\s*,\s*(?:'[^'\r\n]*'|\"[^\"\r\n]*\"|[^'\"\s();|&,]+))*)",
    re.IGNORECASE,
)
_SHORT_NAME_RE = re.compile(r"\A([a-z0-9._-]+)~\d+\Z")


def _decode_nested_encoded_commands(text: str) -> str:
    """Decode nested powershell -EncodedCommand blobs so their payload is also inspected."""
    extra: list[str] = []
    pending = [text]
    seen = 0
    for _ in range(4):
        nxt: list[str] = []
        for chunk in pending:
            for m in _PS_ENCODED_ARG_RE.finditer(chunk):
                blob = m.group(1)
                try:
                    raw = base64.b64decode(blob + "=" * (-len(blob) % 4))
                    decoded = raw.decode("utf-16-le")
                except Exception:
                    continue
                if not decoded:
                    continue
                printable = sum(ch.isprintable() or ch.isspace() for ch in decoded)
                if printable < max(1, int(len(decoded) * 0.8)):
                    continue
                extra.append(decoded)
                nxt.append(decoded)
                seen += 1
                if seen > 32:
                    return "\n".join(extra)
        if not nxt:
            break
        pending = nxt
    return "\n".join(extra)


def _split_comma_parts(expr: str) -> list[str] | None:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    depth = 0
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                if i + 1 < len(expr) and expr[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    quote = None
        elif quote == '"':
            buf.append(ch)
            if ch == '"':
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                buf.append(ch)
            elif ch in "([":
                depth += 1
                buf.append(ch)
            elif ch in ")]":
                if depth == 0:
                    return None
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        i += 1
    if quote is not None or depth != 0:
        return None
    parts.append("".join(buf).strip())
    return parts


def _assembly_operand(part: str, vars_map: dict[str, str]) -> str | None:
    part = part.strip()
    if len(part) >= 2 and part[0] == "'" and part[-1] == "'":
        return part[1:-1].replace("''", "'")
    if len(part) >= 2 and part[0] == '"' and part[-1] == '"':
        return _subst_shell_vars(part[1:-1], vars_map)
    if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", part):
        return vars_map.get(part[1:].lower())
    if (re.fullmatch(r"[^\s'\"();|&$]+", part)
            and (":" in part or "\\" in part or "*" in part or "?" in part)):
        return part
    return None


def _collapse_string_assembly(text: str, vars_map: dict[str, str]) -> str:
    def _quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def concat_rep(m: re.Match[str]) -> str:
        parts = _split_comma_parts(m.group(1))
        if not parts:
            return m.group(0)
        vals = [_assembly_operand(p, vars_map) for p in parts]
        if any(v is None for v in vals):
            return m.group(0)
        return _quote("".join(vals))

    def join_call_rep(m: re.Match[str]) -> str:
        parts = _split_comma_parts(m.group(1))
        if not parts or len(parts) < 2:
            return m.group(0)
        sep = _assembly_operand(parts[0], vars_map)
        vals = [_assembly_operand(p, vars_map) for p in parts[1:]]
        if sep is None or any(v is None for v in vals):
            return m.group(0)
        return _quote(sep.join(vals))

    def join_op_rep(m: re.Match[str]) -> str:
        arr = m.group(1) if m.group(1) is not None else m.group(2)
        sep = m.group(4) if m.group(4) is not None else (m.group(5) or "")
        parts = _split_comma_parts(arr)
        if not parts:
            return m.group(0)
        vals = [_assembly_operand(p, vars_map) for p in parts]
        if any(v is None for v in vals):
            return m.group(0)
        return _quote(sep.join(vals))

    def fmt_rep(m: re.Match[str]) -> str:
        fmt = m.group(2) if m.group(2) is not None else m.group(3)
        parts = _split_comma_parts(m.group(4))
        if not parts:
            return m.group(0)
        vals = [_assembly_operand(p, vars_map) for p in parts]
        if any(v is None for v in vals):
            return m.group(0)
        out = fmt
        for i, v in enumerate(vals):
            out = out.replace("{" + str(i) + "}", v)
        return _quote(out)

    text = _PS_CONCAT_RE.sub(concat_rep, text)
    text = _PS_JOIN_CALL_RE.sub(join_call_rep, text)
    text = _PS_JOIN_OP_RE.sub(join_op_rep, text)

    def join_unary_rep(m: re.Match[str]) -> str:
        parts = _split_comma_parts(m.group(1))
        if not parts:
            return m.group(0)
        vals = [_assembly_operand(p, vars_map) for p in parts]
        if any(v is None for v in vals):
            return m.group(0)
        return _quote("".join(vals))

    text = _PS_JOIN_UNARY_RE.sub(join_unary_rep, text)
    text = _PS_FORMAT_RE.sub(fmt_rep, text)
    return text


def _shell_targets_protected_instance_asset(command: str, cwd: Path, protected: tuple[Path, ...]) -> bool:
    """Normalize env vars, string concatenation, relative paths, case and wildcards."""
    text = command.replace("`", "")
    nested = _decode_nested_encoded_commands(text)
    if nested:
        text = text + "\n" + nested
    vars_map: dict[str, str] = {}
    quoted_concat = re.compile(r"(['\"])([^'\"\r\n]*)\1\s*\+\s*(['\"])([^'\"\r\n]*)\3")
    for _ in range(4):
        text = _expand_shell_env(text)
        for m in _VAR_ASSIGN_RE.finditer(text):
            rhs = _eval_concat_expr(m.group(2), vars_map)
            if rhs is not None:
                vars_map[m.group(1).lower()] = rhs
        next_text = _subst_shell_vars(text, vars_map)
        for _c in range(6):
            collapsed = quoted_concat.sub(lambda m: m.group(2) + m.group(4), next_text)
            if collapsed == next_text:
                break
            next_text = collapsed
        next_text = _collapse_string_assembly(next_text, vars_map)
        next_text = _expand_shell_env(next_text)
        if next_text == text:
            break
        text = next_text

    compact = text.replace('"', '').replace("'", "").replace("/", "\\").casefold()
    compact = re.sub(r"[ \t]*\\[ \t]*", lambda _m: "\\", compact)
    if _INSTANCE_ASSET_LITERAL_RE.search(compact):
        return True

    state_roots: list[str] = []
    for raw_root in (os.environ.get("LOCALAPPDATA"),):
        if raw_root:
            state_roots.append(ntpath.normpath((raw_root + r"\OpenComputerUse").casefold().replace("/", "\\")))
    env_state = os.environ.get("GEMINI_MCP_STATE_DIR")
    if env_state:
        state_roots.append(ntpath.normpath(env_state.casefold().replace("/", "\\")))
    for p in protected or ():
        s = ntpath.normpath(str(p).casefold().replace("/", "\\"))
        if ntpath.basename(s) in _INSTANCE_ASSET_NAMES:
            parent_dir = ntpath.dirname(s)
            if parent_dir and len(parent_dir) > 3:
                state_roots.append(parent_dir)

    cwd_norm = ntpath.normpath(str(cwd).casefold().replace("/", "\\"))
    tokens = [t for t in re.split(r"[\s;|&=(),<>]+", compact) if 0 < len(t) <= 512][:4000]
    for tok in tokens:
        if not any(c in tok for c in ("\\", "*", "?", "[")) and tok not in _INSTANCE_ASSET_NAMES:
            continue
        if "{" in tok or "}" in tok:
            continue
        norm_tok = ntpath.normpath(tok)
        cands = [norm_tok]
        if not ntpath.isabs(norm_tok) and not norm_tok.startswith("\\"):
            cands.append(ntpath.normpath(ntpath.join(cwd_norm, norm_tok)))
        for cand in cands:
            segs = [s for s in cand.split("\\") if s]
            for idx, seg in enumerate(segs):
                if len(seg) > 260:
                    continue
                if seg in _INSTANCE_ASSET_NAMES:
                    return True
                sm = _SHORT_NAME_RE.match(seg)
                if sm:
                    pre = sm.group(1)
                    if len(pre) >= 4 and (
                        any(n.startswith(pre) for n in _INSTANCE_ASSET_NAMES)
                        or "opencomputeruse".startswith(pre)
                        or ".state".startswith(pre)
                    ):
                        return True
                if not any(ch in seg for ch in ("*", "?", "[")):
                    continue
                try:
                    pattern = re.compile(fnmatch.translate(seg))
                except re.error:
                    continue
                above = segs[:idx]
                seg_in_ocu = (
                    any(s in ("opencomputeruse", ".state") or s in _INSTANCE_ASSET_NAMES for s in above)
                    or any(bool(r) and (cand.startswith(r + "\\") or cand == r) for r in state_roots)
                )
                for name in _INSTANCE_ASSET_NAMES:
                    if pattern.fullmatch(name):
                        pieces = re.split(r"[\*\?]+|\[[^\]]*\]", seg)
                        pre = pieces[0] if pieces else ""
                        suf = pieces[-1] if len(pieces) > 1 and pieces[-1] else ""
                        if seg_in_ocu or len(pre) >= 7 or len(suf) >= 12:
                            return True
    return False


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
                or re.search(r"(?<![\w.])(?:\.state|desktop-authorization\.json|plugin-control\.json|console-pregrants\.(?:dpapi|lock)|scope-grants\.(?:dpapi|lock|jsonl)|dsh-bridge|credential-[\w-]+\.dpapi|agent-profiles|antigravity-profiles|agent-secrets|agent-backups|local-agent-verification\.json)(?![\w.])",
                             normalized)
                or re.search(r"(?:geminicomputerusemcp|geminicomputeruse-fullaccess)\.migration-backup-|opencomputeruse(?:-fullaccess)?\.migrating-", normalized)
                or any(path in normalized for path in direct_paths)):
            raise ActionRejected("The command explicitly targets a protected system or control-plane operation.",
                                 code="shell_policy_denied")
        if _shell_targets_protected_instance_asset(command, cwd, self.protected):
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
