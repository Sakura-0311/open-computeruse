"""Lightweight, non-focus-stealing wake dispatcher for web AI group chat members.

Design invariants (v4.6.3):
- Only targets ``gemini_web`` (``gemini.google.com``) and ``claude_web`` (``claude.ai``).
- ``meta_muse`` relies on its own scheduled poll; this module never touches a browser for Muse.
- Never steals window/tab focus: never calls ``window.focus()``, ``Target.activateTarget``,
  ``Page.bringToFront``, ``chrome.tabs.update``, or ``chrome.windows.update``.
- Never interrupts the user: aborts with ``user_typing`` / ``user_focused`` / ``model_busy``
  if the editor already contains text, the user is actively typing in another editable box,
  or the model is currently generating.
- Fails silently: if no tab is found, extension/CDP is unavailable, or injection fails,
  returns ``{"ok": False, "status": "offline_queued", "reason": ...}`` without raising so
  messages stay safely in SQLite's offline queue for later ``agent_sync``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import socket
import struct
import threading
import time
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

from .web_member_profiles import get_web_member_wake_enabled

WAKE_PROMPT_TEXT = "同步群聊"
PLATFORM_ORIGINS: dict[str, tuple[str, ...]] = {
    "gemini_web": ("https://gemini.google.com",),
    "claude_web": ("https://claude.ai",),
}
DEFAULT_CDP_PORTS: tuple[int, ...] = (9222, 9223, 9224)
_NON_INTERRUPTING_RETRY_REASONS = frozenset({"user_typing", "user_focused", "model_busy"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def build_web_wake_js(platform: str, prompt_text: str = WAKE_PROMPT_TEXT) -> str:
    """Build a self-contained async IIFE that safely injects and submits ``prompt_text``.

    Never calls ``window.focus()`` and aborts immediately when the user is typing
    or the model is still streaming a reply.
    """
    plat_json = json.dumps(str(platform or "").strip().lower())
    prompt_json = json.dumps(str(prompt_text or WAKE_PROMPT_TEXT), ensure_ascii=False)
    return f"""(async () => {{
  const platform = {plat_json};
  const promptText = {prompt_json};
  const stopSelectors = [
    'button[aria-label*="Stop" i]',
    'button[aria-label*="停止"]',
    'button[data-testid="stop-button"]'
  ];
  for (const sel of stopSelectors) {{
    const btn = document.querySelector(sel);
    if (btn && btn.offsetParent !== null) {{
      return {{ ok: false, reason: "model_busy" }};
    }}
  }}
  const editorSelectors = platform === "claude_web"
    ? [
        'div.ProseMirror[contenteditable="true"]',
        'fieldset [contenteditable="true"]',
        'div[role="textbox"][contenteditable="true"]',
        'textarea'
      ]
    : [
        'rich-textarea .ql-editor[contenteditable="true"]',
        'div.ql-editor[contenteditable="true"]',
        'div[role="textbox"][contenteditable="true"]',
        'textarea'
      ];
  let editor = null;
  for (const sel of editorSelectors) {{
    const el = document.querySelector(sel);
    if (el) {{ editor = el; break; }}
  }}
  if (!editor) {{
    return {{ ok: false, reason: "editor_not_found" }};
  }}
  const readText = (el) => ((el && ("value" in el && typeof el.value === "string" ? el.value : el.innerText || el.textContent)) || "").trim();
  if (readText(editor).length > 0) {{
    return {{ ok: false, reason: "user_typing" }};
  }}
  const active = document.activeElement;
  if (document.hasFocus() && active && active !== editor) {{
    const tag = (active.tagName || "").toUpperCase();
    const isEditable = tag === "INPUT" || tag === "TEXTAREA" || active.isContentEditable;
    if (isEditable && readText(active).length > 0) {{
      return {{ ok: false, reason: "user_focused" }};
    }}
  }}
  if (editor.tagName === "TEXTAREA") {{
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
    if (setter) setter.call(editor, promptText);
    else editor.value = promptText;
    editor.dispatchEvent(new InputEvent("input", {{ bubbles: true, data: promptText, inputType: "insertText" }}));
    editor.dispatchEvent(new Event("change", {{ bubbles: true }}));
  }} else {{
    const p = editor.querySelector("p");
    if (p) {{
      p.textContent = promptText;
    }} else {{
      editor.textContent = promptText;
    }}
    editor.dispatchEvent(new InputEvent("input", {{ bubbles: true, data: promptText, inputType: "insertText" }}));
  }}
  await new Promise((r) => setTimeout(r, 120));
  const sendSelectors = [
    'button.send-button:not([disabled])',
    'button[data-testid="send-button"]:not([disabled])',
    'button[aria-label*="Send" i]:not([disabled])',
    'button[aria-label*="发送"]:not([disabled])'
  ];
  let sendBtn = null;
  for (const sel of sendSelectors) {{
    const b = document.querySelector(sel);
    if (b && !b.disabled && b.getAttribute("aria-disabled") !== "true") {{
      sendBtn = b;
      break;
    }}
  }}
  if (sendBtn) {{
    sendBtn.click();
    return {{ ok: true, channel: "dom", sent: true, via: "button" }};
  }}
  editor.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }}));
  editor.dispatchEvent(new KeyboardEvent("keyup", {{ key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }}));
  return {{ ok: true, channel: "dom", sent: true, via: "enter" }};
}})()"""


def _is_loopback_host(host: str | None) -> bool:
    h = str(host or "").strip().lower().strip("[]")
    return h in _LOOPBACK_HOSTS


def discover_cdp_urls(override: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """Return validated loopback CDP HTTP base URLs."""
    candidates: list[str] = []
    if override is not None:
        candidates = [str(u).strip() for u in override if str(u).strip()]
    else:
        env_raw = str(os.environ.get("OCU_WEB_WAKE_CDP_URLS") or "").strip()
        if env_raw:
            candidates = [part.strip() for part in env_raw.split(",") if part.strip()]
        else:
            candidates = [f"http://127.0.0.1:{p}" for p in DEFAULT_CDP_PORTS]
    valid: list[str] = []
    for raw in candidates:
        try:
            u = urlsplit(raw)
            if u.scheme not in ("http", "https") or not _is_loopback_host(u.hostname) or not u.port:
                continue
            if u.username or u.password:
                continue
            valid.append(f"{u.scheme}://{u.hostname}:{u.port}")
        except Exception:
            continue
    return valid


def _pick_target_for_platform(targets: list[dict[str, Any]], origins: tuple[str, ...]) -> dict[str, Any] | None:
    origin_hosts = {urlsplit(o).hostname.lower() for o in origins if urlsplit(o).hostname}
    preferred: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        if t.get("type") != "page":
            continue
        ws_url = str(t.get("webSocketDebuggerUrl") or "").strip()
        page_url = str(t.get("url") or "").strip()
        if not ws_url or not page_url:
            continue
        parsed_page = urlsplit(page_url)
        host = (parsed_page.hostname or "").lower()
        if host not in origin_hosts:
            continue
        parsed_ws = urlsplit(ws_url)
        if parsed_ws.scheme != "ws" or not _is_loopback_host(parsed_ws.hostname) or not parsed_ws.port:
            continue
        if "/app" in (parsed_page.path or "") or "/chat" in (parsed_page.path or ""):
            preferred.append(t)
        else:
            fallback.append(t)
    if preferred:
        return preferred[0]
    if fallback:
        return fallback[0]
    return None


def _ws_recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("websocket closed")
        buf.extend(chunk)
    return bytes(buf)


def _ws_send_text(sock: socket.socket, payload: str) -> None:
    data = payload.encode("utf-8")
    mask = secrets.token_bytes(4)
    header = bytearray([0x81])  # FIN + text frame
    length = len(data)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    sock.sendall(bytes(header) + mask + masked)


def _ws_recv_text(sock: socket.socket) -> str:
    while True:
        h = _ws_recv_exact(sock, 2)
        opcode = h[0] & 0x0F
        masked = (h[1] & 0x80) != 0
        length = h[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", _ws_recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _ws_recv_exact(sock, 8))[0]
        if length > 2 * 1024 * 1024:
            raise ValueError("websocket frame too large")
        mask = _ws_recv_exact(sock, 4) if masked else b""
        data = _ws_recv_exact(sock, length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:  # close
            raise ConnectionError("websocket closed by peer")
        if opcode == 0x9:  # ping -> pong
            sock.sendall(bytes([0x8A, 0x80]) + secrets.token_bytes(4))
            continue
        if opcode == 0xA:  # pong
            continue
        if opcode == 0x1:
            return data.decode("utf-8", errors="replace")


def _cdp_runtime_evaluate(ws_url: str, expression: str, *, timeout_s: float = 2.5) -> dict[str, Any]:
    """Minimal stdlib RFC 6455 loopback-only CDP Runtime.evaluate client.

    Never sends ``Target.activateTarget`` or ``Page.bringToFront``.
    """
    parsed = urlsplit(ws_url)
    if parsed.scheme != "ws" or not _is_loopback_host(parsed.hostname) or not parsed.port:
        return {"ok": False, "reason": "cdp_non_loopback"}
    host = parsed.hostname or "127.0.0.1"
    connect_host = host.strip("[]")
    path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    expected_accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")

    with socket.create_connection((connect_host, int(parsed.port)), timeout=timeout_s) as sock:
        sock.settimeout(timeout_s)
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{parsed.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                return {"ok": False, "reason": "cdp_handshake_failed"}
            head += chunk
            if len(head) > 16384:
                return {"ok": False, "reason": "cdp_handshake_too_large"}
        header_text = head.split(b"\r\n\r\n", 1)[0].decode("latin1", errors="replace")
        if " 101 " not in header_text.splitlines()[0]:
            return {"ok": False, "reason": "cdp_upgrade_rejected"}
        if expected_accept.lower() not in header_text.lower():
            return {"ok": False, "reason": "cdp_bad_accept"}
        call_id = 1
        msg = json.dumps(
            {
                "id": call_id,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": expression,
                    "awaitPromise": True,
                    "returnByValue": True,
                    "userGesture": False,
                },
            }
        )
        _ws_send_text(sock, msg)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            raw = _ws_recv_text(sock)
            data = json.loads(raw)
            if data.get("id") != call_id:
                continue
            if "error" in data:
                return {"ok": False, "reason": "cdp_eval_error"}
            res = (data.get("result") or {}).get("result") or {}
            if res.get("subtype") == "error":
                return {"ok": False, "reason": "js_exception"}
            val = res.get("value")
            if isinstance(val, dict):
                return val
            return {"ok": False, "reason": "unexpected_result"}
        return {"ok": False, "reason": "cdp_timeout"}


def _attempt_cdp_wake(
    platform: str,
    origins: tuple[str, ...],
    prompt_text: str,
    cdp_urls: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    urls = discover_cdp_urls(cdp_urls)
    if not urls:
        return {"ok": False, "reason": "cdp_unavailable"}
    expr = build_web_wake_js(platform, prompt_text)
    last_reason = "cdp_unavailable"
    any_cdp_answered = False
    for base in urls:
        try:
            req = urllib.request.Request(f"{base}/json/list", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=0.25) as resp:
                targets = json.loads(resp.read(256 * 1024).decode("utf-8", errors="replace"))
        except Exception:
            continue
        any_cdp_answered = True
        if not isinstance(targets, list):
            last_reason = "no_tab"
            continue
        target = _pick_target_for_platform(targets, origins)
        if target is None:
            last_reason = "no_tab"
            continue
        try:
            res = _cdp_runtime_evaluate(str(target["webSocketDebuggerUrl"]), expr, timeout_s=2.5)
            if res.get("ok"):
                return {**res, "channel": res.get("channel") or "cdp"}
            return {"ok": False, "reason": str(res.get("reason") or "inject_failed"), "channel": "cdp"}
        except Exception:
            last_reason = "cdp_error"
    return {"ok": False, "reason": last_reason if any_cdp_answered else "cdp_unavailable"}


def attempt_web_member_wake(
    platform: str,
    *,
    tab_bridge: Any = None,
    prompt_text: str = WAKE_PROMPT_TEXT,
    cdp_urls: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Try non-focus-stealing lightweight wake for a web AI member.

    Never raises and never steals focus. Falls back cleanly to ``offline_queued``.
    """
    plat = str(platform or "").strip().lower()
    if plat == "meta_muse":
        return {"ok": False, "status": "muse_poll_only", "reason": "muse_scheduled_poll_only"}
    origins = PLATFORM_ORIGINS.get(plat)
    if not origins:
        return {"ok": False, "status": "offline_queued", "reason": "unsupported_platform"}

    # Channel 1: browser extension background wake (only if connected & origin allowed).
    if tab_bridge is not None and callable(getattr(tab_bridge, "request_web_wake", None)):
        for origin in origins:
            try:
                ext_res = tab_bridge.request_web_wake(origin, plat, prompt_text, timeout=2.5)
                if isinstance(ext_res, dict) and ext_res.get("ok"):
                    return {**ext_res, "channel": "extension", "status": "woken"}
                if isinstance(ext_res, dict) and str(ext_res.get("reason") or "") in _NON_INTERRUPTING_RETRY_REASONS:
                    return {
                        "ok": False,
                        "status": "deferred",
                        "reason": str(ext_res["reason"]),
                        "channel": "extension",
                    }
            except Exception:
                pass

    # Channel 2: local loopback CDP wake (never activates tab or brings window to front).
    try:
        cdp_res = _attempt_cdp_wake(plat, origins, prompt_text, cdp_urls=cdp_urls)
        if cdp_res.get("ok"):
            return {**cdp_res, "channel": "cdp", "status": "woken"}
        reason = str(cdp_res.get("reason") or "offline_queued")
        status = "deferred" if reason in _NON_INTERRUPTING_RETRY_REASONS else "offline_queued"
        return {"ok": False, "status": status, "reason": reason}
    except Exception:
        return {"ok": False, "status": "offline_queued", "reason": "wake_failed"}


class WebWakeWorker:
    """Persistent background worker draining ``room_wake_queue`` for Gemini/Claude web members."""

    def __init__(
        self,
        bus: Any,
        state: Any = None,
        controls: Any = None,
        *,
        wake_fn: Callable[..., dict[str, Any]] = attempt_web_member_wake,
        poll_interval_s: float = 2.0,
    ) -> None:
        self.bus = bus
        self.state = state
        self.controls = controls
        self._wake_fn = wake_fn
        self._poll_interval_s = max(0.2, float(poll_interval_s))
        self._event = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False
        self._lock = threading.Lock()

    def _on_enqueued(self) -> None:
        self._event.set()

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stop.clear()
            # Trigger immediately on startup to recover any pending wake items from before restart.
            self._event.set()
            if hasattr(self.bus, "add_web_wake_listener"):
                self.bus.add_web_wake_listener(self._on_enqueued)
            self._thread = threading.Thread(
                target=self._run_loop,
                name="ocu-web-wake-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout_s: float = 3.0) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
            self._stop.set()
            self._event.set()
            th = self._thread
            self._thread = None
        if hasattr(self.bus, "remove_web_wake_listener"):
            try:
                self.bus.remove_web_wake_listener(self._on_enqueued)
            except Exception:
                pass
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout_s)

    def _emergency_active(self) -> bool:
        try:
            if self.controls is not None and getattr(self.controls, "stopped", None) is not None:
                if self.controls.stopped.is_set():
                    return True
        except Exception:
            pass
        try:
            if hasattr(self.bus, "is_emergency_active") and self.bus.is_emergency_active():
                return True
        except Exception:
            pass
        return False

    def process_once(self, *, now: float | None = None, limit: int = 5) -> list[dict[str, Any]]:
        if self._emergency_active():
            return []
        if not get_web_member_wake_enabled(self.state):
            return []
        claimed = self.bus.claim_due_web_wakes(limit=limit, now=now)
        if not claimed:
            return []
        results: list[dict[str, Any]] = []
        tab_bridge = getattr(self.controls, "tab_bridge", None) if self.controls is not None else None
        for item in claimed:
            wid = int(item["id"])
            plat = str(item.get("platform") or "")
            attempts = int(item.get("attempt_count") or 1)
            try:
                res = self._wake_fn(plat, tab_bridge=tab_bridge, prompt_text=WAKE_PROMPT_TEXT)
                if not isinstance(res, dict):
                    res = {"ok": False, "reason": "invalid_wake_result"}
            except Exception:
                res = {"ok": False, "reason": "wake_exception"}

            if res.get("ok"):
                self.bus.finish_wake_item(wid, outcome="completed", error="", now=now)
                outcome = "completed"
            else:
                reason = str(res.get("reason") or "offline_queued")
                if attempts >= 3:
                    self.bus.finish_wake_item(wid, outcome="dropped", error=reason, now=now)
                    outcome = "dropped"
                else:
                    retry_s = 20.0 if reason in _NON_INTERRUPTING_RETRY_REASONS else 30.0
                    self.bus.finish_wake_item(wid, outcome="deferred", error=reason, retry_after_s=retry_s, now=now)
                    outcome = "deferred"
            results.append({"id": wid, "member_key": item.get("member_key"), "platform": plat, "outcome": outcome, "result": res})
        return results

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            self._event.wait(timeout=self._poll_interval_s)
            self._event.clear()
            if self._stop.is_set():
                break
            try:
                self.process_once()
            except Exception:
                # Never let transient errors kill the persistent background worker.
                pass
