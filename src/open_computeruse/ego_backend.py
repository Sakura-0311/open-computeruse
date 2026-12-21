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

from .browser import BrowserError, _hostname, _https_url, validate_public_browser_host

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
    env = dict(os.environ, OCU_SIGNED_EGO_PATH=str(exe))
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command",
            "$s=Get-AuthenticodeSignature -LiteralPath $env:OCU_SIGNED_EGO_PATH; "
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

    def _run(self, script: str, *, cleanup=False):
        exe = signed_vendor_cli()
        if not cleanup:
            self._check()
        p = subprocess.Popen([str(exe), "nodejs"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 25
            pending = script.encode("utf-8")
            while True:
                if not cleanup:
                    self._check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BrowserError("EgoLite probe timed out.", code="ego_timeout", outcome_unknown=True)
                try:
                    output, _ = p.communicate(pending, timeout=min(.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    pending = None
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
try {{
 const page = task.page('p1');
 await page.goto({url});
 if ((await page.url()) !== {url}) throw Error('fixture origin mismatch');
 const snapshot = await page.snapshot();
 if ((await page.url()) !== {url} || !JSON.stringify(snapshot).includes({FIXTURE_TEXT!r})) throw Error('fixture mismatch');
 console.log({FRAME!r}+JSON.stringify({{fixture:true}}));
}} finally {{ await task.finish({{keep:[]}}); }}"""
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
        space, self._space = self._space, None
        if space:
            try:
                self._run(f"const task = await useTaskSpace({json.dumps(space)}); await task.finish({{keep:[]}});", cleanup=True)
            except (BrowserError, OSError):
                pass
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



def manual_host(url: str | None, allowed_hosts) -> str | None:
    if not url or not url.startswith(MANUAL_PREFIX):
        return None
    host = url[len(MANUAL_PREFIX):]
    try:
        canonical = _hostname(host)
        if host != canonical or canonical not in {_hostname(item) for item in allowed_hosts}:
            raise BrowserError("The manual target must be an exact configured HTTPS hostname.", code="ego_host_denied")
        _https_url("https://" + host + "/", frozenset({host}))
        return host
    except (TypeError, ValueError, BrowserError):
        raise BrowserError("The manual target must be an exact configured HTTPS hostname.", code="ego_host_denied") from None


class EgoManualReadBrowser(EgoReadOnlyBrowser):
    """A dedicated Space whose user manually navigates; only approved origin/title are read."""

    def __init__(self, folder, audit, generation, host, owner_check=None):
        super().__init__(folder, audit, generation, owner_check)
        self.host = host
        self._space_id = None
        self._handed = False

    def _receipt(self, text):
        marked = [line.strip()[len(FRAME):] for line in text.splitlines() if line.strip().startswith(FRAME)]
        try:
            if len(marked) != 1:
                raise ValueError
            value = json.loads(marked[0])
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (ValueError, TypeError):
            raise BrowserError("EgoLite did not return the expected private broker receipt.", code="ego_probe_failed") from None

    def start(self, profile=None, *, headless=None):
        if profile is not None or headless is True:
            self._unsupported()
        self._generation = self._expected_generation
        self._check()
        validate_public_browser_host(self.host)
        self._check()
        self._space = "OCU manual origin read " + uuid.uuid4().hex
        name = json.dumps(self._space)
        # On handoff the dedicated page remains with the user; never claim arbitrary Spaces.
        script = f"""const task = await createTaskSpace({name});
if (task.name !== {name} || task.ownership !== 'agent' || !Number.isSafeInteger(task.spaceId)) throw Error('space mismatch');
const page = task.page('p1');
if (page.label !== 'p1' || page.spaceId !== task.spaceId || page.openedBy !== 'agent' || (await page.url()) !== 'about:blank') throw Error('page mismatch');
const id = task.spaceId;
await task.handOff();
console.log({FRAME!r}+JSON.stringify({{space_id:id,handed:true}}));"""
        try:
            # Once the operation may have handed off, leave the Space alone on close/revocation.
            self._handed = True
            receipt = self._receipt(self._run(script))
            self._check()
            sid = receipt.get("space_id")
            if type(sid) is not int or sid < 0 or receipt.get("handed") is not True:
                raise BrowserError("EgoLite handoff was not verified.", code="ego_probe_failed")
            self._space_id = sid
            self.audit("ego_manual_handoff", "L2", "success", 0, detail=self.host)
            return {"state": "awaiting_user_navigation", "backend": "egolite_manual_metadata", "paused": True,
                    "allowed_origin": "https://" + self.host,
                    "instructions": "In the dedicated EgoLite OCU Space p1, manually navigate to the approved origin. Then request resume and approve the local metadata read."}
        except BaseException:
            self.close()
            raise

    def begin_handoff(self, reason="human_takeover"):
        self._check()
        if not self._handed:
            self._unsupported()
        return {"state": "awaiting_user_navigation", "allowed_origin": "https://" + self.host}

    def finish_handoff(self, authorize=None):
        self._check()
        if not callable(authorize) or not self._handed or self._space_id is None or not self._space:
            self._unsupported()
        self._snapshot = None
        # Local L3 is invoked by Controls before any reclaim/read and checked again afterwards.
        authorize()
        self._check()
        validate_public_browser_host(self.host)
        self._check()
        name, space_id, host = json.dumps(self._space), self._space_id, json.dumps(self.host)
        script = f"""const task = await takeOverTaskSpace({name});
if (task.name !== {name} || task.spaceId !== {space_id} || task.ownership !== 'agent') throw Error('space identity mismatch');
try {{
 const page = task.page('p1');
 if (page.label !== 'p1' || page.spaceId !== {space_id} || page.openedBy !== 'agent') throw Error('page identity mismatch');
 const before = await page.url();
 const location = new URL(before);
 if (location.protocol !== 'https:' || location.hostname !== {host} || location.port || location.username || location.password) throw Error('host or scheme mismatch');
 const title = String(await page.title()).slice(0, 160);
 if ((await page.url()) !== before || task.ownership !== 'agent') throw Error('page changed');
 console.log({FRAME!r}+JSON.stringify({{origin:location.origin,title}}));
}} finally {{ await task.handOff(); }}"""
        try:
            result = self._receipt(self._run(script))
            self._check()
            if result.get("origin") != "https://" + self.host or type(result.get("title")) is not str:
                raise BrowserError("EgoLite receipt did not match the approved origin.", code="ego_host_denied")
            from .clipboard import _redact
            title = _redact(" ".join(result["title"].split())[:160])["text"]
            self._snapshot = {"snapshot_id": secrets.token_urlsafe(12), "url": "https://" + self.host, "title": title,
                              "elements": [], "accessibility_tree": "", "backend": "egolite_manual_metadata",
                              "metadata_only": True, "paused": True}
            self.audit("ego_manual_metadata", "L3", "success", 0, detail=self.host)
            return {"state": "metadata_read_handed_to_user", "paused": True}
        except BaseException:
            self._snapshot = None
            raise

    def close(self):
        self._generation = None
        self._snapshot = None
        self._space = None
        self._space_id = None
        # A handed-off Space is now user-controlled: never reclaim or close it without a new approval.
        return {"state": "closed", "user_controlled_space_retained": self._handed}
