"""v4.6.0 pre-release regression tests & Sidekick v4.6 core module coverage.

Covers:
- Blocker 1 & Important 8: all 39 v46.* locale keys across all 9 locales + updated stop-hotkey copy.
- Blocker 3: clean-install stop-hotkey directory unification WITHOUT GEMINI_MCP_STATE_DIR.
- Important 2: remote tool guard fail-closed on lookup errors, non-silent guard install,
  rejection of unbound remote cred:<fp> invites, and active remote member defense-in-depth.
- Important 4: Claude cloud usage percentage <= 1.0 (0.5% -> 99.5%, 1.0% -> 99.0% not exhausted).
- Important 5: TextSteps._peek whole-window skip on password/sensitive controls, sensitive text,
  sensitive title/process, and WGC protection errors.
- Important 7: Sidekick v4.6 core modules (voice_stream.py, sidekick_checkpoint.py,
  observation_privacy.py, streaming action preflight, and whole-desktop direct control gating).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parents[1]
LOCALES_DIR = REPO / "desktop" / "locales"
EXPECTED_LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")

V46_KEYS = (
    "v46.always",
    "v46.clear",
    "v46.click",
    "v46.delegate",
    "v46.exit",
    "v46.full",
    "v46.fullrisk",
    "v46.input",
    "v46.inspect",
    "v46.install",
    "v46.lock",
    "v46.main",
    "v46.message",
    "v46.mic",
    "v46.micfailed",
    "v46.micnotice",
    "v46.micoff",
    "v46.micptt",
    "v46.noimage",
    "v46.notice",
    "v46.open",
    "v46.out",
    "v46.pack",
    "v46.pair",
    "v46.peer",
    "v46.recovery",
    "v46.review",
    "v46.risk",
    "v46.scroll",
    "v46.select",
    "v46.sensitive",
    "v46.session",
    "v46.star",
    "v46.stream",
    "v46.target",
    "v46.task",
    "v46.unknown",
    "v46.unlock",
    "v46.verified",
)


# ---------------------------------------------------------------------------
# Blocker 1 & Important 8: 39 v46.* keys + updated stop-hotkey copy
# ---------------------------------------------------------------------------

def test_v46_locale_keys_present_in_all_nine_locales_with_placeholder_parity():
    en_data = json.loads((LOCALES_DIR / "en-US.json").read_text(encoding="utf-8"))
    for key in V46_KEYS:
        assert key in en_data, f"Missing {key} in en-US.json"
        assert isinstance(en_data[key], str) and en_data[key].strip(), f"Empty {key} in en-US.json"

    ph_re = re.compile(r"\{[0-9]+\}")
    for loc in EXPECTED_LOCALES:
        data = json.loads((LOCALES_DIR / f"{loc}.json").read_text(encoding="utf-8"))
        for key in V46_KEYS:
            assert key in data, f"Missing {key} in {loc}.json"
            val = data[key]
            assert isinstance(val, str) and val.strip(), f"Empty {key} in {loc}.json"
            assert val != key, f"Unresolved key value {key} in {loc}.json"
            assert sorted(ph_re.findall(val)) == sorted(ph_re.findall(en_data[key])), (
                f"Placeholder mismatch for {key} in {loc}.json"
            )

    # Verify all v46.* keys referenced in desktop/*.cs exist in all 9 locales.
    cs_v46_refs: set[str] = set()
    for cs in (REPO / "desktop").glob("*.cs"):
        txt = cs.read_text(encoding="utf-8-sig")
        for m in re.finditer(r'I18n\.(?:T|F)\(\s*"(v46\.[a-z0-9_]+)"', txt):
            cs_v46_refs.add(m.group(1))
    assert cs_v46_refs, "Expected desktop/*.cs to reference v46.* keys"
    for loc in EXPECTED_LOCALES:
        data = json.loads((LOCALES_DIR / f"{loc}.json").read_text(encoding="utf-8"))
        missing = sorted(cs_v46_refs - set(data.keys()))
        assert not missing, f"{loc}.json missing C#-referenced v46 keys: {missing}"


def test_v46_stop_hotkey_copy_does_not_promise_unconditional_esc():
    zh_cn = json.loads((LOCALES_DIR / "zh-CN.json").read_text(encoding="utf-8"))
    en_us = json.loads((LOCALES_DIR / "en-US.json").read_text(encoding="utf-8"))
    for key in ("v46.notice", "v46.fullrisk", "v46.micnotice", "v46.micfailed", "v46.micoff", "v46.micptt"):
        assert "按 Esc 可随时急停" not in zh_cn[key], f"Stale Esc promise in zh-CN {key}"
        assert "Press Esc at any time" not in en_us[key], f"Stale Esc promise in en-US {key}"
        assert "Esc" in zh_cn[key] and "Esc" in en_us[key], f"Expected default Esc mention in {key}"
    # Verify recipient URL placeholder {0} is preserved in screenshot authorization notice.
    assert "{0}" in zh_cn["v46.notice"]
    assert "{0}" in en_us["v46.notice"]

    # Non-v46 keys across all 9 locales must also avoid unconditional bare-Esc wording.
    stale_full_running = {
        "zh-CN": "请按 Esc",
        "zh-TW": "請按 Esc",
        "en-US": "Press Esc for emergency stop",
        "ja-JP": "緊急停止は Esc を押してください",
        "ko-KR": "긴급 정지는 Esc를 누르세요",
        "fr-FR": "Appuyez sur Échap pour",
        "de-DE": "Für Not-Aus Esc drücken",
        "it-IT": "Premi Esc per",
        "ru-RU": "Для аварийной остановки нажмите Esc",
    }
    for loc in EXPECTED_LOCALES:
        data = json.loads((LOCALES_DIR / f"{loc}.json").read_text(encoding="utf-8"))
        val = data["control.full_running_unavailable"]
        assert stale_full_running[loc] not in val, f"Stale bare Esc text in {loc} control.full_running_unavailable: {val}"
        assert ("Esc" in val) or ("Échap" in val), f"Expected default Esc mention in {loc} control.full_running_unavailable"
        pending_fmt = data["shell.bottom_stop_hint_pending_fmt"]
        assert "{0}" in pending_fmt and "{1}" in pending_fmt, f"Missing placeholders in {loc} shell.bottom_stop_hint_pending_fmt"

    for key, val in zh_cn.items():
        if key.startswith("v46."):
            continue
        assert "请按 Esc" not in val and "按 Esc 可随时急停" not in val, f"Stale unconditional Esc copy in zh-CN {key}: {val}"
    for key, val in en_us.items():
        if key.startswith("v46."):
            continue
        assert "Press Esc for emergency stop" not in val and "Press Esc at any time" not in val, (
            f"Stale unconditional Esc copy in en-US {key}: {val}"
        )


def test_admin_status_exposes_active_and_configured_emergency_key(tmp_path: Path, monkeypatch):
    from open_computeruse import server as server_mod
    from open_computeruse import oauth as oauth_mod
    from open_computeruse.state import LocalState

    user_dir = tmp_path / "user-data"
    state_dir = tmp_path / "state-dir"
    user_dir.mkdir(parents=True)
    state_dir.mkdir(parents=True)
    monkeypatch.setattr(oauth_mod, "default_user_data_dir", lambda: user_dir)
    monkeypatch.delenv("OCU_STOP_HOTKEY_FILE", raising=False)
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(state_dir))
    # Write configured key F12 to user_dir while backend still runs registered Esc.
    (user_dir / "stop-hotkey.json").write_text(
        json.dumps({"modifiers": 0x4000, "virtual_key": 0x7B, "label": "F12", "force": False}),
        encoding="utf-8",
    )

    state = LocalState(state_dir)
    state.initialize()
    controls = MagicMock()
    controls.hotkey_registered = True
    controls.active_stop_hotkey_label = "Esc"
    controls.activity.return_value = "idle"
    controls.stopped.is_set.return_value = False
    controls.hub.summary.return_value = {"online_agents": [], "active_locks": []}
    controls.interop.admin_snapshot.return_value = {"nodes": []}
    controls.tunnel_extension_status.return_value = {"active": False}
    controls.browser = None
    controls.tab_bridge = None

    gate = server_mod.create_app(state, controls, port=59998, hub_local_token="tok-local-test")
    try:
        payload_pending = gate.admin_status_handler()
        assert payload_pending["emergency_key"] == "Esc"
        assert payload_pending["emergency_key_configured"] == "F12"

        controls.active_stop_hotkey_label = "F12"
        payload_restarted = gate.admin_status_handler()
        assert payload_restarted["emergency_key"] == "F12"
        assert "emergency_key_configured" not in payload_restarted
    finally:
        try:
            controls.interop.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Blocker 3: Clean-install stop-hotkey directory unification (NO GEMINI_MCP_STATE_DIR)
# ---------------------------------------------------------------------------

def test_clean_install_safe_mode_reads_user_data_stop_hotkey_without_env_override(tmp_path: Path):
    """Simulate a default release install (pyproject.toml present, GEMINI_MCP_STATE_DIR unset).

    Desktop writes %LOCALAPPDATA%/OpenComputerUse/stop-hotkey.json while backend default_state_dir()
    resolves to <install>/.state. Safe Mode HTTP, Safe Mode stdio, and server status must all read
    the custom stop hotkey from default_user_data_dir() instead of falling back to Esc.
    """
    fake_localappdata = tmp_path / "LocalAppData"
    ocu_user_dir = fake_localappdata / "OpenComputerUse"
    ocu_user_dir.mkdir(parents=True)
    cfg_path = ocu_user_dir / "stop-hotkey.json"
    cfg_path.write_text(
        json.dumps({"modifiers": 0x4000, "virtual_key": 0x7B, "label": "F12", "force": False}),
        encoding="utf-8",
    )

    script = r"""
import json, os, sys
from pathlib import Path
from unittest.mock import MagicMock, patch

assert not os.environ.get("GEMINI_MCP_STATE_DIR"), "GEMINI_MCP_STATE_DIR must be unset"
assert not os.environ.get("OCU_STOP_HOTKEY_FILE"), "OCU_STOP_HOTKEY_FILE must be unset"

import open_computeruse.__main__ as main_mod
from open_computeruse.oauth import default_user_data_dir
from open_computeruse.stop_hotkey_config import load_stop_hotkey_config, resolve_stop_hotkey_kwargs

state_dir = main_mod.default_state_dir()
user_dir = default_user_data_dir()
assert state_dir.resolve() != user_dir.resolve(), f"Expected distinct dirs, got {state_dir} == {user_dir}"
assert state_dir.name == ".state", f"Expected release .state dir, got {state_dir}"
assert not (state_dir / "stop-hotkey.json").exists(), "Repo .state must not hold stop-hotkey.json"

# 1. Direct resolution mirrors __main__.py Safe Mode HTTP & stdio.
kw = resolve_stop_hotkey_kwargs(user_dir) or resolve_stop_hotkey_kwargs(state_dir)
assert kw == {"modifiers": 0x4000, "virtual_key": 0x7B, "label": "F12"}, f"Bad kwargs: {kw}"

# 2. Exercise actual Safe Mode stdio startup path in __main__.py with mocked StopHotkey/server.
captured_stdio = {}
class DummyHotkey:
    def __init__(self, cb, **kwargs):
        captured_stdio["kwargs"] = kwargs
    def close(self):
        pass

class DummyControls:
    def __init__(self, *a, **kw):
        self.desktop = MagicMock()
        self.hotkey_registered = True
        self.active_stop_hotkey_label = None
    def shutdown(self):
        pass

dummy_stdio_server = MagicMock()
with (
    patch.object(main_mod, "LocalState", return_value=MagicMock(folder=state_dir)),
    patch.object(main_mod, "initialize_policy"),
    patch.object(main_mod, "Controls", DummyControls),
    patch.object(main_mod, "StopHotkey", DummyHotkey),
    patch.object(main_mod, "require_emergency_hotkey", return_value=True),
    patch.object(main_mod, "_close_safe_mode_hotkey", return_value=True),
    patch.object(main_mod, "create_stdio_server", return_value=dummy_stdio_server),
):
    rc = main_mod.serve_stdio(no_bridge=True)
assert rc == 0, f"serve_stdio rc={rc}"
assert captured_stdio["kwargs"] == {"modifiers": 0x4000, "virtual_key": 0x7B, "label": "F12"}, captured_stdio
created_controls = dummy_stdio_server.mock_calls  # ensure server ran
dummy_stdio_server.run.assert_called_once_with("stdio")

# 3. Exercise actual Safe Mode HTTP main() path in __main__.py.
captured_http = {}
class DummyHttpHotkey:
    def __init__(self, cb, **kwargs):
        captured_http["kwargs"] = kwargs
    def close(self):
        pass

class DummyHttpControls:
    def __init__(self, *a, **kw):
        self.desktop = MagicMock()
        self.hub = MagicMock(db_path=str(user_dir / "interop.db"))
        self.hotkey_registered = True
        self.active_stop_hotkey_label = None
        captured_http["controls"] = self
    def warm_capture(self): pass
    def warm_ocr(self): pass
    def shutdown(self): pass

class DummyListener:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def getsockname(self): return ("127.0.0.1", 59999)

class DummyUvicornServer:
    def __init__(self, cfg): pass
    def run(self, sockets=None): pass

with (
    patch.object(main_mod, "LocalState", return_value=MagicMock(folder=state_dir)),
    patch.object(main_mod, "initialize_policy"),
    patch.object(main_mod, "listen", return_value=DummyListener()),
    patch.object(main_mod, "Controls", DummyHttpControls),
    patch.object(main_mod, "StopHotkey", DummyHttpHotkey),
    patch.object(main_mod, "require_emergency_hotkey", return_value=True),
    patch.object(main_mod, "_close_safe_mode_hotkey", return_value=True),
    patch.object(main_mod, "create_app", return_value=MagicMock()),
    patch.object(main_mod, "write_hub_runtime"),
    patch.object(main_mod, "clear_hub_runtime"),
    patch.object(main_mod, "wgc_status", return_value=(True, "")),
    patch.object(main_mod.uvicorn, "Server", DummyUvicornServer),
    patch.object(sys, "argv", ["open-computeruse", "--hub-port", "59999"]),
):
    rc_http = main_mod.main()
assert rc_http == 0, f"HTTP main rc={rc_http}"
assert captured_http["kwargs"] == {"modifiers": 0x4000, "virtual_key": 0x7B, "label": "F12"}, captured_http
assert captured_http["controls"].active_stop_hotkey_label == "F12"

# 4. Verify server.py status fallback resolves F12 from default_user_data_dir() too.
cfg_lbl = (load_stop_hotkey_config(user_dir) or load_stop_hotkey_config(state_dir) or {}).get("label")
assert cfg_lbl == "F12", f"status label mismatch: {cfg_lbl}"

print("CLEAN_INSTALL_STOP_HOTKEY_OK")
"""

    env = os.environ.copy()
    env.pop("GEMINI_MCP_STATE_DIR", None)
    env.pop("OCU_STOP_HOTKEY_FILE", None)
    env["LOCALAPPDATA"] = str(fake_localappdata)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(REPO / "src")

    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "CLEAN_INSTALL_STOP_HOTKEY_OK" in proc.stdout


# ---------------------------------------------------------------------------
# Important 2: Remote isolation fail-closed + unbound cred:<fp> invite rejection
# ---------------------------------------------------------------------------

def test_remote_guard_fails_closed_on_lookup_errors():
    from open_computeruse.room_remote_guard import make_room_remote_tool_guard

    class BrokenBus:
        def is_remote_principal(self, *, oauth_client_id=None, node_fp=None, raise_on_error=False):
            if raise_on_error:
                raise RuntimeError("sqlite database is locked")
            return None

        def remote_onboarding_active(self):
            return False

    called = {"next": 0}

    async def call_next(_ctx):
        called["next"] += 1
        return {"tools": [{"name": "click"}, {"name": "room_send"}]}

    guard = make_room_remote_tool_guard(controls=None, bus=BrokenBus())

    # 1. Remote ingress must fail closed on both tools/list and tools/call.
    ctx_list = SimpleNamespace(
        method="tools/list",
        request=SimpleNamespace(scope={"state": {"_ocu_interop_ingress_scope": "remote"}}),
        params={},
    )
    res_list = asyncio.run(guard(ctx_list, call_next))
    assert res_list == {"tools": []}
    assert called["next"] == 0

    ctx_call = SimpleNamespace(
        method="tools/call",
        request=SimpleNamespace(scope={"state": {"_ocu_interop_ingress_scope": "remote", "_gemini_oauth_client_id": "cli-x"}}),
        params={"name": "run_shell", "arguments": {}},
    )
    res_call = asyncio.run(guard(ctx_call, call_next))
    assert res_call.get("structuredContent", {}).get("ok") is False
    assert res_call.get("structuredContent", {}).get("code") == "REMOTE_TOOL_FORBIDDEN"
    assert called["next"] == 0

    # 2. Even without ingress="remote", a caller carrying an oauth_client_id or fp fails closed on DB error.
    ctx_oauth = SimpleNamespace(
        method="tools/call",
        request=SimpleNamespace(scope={"state": {"_gemini_oauth_client_id": "cli-oauth-only"}}),
        params={"name": "click", "arguments": {}},
    )
    res_oauth = asyncio.run(guard(ctx_oauth, call_next))
    assert res_oauth.get("structuredContent", {}).get("ok") is False
    assert res_oauth.get("structuredContent", {}).get("code") == "REMOTE_TOOL_FORBIDDEN"
    assert called["next"] == 0

    # 3. Onboarding lookup failure with remote ingress also fails closed.
    class BrokenOnboardingBus:
        def is_remote_principal(self, *, oauth_client_id=None, node_fp=None, raise_on_error=False):
            return None

        def remote_onboarding_active(self):
            raise RuntimeError("io error")

    guard2 = make_room_remote_tool_guard(controls=None, bus=BrokenOnboardingBus())
    res_ob = asyncio.run(guard2(ctx_list, call_next))
    assert res_ob == {"tools": []}
    assert called["next"] == 0


def test_register_room_mcp_tools_raises_if_middleware_unsupported():
    from open_computeruse.room_tools import register_room_mcp_tools

    class NoMiddlewareMcp:
        pass

    def fake_register(*_a, **_kw):
        def _dec(fn):
            return fn
        return _dec

    with pytest.raises(RuntimeError, match="Failed to install room_remote_guard"):
        register_room_mcp_tools(fake_register, mcp=NoMiddlewareMcp(), controls=MagicMock(), state=MagicMock())


def test_unbound_remote_cred_invite_rejected_and_active_member_defense_in_depth(tmp_path: Path):
    from open_computeruse.core import Controls
    from open_computeruse.room_bus import RoomBus, RoomError, REMOTE_INTEROP_DISABLED, close_all_room_buses
    from open_computeruse.state import LocalState

    st = LocalState(folder=tmp_path / "state")
    ctl = Controls(state=st)
    bus = RoomBus(controls=ctl, state=st, start_daemon=False)
    try:
        with bus._tx(write=True) as conn:
            conn.execute("UPDATE interop_config SET allow_remote_interop=1 WHERE id=1")
        created = bus.http_create_room({"title": "sec-room", "allow_remote_members": False})
        room_id = created["room_id"]
        bus.http_remote_allow({"room_id": room_id, "enabled": True, "confirm_remote_context_export": True})

        # Insert an unbound remote credential binding (ingress_scope='remote', NOT in room_remote_principals).
        with bus._tx(write=True) as conn:
            conn.execute(
                """INSERT INTO room_identity_bindings
                   (node_fp, member_key, member_kind, oauth_client_id, ingress_scope, transport_kind, bound_at, last_seen_at)
                   VALUES (?, ?, 'remote', '', 'remote', 'http', 1.0, 1.0)""",
                ("fp_unbound_001", "cred:fp_unbound_001"),
            )

        with pytest.raises(RoomError) as exc_info:
            bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref="cred:fp_unbound_001")
        assert exc_info.value.code == REMOTE_INTEROP_DISABLED
        assert exc_info.value.status_code == 403

        # A revoked remote principal must also be rejected when invited by cred:<fp>.
        bus.upsert_active_remote_principal("cid-revoked", alias="RevokedBot", node_fp="fp_revoked_001")
        with bus._tx(write=True) as conn:
            conn.execute("UPDATE room_remote_principals SET status='revoked' WHERE oauth_client_id='cid-revoked'")
        with pytest.raises(RoomError) as exc_rev:
            bus.manage(_local_user_actor=True, action="invite", room_id=room_id, member_ref="cred:fp_revoked_001")
        assert exc_rev.value.code == REMOTE_INTEROP_DISABLED

        # Defense-in-depth: even if an active remote member row exists directly in room_members,
        # is_remote_principal(node_fp=...) still treats it as active remote so guard isolates it.
        with bus._tx(write=True) as conn:
            conn.execute(
                """INSERT INTO room_members
                   (room_id, member_key, member_kind, role, alias, active, created_at, updated_at)
                   VALUES (?, 'cred:fp_defense_002', 'remote', 'member', 'DefenseBot', 1, 1.0, 1.0)""",
                (room_id,),
            )
        assert bus.is_remote_principal(node_fp="fp_defense_002", raise_on_error=True) == "active"
    finally:
        bus.close()
        close_all_room_buses()
        it = getattr(ctl, "interop", None)
        if it is not None and getattr(it, "_conn", None) is not None:
            it._conn.close()
            it._conn = None


# ---------------------------------------------------------------------------
# Important 4: Claude cloud usage percentage <= 1.0
# ---------------------------------------------------------------------------

def test_claude_cloud_utilization_sub_one_percent_not_misread_as_ratio(tmp_path: Path):
    from open_computeruse.quota_collectors import ClaudeLocalCollector

    claude_home = tmp_path / ".claude"
    claude_home.mkdir()
    (claude_home / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-oat01-test-token"}}),
        encoding="utf-8",
    )

    class StubProbe:
        def __init__(self, payload: dict):
            self.payload = payload

        def fetch_claude_usage(self, _token: str) -> dict:
            return dict(self.payload)

    collector = ClaudeLocalCollector()
    salt = b"unit-test-salt-16"

    # utilization=0.5% -> remaining 99.5% (NOT 50.0%!)
    # utilization=1.0% -> remaining 99.0% and NOT exhausted (NOT 0.0% / exhausted=1!)
    # utilization=0.0% -> remaining 100.0%, not exhausted
    # utilization=100.0% -> remaining 0.0%, exhausted=1
    res = collector.collect(
        member_key="inst:claude-code:test",
        home_path=str(claude_home),
        salt=salt,
        cloud_api_enabled=True,
        cloud_probe=StubProbe({
            "five_hour": {"utilization": 0.5, "resets_at": None},
            "seven_day": {"utilization": 1.0, "resets_at": None},
            "seven_day_opus": {"utilization": 0.0, "resets_at": None},
            "seven_day_sonnet": {"utilization": 100.0, "resets_at": None},
        }),
        now=1700000000.0,
    )
    by_win = {w["window_key"]: w for w in res["windows"]}
    assert by_win["five_hour"]["remaining_pct"] == pytest.approx(99.5)
    assert by_win["five_hour"]["exhausted"] == 0
    assert by_win["seven_day"]["remaining_pct"] == pytest.approx(99.0)
    assert by_win["seven_day"]["exhausted"] == 0
    assert by_win["seven_day_opus"]["remaining_pct"] == pytest.approx(100.0)
    assert by_win["seven_day_opus"]["exhausted"] == 0
    assert by_win["seven_day_sonnet"]["remaining_pct"] == pytest.approx(0.0)
    assert by_win["seven_day_sonnet"]["exhausted"] == 1


# ---------------------------------------------------------------------------
# Important 5: TextSteps._peek whole-window skip + sensitive content checks
# ---------------------------------------------------------------------------

def _make_peek_harness(window: dict, state_payload: dict, *, wgc_error=None):
    from open_computeruse.core import ExecutionError
    from open_computeruse.desktop import ActionRejected
    from open_computeruse.text_step import TextSteps

    class FakeControls:
        active = None

        async def run(self, _name, _level, fn, arg_fn, arg, **_kw):
            try:
                return fn(arg_fn, arg)
            except ActionRejected as exc:
                raise ExecutionError(str(exc)) from exc

    class FakeObserver:
        def _verify_wgc_protection(self, _win, foreground=True):
            if wgc_error is not None:
                raise wgc_error

    class FakeDesktop:
        observer = FakeObserver()
        scopes = SimpleNamespace(enabled=False, valid=lambda _g: True)

        def inspect_state(self, _lease, **_kw):
            return state_payload

    class FakeStep:
        retiring = False
        busy = False
        phase = "planning"
        planner = None
        _guide_pending = None
        _guide_confirmed = None
        lease = "lease-1"
        owner = "bar:test"
        observation_grant = None

        def __init__(self):
            self.window = dict(window)
            self.desktop = FakeDesktop()

        def interrupted(self):
            return False

        def validate(self):
            return None

        def run(self, fn, arg):
            return fn(arg)

    ts = TextSteps(FakeControls())
    task_id = "a" * 32
    ts.active[task_id] = FakeStep()
    return ts, task_id


def test_peek_skips_whole_window_on_password_or_sensitive_content():
    from open_computeruse.windows import WindowsObservationError

    benign_win = {"hwnd": 101, "pid": 42, "title": "Notepad - draft.txt", "process": "notepad.exe"}

    # 1. Password control alongside benign controls & document_text must reject the ENTIRE window.
    ts, tid = _make_peek_harness(
        benign_win,
        {
            "window": dict(benign_win),
            "elements": [
                {"name": "Submit", "control_type": "Button", "password": False, "rect": [1, 2, 3, 4]},
                {"name": "Pin", "control_type": "Edit", "password": True, "rect": [5, 6, 7, 8]},
            ],
            "document_text": "Public heading",
        },
    )
    res_pwd = asyncio.run(ts._peek({"task": tid, "hwnd": 101}))
    assert res_pwd == {"state": "unavailable"}

    # 2. Sensitive document_text (e.g. verification code / secret) rejects the entire window.
    ts_doc, tid_doc = _make_peek_harness(
        benign_win,
        {
            "window": dict(benign_win),
            "elements": [{"name": "OK", "control_type": "Button", "password": False}],
            "document_text": "您的登录验证码为 839201，请勿泄露",
        },
    )
    assert asyncio.run(ts_doc._peek({"task": tid_doc, "hwnd": 101})) == {"state": "unavailable"}

    # 3. Sensitive window title/process rejects before returning anything.
    ts_title, tid_title = _make_peek_harness(
        {"hwnd": 101, "pid": 42, "title": "1Password Vault", "process": "1password.exe"},
        {"window": {"hwnd": 101, "pid": 42, "title": "1Password Vault", "process": "1password.exe"}, "elements": []},
    )
    assert asyncio.run(ts_title._peek({"task": tid_title, "hwnd": 101})) == {"state": "unavailable"}

    # 4. WGC protection rejection fails closed.
    ts_wgc, tid_wgc = _make_peek_harness(
        benign_win,
        {"window": dict(benign_win), "elements": []},
        wgc_error=WindowsObservationError("sensitive_window", "WDA protected"),
    )
    assert asyncio.run(ts_wgc._peek({"task": tid_wgc, "hwnd": 101})) == {"state": "unavailable"}

    # 5. pixels=True is always invalid in read-only peek.
    assert asyncio.run(ts._peek({"task": tid, "hwnd": 101, "pixels": True})) == {"state": "invalid"}

    # 6. Benign window succeeds and returns sanitized controls and document_text.
    ts_ok, tid_ok = _make_peek_harness(
        benign_win,
        {
            "window": dict(benign_win),
            "elements": [{"name": "Save", "control_type": "Button", "password": False, "rect": [10, 20, 80, 50]}],
            "document_text": "Quarterly notes",
        },
    )
    ok_res = asyncio.run(ts_ok._peek({"task": tid_ok, "hwnd": 101}))
    assert ok_res["state"] == "peeked"
    assert ok_res["view"]["title"] == "Notepad - draft.txt"
    assert ok_res["view"]["controls"][0]["name"] == "Save"
    assert ok_res["view"]["visible_text"] == "Quarterly notes"


# ---------------------------------------------------------------------------
# Important 7: Sidekick v4.6 core modules
# ---------------------------------------------------------------------------

def test_voice_stream_verified_sessions_and_stop_words(tmp_path: Path, monkeypatch):
    from open_computeruse import voice_stream as vs

    # 1. verified() hash checks.
    sample = tmp_path / "weight.bin"
    assert vs.verified(sample, "0" * 64) is False
    sample.write_bytes(b"hello-voice")
    good_sha = hashlib.sha256(b"hello-voice").hexdigest()
    assert vs.verified(sample, "0" * 64) is False
    assert vs.verified(sample, good_sha) is True

    # 2. Stub sherpa_onnx + numpy to exercise Stream.feed & Sessions.handle with zero disk persistence.
    class FakeStreamObj:
        def __init__(self):
            self.chunks = 0
            self.finished = False

        def accept_waveform(self, _sr, _samples):
            self.chunks += 1

        def input_finished(self):
            self.finished = True

    class FakeKws:
        def __init__(self, stop_on_chunk=None):
            self.stop_on_chunk = stop_on_chunk
            self._ready = False

        def create_stream(self):
            return FakeStreamObj()

        def is_ready(self, st):
            if st.chunks > 0 and not getattr(st, "_decoded", False):
                return True
            return False

        def decode_stream(self, st):
            st._decoded = True

        def get_result(self, st):
            return "@停" if (self.stop_on_chunk is not None and st.chunks >= self.stop_on_chunk) else ""

    class FakeAsr:
        def __init__(self, results):
            self._results = list(results)
            self._idx = 0

        def create_stream(self):
            return FakeStreamObj()

        def is_ready(self, st):
            return st.chunks > 0 and not getattr(st, "_asr_done", False)

        def decode_stream(self, st):
            st._asr_done = True

        def get_result(self, _st):
            val = self._results[min(self._idx, len(self._results) - 1)]
            self._idx += 1
            return val

    class FakeVad:
        def __init__(self, _cfg, buffer_size_in_seconds=10):
            self._items = []

        def accept_waveform(self, _samples):
            self._items.append(1)

        def empty(self):
            return len(self._items) == 0

        def pop(self):
            self._items.pop(0)

    fake_so = types.ModuleType("sherpa_onnx")
    fake_so.VoiceActivityDetector = FakeVad
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake_so)

    fake_np = types.ModuleType("numpy")
    fake_np.float32 = float
    fake_np.zeros = lambda n, dtype=None: [0.0] * n
    fake_np.concatenate = lambda seq: list(seq[0]) + list(seq[1])

    class _Arr(list):
        def astype(self, _dt):
            return self
        def __truediv__(self, denom):
            return _Arr([x / denom for x in self])

    fake_np.frombuffer = lambda buf, dtype=None: _Arr([0.0] * (len(buf) // 2))
    monkeypatch.setitem(sys.modules, "numpy", fake_np)

    # Reject bad session keys, bad ops, wrong seq, oversized/odd PCM frames.
    sess = vs.Sessions()
    assert sess.handle({"op": "open", "key": "not-32-hex"}) == {"ok": False}
    assert sess.handle({"op": "open", "key": "A" * 32}) == {"ok": False}

    # Inject stub engines to avoid downloading model packs.
    sess.engines = SimpleNamespace(kws=FakeKws(stop_on_chunk=None), asr=FakeAsr(["你好", "停止"]), config=object())
    valid_key = "1" * 32
    assert sess.handle({"op": "open", "key": valid_key, "dictate": True}) == {"ok": True}
    # Wrong seq rejected.
    pcm_ok = base64.b64encode(b"\x00\x00" * 100).decode("ascii")
    assert sess.handle({"op": "frame", "key": valid_key, "seq": 99, "pcm": pcm_ok}) == {"ok": False}
    # Oversized PCM (>2560 bytes) and odd-length PCM raise ValueError.
    with pytest.raises(ValueError, match="bad frame"):
        sess.handle({"op": "frame", "key": valid_key, "seq": 0, "pcm": base64.b64encode(b"\x00" * 2562).decode("ascii")})
    with pytest.raises(ValueError, match="bad frame"):
        sess.handle({"op": "frame", "key": valid_key, "seq": 1, "pcm": base64.b64encode(b"\x00" * 3).decode("ascii")})

    # Normal frame returns dictated text; ASR stop word ("停止") triggers stop and auto-closes stream.
    r1 = sess.handle({"op": "frame", "key": valid_key, "seq": 2, "pcm": pcm_ok})
    assert r1["ok"] is True and r1["text"] == "你好" and r1["boundary"] is True
    r2 = sess.handle({"op": "frame", "key": valid_key, "seq": 3, "pcm": pcm_ok})
    assert r2 == {"ok": True, "stop": True}
    assert valid_key not in sess.streams

    # KWS stop word triggers stop even when dictate=False.
    sess2 = vs.Sessions()
    sess2.engines = SimpleNamespace(kws=FakeKws(stop_on_chunk=1), asr=FakeAsr([""]), config=object())
    k2 = "2" * 32
    assert sess2.handle({"op": "open", "key": k2, "dictate": False}) == {"ok": True}
    assert sess2.handle({"op": "frame", "key": k2, "seq": 0, "pcm": pcm_ok}) == {"ok": True, "stop": True}
    assert k2 not in sess2.streams

    # Audio is never persisted to disk.
    assert [p.name for p in tmp_path.iterdir()] == ["weight.bin"]


def test_sidekick_checkpoint_write_ahead_and_crash_recovery_refusal(tmp_path: Path):
    from open_computeruse.sidekick_checkpoint import Checkpoint

    with pytest.raises(ValueError, match="invalid checkpoint"):
        Checkpoint("../escape", "click", folder=tmp_path)
    with pytest.raises(ValueError, match="invalid checkpoint"):
        Checkpoint("short", "click", folder=tmp_path)

    key = "a1b2c3d4" * 4
    cp = Checkpoint(key, "click", folder=tmp_path)
    assert cp.data["state"] == "new" and cp.data["goal"] == "click"

    # Normal lifecycle: pending -> sent -> verified.
    cp.mark("pending", substep=1)
    assert cp.data["step"] == 1 and cp.data["sent"] == 0

    # Reopening a pending checkpoint MUST fail closed ("previous result unknown").
    with pytest.raises(ValueError, match="previous result unknown"):
        Checkpoint(key, "click", folder=tmp_path)

    cp.mark("sent")
    assert cp.data["sent"] == 1 and cp.data["verified"] == 0
    # Reopening a sent (unverified) checkpoint MUST also fail closed.
    with pytest.raises(ValueError, match="previous result unknown"):
        Checkpoint(key, "click", folder=tmp_path)

    cp.mark("verified")
    assert cp.data["verified"] == 1 and cp.data["state"] == "verified"

    # Reopening after verified succeeds and preserves counters.
    reopened = Checkpoint(key, "click", folder=tmp_path)
    assert reopened.data["verified"] == 1 and reopened.data["sent"] == 1

    # On Windows, persisted checkpoint bytes are DPAPI-protected (not plaintext JSON).
    raw_bytes = (tmp_path / f"{key}.bin").read_bytes()
    if os.name == "nt":
        assert b'"verified"' not in raw_bytes


def test_observation_privacy_sensitive_consent_and_approved_frame(tmp_path: Path, monkeypatch):
    from open_computeruse import observation_privacy as op
    from open_computeruse.desktop import ActionRejected
    from open_computeruse.windows import WindowsObservationError

    # 1. sensitive() checks.
    assert op.sensitive({"password": True, "name": "box"}) is True
    assert op.sensitive({"is_pwd": True}) is True
    assert op.sensitive(["ok", {"nested": "1Password"}]) is True
    assert op.sensitive("请输入登录验证码") is True
    assert op.sensitive("token=ghp_1234567890abcdef1234567890abcdef1234") is True
    assert op.sensitive("Notepad - meeting-notes.txt") is False

    # 2. consent_current() checks against isolated sidekick-settings.json.
    monkeypatch.setattr(op, "default_user_data_dir", lambda: tmp_path)
    rev = "a" * 32
    route = "b" * 32
    assert op.consent_current(rev, route) is False
    assert op.consent_current("bad", route) is False

    settings_path = tmp_path / "sidekick-settings.json"
    settings_path.write_text(
        json.dumps({"Enabled": True, "ImageAllowed": True, "ImageRevision": rev, "ImageRoute": route}),
        encoding="utf-8",
    )
    assert op.consent_current(rev, route) is True
    assert op.consent_current(rev, "c" * 32) is False

    # Revoking ImageAllowed fails closed immediately.
    settings_path.write_text(
        json.dumps({"Enabled": True, "ImageAllowed": False, "ImageRevision": rev, "ImageRoute": route}),
        encoding="utf-8",
    )
    assert op.consent_current(rev, route) is False

    # 3. safe_window() & approved_frame() fail-closed checks.
    settings_path.write_text(
        json.dumps({"Enabled": True, "ImageAllowed": True, "ImageRevision": rev, "ImageRoute": route}),
        encoding="utf-8",
    )

    def make_step(win, tree, ocr_result=None, wgc_err=None):
        class Obs:
            def _verify_wgc_protection(self, _w, foreground=True):
                if wgc_err:
                    raise wgc_err

            def inspect_ui(self, _hwnd, **_kw):
                return tree

            def ocr_image(self, _img, _meta, **_kw):
                return ocr_result

        return SimpleNamespace(
            window=win,
            image_revision=rev,
            planner_id=route,
            desktop=SimpleNamespace(observer=Obs()),
            check=lambda: None,
        )

    clean_win = {"hwnd": 10, "title": "Editor", "process": "editor.exe"}
    clean_tree = {"elements": [{"name": "Run", "password": False}], "truncated": False}

    # Sensitive window title raises ActionRejected.
    with pytest.raises(ActionRejected):
        op.safe_window(make_step({"hwnd": 10, "title": "KeePassXC", "process": "keepassxc.exe"}, clean_tree))

    # WGC protection raises ActionRejected.
    with pytest.raises(ActionRejected):
        op.safe_window(make_step(clean_win, clean_tree, wgc_err=WindowsObservationError("sensitive_window", "wda")))

    # Truncated UIA tree returns False (cannot prove window is free of password fields).
    assert op.safe_window(make_step(clean_win, {"elements": [{"name": "Run"}], "truncated": True})) is False

    # Clean tree + sensitive OCR text raises ActionRejected.
    with pytest.raises(ActionRejected):
        op.approved_frame(
            make_step(clean_win, clean_tree, ocr_result={"words": [{"text": "Master Password:"}], "truncated": False, "detected_lines": 1, "recognized_lines": 1}),
            b"img",
            {},
        )

    # Incomplete OCR recognition returns False.
    assert op.approved_frame(
        make_step(clean_win, clean_tree, ocr_result={"words": [{"text": "Hello"}], "truncated": False, "detected_lines": 5, "recognized_lines": 2}),
        b"img",
        {},
    ) is False

    # Full clean OCR returns True.
    assert op.approved_frame(
        make_step(clean_win, clean_tree, ocr_result={"words": [{"text": "Hello world"}], "truncated": False, "detected_lines": 1, "recognized_lines": 1}),
        b"img",
        {},
    ) is True


def test_whole_desktop_direct_control_and_streaming_preflight(tmp_path: Path, monkeypatch):
    from open_computeruse import oauth as oauth_mod
    from open_computeruse.text_step import Step, desktop_control_current, direct_control_current

    monkeypatch.setattr(oauth_mod, "default_user_data_dir", lambda: tmp_path)
    rev = "d" * 32
    sess = "e" * 32
    cfg = tmp_path / "sidekick-settings.json"

    assert direct_control_current(rev) is False
    assert desktop_control_current(rev, sess) is False

    # Session-scoped whole-desktop direct control requires matching revision AND session id.
    cfg.write_text(
        json.dumps({
            "Enabled": True,
            "DirectControl": True,
            "DirectRevision": rev,
            "DesktopDuration": "session",
            "DesktopSession": sess,
        }),
        encoding="utf-8",
    )
    assert direct_control_current(rev) is True
    assert desktop_control_current(rev, sess) is True
    assert desktop_control_current(rev, "f" * 32) is False
    assert desktop_control_current(rev, "not-hex") is False

    # Always-scoped whole-desktop allows without session match.
    cfg.write_text(
        json.dumps({
            "Enabled": True,
            "DirectControl": True,
            "DirectRevision": rev,
            "DesktopDuration": "always",
        }),
        encoding="utf-8",
    )
    assert desktop_control_current(rev, None) is True

    # Duplicate JSON keys or disabled DirectControl must fail closed.
    cfg.write_text(
        '{"Enabled": true, "DirectControl": false, "DirectControl": true, "DirectRevision": "' + rev + '"}',
        encoding="utf-8",
    )
    assert direct_control_current(rev) is False

    # Oversized settings file (>32KB) rejected.
    cfg.write_text(" " * 33000, encoding="utf-8")
    assert direct_control_current(rev) is False

    # Streaming action preflight (read-only candidate validation & guarded-control detection).
    controls = SimpleNamespace(desktop=SimpleNamespace())
    step = Step(controls, pixels=True)
    step.refs = {
        "e1": {"name": "Save", "automation_id": "btnSave"},
        "e2": {"name": "Delete All", "automation_id": "btnDelete"},
    }
    step.focused = ("focus", 1)
    step.validate = lambda: None
    step.check = lambda: None
    step.focus = lambda: ("focus", 1)

    assert step.preflight("not-json") == {"state": "invalid"}
    assert step.preflight('{"element_ref":"e1"}') == {"state": "checked", "individual_review": False}
    assert step.preflight('{"element_ref":"e2"}') == {"state": "checked", "individual_review": True}
    assert step.preflight('{"click":[500,500]}') == {"state": "checked", "individual_review": True}

    # Focus drift reports stale.
    step.focus = lambda: ("focus", 2)
    assert step.preflight('{"element_ref":"e1"}') == {"state": "stale"}
