"""Local Sidekick privacy checks, before capture and before any image leaves the hub."""
import json
import re

from .interop import scan_secret_morphology
from .oauth import default_user_data_dir

_CREDENTIAL = re.compile(
    r"credentialui|consent\.exe|logonui|keepass|1password|bitwarden|lastpass|authenticator|"
    r"password|passcode|passphrase|private.key|api.?key|access.?token|secret.?key|one.time.code|"
    r"密码|密碼|口令|凭据|憑證|密钥|金鑰|验证码|驗證碼|动态码|恢复码|助记词|安全密钥|登录验证", re.I)


def sensitive(value):
    if isinstance(value, dict):
        if value.get("password") or value.get("is_pwd"):
            return True
        return any(sensitive(v) for v in value.values())
    if isinstance(value, (tuple, list)):
        return any(sensitive(v) for v in value)
    return isinstance(value, str) and bool(_CREDENTIAL.search(value) or scan_secret_morphology(value))


def consent_current(revision, route):
    if not all(isinstance(v, str) and re.fullmatch("[a-f0-9]{32}", v) for v in (revision, route)):
        return False
    try:
        data = json.loads((default_user_data_dir() / "sidekick-settings.json").read_text("utf-8-sig"))
        return (isinstance(data, dict) and data.get("Enabled") is True and data.get("ImageAllowed") is True
                and data.get("ImageRevision") == revision and data.get("ImageRoute") == route)
    except (OSError, ValueError):
        return False


def safe_window(step):
    from .desktop import ActionRejected
    from .windows import WindowsObservationError
    observer, window = step.desktop.observer, step.window
    if sensitive([window.get("title"), window.get("process")]):
        raise ActionRejected("Protected window.", code="sensitive_window")
    try:
        observer._verify_wgc_protection(window, foreground=True)
        tree = observer.inspect_ui(window["hwnd"], max_nodes=600, max_depth=24,
                                   include_offscreen=False, cancelled=step.check)
        if sensitive(tree):
            raise ActionRejected("Protected controls.", code="sensitive_window")
        return bool(tree.get("elements") and not tree.get("truncated"))
    except WindowsObservationError as error:
        if error.code == "sensitive_window":
            raise ActionRejected("Protected window.", code="sensitive_window") from error
        return False


def approved_frame(step, image, meta):
    from .desktop import ActionRejected
    from .windows import WindowsObservationError
    step.check()
    if not consent_current(step.image_revision, step.planner_id) or not safe_window(step):
        return False
    try:
        result = step.desktop.observer.ocr_image(image, meta, cancelled=step.check)
        text = " ".join(w["text"] for w in result["words"])
        if sensitive(text):
            raise ActionRejected("Sensitive text in observation.", code="sensitive_window")
        return bool(text.strip() and not result.get("truncated") and
                    result.get("detected_lines", 0) <= result.get("recognized_lines", 0))
    except (WindowsObservationError, KeyError, TypeError, OSError):
        return False
