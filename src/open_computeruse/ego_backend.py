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


def enabled_generation(folder: Path) -> str | None:
    try:
        p = folder / SETTINGS_FILE
        if p.is_symlink() or p.stat().st_size > 4096:
            return None
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        if type(obj.get("schema")) is not int or obj["schema"] != 1:
            return None
        if obj.get("enabled") is not True or obj.get("risk_acknowledged") is not True:
            return None
        return str(uuid.UUID(obj["generation"]))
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
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 25
            pending = script.encode("utf-8")
            while True:
                self._check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BrowserError("EgoLite probe timed out.", code="ego_timeout", outcome_unknown=True)
                try:
                    output, _ = p.communicate(pending, timeout=min(.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    pending = None
            self._check()
            if p.returncode or len(output) > 65536:
                raise BrowserError("EgoLite scoped probe did not complete.", code="ego_probe_failed")
            return output.decode("utf-8", errors="replace")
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
}} finally {{
 if (task.spaceId !== id || task.name !== {name} || task.ownership !== 'agent') throw Error('space no longer agent-owned');
 await task.finish({{keep:[]}});
}}
console.log({FRAME!r}+JSON.stringify({{fixture:true}}));"""
        try:
            result = self._run(script)
            self._check()
            if not any(line.strip() == FRAME + '{"fixture":true}' for line in result.splitlines()):
                raise BrowserError("EgoLite fixture read was not verified.", code="ego_probe_failed")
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
