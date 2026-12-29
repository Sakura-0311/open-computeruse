"""Stage 2 UI unification tests: collapsible left nav rail, bottom Esc hint bar, Connection Home, Swarm extraction & tray quick actions."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def _strip_cs_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            out.append(text[i : min(j + 1, n)])
            i = j + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def test_stage2_csharp5_syntax_and_zero_drift_contracts():
    for name in ("DesktopApp.UnifiedShell.cs", "DesktopApp.ConnectionHome.cs", "CollaborationView.GroupChat.cs"):
        text = (DESKTOP / name).read_text(encoding="utf-8-sig")
        for tok in ('$"', "nameof(", "?.", "=>"):
            assert tok not in text, f"forbidden C# 5 token {tok!r} in {name}"
        code_only = _strip_cs_comments(text)
        assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", code_only), f"auto-property initializer in {name}"

    shell_text = (DESKTOP / "DesktopApp.UnifiedShell.cs").read_text(encoding="utf-8-sig")
    for nav_key in ("nav.home", "nav.control", "nav.groupchat", "nav.instances", "nav.quota", "nav.sidekick", "nav.plugin", "nav.settings"):
        assert f'"{nav_key}"' in shell_text, f"missing nav i18n key {nav_key}"
    assert "UnifiedNavCollapseButton" in shell_text
    assert "shell.bottom_stop_hint_fmt" in shell_text
    assert "shell.bottom_stop_hint_pending_fmt" in shell_text
    assert "ApplyBackendEmergencyKeyStatus" in shell_text
    assert "stopHotkeyPendingLabel" not in shell_text, "bottom hint must never display unsaved stopHotkeyPendingLabel"
    assert "EnrichUnifiedTrayMenu" in shell_text
    assert '"Swarm"' in shell_text

    home_text = (DESKTOP / "DesktopApp.ConnectionHome.cs").read_text(encoding="utf-8-sig")
    for i18n_key in ("conn.remote_title", "conn.oauth_title", "conn.plugin_title", "conn.instances_title", "conn.quick_group", "conn.restart_service", "quota.not_logged_in", "quota.ls_not_running"):
        assert f'"{i18n_key}"' in home_text, f"missing ConnectionHome i18n key {i18n_key}"
    # Optimization 3: tunnel status must use structured state, never Chinese/English string matching.
    assert 'IndexOf("已连"' not in home_text and 'IndexOf("连接中"' not in home_text

    gc_text = (DESKTOP / "CollaborationView.GroupChat.cs").read_text(encoding="utf-8-sig")
    assert gc_text.count("InitializeUnifiedShell();") == 1


def test_v461_hotfix_ui_contracts():
    home_text = (DESKTOP / "DesktopApp.ConnectionHome.cs").read_text(encoding="utf-8-sig")
    # 1. Mode switch uses ConsoleModeStore constants, never raw "full"/"safe".
    assert "SelectMode(ConsoleModeStore.FullAccessMode)" in home_text
    assert "SelectMode(ConsoleModeStore.SafeMode)" in home_text
    assert 'SelectMode("full")' not in home_text and 'SelectMode("safe")' not in home_text
    # 2. No hardcoded preview port 18790 fallback; reads mcp-endpoint.json.
    assert "18790" not in home_text
    assert "ResolveEndpointFromConfigFile()" in home_text
    # 3. Inline fault alert & Settings hotkey jump button.
    assert "connHeroAlertBanner" in home_text and "conn.go_settings_hotkey" in home_text

    # 4. Implicit CheckBox template centers Box/Tick/Ring with CornerRadius='7'.
    ds_text = (DESKTOP / "DesignSystem.cs").read_text(encoding="utf-8-sig")
    assert "Grid Width='24' Height='24' VerticalAlignment='Center'" in ds_text
    assert "CornerRadius='7'" in ds_text

    # 5. Quota cloud toggle uses DsToggleSwitch + offline hint & theme styling.
    quota_text = (DESKTOP / "CollaborationView.Quota.cs").read_text(encoding="utf-8-sig")
    assert 'SetDynamicStyle(quotaCloudToggleBox, "DsToggleSwitch")' in quota_text
    assert "quotaHubOffline" in quota_text and "quota.hub_offline_hint" in quota_text
    assert "quota.hub_offline_action" in quota_text

    # 6. GroupChat room list collapsible even in empty state + floating expand button.
    gc_uni = (DESKTOP / "CollaborationView.GroupChat.Unified.cs").read_text(encoding="utf-8-sig")
    assert "UnifiedRoomListPanelCollapseButton" in gc_uni
    assert "UnifiedRoomListFloatingExpandButton" in gc_uni
    assert "gc.collapse_room_list_short" in gc_uni and "gc.expand_room_list_short" in gc_uni


@pytest.fixture(scope="module")
def shell_desktop_exe(tmp_path_factory):
    root_exe = ROOT / "opencomputeruse.exe"
    before_sha = hashlib.sha256(root_exe.read_bytes()).hexdigest() if root_exe.is_file() else None
    folder = tmp_path_factory.mktemp("ui_stage2_shell_desktop")
    out = folder / "opencomputeruse.exe"
    comp = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(DESKTOP / "build.ps1"),
            "-OutputPath", str(out),
        ],
        cwd=str(ROOT), capture_output=True, text=True, errors="replace", timeout=240,
    )
    assert comp.returncode == 0, comp.stdout[-5000:] + "\n" + comp.stderr[-2000:]
    assert out.is_file() and out.stat().st_size > 100000
    assert out.resolve() != root_exe.resolve()
    if before_sha is not None:
        assert hashlib.sha256(root_exe.read_bytes()).hexdigest() == before_sha
    return out


SHELL_RUNTIME_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using WinForms = System.Windows.Forms;

static class UnifiedShellRuntimeFixture
{
    static readonly BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;
    static readonly BindingFlags SF = BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public;

    static void Check(bool ok, string msg)
    {
        if (!ok) throw new Exception("CHECK FAILED: " + msg);
    }

    static void SetF(object obj, string name, object val)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field: " + name);
        fi.SetValue(obj, val);
    }

    static object GetF(object obj, string name)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field: " + name);
        return fi.GetValue(obj);
    }

    static void CollectTexts(DependencyObject root, List<string> outTexts)
    {
        if (root == null) return;
        var tb = root as TextBlock;
        if (tb != null && !string.IsNullOrEmpty(tb.Text)) outTexts.Add(tb.Text);
        var btn = root as Button;
        if (btn != null && btn.Content is string) outTexts.Add((string)btn.Content);
        var p = root as Panel;
        if (p != null) { foreach (UIElement c in p.Children) CollectTexts(c, outTexts); return; }
        var bd = root as Border;
        if (bd != null) { CollectTexts(bd.Child, outTexts); return; }
        var cc = root as ContentControl;
        if (cc != null) { CollectTexts(cc.Content as DependencyObject, outTexts); return; }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string asmPath = args[0];
            string stateDir = args[1];
            string viewXamlPath = args[2];
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", stateDir);

            var asm = Assembly.LoadFrom(asmPath);
            var i18nType = asm.GetType("OpenComputerUseDesktop.I18n", true);
            var setLocale = i18nType.GetMethod("SetLocale", SF);
            setLocale.Invoke(null, new object[] { "zh-CN", false });
            var app = Application.Current ?? new Application();
            var themeType = asm.GetType("OpenComputerUseDesktop.DesktopTheme", true);
            var dsType = asm.GetType("OpenComputerUseDesktop.DesignSystem", true);
            themeType.GetMethod("Start", SF).Invoke(null, new object[] { app });

            Window win;
            using (var fs = File.OpenRead(viewXamlPath))
            {
                win = (Window)System.Windows.Markup.XamlReader.Load(fs);
            }
            app.MainWindow = win;
            dsType.GetMethod("Apply", SF).Invoke(null, new object[] { win });

            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView", true);
            var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
            SetF(view, "window", win);
            SetF(view, "settingsNavigationReady", true);
            SetF(view, "collabViewReady", true);
            SetF(view, "collabMatrixCombos", new List<ComboBox>());
            SetF(view, "lastInteropSnapshot", null);
            SetF(view, "roomChatTimer", new DispatcherTimer());
            SetF(view, "roomAllRooms", new List<Dictionary<string, object>>());
            SetF(view, "roomCurrentMembers", new List<Dictionary<string, object>>());
            SetF(view, "roomKindIndexMap", new Dictionary<string, int>(StringComparer.Ordinal));
            SetF(view, "roomKindTotalMap", new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase));
            SetF(view, "roomPendingFiles", new List<Dictionary<string, object>>());
            SetF(view, "roomForcedTargetKeys", new List<string>());
            SetF(view, "roomMessagesBySeq", new Dictionary<long, Dictionary<string, object>>());
            SetF(view, "roomBubbleByMessageId", new Dictionary<string, FrameworkElement>(StringComparer.Ordinal));
            SetF(view, "unifiedNavButtons", new Dictionary<string, Button>(StringComparer.Ordinal));
            SetF(view, "unifiedNavLabels", new Dictionary<string, TextBlock>(StringComparer.Ordinal));
            SetF(view, "unifiedControlTabButtons", new Dictionary<string, Button>(StringComparer.Ordinal));
            SetF(view, "unifiedPluginTabButtons", new Dictionary<string, Button>(StringComparer.Ordinal));
            SetF(view, "unifiedSettingsTabButtons", new Dictionary<string, Button>(StringComparer.Ordinal));
            SetF(view, "connCachedOAuthClients", new List<Dictionary<string, object>>());
            SetF(view, "connPublicUrlMasked", true);
            SetF(view, "connOAuthCodeMasked", true);
            SetF(view, "connOAuthUrlMasked", true);
            SetF(view, "action", win.FindName("ActionButton"));
            SetF(view, "control", win.FindName("ControlButton"));

            var trayMenu = new WinForms.ContextMenuStrip();
            var trayOpen = new WinForms.ToolStripMenuItem("Open");
            var trayExit = new WinForms.ToolStripMenuItem("Exit");
            trayMenu.Items.Add(trayOpen);
            trayMenu.Items.Add(trayExit);
            SetF(view, "trayMenu", trayMenu);
            SetF(view, "trayOpenItem", trayOpen);
            SetF(view, "trayExitItem", trayExit);

            // Seed synthetic agents + quota instances (normal, warn, danger, Claude not_logged_in, AG ls_not_running, estimated).
            var descType = asm.GetType("OpenComputerUseDesktop.LocalAgentDescriptor", true);
            var kindEnum = asm.GetType("OpenComputerUseDesktop.LocalAgentKind", true);
            var agentListType = typeof(List<>).MakeGenericType(descType);
            var agentList = (System.Collections.IList)Activator.CreateInstance(agentListType);

            Action<string, string, string> addAgent = delegate(string kindName, string id, string name)
            {
                var d = Activator.CreateInstance(descType, true);
                descType.GetField("Kind").SetValue(d, Enum.Parse(kindEnum, kindName));
                descType.GetField("Id").SetValue(d, id);
                descType.GetField("DisplayName").SetValue(d, name);
                agentList.Add(d);
            };
            addAgent("Codex", "codex-1", "Codex");
            addAgent("ClaudeCode", "claude-code-1", "Claude Code");
            addAgent("Antigravity", "antigravity-1", "Antigravity");
            addAgent("Cursor", "cursor-1", "Cursor");
            SetF(view, "detectedAgents", agentList);

            var quotaList = new List<Dictionary<string, object>> {
                new Dictionary<string, object> { { "kind", "codex" }, { "member_key", "inst:codex:1" }, { "remaining_pct_worst", 76.0 }, { "is_estimated", false } },
                new Dictionary<string, object> { { "kind", "claude-code" }, { "member_key", "inst:claude-code:1" }, { "collect_status", "not_logged_in" } },
                new Dictionary<string, object> { { "kind", "antigravity" }, { "member_key", "inst:antigravity:1" }, { "collect_status", "ls_not_running" } },
                new Dictionary<string, object> { { "kind", "cursor" }, { "member_key", "inst:cursor:1" }, { "remaining_pct_worst", 8.0 }, { "is_estimated", true } }
            };
            SetF(view, "quotaInstancesList", quotaList);

            // Seed OAuth authorized clients chip list.
            var clients = new List<Dictionary<string, object>> {
                new Dictionary<string, object> { { "client_id", "cid_1" }, { "client_name", "Muse" } },
                new Dictionary<string, object> { { "client_id", "cid_2" }, { "client_name", "ChatGPT" } }
            };
            SetF(view, "connCachedOAuthClients", clients);

            // Mount GroupChat -> StopHotkey -> Quota -> UnifiedShell!
            viewType.GetMethod("InitializeGroupChatRoomView", F).Invoke(view, null);
            Check((bool)GetF(view, "unifiedShellInitialized"), "unifiedShellInitialized == true");

            // 1. Legacy bars collapsed.
            Check(((UIElement)win.FindName("NavStrip")).Visibility == Visibility.Collapsed, "NavStrip collapsed");
            Check(((UIElement)win.FindName("StatusBarStrip")).Visibility == Visibility.Collapsed, "StatusBarStrip collapsed");
            Check(((UIElement)win.FindName("SettingsMenu")).Visibility == Visibility.Collapsed, "SettingsMenu collapsed");
            Check(((UIElement)win.FindName("PinnedControlStrip")).Visibility == Visibility.Collapsed, "PinnedControlStrip collapsed");

            // 2. All 8 nav rail buttons exist.
            string[] routes = new string[] { "Home", "Control", "GroupChat", "Instances", "Quota", "Sidekick", "Plugin", "Settings" };
            foreach (string r in routes)
            {
                Check(win.FindName("UnifiedNavBtn_" + r) is Button, "missing nav button: " + r);
            }

            // 3. Collapse button always visible across ALL 8 routes and toggles width 172 <-> 56.
            var collapseBtn = (Button)win.FindName("UnifiedNavCollapseButton");
            var navCol = (ColumnDefinition)GetF(view, "unifiedNavCol");
            var navLabels = (Dictionary<string, TextBlock>)GetF(view, "unifiedNavLabels");
            var navMethod = viewType.GetMethod("NavigateUnifiedRoute", F);
            Check(navCol.Width.Value == 172.0, "initial nav width 172");
            foreach (string r in routes)
            {
                navMethod.Invoke(view, new object[] { r, null });
                Check(collapseBtn.Visibility == Visibility.Visible, "collapseBtn hidden on route " + r);
            }
            collapseBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(navCol.Width.Value == 56.0, "collapsed nav width 56");
            Check(navLabels["Home"].Visibility == Visibility.Collapsed, "labels collapsed when rail collapsed");
            Check(collapseBtn.Visibility == Visibility.Visible, "collapseBtn still visible when collapsed");
            collapseBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(navCol.Width.Value == 172.0, "expanded nav width restored to 172");
            Check(navLabels["Home"].Visibility == Visibility.Visible, "labels visible when rail expanded");

            // 4. Bottom stop-hotkey hint binds to backend registered key, ignores unsaved drafts, and flags pending restarts.
            var bottomHint = (TextBlock)win.FindName("UnifiedBottomHintText");
            Check(bottomHint != null && bottomHint.Text == "操控进行时按 Esc 退出（可在设置改键）", "default Esc bottom hint: " + (bottomHint != null ? bottomHint.Text : "null"));
            SetF(view, "stopHotkeyPendingLabel", "F12");
            viewType.GetMethod("UpdateUnifiedBottomHintText", F).Invoke(view, null);
            Check(bottomHint.Text == "操控进行时按 Esc 退出（可在设置改键）", "unsaved draft must not alter bottom hint: " + bottomHint.Text);
            var applyEk = viewType.GetMethod("ApplyBackendEmergencyKeyStatus", F);
            var notifySaved = viewType.GetMethod("NotifyStopHotkeyConfigSaved", F);
            applyEk.Invoke(view, new object[] { "Esc", null });
            notifySaved.Invoke(view, new object[] { "F12" });
            Check(bottomHint.Text == "操控进行时按 Esc 退出（新键 F12 重启服务后生效）", "immediate post-save pending hint (zh-CN): " + bottomHint.Text);
            notifySaved.Invoke(view, new object[] { "Esc" });
            Check(bottomHint.Text == "操控进行时按 Esc 退出（可在设置改键）", "cleared pending hint after reset (zh-CN): " + bottomHint.Text);
            applyEk.Invoke(view, new object[] { "Esc", "F12" });
            Check(bottomHint.Text == "操控进行时按 Esc 退出（新键 F12 重启服务后生效）", "pending restart bottom hint (zh-CN): " + bottomHint.Text);
            applyEk.Invoke(view, new object[] { "Ctrl+Shift+Esc", null });
            Check(bottomHint.Text == "操控进行时按 Ctrl+Shift+Esc 退出（可在设置改键）", "active backend hotkey bottom hint: " + bottomHint.Text);
            int beforeStopDlg = (int)GetF(view, "stopHotkeyDialogOpenCount");
            ((Button)GetF(view, "unifiedBottomHintBtn")).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check((int)GetF(view, "stopHotkeyDialogOpenCount") == beforeStopDlg + 1, "bottom hint click opens dedicated stop-hotkey dialog");
            navMethod.Invoke(view, new object[] { "Settings", "Advanced" });
            var stopCard = (Border)GetF(view, "stopHotkeyCard");
            Check(stopCard == null || stopCard.Visibility == Visibility.Collapsed, "stopHotkeyCard stays hidden inside Settings Advanced");

            // 5. Connection Home cards + instance quota badges + OAuth chips.
            navMethod.Invoke(view, new object[] { "Home", null });
            var home = (Grid)win.FindName("UnifiedConnectionHome");
            Check(home != null && home.Visibility == Visibility.Visible, "ConnectionHome visible on Home");
            Check(((UIElement)win.FindName("Hero")).Visibility == Visibility.Collapsed, "legacy Hero collapsed");
            Check(((UIElement)win.FindName("Body")).Visibility == Visibility.Collapsed, "legacy Body collapsed");
            var texts = new List<string>();
            CollectTexts(home, texts);
            string joined = string.Join("|", texts.ToArray());
            foreach (string need in new string[] { "远程连接", "OAuth 授权", "浏览器插件", "已连接 Agent 实例", "一键拉群", "重启服务", "76%", "未登录", "LS未运行", "~8%", "Muse", "ChatGPT", "撤销" })
            {
                Check(joined.Contains(need), "ConnectionHome missing text: " + need);
            }

            // 6. Control -> Swarm extracted cleanly, legacy collab header hidden.
            navMethod.Invoke(view, new object[] { "Control", "Swarm" });
            var swarmPage = (StackPanel)win.FindName("SettingsSwarmPage");
            var collabPage = (StackPanel)win.FindName("SettingsCollaborationPage");
            Check(swarmPage.Visibility == Visibility.Visible, "Swarm page visible under Control");
            Check(((UIElement)collabPage.Children[0]).Visibility == Visibility.Collapsed, "legacy collab header hidden under Control/Swarm");

            // 7. Quota route collapses GroupChat left room list & shows quotaOverviewHost.
            navMethod.Invoke(view, new object[] { "Quota", null });
            var roomRoot = (Grid)win.FindName("roomChatRoot");
            var mainGrid = (Grid)roomRoot.Children[0];
            Check(mainGrid.ColumnDefinitions[0].Width.Value == 0.0, "room list col collapsed on Quota route");
            Check(((Grid)win.FindName("quotaOverviewHost")).Visibility == Visibility.Visible, "quotaOverviewHost visible on Quota");

            // Returning to GroupChat restores left room list & hides quotaOverviewHost.
            navMethod.Invoke(view, new object[] { "GroupChat", null });
            Check(mainGrid.ColumnDefinitions[0].Width.IsAuto, "room list col restored on GroupChat");
            Check(((Grid)win.FindName("quotaOverviewHost")).Visibility == Visibility.Collapsed, "quotaOverviewHost hidden on GroupChat");

            // 8. Plugin route switches Tabs <-> Isolated.
            navMethod.Invoke(view, new object[] { "Plugin", "Tabs" });
            Check(((StackPanel)win.FindName("SettingsPluginPage")).Visibility == Visibility.Visible, "Plugin Tabs visible");
            navMethod.Invoke(view, new object[] { "Plugin", "Isolated" });
            Check(((StackPanel)win.FindName("SettingsIsolatedPage")).Visibility == Visibility.Visible, "Plugin Isolated visible");

            // 9. Tray quick actions enrich menu cleanly without losing Open/Exit.
            viewType.GetMethod("EnrichUnifiedTrayMenu", F).Invoke(view, null);
            var trayTexts = new List<string>();
            foreach (WinForms.ToolStripItem it in trayMenu.Items)
            {
                if (!string.IsNullOrEmpty(it.Text)) trayTexts.Add(it.Text);
            }
            string trayJoined = string.Join("|", trayTexts.ToArray());
            Check(trayMenu.Items.Contains(trayOpen) && trayMenu.Items.Contains(trayExit), "tray preserves Open/Exit");
            foreach (string need in new string[] { "打开群聊", "打开额度总览", "打开伴行", "MCP" })
            {
                Check(trayJoined.Contains(need), "tray missing quick item: " + need + " in " + trayJoined);
            }

            // 10. Verify en-US localization on bottom hint (active + pending restart) & ConnectionHome (no hardcoded Chinese leak).
            setLocale.Invoke(null, new object[] { "en-US", false });
            applyEk.Invoke(view, new object[] { "Esc", "F12" });
            Check(bottomHint.Text == "Press Esc to stop control (new key F12 takes effect after restart)", "en-US pending bottom hint mismatch: " + bottomHint.Text);
            applyEk.Invoke(view, new object[] { "Ctrl+Shift+Esc", null });
            Check(bottomHint.Text == "Press Ctrl+Shift+Esc to stop control (rebind in Settings)", "en-US bottom hint mismatch: " + bottomHint.Text);
            viewType.GetMethod("RefreshConnectionHomeUi", F).Invoke(view, null);
            var enTexts = new List<string>();
            CollectTexts(home, enTexts);
            string enJoined = string.Join("|", enTexts.ToArray());
            Check(enJoined.Contains("Not logged in"), "en-US ConnectionHome missing 'Not logged in': " + enJoined);
            Check(enJoined.Contains("LS not running"), "en-US ConnectionHome missing 'LS not running': " + enJoined);
            Check(enJoined.Contains("Revoke"), "en-US ConnectionHome missing 'Revoke': " + enJoined);
            Check(enJoined.Contains("Standard Tunnel"), "en-US ConnectionHome missing 'Standard Tunnel': " + enJoined);
            setLocale.Invoke(null, new object[] { "zh-CN", false });

            // Stop timer cleanly.
            var timer = (DispatcherTimer)GetF(view, "unifiedSyncTimer");
            if (timer != null) timer.Stop();
            var roomTimer = (DispatcherTimer)GetF(view, "roomChatTimer");
            if (roomTimer != null) roomTimer.Stop();

            Console.WriteLine("PASS Stage 2 unified shell, collapsible rail, Connection Home, Swarm extraction & tray checks");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}
'''


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_stage2_temp_wpf_build_and_runtime_shell_e2e(shell_desktop_exe, tmp_path):
    wpf = CSC.parent / "WPF"
    state_dir = tmp_path / "shell_state"
    state_dir.mkdir()

    cs = tmp_path / "UnifiedShellRuntimeFixture.cs"
    exe = tmp_path / "UnifiedShellRuntimeFixture.exe"
    cs.write_text(SHELL_RUNTIME_HARNESS, encoding="utf-8")

    comp = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            f"/out:{exe}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            str(cs),
        ],
        capture_output=True, text=True, errors="replace", timeout=40,
    )
    assert comp.returncode == 0, comp.stdout + comp.stderr

    run = subprocess.run(
        [str(exe), str(shell_desktop_exe), str(state_dir), str(DESKTOP / "View.xaml")],
        capture_output=True, text=True, errors="replace", timeout=60,
        env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state_dir)),
    )
    assert run.returncode == 0, run.stdout + "\n" + run.stderr
    assert "PASS Stage 2 unified shell" in run.stdout
