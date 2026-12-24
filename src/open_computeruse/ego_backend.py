"""Opt-in EgoLite broker. Only the explicit synthetic QA probe is implemented."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import uuid
from urllib.parse import quote

from .browser import BrowserError

SETTINGS_FILE = "ego-backend.json"
PROBE_URL = "ocu://ego-probe"
MANUAL_PREFIX = "ocu://ego-manual-read/"
FIXTURE_TEXT = "OCU EGO READ ONLY FIXTURE"
FIXTURE_URL = "data:text/html;charset=utf-8," + quote(
    "<!doctype html><meta http-equiv=Content-Security-Policy content=\"default-src 'none'\">"
    "<title>OCU Ego fixture</title><h1>" + FIXTURE_TEXT + "</h1>"
)
FRAME = "OCU_EGO_RESULT:"
CLOSE_FRAME = "OCU_EGO_CLOSED:"


def enabled_generation(folder: Path) -> str | None:
    try:
        from .state_migration import NEW_FULL_ACCESS_DIR_NAME, LEGACY_FULL_ACCESS_DIR_NAME, _redirected
        if any(_redirected(component) for component in (*folder.absolute().parents, folder.absolute())):
            return None
        if folder.parent.name in (NEW_FULL_ACCESS_DIR_NAME, LEGACY_FULL_ACCESS_DIR_NAME) and len(folder.name) == 32:
            instance = uuid.UUID(folder.name)
            if instance.int == 0 or folder.name != instance.hex:
                return None
            folder = folder.parent
        p = folder / SETTINGS_FILE
        if _redirected(p) or p.stat().st_size > 4096:
            return None
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        if type(obj.get("schema")) is not int or obj["schema"] != 1:
            return None
        if obj.get("enabled") is not True or obj.get("risk_acknowledged") is not True:
            return None
        generation = uuid.UUID(obj["generation"])
        return str(generation) if generation.int else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def signed_vendor_cli() -> Path:
    if os.name != "nt":
        raise BrowserError("EgoLite is unavailable on this platform.", code="ego_unavailable")
    base = Path(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\Program Files"))) / "Citro Labs" / "ego lite" / "Application"
    candidates = []
    try:
        for directory in base.iterdir():
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", directory.name):
                exe = directory / "ego-browser.exe"
                if exe.is_file() and exe.resolve() == exe.absolute():
                    candidates.append((tuple(map(int, directory.name.split("."))), exe))
    except OSError:
        pass
    if not candidates:
        raise BrowserError("Install EgoLite from its official vendor first.", code="ego_unavailable")
    version, exe = max(candidates)
    if version != (0, 6, 5, 39):
        raise BrowserError("The installed EgoLite runtime version is not verified for the fixed probe.", code="ego_unavailable")
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    modules = ps.parent / "Modules"
    security_module = modules / "Microsoft.PowerShell.Security" / "Microsoft.PowerShell.Security.psd1"
    # PowerShell 7's inherited module path can prevent this Windows PowerShell
    # child from locating its own security cmdlet. Load only the system module
    # from the exact sibling path and fail closed on every error.
    env = dict(os.environ, OCU_SIGNED_EGO_PATH=str(exe), OCU_SECURITY_MODULE_PATH=str(security_module),
               PSModulePath=str(modules))
    try:
        result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command",
            "$ErrorActionPreference='Stop'; Import-Module $env:OCU_SECURITY_MODULE_PATH; "
            "$s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $env:OCU_SIGNED_EGO_PATH; "
            r"if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '^CN=CITRO LABS PTE\. LIMITED(?:,|$)') {exit 1}; exit 0"],
            env=env, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise BrowserError("Could not verify EgoLite runtime signature.", code="ego_unavailable") from None
    if result.returncode != 0:
        raise BrowserError("EgoLite runtime vendor signature was not verified.", code="ego_unavailable")
    return exe


def verified_fixture_receipt(streams: tuple[str, str], name: str) -> None:
    """Require exact read and structured TaskFinishReceipt from the same Space.

    The signed Windows host may route its entire console stream to stderr. Never
    return raw vendor output, merge streams, or trust exit status alone. An SDK
    status footer is optional presentation, but a conflicting footer is rejected.
    """
    candidates = [stream for stream in streams if FRAME in stream or CLOSE_FRAME in stream]
    if len(candidates) != 1:
        raise BrowserError("EgoLite fixture proof stream was not verified.", code="ego_probe_failed")
    if candidates[0].count(FRAME) != 1 or candidates[0].count(CLOSE_FRAME) != 1:
        raise BrowserError("EgoLite fixture proof markers were not unique.", code="ego_probe_failed")
    lines = candidates[0].splitlines()
    read = [line for line in lines if line.startswith(FRAME)]
    close = [line for line in lines if line.startswith(CLOSE_FRAME)]
    try:
        if len(read) != 1:
            raise ValueError
        receipt = json.loads(read[0][len(FRAME):])
        sid = receipt["space_id"]
        expected_read = FRAME + json.dumps({"fixture": True, "space_id": sid, "space_name": name}, separators=(",", ":"))
        if type(sid) is not int or not 0 <= sid <= 9007199254740991 or read[0] != expected_read:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise BrowserError("EgoLite fixture read receipt was not verified.", code="ego_probe_failed") from None
    expected_close = CLOSE_FRAME + json.dumps({"space_id": sid, "space_name": name, "closed": True,
        "closed_labels": ["p1"], "kept_labels": [], "preserved_unmanaged": 0}, separators=(",", ":"))
    expected_footer = f"[{sid} {json.dumps(name)} closed]"
    # Official footer state starts with [<space id> <JSON name>; a round may
    # contain several entries, which would be a scope mismatch for this probe.
    footers = [line for stream in streams for line in stream.splitlines() if re.match(r'^\[\d+ "', line.lstrip())]
    if (close != [expected_close] or lines.index(read[0]) >= lines.index(expected_close)
            or footers not in ([], [expected_footer])
            or (footers and (expected_footer not in lines or lines.index(expected_footer) <= lines.index(expected_close)))):
        raise BrowserError("EgoLite fixture cleanup receipt was not verified.", code="ego_probe_failed")


class EgoReadOnlyBrowser:
    default_headless = False
    upstream_proxy = None
    verified = False

    def __init__(self, folder: Path, audit, generation: str, owner_check=None):
        self.folder = folder
        self.audit = audit
        self._expected_generation = generation
        self._owner_check = owner_check or (lambda: None)
        self._generation = None
        self._snapshot = None
        self._space = None

    @property
    def running(self):
        return bool(self._generation and enabled_generation(self.folder) == self._generation)

    def _check(self):
        self._owner_check()
        if not self.running:
            self._generation = None
            self._snapshot = None
            raise BrowserError("EgoLite backend was disabled or consent changed.", code="ego_revoked")

    @staticmethod
    def _unsupported(*args, **kwargs):
        raise BrowserError("EgoLite supports only the explicit synthetic read-only QA probe; network and input operations unavailable.", code="ego_unsupported")

    validate_navigation = navigate = bind_role = bind_label = bind_ref = ref_name = scroll = click_role = type_label = click_ref = type_ref = press_key = download = wait = handoff = screenshot = _unsupported

    def _run(self, script: str):
        exe = signed_vendor_cli()
        self._check()
        p = subprocess.Popen([str(exe), "nodejs"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 25
            pending = script.encode("utf-8")
            while True:
                self._check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BrowserError("EgoLite probe timed out.", code="ego_timeout", outcome_unknown=True)
                try:
                    output, errors = p.communicate(pending, timeout=min(.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    pending = None
            self._check()
            if p.returncode or len(output) + len(errors or b"") > 65536:
                raise BrowserError("EgoLite scoped probe did not complete.", code="ego_probe_failed")
            return (output.decode("utf-8", errors="replace"), (errors or b"").decode("utf-8", errors="replace"))
        finally:
            if p.poll() is None:
                p.kill()
                p.communicate()

    def start(self, profile=None, *, headless=None):
        if profile is not None or headless is True:
            self._unsupported()
        self._generation = self._expected_generation
        self._snapshot = None
        self._check()
        self._space = "OCU synthetic probe " + uuid.uuid4().hex
        name, url = json.dumps(self._space), json.dumps(FIXTURE_URL)
        script = f"""const task = await createTaskSpace({name});
if (task.name !== {name} || task.ownership !== 'agent' || !Number.isSafeInteger(task.spaceId)) throw Error('space identity mismatch');
const id = task.spaceId;
try {{
 // task.page(label) is lazy; task.pages() reconciles and hydrates origin/target identity.
 const pages = await task.pages();
 if (pages.length !== 1) throw Error('page count mismatch');
 const page = pages[0];
 const targetId = page.targetId;
 const verifyPage = () => {{
  if (page.label !== 'p1' || page.spaceId !== id || page.openedBy !== 'agent' || typeof targetId !== 'string' || !targetId || page.targetId !== targetId || task.ownership !== 'agent') throw Error('page identity mismatch');
 }};
 verifyPage();
 await page.goto({url});
 verifyPage();
 if ((await page.url()) !== {url}) throw Error('fixture origin mismatch');
 verifyPage();
 const snapshot = await page.snapshot();
 verifyPage();
 if ((await page.url()) !== {url} || !JSON.stringify(snapshot).includes({FIXTURE_TEXT!r})) throw Error('fixture mismatch');
 verifyPage();
 console.log({FRAME!r}+JSON.stringify({{fixture:true,space_id:id,space_name:{name}}}));
}} finally {{
 if (task.spaceId !== id || task.name !== {name} || task.ownership !== 'agent') throw Error('space no longer agent-owned');
 const closed = await task.finish({{keep:[]}});
 if (closed.spaceId !== id || closed.closedSpace !== true || !Array.isArray(closed.closedManagedLabels) || closed.closedManagedLabels.length !== 1 || closed.closedManagedLabels[0] !== 'p1' || !Array.isArray(closed.keptManagedLabels) || closed.keptManagedLabels.length !== 0 || closed.preservedUnmanagedCount !== 0) throw Error('fixture cleanup mismatch');
 console.log({CLOSE_FRAME!r}+JSON.stringify({{space_id:id,space_name:{name},closed:closed.closedSpace,closed_labels:closed.closedManagedLabels,kept_labels:closed.keptManagedLabels,preserved_unmanaged:closed.preservedUnmanagedCount}}));
}}"""
        try:
            result = self._run(script)
            self._check()
            verified_fixture_receipt(result, self._space)
            self._snapshot = {"snapshot_id": secrets.token_urlsafe(12), "url": PROBE_URL, "title": "OCU Ego synthetic fixture", "elements": [],
                              "accessibility_tree": FIXTURE_TEXT, "backend": "egolite_synthetic_read_only"}
            self._space = None
            self.audit("ego_synthetic_read", "L1", "success", 0, detail="synthetic fixture")
            return {"state": "ready", "backend": "egolite_synthetic_read_only"}
        except BaseException:
            self.close()
            raise

    def close(self):
        self._generation = None
        self._snapshot = None
        # A killed vendor script may leave the synthetic fixture Space visible. Never
        # reattach by mutable name: only the still-running original task may finish it.
        self._space = None
        return {"state": "closed"}

    def snapshot(self, include_console_errors=False, network_idle_timeout_ms=None, check=None, selector=None):
        self._check()
        if selector is not None or include_console_errors or network_idle_timeout_ms is not None:
            self._unsupported()
        if check:
            check()
        if self._snapshot is None:
            raise BrowserError("Run the synthetic probe first.", code="ego_probe_failed")
        result = dict(self._snapshot)
        self._check()
        return result

    def watchdog_mark(self):
        self._check()
        return 0

    def watchdog_result(self, mark, action_started=False):
        self._check()
        return []

    def delta_state(self):
        self._check()
        return {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._unsupported
