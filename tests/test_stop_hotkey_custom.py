"""Tests for customizable emergency stop hotkey (Python config + C# 5 WPF card)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from open_computeruse import __main__ as launcher, approval
from open_computeruse.stop_hotkey_config import (
    DEFAULT_STOP_LABEL,
    DEFAULT_STOP_MODIFIERS,
    DEFAULT_STOP_VK,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    load_stop_hotkey_config,
    parse_hotkey_spec,
    probe_hotkey_conflict,
    reset_stop_hotkey_config,
    resolve_stop_hotkey_kwargs,
    resolve_stop_hotkey_label,
    save_stop_hotkey_config,
    stop_hotkey_config_path,
)

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def test_default_esc_and_parse_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("OCU_STOP_HOTKEY_FILE", str(tmp_path / "stop-hotkey.json"))
    assert load_stop_hotkey_config() is None
    assert resolve_stop_hotkey_kwargs() is None
    assert resolve_stop_hotkey_label("Esc") == "Esc"

    mods, vk, label = parse_hotkey_spec("Ctrl+Shift+Esc")
    assert mods == (MOD_NOREPEAT | MOD_CONTROL | MOD_SHIFT)
    assert vk == 0x1B
    assert label == "Ctrl+Shift+Esc"

    with pytest.raises(ValueError):
        parse_hotkey_spec("Ctrl")
    with pytest.raises(ValueError):
        parse_hotkey_spec("")


def test_conflict_detection_and_force_save_never_errors(tmp_path, monkeypatch):
    cfg_file = tmp_path / "stop-hotkey.json"
    monkeypatch.setenv("OCU_STOP_HOTKEY_FILE", str(cfg_file))

    # 1. System reserved shortcut Ctrl+C triggers conflict warning.
    p_sys = probe_hotkey_conflict(MOD_CONTROL | MOD_NOREPEAT, ord("C"), label="Ctrl+C", state_dir=tmp_path, win32_probe=lambda m, v: True)
    assert p_sys["conflict"] is True and p_sys["can_force"] is True

    # 2. OCU nav shortcut Ctrl+1 triggers conflict warning.
    p_nav = probe_hotkey_conflict(MOD_CONTROL | MOD_NOREPEAT, ord("1"), label="Ctrl+1", state_dir=tmp_path, win32_probe=lambda m, v: True)
    assert p_nav["conflict"] is True

    # 3. Occupied hotkey via Win32 probe.
    p_occ = probe_hotkey_conflict(MOD_ALT | MOD_NOREPEAT, 0x7B, label="Alt+F12", state_dir=tmp_path, win32_probe=lambda m, v: False)
    assert p_occ["conflict"] is True and p_occ["severity"] == "occupied"

    # 4. Non-forced save with conflict asks confirmation without raising.
    s_ask = save_stop_hotkey_config(MOD_ALT | MOD_NOREPEAT, 0x7B, "Alt+F12", force=False, state_dir=tmp_path, win32_probe=lambda m, v: False)
    assert s_ask["ok"] is True and s_ask["saved"] is False and s_ask["needs_confirm"] is True
    assert not cfg_file.exists()

    # 5. Forced save succeeds cleanly with zero error even under conflict!
    s_force = save_stop_hotkey_config(MOD_ALT | MOD_NOREPEAT, 0x7B, "Alt+F12", force=True, state_dir=tmp_path, win32_probe=lambda m, v: False)
    assert s_force["ok"] is True and s_force["saved"] is True and s_force["forced"] is True
    assert cfg_file.is_file()
    loaded = load_stop_hotkey_config(tmp_path)
    assert loaded["label"] == "Alt+F12" and loaded["force"] is True
    assert resolve_stop_hotkey_label("Esc", tmp_path) == "Alt+F12"

    # 6. Reset restores default Esc.
    reset_stop_hotkey_config(tmp_path)
    assert load_stop_hotkey_config(tmp_path) is None
    assert resolve_stop_hotkey_label("Esc", tmp_path) == "Esc"


def test_sidekick_voice_hotkey_conflict_detected(tmp_path, monkeypatch):
    monkeypatch.setenv("OCU_STOP_HOTKEY_FILE", str(tmp_path / "stop-hotkey.json"))
    (tmp_path / "sidekick-voice.json").write_text(json.dumps({
        "hotkey_enabled": True,
        "hotkey_modifiers": MOD_CONTROL | MOD_ALT,
        "hotkey_vk": ord("V"),
        "hotkey_label": "Ctrl+Alt+V",
    }), encoding="utf-8")
    p = probe_hotkey_conflict(MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("V"), label="Ctrl+Alt+V", state_dir=tmp_path, win32_probe=lambda m, v: True)
    assert p["conflict"] is True
    assert any("伴行语音" in r for r in p["reasons"])


def test_main_stop_hotkey_kwargs_preserve_default_and_apply_custom(tmp_path, monkeypatch):
    cfg_file = tmp_path / "stop-hotkey.json"
    monkeypatch.setenv("OCU_STOP_HOTKEY_FILE", str(cfg_file))
    # Default: None -> __main__.py passes exact legacy arguments.
    assert resolve_stop_hotkey_kwargs(tmp_path, full_access=True) is None
    # Custom: returns exact kwargs dict for StopHotkey.
    save_stop_hotkey_config(MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x1B, "Ctrl+Shift+Esc", force=True, state_dir=tmp_path, win32_probe=lambda m, v: True)
    kw = resolve_stop_hotkey_kwargs(tmp_path, full_access=True)
    assert kw == {"modifiers": MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, "virtual_key": 0x1B, "label": "Ctrl+Shift+Esc"}


def test_stop_hotkey_csharp5_syntax_contract():
    cs_path = ROOT / "desktop" / "DesktopApp.StopHotkey.cs"
    assert cs_path.is_file()
    text = cs_path.read_text(encoding="utf-8")
    for tok in ('$"', "nameof(", "?.", "=>"):
        assert tok not in text, f"forbidden C#5 token {tok!r} in DesktopApp.StopHotkey.cs"
    assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", text)
    assert "SettingsAdvancedPage" in text
    assert "InitializeStopHotkeySettings" in text
    assert "仍要强行修改" in text
    assert "StopHotkeyRegister" in text
    assert "StopHotkeyUnregister" in text


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_stop_hotkey_temp_wpf_build_and_runtime_force_save(tmp_path):
    exe_out = tmp_path / "ocu-stop-hotkey-test.exe"
    build = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "desktop" / "build.ps1"), "-OutputPath", str(exe_out)],
        capture_output=True, text=True, errors="replace", timeout=120,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    assert exe_out.is_file()

    cfg_file = tmp_path / "stop-hotkey.json"
    harness_cs = tmp_path / "StopHotkeyHarness.cs"
    harness_exe = tmp_path / "StopHotkeyHarness.exe"
    harness_cs.write_text(r'''
using System;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;

static class StopHotkeyHarness
{
    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string exePath = args[0];
            string cfgPath = args[1];
            Environment.SetEnvironmentVariable("OCU_STOP_HOTKEY_FILE", cfgPath);
            var asm = Assembly.LoadFrom(exePath);
            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView", true);
            const BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;

            var win = new Window();
            var advPage = new StackPanel { Name = "SettingsAdvancedPage" };
            var themeCard = new Border { Name = "ThemeCard" };
            advPage.Children.Add(themeCard);
            var ns = new NameScope();
            NameScope.SetNameScope(win, ns);
            ns.RegisterName("SettingsAdvancedPage", advPage);
            ns.RegisterName("ThemeCard", themeCard);
            win.Content = advPage;

            var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
            viewType.GetField("window", F).SetValue(view, win);

            // Force probe to report occupied conflict.
            Func<uint, uint, bool> busyProbe = delegate(uint m, uint v) { return false; };
            viewType.GetField("stopHotkeyWin32ProbeOverride", F).SetValue(view, busyProbe);

            viewType.GetMethod("InitializeStopHotkeySettings", F).Invoke(view, null);
            if (advPage.Children.Count != 2) throw new Exception("card not mounted in SettingsAdvancedPage");

            var saveMethod = viewType.GetMethod("SaveStopHotkeyCore", F);
            // 1) non-force with conflict -> needsConfirm=true, returns false, no exception
            object[] a1 = new object[] { 0x4001u, 0x7Bu, "Alt+F12", false, null, false, false };
            bool r1 = (bool)saveMethod.Invoke(view, a1);
            if (r1 || !(bool)a1[5] || !(bool)a1[6]) throw new Exception("expected conflict needsConfirm");

            // 2) force=true with conflict -> returns true, writes config, zero exception!
            object[] a2 = new object[] { 0x4001u, 0x7Bu, "Alt+F12", true, null, false, false };
            bool r2 = (bool)saveMethod.Invoke(view, a2);
            if (!r2 || !(bool)a2[5]) throw new Exception("expected force save ok with conflict flag");
            if (!File.Exists(cfgPath)) throw new Exception("config file not created");

            Console.WriteLine("PASS StopHotkey WPF runtime checks");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
''', encoding="utf-8")

    wpf = CSC.parent / "WPF"
    comp = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            f"/out:{harness_exe}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            str(harness_cs),
        ],
        capture_output=True, text=True, errors="replace", timeout=40,
    )
    assert comp.returncode == 0, comp.stdout + comp.stderr
    run = subprocess.run([str(harness_exe), str(exe_out), str(cfg_file)], capture_output=True, text=True, errors="replace", timeout=40)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "PASS StopHotkey WPF runtime checks" in run.stdout
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["label"] == "Alt+F12" and saved["force"] is True


def test_legacy_v450_esc_owner_mutex_fallback_on_default_path_only(tmp_path):
    from open_computeruse import approval

    sys_default = approval._system_default_broadcast_path()
    hk_default = approval.StopHotkey(lambda: None, broadcast_path=sys_default)
    names_default = hk_default._owner_mutex_names()
    assert names_default[0] == hk_default._owner_mutex_name()
    assert approval._OWNER_MUTEX_PREFIX in names_default

    # Custom broadcast path (isolated test/state dir) must NOT fall back to legacy global mutex.
    hk_custom = approval.StopHotkey(lambda: None, broadcast_path=tmp_path / "isolated-esc.json")
    assert hk_custom._owner_mutex_names() == (hk_custom._owner_mutex_name(),)

    # Custom hotkey (non-Esc) must NOT fall back to legacy Esc mutex either.
    hk_rebound = approval.StopHotkey(
        lambda: None,
        modifiers=0x4002,
        virtual_key=0x7B,
        label="Ctrl+F12",
        broadcast_path=sys_default,
    )
    assert hk_rebound._owner_mutex_names() == (hk_rebound._owner_mutex_name(),)
