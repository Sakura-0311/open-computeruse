"""Stages 3-6 UI unification tests: Group Chat, Per-Instance Cards, Dual-Window Quota, Settings 2x2, Logs & 9-Locale I18n."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from open_computeruse.core import Controls
from open_computeruse.room_admin import room_admin_dispatch
from open_computeruse.room_bus import close_all_room_buses, get_room_bus
from open_computeruse.state import LocalState

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")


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


def test_backend_room_tasks_and_summaries_admin_routes(tmp_path):
    close_all_room_buses()
    state = LocalState(tmp_path)
    controls = Controls(state)
    try:
        bus = get_room_bus(controls)
        created = bus.http_create_room({"title": "Stage3 Admin Test"})
        rid = created.get("room_id") or created["room"]["room_id"]
        # Seed a task row and a summary row directly to verify read-only admin routes.
        with bus._tx(write=True) as conn:
            conn.execute(
                "INSERT INTO room_messages (id, room_id, seq, sender_member_key, sender_kind, msg_type, visibility, text, created_at) "
                "VALUES ('m_del_1', ?, 99, 'local_user', 'local_user', 'delegate', 'targeted', 'Run unit tests', 1782000000.0)",
                (rid,),
            )
            conn.execute(
                "INSERT INTO room_task_states (message_id, assignee_member_key, room_id, state, updated_at) "
                "VALUES ('m_del_1', 'inst:codex:p1', ?, 'in_progress', 1782000001.0)",
                (rid,),
            )
            conn.execute(
                "INSERT INTO room_context_summaries (segment_id, room_id, scope, start_seq, end_seq, summary_text, token_estimate, source, created_at) "
                "VALUES ('seg_1', ?, 'public_room', 1, 10, 'Summary of messages 1..10', 42, 'extractive', 1782000002.0)",
                (rid,),
            )

        status_t, resp_t = room_admin_dispatch("room/tasks", {"room_id": rid}, controls=controls, state=state)
        assert status_t == 200 and resp_t["ok"] is True
        assert len(resp_t["tasks"]) == 1
        assert resp_t["tasks"][0]["state"] == "in_progress"
        assert resp_t["tasks"][0]["assignee_member_key"] == "inst:codex:p1"

        status_s, resp_s = room_admin_dispatch("room/summaries", {"room_id": rid}, controls=controls, state=state)
        assert status_s == 200 and resp_s["ok"] is True
        assert len(resp_s["summaries"]) == 1
        assert resp_s["summaries"][0]["summary_text"] == "Summary of messages 1..10"
        assert resp_s["summaries"][0]["token_estimate"] == 42
    finally:
        close_all_room_buses()


def test_stages3_to_6_csharp5_syntax_and_i18n_cleanup_contracts():
    cs_files = (
        "CollaborationView.GroupChat.Unified.cs",
        "DesktopApp.InstancesUnified.cs",
        "CollaborationView.Quota.Unified.cs",
        "DesktopApp.SettingsUnified.cs",
        "DesktopApp.UnifiedShell.cs",
    )
    for name in cs_files:
        text = (DESKTOP / name).read_text(encoding="utf-8-sig")
        for tok in ('$"', "nameof(", "?.", "=>"):
            assert tok not in text, f"forbidden C# 5 token {tok!r} in {name}"
        code_only = _strip_cs_comments(text)
        assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", code_only), f"auto-property initializer in {name}"

    # Stage 6: View.xaml has zero remaining Chinese attribute defaults.
    xaml = (DESKTOP / "View.xaml").read_text(encoding="utf-8")
    cn_attrs = re.findall(r'([A-Za-z0-9_.:]+)="([^"]*[\u4e00-\u9fff][^"]*)"', xaml)
    assert cn_attrs == [], f"remaining Chinese attributes in View.xaml: {cn_attrs[:5]}"

    # Stage 6: All 9 locales have identical key sets, no BOM, new Stage 1-5 keys present.
    loaded = {}
    for loc in LOCALES:
        raw = (DESKTOP / "locales" / f"{loc}.json").read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM in {loc}"
        loaded[loc] = json.loads(raw.decode("utf-8"))
    ref_keys = set(loaded["zh-CN"].keys())
    for loc, data in loaded.items():
        assert set(data.keys()) == ref_keys, f"key mismatch in {loc}"
        for k in ("skin.forest", "skin.slate", "skin.sea_salt", "skin.warm_sand", "nav.home", "gc.tasks_title", "quota.gov_merge", "logs.center_title", "v46.notice", "v46.fullrisk", "v46.micnotice", "v46.risk", "v46.recovery"):
            assert k in data and data[k].strip(), f"missing {k} in {loc}"


@pytest.fixture(scope="module")
def stages3_to_6_exe(tmp_path_factory):
    root_exe = ROOT / "opencomputeruse.exe"
    before_sha = hashlib.sha256(root_exe.read_bytes()).hexdigest() if root_exe.is_file() else None
    folder = tmp_path_factory.mktemp("ui_stages3_to_6_desktop")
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


STAGES3_TO_6_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

static class Stages3To6Fixture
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
        var cb = root as CheckBox;
        if (cb != null && cb.Content is string) outTexts.Add((string)cb.Content);
        var p = root as Panel;
        if (p != null) { foreach (UIElement c in p.Children) CollectTexts(c, outTexts); return; }
        var bd = root as Border;
        if (bd != null) { CollectTexts(bd.Child, outTexts); return; }
        var sv = root as ScrollViewer;
        if (sv != null) { CollectTexts(sv.Content as DependencyObject, outTexts); return; }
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
            SetF(view, "roomAllRooms", new List<Dictionary<string, object>> {
                new Dictionary<string, object> {
                    { "room_id", "rm_1" }, { "title", "Test Room" }, { "paused", false },
                    { "allow_remote_members", false }, { "shared_files_enabled", true }
                }
            });
            SetF(view, "currentRoomId", "rm_1");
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
            SetF(view, "settingsModeButtons", new Dictionary<string, Button>(StringComparer.Ordinal));
            SetF(view, "settingsSkinCards", new Dictionary<string, Border>(StringComparer.Ordinal));
            SetF(view, "connCachedOAuthClients", new List<Dictionary<string, object>>());
            SetF(view, "action", win.FindName("ActionButton"));
            SetF(view, "control", win.FindName("ControlButton"));
            SetF(view, "updateButton", win.FindName("UpdateButton"));
            SetF(view, "updateCheckTimer", new DispatcherTimer { Interval = TimeSpan.FromHours(24) });

            // Seed 4 instances across 2 apps (2 Codex accounts + 2 Claude accounts) to prove NO app aggregation!
            var descType = asm.GetType("OpenComputerUseDesktop.LocalAgentDescriptor", true);
            var kindEnum = asm.GetType("OpenComputerUseDesktop.LocalAgentKind", true);
            var profType = asm.GetType("OpenComputerUseDesktop.AgentInstanceProfile", true);
            var agentListType = typeof(List<>).MakeGenericType(descType);
            var agentList = (System.Collections.IList)Activator.CreateInstance(agentListType);

            Action<string, string, string, string, string, bool> addAgent = delegate(string kindName, string slug, string id, string name, string fp, bool running)
            {
                var prof = Activator.CreateInstance(profType, true);
                profType.GetField("Kind").SetValue(prof, Enum.Parse(kindEnum, kindName));
                profType.GetField("KindSlug").SetValue(prof, slug);
                profType.GetField("IsolationRoot").SetValue(prof, @"C:\fake-home\" + id);
                profType.GetField("Fingerprint").SetValue(prof, fp);
                profType.GetField("Running").SetValue(prof, running);
                var d = Activator.CreateInstance(descType, true);
                descType.GetField("Kind", F).SetValue(d, Enum.Parse(kindEnum, kindName));
                descType.GetField("Id", F).SetValue(d, id);
                descType.GetField("DisplayName", F).SetValue(d, name);
                descType.GetField("AgentProfile", F).SetValue(d, prof);
                agentList.Add(d);
            };
            addAgent("Codex", "codex", "codex-a", "Codex Work", "aaaa1111bbbb2222", true);
            addAgent("Codex", "codex", "codex-b", "Codex Personal", "cccc3333dddd4444", false);
            addAgent("ClaudeCode", "claude-code", "claude-a", "Claude Main", "eeee5555ffff6666", true);
            addAgent("ClaudeCode", "claude-code", "claude-b", "Claude Alt", "1111222233334444", false);
            SetF(view, "detectedAgents", agentList);

            // Seed dual-window pool + Claude not_logged_in pool.
            var poolCodex = new Dictionary<string, object> {
                { "pool_key", "pool_codex_work" }, { "label", "Codex Work Pool" }, { "kind", "codex" },
                { "identity_basis", "account_id" }, { "quota_state", "ok" }, { "remaining_pct_worst", 76.0 },
                { "windows", new object[] {
                    new Dictionary<string, object> { { "window_key", "five_hour" }, { "remaining_pct", 76.0 }, { "countdown_s", 3600.0 }, { "is_estimated", false } },
                    new Dictionary<string, object> { { "window_key", "weekly" }, { "remaining_pct", 88.0 }, { "countdown_s", 86400.0 }, { "is_estimated", false } }
                } }
            };
            var poolClaude = new Dictionary<string, object> {
                { "pool_key", "pool_claude_main" }, { "label", "Claude Main Pool" }, { "kind", "claude" },
                { "identity_basis", "home_dir_assumed" }, { "quota_state", "unknown" },
                { "windows", new object[0] }, { "today_tokens", 1234L }, { "today_calls", 5L }
            };
            SetF(view, "quotaPoolsList", new List<Dictionary<string, object>> { poolCodex, poolClaude });
            SetF(view, "quotaPoolsByKey", new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal) {
                { "pool_codex_work", poolCodex }, { "pool_claude_main", poolClaude }
            });
            SetF(view, "quotaInstancesList", new List<Dictionary<string, object>> {
                new Dictionary<string, object> { { "member_key", "inst:codex:aaaa1111bbbb2222" }, { "kind", "codex" }, { "pool_key", "pool_codex_work" }, { "remaining_pct_worst", 76.0 } },
                new Dictionary<string, object> { { "member_key", "inst:claude-code:eeee5555ffff6666" }, { "kind", "claude-code" }, { "pool_key", "pool_claude_main" }, { "collect_status", "not_logged_in" } }
            });

            viewType.GetMethod("InitializeGroupChatRoomView", F).Invoke(view, null);
            var nav = viewType.GetMethod("NavigateUnifiedRoute", F);

            // --- STAGE 3 CHECKS: Group Chat ---
            nav.Invoke(view, new object[] { "GroupChat", null });
            Check(((UIElement)win.FindName("CollabChatPanel")).Visibility == Visibility.Collapsed, "legacy observer chat hidden");
            var roomListBtn = (Button)win.FindName("UnifiedRoomListCollapseButton");
            Check(roomListBtn != null && roomListBtn.Visibility == Visibility.Visible, "room list collapse button present");
            var roomRoot = (Grid)win.FindName("roomChatRoot");
            var mainGrid = (Grid)roomRoot.Children[0];
            roomListBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(mainGrid.ColumnDefinitions[0].Width.Value == 0.0, "room list collapsed on click");
            roomListBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(mainGrid.ColumnDefinitions[0].Width.IsAuto, "room list expanded on click");
            Check(win.FindName("UnifiedRoomTasksButton") is Button, "Tasks button mounted");
            Check(win.FindName("UnifiedRoomSummariesButton") is Button, "Summaries button mounted");
            Check(win.FindName("UnifiedRoomPauseButton") is Button, "Pause button mounted");
            Check(win.FindName("UnifiedRoomRevokeButton") is Button, "Revoke button mounted");
            Check(win.FindName("UnifiedRoomDrawerRemoteToggle") is CheckBox, "Drawer remote toggle mounted");
            Check(win.FindName("UnifiedRoomDrawerSharedFilesToggle") is CheckBox, "Drawer shared files toggle mounted");

            // --- STAGE 4A CHECKS: Per-Instance Cards (NO app aggregation!) ---
            nav.Invoke(view, new object[] { "Instances", null });
            var wrap = (WrapPanel)win.FindName("UnifiedInstancesCardsWrap");
            Check(wrap != null, "UnifiedInstancesCardsWrap exists");
            int instCards = 0;
            foreach (UIElement el in wrap.Children)
            {
                var bd = el as Border;
                if (bd != null && bd.Tag is string && ((string)bd.Tag).StartsWith("instance_card:", StringComparison.Ordinal))
                    instCards++;
            }
            Check(instCards == 4, "expected 4 separate per-instance cards (no app aggregation), got " + instCards);
            var instTexts = new List<string>();
            CollectTexts(wrap, instTexts);
            string instJoined = string.Join("|", instTexts.ToArray());
            Check(instJoined.Contains("Codex Work") && instJoined.Contains("Codex Personal"), "both Codex accounts rendered separately");
            Check(instJoined.Contains("Claude Main") && instJoined.Contains("Claude Alt"), "both Claude accounts rendered separately");
            Check(instJoined.Contains("76%") && instJoined.Contains("88%"), "dual 5h + weekly quota shown on Codex card");
            Check(instJoined.Contains("未登录"), "Claude not_logged_in shown on card");

            // Important 6: verify Codex Personal & Claude Alt do NOT inherit another account's quota!
            foreach (UIElement el in wrap.Children)
            {
                var bd = el as Border;
                if (bd == null || !(bd.Tag is string)) continue;
                string tag = (string)bd.Tag;
                var cardTexts = new List<string>();
                CollectTexts(bd, cardTexts);
                string cj = string.Join("|", cardTexts.ToArray());
                if (tag == "instance_card:codex-b")
                    Check(!cj.Contains("76%") && !cj.Contains("88%"), "Codex Personal wrongly inherited Codex Work quota: " + cj);
                if (tag == "instance_card:claude-b")
                    Check(!cj.Contains("未登录"), "Claude Alt wrongly inherited Claude Main status: " + cj);
            }

            // Blocker 4: verify all 4 matrix quick presets build valid confirmed payloads (disable_all, message, delegate, star).
            var buildPreset = viewType.GetMethod("BuildQuickInteropPresetRequest", SF);
            Check(buildPreset != null, "BuildQuickInteropPresetRequest missing");
            var fakeSnap = new Dictionary<string, object> {
                { "matrix_revision", 7L },
                { "delegate_tier_enabled", true },
                { "nodes", new object[] {
                    new Dictionary<string, object> { { "fingerprint", "fp_aaa" }, { "display_name", "Codex A" }, { "status", "online" } },
                    new Dictionary<string, object> { { "fingerprint", "fp_bbb" }, { "display_name", "Claude B" }, { "status", "online" } }
                } }
            };
            object[] pOff = new object[] { "disable_all", fakeSnap, null, null, false, null, null, null };
            Check((bool)buildPreset.Invoke(null, pOff), "disable_all preset failed");
            Check((string)pOff[2] == "/_hub/admin/interop/matrix/disable-all", "disable_all route mismatch: " + pOff[2]);

            object[] pMsg = new object[] { "message", fakeSnap, null, null, false, null, null, null };
            Check((bool)buildPreset.Invoke(null, pMsg), "message preset failed");
            var msgBody = (Dictionary<string, object>)pMsg[3];
            Check((bool)msgBody["risk_acknowledged"] && !string.IsNullOrEmpty((string)pMsg[6]), "message preset must require confirmation & send risk_acknowledged");

            object[] pDel = new object[] { "delegate", fakeSnap, null, null, false, null, null, null };
            Check((bool)buildPreset.Invoke(null, pDel), "delegate preset failed");
            var delBody = (Dictionary<string, object>)pDel[3];
            Check((bool)delBody["risk_acknowledged"] && (string)delBody["preset"] == "delegate", "delegate preset body mismatch");

            object[] pStar = new object[] { "star", fakeSnap, null, null, false, null, null, null };
            Check((bool)buildPreset.Invoke(null, pStar), "star preset failed");
            var starBody = (Dictionary<string, object>)pStar[3];
            Check((bool)starBody["risk_acknowledged"] && (string)starBody["main"] == "fp_aaa" && (bool)pStar[4], "star preset must include main, risk_acknowledged & enableSwarmAfter");

            // Locked delegation tier must be blocked before posting.
            fakeSnap["delegate_tier_enabled"] = false;
            object[] pDelLocked = new object[] { "delegate", fakeSnap, null, null, false, null, null, null };
            Check(!(bool)buildPreset.Invoke(null, pDelLocked) && !string.IsNullOrEmpty((string)pDelLocked[7]), "locked delegate must block with message");

            // Important 3: verify Log Center resolves real paths (.state\install.log, .state\ssh-v2\tunnel.log, logs\local-agent-test.log).
            var resolveLog = viewType.GetMethod("ResolveUnifiedLogPath", F);
            Check(resolveLog != null, "ResolveUnifiedLogPath missing");
            string pInstLog = (string)resolveLog.Invoke(view, new object[] { "install" });
            string pTunLog = (string)resolveLog.Invoke(view, new object[] { "tunnel" });
            string pAgLog = (string)resolveLog.Invoke(view, new object[] { "agent" });
            Check(pAgLog.Replace('/', '\\').EndsWith("\\logs\\local-agent-test.log", StringComparison.OrdinalIgnoreCase), "agent log path wrong: " + pAgLog);
            Check(!string.IsNullOrEmpty(pInstLog) && pInstLog.EndsWith("install.log", StringComparison.OrdinalIgnoreCase), "install log path wrong: " + pInstLog);
            Check(!string.IsNullOrEmpty(pTunLog) && pTunLog.EndsWith("tunnel.log", StringComparison.OrdinalIgnoreCase), "tunnel log path wrong: " + pTunLog);

            // Filter by app -> narrows to 2 Codex cards.
            var filter = (ComboBox)win.FindName("UnifiedInstancesAppFilter");
            int codexIdx = -1;
            for (int i = 0; i < filter.Items.Count; i++)
            {
                var it = filter.Items[i] as ComboBoxItem;
                if (it != null && Convert.ToString(it.Tag) == "codex") codexIdx = i;
            }
            Check(codexIdx > 0, "codex option present in app filter");
            filter.SelectedIndex = codexIdx;
            int filteredCards = 0;
            foreach (UIElement el in wrap.Children)
            {
                var bd = el as Border;
                if (bd != null && bd.Tag is string && ((string)bd.Tag).StartsWith("instance_card:", StringComparison.Ordinal))
                    filteredCards++;
            }
            Check(filteredCards == 2, "codex app filter shows 2 cards, got " + filteredCards);

            // --- STAGE 4B CHECKS: Dual-Window Quota & Governance ---
            nav.Invoke(view, new object[] { "Quota", null });
            viewType.GetMethod("RenderQuotaOverview", F).Invoke(view, null);
            var quotaHost = (Grid)win.FindName("quotaOverviewHost");
            var qTexts = new List<string>();
            CollectTexts(quotaHost, qTexts);
            string qJoined = string.Join("|", qTexts.ToArray());
            Check(qJoined.Contains("5 小时窗口") && qJoined.Contains("周窗口"), "dual 5h + weekly windows rendered in Quota");
            Check(qJoined.Contains("76%") && qJoined.Contains("88%"), "dual window percentages rendered");
            Check(qJoined.Contains("1234"), "consumption-only tokens displayed for windowless pool");
            Check(win.FindName("QuotaMergePoolButton") is Button, "Merge pool button mounted");
            Check(win.FindName("QuotaSplitPoolButton") is Button, "Split pool button mounted");
            Check(win.FindName("QuotaBudgetButton") is Button, "Budget button mounted");
            Check(win.FindName("QuotaAssignPoolButton") is Button, "Assign pool button mounted");

            // --- STAGE 5 CHECKS: Settings 2x2 Grid, Skins, Import Stub, Update Auto-Check, Whitelist & Logs ---
            nav.Invoke(view, new object[] { "Settings", "Overview" });
            var settingsGrid = (Grid)win.FindName("UnifiedSettingsOverviewGrid");
            Check(settingsGrid != null && settingsGrid.Visibility == Visibility.Visible, "Settings 2x2 grid visible");
            foreach (string sk in new string[] { "forest", "slate", "sea_salt", "warm_sand" })
            {
                Check(win.FindName("SettingsSkinCard_" + sk) is Border, "missing skin card: " + sk);
            }
            // Click sea_salt skin card -> updates DesktopTheme.SkinId live.
            var seaCard = (Border)win.FindName("SettingsSkinCard_sea_salt");
            seaCard.RaiseEvent(new System.Windows.Input.MouseButtonEventArgs(System.Windows.Input.Mouse.PrimaryDevice, 0, System.Windows.Input.MouseButton.Left) { RoutedEvent = UIElement.MouseLeftButtonUpEvent });
            Check(Convert.ToString(themeType.GetProperty("SkinId", SF).GetValue(null, null)) == "sea_salt", "skin switched to sea_salt");

            // Click Import Skin -> shows reserved notice without throwing.
            var importBtn = (Button)win.FindName("SettingsImportSkinButton");
            importBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            var noticeTb = (TextBlock)GetF(view, "settingsSkinNoticeText");
            Check(noticeTb.Visibility == Visibility.Visible && noticeTb.Text.Contains("预留"), "import skin shows reserved notice");

            // Auto-update toggle persists to ui-update-autocheck.txt and stops/starts timer.
            var autoToggle = (CheckBox)win.FindName("SettingsAutoUpdateToggle");
            var updTimer = (DispatcherTimer)GetF(view, "updateCheckTimer");
            autoToggle.IsChecked = false;
            autoToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(File.ReadAllText(Path.Combine(stateDir, "ui-update-autocheck.txt")).Trim() == "0", "auto-update persisted 0");
            Check(!updTimer.IsEnabled, "updateCheckTimer stopped when auto-update off");
            autoToggle.IsChecked = true;
            autoToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(File.ReadAllText(Path.Combine(stateDir, "ui-update-autocheck.txt")).Trim() == "1", "auto-update persisted 1");
            Check(updTimer.IsEnabled, "updateCheckTimer started when auto-update on");

            Check(win.FindName("SettingsCheckUpdateButton") is Button, "Check Update button mounted");
            Check(win.FindName("SettingsManageWhitelistButton") is Button, "Manage Whitelist button mounted");
            Check(win.FindName("SettingsViewLogsButton") is Button, "View Logs button mounted");

            // Stop timers cleanly.
            var t1 = (DispatcherTimer)GetF(view, "unifiedSyncTimer"); if (t1 != null) t1.Stop();
            var t2 = (DispatcherTimer)GetF(view, "roomChatTimer"); if (t2 != null) t2.Stop();
            updTimer.Stop();

            Console.WriteLine("PASS Stages 3-6 unification runtime checks (GroupChat, Per-Instance, Dual-Quota, Settings 2x2, AutoUpdate)");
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
def test_stages3_to_6_temp_wpf_build_and_runtime_e2e(stages3_to_6_exe, tmp_path):
    wpf = CSC.parent / "WPF"
    state_dir = tmp_path / "s36_state"
    state_dir.mkdir()

    cs = tmp_path / "Stages3To6Fixture.cs"
    exe = tmp_path / "Stages3To6Fixture.exe"
    cs.write_text(STAGES3_TO_6_HARNESS, encoding="utf-8")

    comp = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            f"/out:{exe}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            str(cs),
        ],
        capture_output=True, text=True, errors="replace", timeout=40,
    )
    assert comp.returncode == 0, comp.stdout + comp.stderr

    run = subprocess.run(
        [str(exe), str(stages3_to_6_exe), str(state_dir), str(DESKTOP / "View.xaml")],
        capture_output=True, text=True, errors="replace", timeout=60,
        env=dict(os.environ, GEMINI_MCP_STATE_DIR=str(state_dir)),
    )
    assert run.returncode == 0, run.stdout + "\n" + run.stderr
    assert "PASS Stages 3-6 unification runtime checks" in run.stdout
