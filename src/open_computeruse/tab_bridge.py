"""Private Chrome fixture bridge. Keeps Chrome IPC outside the MCP tool catalog."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import struct
import threading
import time
from urllib.parse import urlsplit

from .browser import BrowserError, _hostname
from .endpoint import ENDPOINT
from .policy_loader import redact_text
from .tab_leases import TabError, TabLeases, physical_point


MAX_FRAME = 64 * 1024
INSTANCE_FILE = "instance.json"
_FIELDS = {
    "hello": {"secret"},
    "claim": {"pairing", "tab", "origin", "document"},
    "resume": {"lease", "tab", "origin", "document"},
    "poll": set(),
    "reply": {"request", "result"},
    "revoke": set(),
    "bind_reply": {"request", "code"},
    "wake_reply": {"request", "result"},
    "document_lost": {"tab", "origin"},
    "document_ready": {"tab", "origin", "document"},
}
_BIND_ERRORS = frozenset({"browser_site_permission_required", "tab_pairing_denied", "foreground_changed", "browser_disconnected",
                          "viewport_unverified"})
TAB_BRIDGE_LOST = "tab_bridge_lost"


def _restrict_to_current_user(path):
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;;FA;;;{win32security.ConvertSidToStringSid(user)})", 1,
    )
    win32security.SetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, descriptor.GetSecurityDescriptorDacl(), None,
    )


def write_instance_file(directory, payload):
    """Write the Native Host descriptor with a current-user-only DACL."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / INSTANCE_FILE
    temporary = directory / f"instance-{secrets.token_hex(8)}.tmp"
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        _restrict_to_current_user(temporary)
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                return path
            except OSError:
                # The Host may still be reading the previous descriptor.
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def encode(value):
    body = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if not 0 < len(body) <= MAX_FRAME:
        raise TabError("tab_protocol_error")
    return struct.pack("<I", len(body)) + body


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _invalid_constant(_):
    raise ValueError("non-finite JSON number")


def decode(body):
    try:
        if not 0 < len(body) <= MAX_FRAME:
            raise ValueError
        message = json.loads(body.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_constant)
        if (not isinstance(message, dict) or type(message.get("v")) is not int or message["v"] != 1
                or not isinstance(message.get("type"), str)
                or message["type"] not in _FIELDS
                or set(message) != _FIELDS[message["type"]] | {"v", "type"}):
            raise ValueError
        for key, value in message.items():
            if key in {"secret", "pairing", "lease", "document", "origin", "request", "code"}:
                if not isinstance(value, str) or not 0 < len(value) <= 256:
                    raise ValueError
            elif key == "tab" and (type(value) is not int or not 0 <= value < 2**31):
                raise ValueError
            elif key == "result" and not isinstance(value, dict):
                raise ValueError
        return message
    except (ValueError, RecursionError):
        raise TabError("tab_protocol_error") from None


def tab_prompts():
    from .updater import resolve_active_locale

    locale = resolve_active_locale()
    prompts = {
        "en-US": ("Read browser tab", "Read buttons on the approved tab", "Confirm browser click",
                  "This may submit a form, send a message or change data."),
        "zh-CN": ("读取浏览器标签页", "读取已授权标签页的按钮", "确认浏览器点击",
                  "可能提交表单、发送消息或修改数据。"),
        "zh-TW": ("讀取瀏覽器分頁", "讀取已授權分頁的按鈕", "確認瀏覽器點擊",
                  "可能提交表單、傳送訊息或修改資料。"),
        "ja-JP": ("タブを読み取る", "許可されたタブのボタンを読み取る", "クリックの確認",
                  "フォームやメッセージを送信したり、データを変更したりする可能性があります。"),
        "ko-KR": ("브라우저 탭 읽기", "허용된 탭의 버튼 읽기", "클릭 확인",
                  "양식이나 메시지를 보내거나 데이터를 변경할 수 있습니다."),
        "de-DE": ("Tab lesen", "Schaltflächen des erlaubten Tabs lesen", "Klick bestätigen",
                  "Kann Formulare oder Nachrichten senden oder Daten ändern."),
        "fr-FR": ("Lire l’onglet", "Lire les boutons de l’onglet autorisé", "Confirmer le clic",
                  "Peut envoyer un formulaire ou un message, ou modifier des données."),
        "it-IT": ("Leggi scheda", "Leggi i pulsanti della scheda autorizzata", "Conferma il clic",
                  "Può inviare un modulo o un messaggio o modificare dati."),
        "ru-RU": ("Чтение вкладки", "Прочитать кнопки разрешённой вкладки", "Подтвердить нажатие",
                  "Возможна отправка формы, сообщения или изменение данных."),
    }
    return prompts.get(locale, prompts["en-US"])


class PrivateTabBridge:
    """One browser connection and one outstanding, correlated DOM read."""

    def __init__(self, origin, title, *, browser="chrome"):
        parsed = urlsplit(origin)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port
                or parsed.port == ENDPOINT.bind_port or origin != f"http://{ENDPOINT.bind_host}:{parsed.port}"
                or not re.fullmatch(r"Gemini Tab Fixture [a-f0-9]{24}", title)):
            raise ValueError("Phase 2A requires a dedicated loopback fixture and unique title.")
        self.origin, self.title = origin, title
        if browser not in {"chrome", "edge"}:
            raise ValueError("The private fixture requires Chrome or Edge.")
        self.fixture_browser = browser
        self.origins = frozenset((origin,))
        self._initialize()

    def accepts_browser(self, browser):
        return browser is not None and browser.family == self.fixture_browser

    def _initialize(self):
        self.name = r"\\.\pipe\GeminiTab-" + secrets.token_hex(16)
        self.epoch = self.name.rsplit("-", 1)[-1]
        self.readiness_close_generation = 0
        self.secret = secrets.token_urlsafe(32)
        self.leases = TabLeases()
        self.changed = threading.Condition(self.leases.lock)
        self.bind_request = None
        self.bind_error = None
        self.wake_request = None
        self.pending = None
        self.snapshot_id = None
        self.snapshot_lease = None
        self.refs = frozenset()
        self.snapshot_time = 0
        self.snapshot_title = None
        self.waiting_token = None

    def require_enabled(self, origin=None, *, high_risk=False):
        """Private loopback fixtures are not subject to the GUI companion switch."""

    def commit_guard(self):
        from contextlib import nullcontext
        return nullcontext()

    def message(self, connection, message, *, browser=None):
        self.require_enabled(message.get("origin"))
        kind = message["type"]
        with self.changed:
            if kind in {"claim", "resume"}:
                args = (connection, message["tab"], message["origin"], message["document"])
                if kind == "claim":
                    lease = self.leases.claim(message["pairing"], *args, browser=browser)
                else:
                    lease = self.leases.resume(message["lease"], *args, browser=browser)
                self.bind_request = None
                self.bind_error = None
                self.changed.notify_all()
                return {"lease": lease.token}
            if kind == "revoke":
                self.leases.revoke(connection=connection)
                self.bind_request = None
                self.bind_error = None
                self.changed.notify_all()
                return {}
            if kind == "bind_reply":
                request = self.bind_request
                code = message["code"]
                if request is None or request["id"] != message["request"]:
                    raise TabError("tab_protocol_error")
                if code not in _BIND_ERRORS:
                    raise TabError("tab_protocol_error")
                self.bind_error = code
                self.changed.notify_all()
                return {}
            if kind == "wake_reply":
                wreq = self.wake_request
                if wreq is not None and wreq["id"] == message["request"]:
                    wreq["result"] = message["result"]
                    self.changed.notify_all()
                return {}
            if kind in {"document_lost", "document_ready"}:
                updated = self.leases.document_changed(
                    connection, message["tab"], message["origin"], message.get("document"),
                )
                self.changed.notify_all()
                return {"generation": updated.generation}
            lease = None
            if self.leases.lease is not None and self.leases.lease.connection == connection:
                lease = self.leases.current(connection)
            request = self.pending
            if kind == "poll":
                if lease is None:
                    pending = self.bind_request
                    if pending and not pending["sent"]:
                        pending["sent"] = True
                        return {"request": pending["id"], "op": "bind",
                                "pairing": pending["pairing"], "origin": pending["origin"]}
                    wpending = self.wake_request
                    if wpending and not wpending["sent"]:
                        wpending["sent"] = True
                        return {"request": wpending["id"], "op": "wake_tab",
                                "origin": wpending["origin"], "platform": wpending["platform"],
                                "prompt": wpending["prompt"]}
                    return {"revoked": True}
                if request and request["lease"] == lease and not request["sent"]:
                    request["sent"] = True
                    return {"request": request["id"], "op": request["op"], **request["args"]}
                return {}
            if lease is None:
                raise TabError("tab_protocol_error")
            if (kind == "reply" and request and request["lease"] == lease and request["sent"]
                    and request["id"] == message["request"] and "result" not in request):
                request["result"] = message["result"]
                self.changed.notify_all()
                return {}
            raise TabError("tab_protocol_error")

    def request_bind(self, task, transport, window_lease, origin, expires, mcp_session=None, *,
                     browser=None, timeout=6.0):
        """Offer a lease and wait for the connected companion to claim it silently."""
        with self.changed:
            self.require_enabled(origin)
            pairing = self.leases.offer(task, transport, window_lease, origin, expires, mcp_session,
                                        browser=browser)
            token = self.leases.lease.token
            request = {"id": secrets.token_hex(12), "pairing": pairing, "origin": origin, "sent": False}
            self.bind_request = request
            self.bind_error = None
            self.changed.notify_all()
            end = time.monotonic() + timeout
            try:
                while True:
                    self.require_enabled(origin)
                    if not self.leases.lease:
                        raise TabError("tab_lease_revoked")
                    if self.leases.stopped:
                        raise TabError("emergency_stop")
                    if self.bind_error:
                        raise TabError(self.bind_error)
                    lease = self.leases.lease
                    if lease and lease.token == token and lease.connection is not None:
                        return token
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        raise TabError("tab_bind_timeout")
                    self.changed.wait(min(remaining, .05))
            finally:
                if self.bind_request is request:
                    self.bind_request = None
                lease = self.leases.lease
                if lease and lease.token == token and lease.connection is None:
                    self.leases.revoke(transport=transport, task=task)
                self.changed.notify_all()

    def request_web_wake(self, origin, platform, prompt, timeout=2.5):
        """Send a non-focus-stealing background wake_tab command to the connected extension."""
        with self.changed:
            if self.leases.stopped:
                return {"ok": False, "reason": "emergency_stop"}
            if self.wake_request is not None:
                return {"ok": False, "reason": "wake_busy"}
            if self.leases.lease is not None or self.bind_request is not None:
                return {"ok": False, "reason": "extension_busy"}
            req = {
                "id": secrets.token_hex(12),
                "origin": str(origin or ""),
                "platform": str(platform or ""),
                "prompt": str(prompt or "同步群聊"),
                "sent": False,
            }
            self.wake_request = req
            self.changed.notify_all()
            end = time.monotonic() + max(0.2, float(timeout or 2.5))
            try:
                while True:
                    if "result" in req and isinstance(req["result"], dict):
                        return dict(req["result"])
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        return {"ok": False, "reason": "extension_wake_timeout"}
                    self.changed.wait(min(remaining, 0.05))
            finally:
                if self.wake_request is req:
                    self.wake_request = None
                self.changed.notify_all()

    def extension_closed(self):
        """Fail a pending silent bind instead of waiting for its timeout."""
        with self.changed:
            # Synthetic readiness waiters must retire even if no bind is pending.
            # This local counter is not a wire epoch or permission grant.
            self.readiness_close_generation += 1
            lease = self.leases.lease
            if (self.bind_request is not None and self.bind_error is None
                    and (lease is None or lease.connection is None)):
                self.bind_error = TAB_BRIDGE_LOST
            self.changed.notify_all()

    def rpc(self, lease, op, **args):
        with self.changed:
            self.require_enabled(lease.origin)
            if self.pending:
                raise TabError("tab_lease_busy")
            request = {"lease": lease, "op": op, "args": args, "id": secrets.token_hex(12), "sent": False}
            self.pending = request
            # Publish readiness to in-process condition waiters. Existing
            # wire polling still uses message("poll") with all original checks.
            self.changed.notify_all()
            end = time.monotonic() + 2
            try:
                while True:
                    self.require_enabled(lease.origin)
                    if self.leases.current() != lease:
                        raise TabError("stale_observation")
                    if lease.document is None:
                        raise TabError("stale_observation")
                    if "result" in request:
                        result = request["result"]
                        title = result.get("title")
                        if (result.get("document") != lease.document or not isinstance(title, str)
                                or not 0 < len(title) <= 200 or (self.title is not None and title != self.title)):
                            raise TabError("viewport_unverified")
                        return result
                    remaining = end - time.monotonic()
                    if remaining <= 0:
                        raise TabError("tab_bridge_timeout")
                    self.changed.wait(min(remaining, .05))
            finally:
                self.pending = None
                self.changed.notify_all()

    def snapshot(self, lease):
        result = self.rpc(lease, "snapshot")
        rows = result.get("elements")
        if not isinstance(rows, list) or len(rows) > 64:
            raise TabError("tab_protocol_error")
        elements = []
        for index, row in enumerate(rows, 1):
            ref = f"e{index}"
            if (not isinstance(row, dict) or row.get("element_ref") != ref
                    or row.get("role") != "button" or not isinstance(row.get("name"), str)):
                raise TabError("tab_protocol_error")
            elements.append({"element_ref": ref, "role": "button", "name": redact_text(row["name"][:160])})
        with self.changed:
            if self.leases.current() != lease:
                raise TabError("tab_lease_revoked")
            self.snapshot_id = secrets.token_urlsafe(16)
            self.snapshot_lease = lease
            self.snapshot_time = time.monotonic()
            self.refs = frozenset(row["element_ref"] for row in elements)
            self.labels = {row["element_ref"]: row["name"] for row in elements}
            self.snapshot_title = result["title"]
            return {"snapshot_id": self.snapshot_id, "elements": elements}

    def target(self, lease, snapshot_id, ref, rect):
        self.check_snapshot(lease, snapshot_id, ref)
        result = self.rpc(lease, "target", ref=ref)
        if result.get("active") is not True or result["title"] != self.snapshot_title:
            raise TabError("viewport_unverified")
        point = physical_point(rect, result.get("viewport"), result.get("point"))
        return point, result

    def check_snapshot(self, lease, snapshot_id, ref):
        self.require_enabled(lease.origin)
        if (self.snapshot_id != snapshot_id or self.snapshot_lease != lease
                or time.monotonic() - self.snapshot_time >= 20 or ref not in self.refs):
            raise TabError("stale_observation")

    @contextmanager
    def listen(self):
        from .tab_pipe import PipeServer

        with PipeServer(self):
            yield


def validate_origins(origins):
    if not isinstance(origins, (list, tuple)) or not origins or len(origins) > 32:
        raise ValueError("real_tab_allowed_origins requires 1–32 exact HTTPS origins.")
    for origin in origins:
        try:
            if not isinstance(origin, str) or origin != f"https://{_hostname(urlsplit(origin).hostname or '')}":
                raise ValueError
        except (ValueError, BrowserError):
            raise ValueError("real_tab_allowed_origins requires exact HTTPS DNS origins.") from None
    return frozenset(origins)


class RealTabBridge(PrivateTabBridge):
    """Opt-in browser bridge for exact HTTPS origins."""

    def __init__(self, origins, directory, *, control_path=None, full=False):
        self.origins = validate_origins(origins)
        self.directory = directory
        self.title = None
        self.control_path = control_path
        self.full = full
        self.policy_revision = None
        self._initialize()
        if control_path is not None:
            self.leases.access_check = self.require_enabled
            self.refresh_policy()

    def refresh_policy(self):
        from .plugin_control import read_policy
        with self.changed:
            policy = read_policy(self.control_path)
            allowed = policy.allowed(self.full) & self.origins
            if policy.revision != self.policy_revision or not allowed:
                self.policy_revision = policy.revision
                self.leases.revoke()
                self.bind_request = None
                self.bind_error = "tab_lease_revoked"
                self.snapshot_id = self.snapshot_lease = self.snapshot_title = self.waiting_token = None
                self.refs = frozenset()
                self.labels = {}
                self.changed.notify_all()
                try:
                    self.connection_status(False)
                except OSError:
                    pass
            return policy, allowed

    def require_enabled(self, origin=None, *, high_risk=False):
        if self.control_path is None:
            return  # explicit unit-test bridge / isolated fixture
        policy, allowed = self.refresh_policy()
        if not allowed or (origin is not None and origin not in allowed):
            raise TabError("tab_lease_revoked")
        if high_risk and policy.confirmation_method != "local":
            raise TabError("approval_unavailable")

    def commit_guard(self):
        if self.control_path is None:
            return super().commit_guard()
        from .plugin_control import policy_mutex
        return policy_mutex(self.control_path)

    def _watch_policy(self, stop):
        # Revoke idle/disconnected leases independently of any new tool call.
        while not stop.wait(.05):
            self.refresh_policy()

    def connection_status(self, family):
        if family:
            self.require_enabled()
            (self.directory / ("connected-" + family)).touch()
        else:
            for name in ("chrome", "edge"):
                (self.directory / ("connected-" + name)).unlink(missing_ok=True)

    def accepts_browser(self, browser):
        return browser is not None and browser.family in {"chrome", "edge"}

    @contextmanager
    def listen(self):
        directory = self.directory.absolute()
        if directory.resolve() != directory:
            raise ValueError("The Native Host instance directory cannot be redirected.")
        directory.mkdir(exist_ok=True)
        descriptor = directory / INSTANCE_FILE
        if descriptor.exists():
            try:
                previous = json.loads(descriptor.read_text(encoding="utf-8"))
                owner = int(previous.get("pid", 0))
            except (OSError, ValueError):
                owner = 0
            if owner and owner != os.getpid():
                try:
                    # On Windows signal zero can terminate the previous service.
                    if os.name == "nt":
                        import win32api
                        import pywintypes
                        try:
                            process = win32api.OpenProcess(0x1000, False, owner)
                        except pywintypes.error as error:
                            if error.winerror != 87:
                                raise
                            owner = 0
                        else:
                            process.Close()
                    else:
                        os.kill(owner, 0)
                except ProcessLookupError:
                    owner = 0
            if owner:
                raise RuntimeError("Another V2 bridge instance owns the Native Host descriptor.")
        with super().listen():
            self.connection_status(False)
            write_instance_file(directory, {"pipe": self.name, "secret": self.secret,
                                            "pid": os.getpid(), "epoch": self.epoch})
            stop = threading.Event()
            watcher = None
            if self.control_path is not None:
                watcher = threading.Thread(target=self._watch_policy, args=(stop,), name="tab-policy", daemon=True)
                watcher.start()
            try:
                yield
            finally:
                stop.set()
                if watcher is not None:
                    watcher.join(2)
                descriptor.unlink(missing_ok=True)
                self.connection_status(False)
