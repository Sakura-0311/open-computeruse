"""Customizable emergency stop hotkey config & conflict probe (0 changes to approval.py).

Supports:
- Defaulting strictly to ``Esc`` (``modifiers=0x4000, virtual_key=0x1B, label="Esc"``).
- Parsing/formatting single safe keys (``Esc``, ``F1``-``F12``, ``Pause``, ``ScrollLock``)
  and modifier combos (``Ctrl``, ``Alt``, ``Shift`` + key).
- Non-destructive conflict detection against OS/common shortcuts, OCU nav shortcuts,
  Sidekick voice hotkey, and live Win32 ``RegisterHotKey`` probe.
- Force override (``force=True``) saves cleanly without raising or returning errors.
"""
from __future__ import annotations

import ctypes
import json
import os
import secrets
from pathlib import Path
from typing import Any, Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

DEFAULT_STOP_MODIFIERS = MOD_NOREPEAT
DEFAULT_STOP_VK = 0x1B
DEFAULT_STOP_LABEL = "Esc"

HOTKEY_CONFIG_ENV = "OCU_STOP_HOTKEY_FILE"
_PROBE_HOTKEY_ID = 0x5354

_KEY_TO_VK: dict[str, int] = {
    "esc": 0x1B,
    "escape": 0x1B,
    "pause": 0x13,
    "scrolllock": 0x91,
    "scroll": 0x91,
    "break": 0x03,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "space": 0x20,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(c): c for c in range(ord("a"), ord("z") + 1)},
    **{str(i): ord(str(i)) for i in range(10)},
}
# Correct uppercase ASCII virtual-key codes for A-Z.
for _ch in range(ord("A"), ord("Z") + 1):
    _KEY_TO_VK[chr(_ch).lower()] = _ch

_VK_TO_NAME: dict[int, str] = {
    0x1B: "Esc",
    0x13: "Pause",
    0x91: "ScrollLock",
    0x2D: "Insert",
    0x2E: "Delete",
    0x24: "Home",
    0x23: "End",
    0x21: "PageUp",
    0x22: "PageDown",
    0x20: "Space",
    **{0x6F + i: f"F{i}" for i in range(1, 13)},
    **{c: chr(c) for c in range(ord("A"), ord("Z") + 1)},
    **{ord(str(i)): str(i) for i in range(10)},
}

_MOD_ONLY_VKS = frozenset({0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5})

_OS_RESERVED_COMBOS: dict[tuple[int, int], str] = {
    (MOD_CONTROL, ord("C")): "系统常用复制快捷键 Ctrl+C",
    (MOD_CONTROL, ord("V")): "系统常用粘贴快捷键 Ctrl+V",
    (MOD_CONTROL, ord("X")): "系统常用剪切快捷键 Ctrl+X",
    (MOD_CONTROL, ord("Z")): "系统常用撤销快捷键 Ctrl+Z",
    (MOD_CONTROL, ord("Y")): "系统常用重做快捷键 Ctrl+Y",
    (MOD_CONTROL, ord("A")): "系统常用全选快捷键 Ctrl+A",
    (MOD_CONTROL, ord("S")): "系统常用保存快捷键 Ctrl+S",
    (MOD_CONTROL, ord("W")): "系统常用关闭标签页快捷键 Ctrl+W",
    (MOD_CONTROL, ord("T")): "系统常用新建标签页快捷键 Ctrl+T",
    (MOD_ALT, 0x73): "系统关闭窗口快捷键 Alt+F4",
    (MOD_CONTROL | MOD_ALT, 0x2E): "系统安全注意力序列 Ctrl+Alt+Del",
    (MOD_WIN, ord("L")): "系统锁屏快捷键 Win+L",
    **{(MOD_CONTROL, ord(str(i))): f"OCU 导航标签页快捷键 Ctrl+{i}" for i in range(1, 8)},
}


def stop_hotkey_config_path(state_dir: str | Path | None = None) -> Path:
    override = os.environ.get(HOTKEY_CONFIG_ENV, "").strip()
    if override:
        return Path(override)
    if state_dir is not None:
        return Path(state_dir) / "stop-hotkey.json"
    env_state = os.environ.get("GEMINI_MCP_STATE_DIR", "").strip()
    if env_state:
        return Path(env_state) / "stop-hotkey.json"
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
    return base / "OpenComputerUse" / "stop-hotkey.json"


def format_hotkey_label(modifiers: int, virtual_key: int) -> str:
    parts: list[str] = []
    if modifiers & MOD_CONTROL:
        parts.append("Ctrl")
    if modifiers & MOD_ALT:
        parts.append("Alt")
    if modifiers & MOD_SHIFT:
        parts.append("Shift")
    if modifiers & MOD_WIN:
        parts.append("Win")
    key_name = _VK_TO_NAME.get(int(virtual_key), f"VK_0x{int(virtual_key):02X}")
    parts.append(key_name)
    return "+".join(parts)


def parse_hotkey_spec(spec: str) -> tuple[int, int, str]:
    """Parse a human-readable hotkey string into ``(modifiers_with_norepeat, vk, label)``."""
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("快捷键不能为空。")
    tokens = [t.strip() for t in raw.replace(" ", "").split("+") if t.strip()]
    if not tokens:
        raise ValueError("快捷键格式无效。")
    mods = MOD_NOREPEAT
    key_tok = ""
    for tok in tokens:
        low = tok.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low in ("alt", "menu"):
            mods |= MOD_ALT
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("win", "meta", "super"):
            mods |= MOD_WIN
        else:
            if key_tok:
                raise ValueError(f"快捷键不能包含多个主键: {raw}")
            key_tok = low
    if not key_tok or key_tok not in _KEY_TO_VK:
        raise ValueError(f"不支持的按键: {key_tok or raw}")
    vk = _KEY_TO_VK[key_tok]
    if vk in _MOD_ONLY_VKS:
        raise ValueError("不能仅使用修饰键作为停止键。")
    return mods, vk, format_hotkey_label(mods, vk)


def load_stop_hotkey_config(state_dir: str | Path | None = None) -> dict[str, Any] | None:
    path = stop_hotkey_config_path(state_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        mods = int(data["modifiers"]) | MOD_NOREPEAT
        vk = int(data["virtual_key"])
    except (KeyError, TypeError, ValueError):
        return None
    if vk <= 0 or vk > 0xFE or vk in _MOD_ONLY_VKS:
        return None
    label = str(data.get("label") or format_hotkey_label(mods, vk)).strip()
    if not label:
        label = format_hotkey_label(mods, vk)
    return {
        "modifiers": mods,
        "virtual_key": vk,
        "label": label,
        "force": bool(data.get("force", False)),
    }


def resolve_stop_hotkey_kwargs(state_dir: str | Path | None = None, *, full_access: bool = False) -> dict[str, Any] | None:
    """Return ``None`` when no custom config exists so callers keep exact default args."""
    _ = full_access
    cfg = load_stop_hotkey_config(state_dir)
    if cfg is None:
        return None
    # Treat explicit default Esc as unchanged default when not customized.
    return {
        "modifiers": int(cfg["modifiers"]),
        "virtual_key": int(cfg["virtual_key"]),
        "label": str(cfg["label"]),
    }


def resolve_stop_hotkey_label(default_label: str, state_dir: str | Path | None = None) -> str:
    cfg = load_stop_hotkey_config(state_dir)
    if cfg is None:
        return default_label
    return str(cfg["label"])


def _default_win32_probe(modifiers: int, virtual_key: int) -> bool:
    """Return True if hotkey is currently free (probe register succeeds), False if occupied."""
    if os.name != "nt":
        return True
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ok = bool(user32.RegisterHotKey(None, _PROBE_HOTKEY_ID, int(modifiers) | MOD_NOREPEAT, int(virtual_key)))
        if ok:
            try:
                user32.UnregisterHotKey(None, _PROBE_HOTKEY_ID)
            except Exception:
                pass
            return True
        return False
    except Exception:
        return True


def _check_sidekick_voice_conflict(modifiers: int, virtual_key: int, state_dir: str | Path | None) -> str | None:
    base = Path(state_dir) if state_dir is not None else stop_hotkey_config_path(state_dir).parent
    vp = base / "sidekick-voice.json"
    if not vp.is_file():
        return None
    try:
        data = json.loads(vp.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("hotkey_enabled"):
            return None
        v_mod = int(data.get("hotkey_modifiers") or 0) & ~MOD_NOREPEAT
        v_vk = int(data.get("hotkey_vk") or 0)
        if v_vk == int(virtual_key) and v_mod == (int(modifiers) & ~MOD_NOREPEAT):
            return f"与伴行语音快捷键 {data.get('hotkey_label') or ''} 冲突"
    except Exception:
        return None
    return None


def probe_hotkey_conflict(
    modifiers: int,
    virtual_key: int,
    *,
    label: str = "",
    state_dir: str | Path | None = None,
    active_hotkey: tuple[int, int] | None = None,
    win32_probe: Callable[[int, int], bool] | None = None,
) -> dict[str, Any]:
    mods_clean = int(modifiers) & ~MOD_NOREPEAT
    vk = int(virtual_key)
    eff_label = label or format_hotkey_label(int(modifiers) | MOD_NOREPEAT, vk)
    reasons: list[str] = []
    severity = "none"

    reserved = _OS_RESERVED_COMBOS.get((mods_clean, vk))
    if reserved:
        reasons.append(reserved)
        severity = "warning"

    voice_msg = _check_sidekick_voice_conflict(int(modifiers), vk, state_dir)
    if voice_msg:
        reasons.append(voice_msg)
        severity = "warning"

    same_as_active = (
        active_hotkey is not None
        and (int(active_hotkey[0]) & ~MOD_NOREPEAT) == mods_clean
        and int(active_hotkey[1]) == vk
    )
    if not same_as_active:
        probe_fn = win32_probe if win32_probe is not None else _default_win32_probe
        if not probe_fn(int(modifiers) | MOD_NOREPEAT, vk):
            reasons.append("该热键当前已被系统或其他程序占用")
            severity = "occupied"

    conflict = bool(reasons)
    msg = f"检测到冲突（{'；'.join(reasons)}），你仍可选择强行修改。" if conflict else f"{eff_label} 当前未检测到冲突。"
    return {
        "ok": True,
        "conflict": conflict,
        "severity": severity,
        "label": eff_label,
        "reasons": reasons,
        "message": msg,
        "can_force": True,
    }


def save_stop_hotkey_config(
    modifiers: int,
    virtual_key: int,
    label: str | None = None,
    *,
    force: bool = False,
    state_dir: str | Path | None = None,
    active_hotkey: tuple[int, int] | None = None,
    win32_probe: Callable[[int, int], bool] | None = None,
) -> dict[str, Any]:
    """Save custom stop hotkey. Conflicts prompt unless ``force=True``, which saves with zero error."""
    mods_full = int(modifiers) | MOD_NOREPEAT
    vk = int(virtual_key)
    eff_label = (label or format_hotkey_label(mods_full, vk)).strip()
    probe = probe_hotkey_conflict(
        mods_full, vk, label=eff_label, state_dir=state_dir,
        active_hotkey=active_hotkey, win32_probe=win32_probe,
    )
    if probe["conflict"] and not force:
        return {
            "ok": True,
            "saved": False,
            "needs_confirm": True,
            "forced": False,
            "conflict": True,
            "severity": probe["severity"],
            "reasons": probe["reasons"],
            "message": probe["message"],
            "label": eff_label,
            "modifiers": mods_full,
            "virtual_key": vk,
        }

    path = stop_hotkey_config_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "modifiers": mods_full,
        "virtual_key": vk,
        "label": eff_label,
        "force": bool(force),
    }
    tmp = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return {
        "ok": True,
        "saved": True,
        "needs_confirm": False,
        "forced": bool(force and probe["conflict"]),
        "conflict": bool(probe["conflict"]),
        "severity": probe["severity"],
        "reasons": probe["reasons"],
        "warning": probe["message"] if probe["conflict"] else "",
        "message": (f"已强行保存停止键 {eff_label}（重启服务后生效）。" if (force and probe["conflict"]) else f"已保存停止键 {eff_label}（重启服务后生效）。"),
        "label": eff_label,
        "modifiers": mods_full,
        "virtual_key": vk,
        "restart_required": True,
    }


def reset_stop_hotkey_config(state_dir: str | Path | None = None) -> dict[str, Any]:
    path = stop_hotkey_config_path(state_dir)
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
    return {
        "ok": True,
        "saved": True,
        "label": DEFAULT_STOP_LABEL,
        "modifiers": DEFAULT_STOP_MODIFIERS,
        "virtual_key": DEFAULT_STOP_VK,
        "restart_required": True,
    }
