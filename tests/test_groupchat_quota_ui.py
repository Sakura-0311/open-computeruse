"""P3-C desktop quota panel static contract + real WPF STA / HTTP E2E tests."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from open_computeruse.core import Controls
from open_computeruse.room_admin import room_admin_dispatch
from open_computeruse.room_bus import close_all_room_buses
from open_computeruse.state import LocalState

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
QUOTA_CS = ROOT / "desktop" / "CollaborationView.Quota.cs"
GROUPCHAT_CS = ROOT / "desktop" / "CollaborationView.GroupChat.cs"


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


def test_quota_cs_csharp5_and_boundary_contract():
    assert QUOTA_CS.is_file(), f"missing {QUOTA_CS}"
    text = QUOTA_CS.read_text(encoding="utf-8")
    assert "namespace OpenComputerUseDesktop" in text
    assert "internal sealed partial class DesktopView" in text

    # Strict C# 5 redlines (zero occurrences anywhere, even in comments).
    for tok in ('$"', "nameof(", "?.", "=>"):
        assert tok not in text, f"forbidden C# 5 token present in CollaborationView.Quota.cs: {tok!r}"
    code_only = _strip_cs_comments(text)
    assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", code_only), "auto-property initializer found"

    required_tokens = [
        "未登录",
        "估算",
        "LS未运行",
        "已耗尽",
        "额度总览",
        "room/quota-overview",
        "room/quota-action",
        "ack_alert",
        "collect_now",
        "toggle_cloud_api",
        "manual_unblock",
        "manual_disable",
        "remaining_pct_worst",
        "is_estimated",
        "cloud_api_enabled",
    ]
    for tok in required_tokens:
        assert tok in text, f"missing required token in CollaborationView.Quota.cs: {tok}"

    # GroupChat.cs must stay free of room/quota and utilization, keeping QuotaPlaceholder intact.
    gc_text = GROUPCHAT_CS.read_text(encoding="utf-8")
    assert "room/quota" not in gc_text
    assert "utilization" not in gc_text
    assert "QuotaPlaceholder" in gc_text
    assert "InitializeQuotaPanel();" in gc_text
    assert "ApplyQuotaToMemberCapsule(" in gc_text
    assert "OnGroupChatTimerQuotaTick();" in gc_text


@pytest.fixture(scope="module")
def quota_desktop_exe(tmp_path_factory):
    root_exe = ROOT / "opencomputeruse.exe"
    before_sha = hashlib.sha256(root_exe.read_bytes()).hexdigest() if root_exe.is_file() else None
    folder = tmp_path_factory.mktemp("p3c_quota_desktop")
    out = folder / "opencomputeruse.exe"
    comp = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "desktop" / "build.ps1"),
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


QUOTA_WPF_E2E_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

class QuotaWpfE2EFixture
{
    static readonly BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic;
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }
    static void SetF(object obj, string name, object val)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field " + name);
        fi.SetValue(obj, val);
    }
    static object GetF(object obj, string name)
    {
        var fi = obj.GetType().GetField(name, F);
        Check(fi != null, "missing field " + name);
        return fi.GetValue(obj);
    }
    static void PumpFor(Dispatcher d, int ms)
    {
        var end = DateTime.UtcNow.AddMilliseconds(ms);
        while (DateTime.UtcNow < end)
        {
            d.Invoke(DispatcherPriority.Background, new Action(delegate { }));
            System.Threading.Thread.Sleep(15);
        }
    }
    static void WaitUntil(Dispatcher d, Func<bool> cond, int timeoutMs, string label)
    {
        var end = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (DateTime.UtcNow < end)
        {
            d.Invoke(DispatcherPriority.Background, new Action(delegate { }));
            if (cond()) return;
            System.Threading.Thread.Sleep(20);
        }
        throw new Exception("timeout waiting for: " + label);
    }
    static string ColorHex(Brush b)
    {
        var sb = b as SolidColorBrush;
        if (sb == null) return "";
        return string.Format("#{0:X2}{1:X2}{2:X2}", sb.Color.R, sb.Color.G, sb.Color.B);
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
    static void CollectButtons(DependencyObject root, List<Button> outBtns)
    {
        if (root == null) return;
        var btn = root as Button;
        if (btn != null) outBtns.Add(btn);
        var p = root as Panel;
        if (p != null) { foreach (UIElement c in p.Children) CollectButtons(c, outBtns); return; }
        var bd = root as Border;
        if (bd != null) { CollectButtons(bd.Child, outBtns); return; }
        var sv = root as ScrollViewer;
        if (sv != null) { CollectButtons(sv.Content as DependencyObject, outBtns); return; }
        var cc = root as ContentControl;
        if (cc != null) { CollectButtons(cc.Content as DependencyObject, outBtns); return; }
    }
    static FrameworkElement FindHeaderElementByTag(StackPanel headerPanel, string tag)
    {
        foreach (UIElement child in headerPanel.Children)
        {
            var fe = child as FrameworkElement;
            if (fe != null && fe.Tag as string == tag) return fe;
        }
        return null;
    }
    static string FindCapsuleTextForAlias(object view, StackPanel headerPanel, List<Dictionary<string, object>> members, string aliasPrefix, out TextBlock badgeTb, out Border capsuleOuter)
    {
        badgeTb = null;
        capsuleOuter = null;
        Dictionary<string, object> target = null;
        foreach (var m in members)
        {
            string al = m.ContainsKey("alias") ? (m["alias"] as string ?? "") : "";
            if (al.StartsWith(aliasPrefix)) { target = m; break; }
        }
        if (target == null) throw new Exception("member not found for alias: " + aliasPrefix);

        string mk = target["member_key"] as string ?? "";
        string kind = (string)view.GetType().GetMethod("ResolveGroupChatMemberKind", BindingFlags.Static | BindingFlags.NonPublic).Invoke(null, new object[] {
            mk,
            target["alias"] as string ?? "",
            target["member_kind"] as string ?? ""
        });
        var single = FindHeaderElementByTag(headerPanel, "gc_header_member:" + mk);
        var stack = FindHeaderElementByTag(headerPanel, "gc_header_stack:" + kind);
        Check(single != null || stack != null, "header representation missing for alias: " + aliasPrefix + " (mk=" + mk + ", kind=" + kind + ")");
        if (single != null)
        {
            string tip = single.ToolTip as string ?? "";
            Check(tip.Contains(aliasPrefix), "single ring tooltip missing alias: " + aliasPrefix + " got " + tip);
            var singleTexts = new List<string>();
            CollectTexts(single, singleTexts);
            Check(!string.Join(" ", singleTexts.ToArray()).Contains(aliasPrefix), "compact single ring should not render inline alias text: " + aliasPrefix);
        }
        else if (stack != null)
        {
            var stackTexts = new List<string>();
            CollectTexts(stack, stackTexts);
            string stackInline = string.Join(" ", stackTexts.ToArray());
            Check(!stackInline.Contains("%"), "stacked header group must hide quota inline until clicked: " + stackInline);
        }

        capsuleOuter = (Border)view.GetType().GetMethod("BuildGroupChatMemberCapsule", F).Invoke(view, new object[] { target });
        var row = capsuleOuter != null ? capsuleOuter.Child as StackPanel : null;
        if (row != null && row.Children.Count > 0)
        {
            UIElement last = row.Children[row.Children.Count - 1];
            if (last is Border) badgeTb = ((Border)last).Child as TextBlock;
            else if (last is TextBlock) badgeTb = (TextBlock)last;
        }
        return badgeTb != null ? badgeTb.Text : "";
    }

    static object CreateDesktopView(Assembly asm, out Window win)
    {
        var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
        string xamlPath = Environment.GetEnvironmentVariable("OCU_HARNESS_VIEW_XAML");
        using (var fs = File.OpenRead(xamlPath))
        {
            win = (Window)System.Windows.Markup.XamlReader.Load(fs);
        }
        var view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);
        SetF(view, "window", win);
        SetF(view, "collabViewReady", true);
        SetF(view, "lastInteropSnapshot", new Dictionary<string, object>());
        SetF(view, "roomChatTimer", new DispatcherTimer());
        SetF(view, "roomAllRooms", new List<Dictionary<string, object>>());
        SetF(view, "roomCurrentMembers", new List<Dictionary<string, object>>());
        SetF(view, "roomKindIndexMap", new Dictionary<string, int>(StringComparer.Ordinal));
        SetF(view, "roomKindTotalMap", new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase));
        SetF(view, "roomPendingFiles", new List<Dictionary<string, object>>());
        SetF(view, "roomForcedTargetKeys", new List<string>());
        SetF(view, "roomMessagesBySeq", new Dictionary<long, Dictionary<string, object>>());
        SetF(view, "roomBubbleByMessageId", new Dictionary<string, FrameworkElement>(StringComparer.Ordinal));
        SetF(view, "quotaPoolsByKey", new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal));
        SetF(view, "quotaInstancesByMemberKey", new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal));
        SetF(view, "quotaPoolsList", new List<Dictionary<string, object>>());
        SetF(view, "quotaInstancesList", new List<Dictionary<string, object>>());
        SetF(view, "quotaActiveAlerts", new List<Dictionary<string, object>>());
        SetF(view, "quotaOverviewDays", 7);
        SetF(view, "quotaLastFetchUtc", DateTime.MinValue);
        SetF(view, "quotaBannerAlertId", "");
        return view;
    }

    static Dictionary<string, object> MkMember(string mk, string alias, string mkind, string ps)
    {
        return new Dictionary<string, object> {
            { "member_key", mk },
            { "alias", alias },
            { "member_kind", mkind },
            { "presence_state", ps },
            { "active", true },
            { "transport_kind", "mcp" }
        };
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string asmPath = args[0];
            string mode = args.Length > 1 ? args[1] : "e2e";
            var asm = Assembly.LoadFrom(asmPath);
            var i18nType = asm.GetType("OpenComputerUseDesktop.I18n", true);
            var setLocale = i18nType.GetMethod("SetLocale", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
            setLocale.Invoke(null, new object[] { "zh-CN", false });
            var app = Application.Current ?? new Application();
            Window win;
            object view = CreateDesktopView(asm, out win);
            var viewType = view.GetType();

            viewType.GetMethod("InitializeGroupChatRoomView", F).Invoke(view, null);
            PumpFor(win.Dispatcher, 200);

            var headerPanel = (StackPanel)GetF(view, "roomHeaderMembersPanel");
            Check(headerPanel != null, "roomHeaderMembersPanel exists");

            if (mode == "real_payload")
            {
                string jsonPath = args[2];
                string rawJson = File.ReadAllText(jsonPath, System.Text.Encoding.UTF8);
                var ser = new JavaScriptSerializer();
                ser.MaxJsonLength = int.MaxValue;
                var payload = ser.Deserialize<Dictionary<string, object>>(rawJson);
                Check(payload != null, "real backend payload parsed");

                var members = new List<Dictionary<string, object>> {
                    MkMember("inst:codex:warn18", "Codex警告", "instance", "online"),
                    MkMember("inst:claude-code:nologin", "Claude未登", "instance", "online"),
                    MkMember("inst:antigravity:lsdown", "AG未启动", "instance", "online"),
                    MkMember("inst:codex:estzero", "Codex估零", "instance", "online")
                };
                viewType.GetMethod("ApplyGroupChatMembers", F).Invoke(view, new object[] { members });
                viewType.GetMethod("ApplyQuotaOverviewPayload", F).Invoke(view, new object[] { payload });

                Check(FindHeaderElementByTag(headerPanel, "gc_header_stack:codex") != null, "real_payload multi-instance codex must render as stacked group");
                Check(FindHeaderElementByTag(headerPanel, "gc_header_member:inst:claude-code:nologin") != null, "real_payload claude single ring missing");
                Check(FindHeaderElementByTag(headerPanel, "gc_header_member:inst:antigravity:lsdown") != null, "real_payload antigravity single ring missing");

                TextBlock tb; Border co;
                string tWarn = FindCapsuleTextForAlias(view, headerPanel, members, "Codex警告", out tb, out co);
                Check(tWarn == "18%", "real_payload Codex warn expected 18%, got " + tWarn);
                Check(ColorHex(tb.Foreground) == "#B45309", "real_payload Codex warn color expected #B45309, got " + ColorHex(tb.Foreground));

                string tNoLogin = FindCapsuleTextForAlias(view, headerPanel, members, "Claude未登", out tb, out co);
                Check(tNoLogin == "未登录", "real_payload Claude expected 未登录, got " + tNoLogin);
                Check(!tNoLogin.Contains("100%"), "real_payload Claude must never show 100%");

                string tLsDown = FindCapsuleTextForAlias(view, headerPanel, members, "AG未启动", out tb, out co);
                Check(tLsDown == "LS未运行", "real_payload AG expected LS未运行, got " + tLsDown);
                Check(tLsDown != "已耗尽", "real_payload AG ls_not_running must not be 已耗尽");

                string tEstZero = FindCapsuleTextForAlias(view, headerPanel, members, "Codex估零", out tb, out co);
                Check(tEstZero.Contains("估算") && tEstZero.Contains("0%"), "real_payload est zero expected ~0% 估算, got " + tEstZero);
                Check(tEstZero != "已耗尽", "real_payload est zero must not be 已耗尽");

                Console.WriteLine("PASS real_payload WPF schema compatibility");
                return 0;
            }

            // E2E mode against mock HTTP server.
            var membersE2E = new List<Dictionary<string, object>> {
                MkMember("inst:codex:ok65", "C健康", "instance", "online"),
                MkMember("inst:codex:warn18", "C告警", "instance", "online"),
                MkMember("inst:codex:crit8", "C严重", "instance", "online"),
                MkMember("inst:codex:exh0", "C耗尽", "instance", "online"),
                MkMember("inst:claude-code:nologin", "Claude空", "instance", "online"),
                MkMember("inst:codex:est42", "C估算42", "instance", "online"),
                MkMember("inst:codex:est0", "C估算0", "instance", "online"),
                MkMember("inst:antigravity:lsdown", "AG离线", "instance", "online"),
                MkMember("oc:remote1", "Muse远", "remote", "online")
            };
            viewType.GetMethod("ApplyGroupChatMembers", F).Invoke(view, new object[] { membersE2E });
            viewType.GetMethod("RefreshQuotaOverview", F).Invoke(view, new object[] { true });

            WaitUntil(win.Dispatcher, delegate {
                return (bool)GetF(view, "quotaHasLoadedOnce");
            }, 5000, "initial quota overview fetch");
            PumpFor(win.Dispatcher, 150);

            var codexStack = FindHeaderElementByTag(headerPanel, "gc_header_stack:codex");
            Check(codexStack != null, "e2e multi-instance codex must render as stacked group");
            var stackTextsE2E = new List<string>();
            CollectTexts(codexStack, stackTextsE2E);
            string stackTextJoined = string.Join(" ", stackTextsE2E.ToArray());
            Check(stackTextJoined.Contains("×6") && !stackTextJoined.Contains("%"), "e2e codex stack expected ×6 without inline quota %, got: " + stackTextJoined);
            Check(FindHeaderElementByTag(headerPanel, "gc_header_member:inst:claude-code:nologin") != null, "e2e claude single ring missing");
            Check(FindHeaderElementByTag(headerPanel, "gc_header_member:inst:antigravity:lsdown") != null, "e2e antigravity single ring missing");
            Check(FindHeaderElementByTag(headerPanel, "gc_header_member:oc:remote1") != null, "e2e remote single ring missing");

            TextBlock badge; Border outer;
            string sOk = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C健康", out badge, out outer);
            Check(sOk == "65%" && ColorHex(badge.Foreground) == "#15803D", "ok65 mismatch: " + sOk + " " + ColorHex(badge.Foreground));

            string sWarn = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C告警", out badge, out outer);
            Check(sWarn == "18%" && ColorHex(badge.Foreground) == "#B45309", "warn18 mismatch: " + sWarn + " " + ColorHex(badge.Foreground));

            string sCrit = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C严重", out badge, out outer);
            Check(sCrit == "8%" && ColorHex(badge.Foreground) == "#C2410C" && badge.FontWeight == FontWeights.Bold,
                  "crit8 mismatch: " + sCrit + " " + ColorHex(badge.Foreground));

            string sExh = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C耗尽", out badge, out outer);
            Check(sExh == "已耗尽" && ColorHex(badge.Foreground) == "#B91C1C", "exh0 mismatch: " + sExh);

            string sNoLogin = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "Claude空", out badge, out outer);
            Check(sNoLogin == "未登录" && !sNoLogin.Contains("100%"), "nologin mismatch: " + sNoLogin);

            string sEst42 = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C估算42", out badge, out outer);
            Check(sEst42 == "~42% 估算", "est42 mismatch: " + sEst42);

            string sEst0 = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C估算0", out badge, out outer);
            Check(sEst0 == "~0% 估算" && sEst0 != "已耗尽", "est0 mismatch: " + sEst0);

            string sLs = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "AG离线", out badge, out outer);
            Check(sLs == "LS未运行" && sLs != "已耗尽", "lsdown mismatch: " + sLs);

            string sRem = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "Muse远", out badge, out outer);
            Check(sRem == "—", "remote mismatch: " + sRem);

            // Check alert banner visible and ack it.
            var alertBanner = (Border)win.FindName("quotaAlertBanner");
            Check(alertBanner != null && alertBanner.Visibility == Visibility.Visible, "alert banner should be visible");
            var ackBtn = (Button)win.FindName("quotaAlertAckButton");
            ackBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            WaitUntil(win.Dispatcher, delegate {
                return alertBanner.Visibility == Visibility.Collapsed;
            }, 5000, "alert banner collapsed after ack");

            // Open Quota Overview page.
            var sidebarBtn = (Button)win.FindName("quotaSidebarButton");
            sidebarBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 300);

            var host = (Grid)win.FindName("quotaOverviewHost");
            Check(host != null && host.Visibility == Visibility.Visible, "quotaOverviewHost visible");

            var allTexts = new List<string>();
            CollectTexts(host, allTexts);
            string joined = string.Join("\n", allTexts.ToArray());
            Check(joined.Contains("未登录"), "overview missing 未登录");
            var poolUnboundTexts = new List<string>();
            CollectTexts((DependencyObject)GetF(view, "quotaOverviewPoolsList"), poolUnboundTexts);
            CollectTexts((DependencyObject)GetF(view, "quotaOverviewUnboundList"), poolUnboundTexts);
            string poolUnboundJoined = string.Join("\n", poolUnboundTexts.ToArray());
            Check(!poolUnboundJoined.Contains("100%"), "overview pool/unbound rows must NOT display 100% for not_logged_in");
            Check(joined.Contains("估算"), "overview missing 估算");
            Check(joined.Contains("LS未运行"), "overview missing LS未运行");
            Check(joined.Contains("$0.4200"), "overview missing OpenCode cost_usd $0.4200");
            Check(joined.Contains("—"), "overview missing dash cost placeholder");

            // Toggle cloud API switch (default OFF -> ON).
            var cloudBox = (CheckBox)win.FindName("quotaCloudToggleBox");
            Check(cloudBox != null && cloudBox.IsChecked == false, "cloud toggle must default OFF");
            cloudBox.IsChecked = true;
            PumpFor(win.Dispatcher, 300);

            // Click collect_now.
            var refreshBtn = (Button)win.FindName("quotaRefreshNowButton");
            refreshBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 300);

            // Click manual_unblock (临时恢复 30 分钟) and manual_disable (禁用派活).
            var btns = new List<Button>();
            CollectButtons(host, btns);
            Button unblockBtn = null, disableBtn = null;
            foreach (var b in btns)
            {
                string ct = b.Content as string ?? "";
                if (unblockBtn == null && ct == "临时恢复 30 分钟") unblockBtn = b;
                if (disableBtn == null && ct == "禁用派活") disableBtn = b;
            }
            Check(unblockBtn != null, "manual_unblock button missing");
            Check(disableBtn != null, "manual_disable button missing");
            unblockBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 250);
            disableBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 250);

            // Return to chat.
            var backBtn = (Button)win.FindName("quotaBackToChatButton");
            backBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 100);
            Check(host.Visibility == Visibility.Collapsed, "quotaOverviewHost should collapse on return");

            // Verify en-US localization switches quota capsule badges cleanly.
            setLocale.Invoke(null, new object[] { "en-US", false });
            viewType.GetMethod("RefreshQuotaCapsulesInHeader", F).Invoke(view, null);
            string sNoLoginEn = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "Claude空", out badge, out outer);
            Check(sNoLoginEn == "Not logged in", "en-US not_logged_in expected 'Not logged in', got " + sNoLoginEn);
            string sExhEn = FindCapsuleTextForAlias(view, headerPanel, membersE2E, "C耗尽", out badge, out outer);
            Check(sExhEn == "Exhausted", "en-US exhausted expected 'Exhausted', got " + sExhEn);
            setLocale.Invoke(null, new object[] { "zh-CN", false });

            Console.WriteLine("PASS Quota WPF E2E checks");
            return 0;
        }
        catch (Exception ex)
        {
            Console.WriteLine("HARNESS FAIL: " + ex);
            return 2;
        }
    }
}
'''


def _compile_harness(tmp_path: Path) -> Path:
    cs_file = tmp_path / "QuotaWpfE2EFixture.cs"
    cs_file.write_text(QUOTA_WPF_E2E_HARNESS, encoding="utf-8")
    exe = tmp_path / "QuotaWpfE2EFixture.exe"
    wpf = CSC.parent / "WPF"
    comp = subprocess.run(
        [
            str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
            "/codepage:65001", "/utf8output",
            f"/out:{exe}",
            f"/reference:{wpf / 'WindowsBase.dll'}",
            f"/reference:{wpf / 'PresentationCore.dll'}",
            f"/reference:{wpf / 'PresentationFramework.dll'}",
            "/reference:System.Xaml.dll",
            "/reference:System.Core.dll",
            "/reference:System.Web.Extensions.dll",
            str(cs_file),
        ],
        capture_output=True, text=True, errors="replace", timeout=60,
    )
    assert comp.returncode == 0, comp.stdout + comp.stderr
    return exe


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_quota_ui_wpf_and_http_e2e(quota_desktop_exe, tmp_path):
    token = "p3c-tok-" + hashlib.sha256(b"p3c-quota-e2e").hexdigest()[:16]
    lock = threading.Lock()
    state = {
        "cloud_api_enabled": False,
        "alert_acked": False,
        "actions": [],
    }
    now = time.time()

    def build_overview() -> dict:
        alerts = [] if state["alert_acked"] else [
            {
                "alert_id": "qa_test_10",
                "pool_key": "qpool_crit8",
                "window_key": "codex:primary",
                "level": "10",
                "remaining_pct": 8.0,
                "is_estimated": False,
                "resets_at": now + 3600,
                "triggered_at": now - 10,
                "acknowledged": False,
            }
        ]
        return {
            "ok": True,
            "server_time": now,
            "pools": [
                {
                    "pool_key": "qpool_ok65",
                    "pool_short": "ok65aaaa",
                    "kind": "codex",
                    "label": "Codex 主池",
                    "identity_basis": "account_id",
                    "exhausted": False,
                    "manual_disabled": False,
                    "quota_state": "ok",
                    "remaining_pct_worst": 65.0,
                    "windows": [
                        {"window_key": "codex:primary", "remaining_pct": 65.0, "countdown_s": 5400, "is_estimated": False, "source": "direct_file", "stale": False}
                    ],
                },
                {
                    "pool_key": "qpool_warn18",
                    "pool_short": "warn18bb",
                    "kind": "codex",
                    "label": "Codex 预警池",
                    "identity_basis": "home_dir_assumed",
                    "exhausted": False,
                    "manual_disabled": False,
                    "quota_state": "low_20",
                    "remaining_pct_worst": 18.0,
                    "windows": [
                        {"window_key": "codex:primary", "remaining_pct": 18.0, "countdown_s": 3600, "is_estimated": False, "source": "direct_file", "stale": False}
                    ],
                },
                {
                    "pool_key": "qpool_crit8",
                    "pool_short": "crit8ccc",
                    "kind": "codex",
                    "label": "Codex 严重池",
                    "identity_basis": "email_hash",
                    "exhausted": False,
                    "manual_disabled": False,
                    "quota_state": "critical_10",
                    "remaining_pct_worst": 8.0,
                    "windows": [
                        {"window_key": "codex:primary", "remaining_pct": 8.0, "countdown_s": 1800, "is_estimated": False, "source": "direct_file", "stale": False}
                    ],
                },
                {
                    "pool_key": "qpool_exh0",
                    "pool_short": "exh0dddd",
                    "kind": "codex",
                    "label": "Codex 耗尽池",
                    "identity_basis": "account_id",
                    "exhausted": True,
                    "exhausted_reason": "runtime_429",
                    "manual_disabled": False,
                    "quota_state": "exhausted",
                    "remaining_pct_worst": 0.0,
                    "windows": [
                        {"window_key": "codex:primary", "remaining_pct": 0.0, "countdown_s": 900, "is_estimated": False, "source": "runtime_429", "stale": False}
                    ],
                },
                {
                    "pool_key": "qpool_est42",
                    "pool_short": "est42eee",
                    "kind": "codex",
                    "label": "Codex 估算池42",
                    "identity_basis": "home_dir_assumed",
                    "exhausted": False,
                    "manual_disabled": False,
                    "quota_state": "unknown",
                    "remaining_pct_worst": None,
                    "windows": [
                        {"window_key": "codex:budget", "remaining_pct": 42.0, "countdown_s": None, "is_estimated": True, "source": "estimated_budget", "stale": False}
                    ],
                },
                {
                    "pool_key": "qpool_est0",
                    "pool_short": "est0ffff",
                    "kind": "codex",
                    "label": "Codex 估算池0",
                    "identity_basis": "home_dir_assumed",
                    "exhausted": False,
                    "manual_disabled": False,
                    "quota_state": "unknown",
                    "remaining_pct_worst": None,
                    "windows": [
                        {"window_key": "codex:budget", "remaining_pct": 0.0, "countdown_s": None, "is_estimated": True, "source": "estimated_budget", "stale": False}
                    ],
                },
            ],
            "instances": [
                {"member_key": "inst:codex:ok65", "kind": "codex", "pool_key": "qpool_ok65", "collect_status": "ok", "capability": "direct_remaining", "home_path_resolved": r"C:\Users\demo\.codex-a"},
                {"member_key": "inst:codex:warn18", "kind": "codex", "pool_key": "qpool_warn18", "collect_status": "ok", "capability": "direct_remaining", "home_path_resolved": r"C:\Users\demo\.codex-b"},
                {"member_key": "inst:codex:crit8", "kind": "codex", "pool_key": "qpool_crit8", "collect_status": "ok", "capability": "direct_remaining", "home_path_resolved": r"C:\Users\demo\.codex-c"},
                {"member_key": "inst:codex:exh0", "kind": "codex", "pool_key": "qpool_exh0", "collect_status": "ok", "capability": "direct_remaining", "home_path_resolved": r"C:\Users\demo\.codex-d"},
                {"member_key": "inst:claude-code:nologin", "kind": "claude-code", "pool_key": "", "collect_status": "not_logged_in", "capability": "not_logged_in", "home_path_resolved": r"C:\Users\demo\.claude", "collect_message": "未检测到登录凭证"},
                {"member_key": "inst:codex:est42", "kind": "codex", "pool_key": "qpool_est42", "collect_status": "ok", "capability": "consumption_only", "home_path_resolved": r"C:\Users\demo\.codex-e"},
                {"member_key": "inst:codex:est0", "kind": "codex", "pool_key": "qpool_est0", "collect_status": "ok", "capability": "consumption_only", "home_path_resolved": r"C:\Users\demo\.codex-f"},
                {"member_key": "inst:antigravity:lsdown", "kind": "antigravity", "pool_key": "", "collect_status": "ls_not_running", "capability": "direct_when_observed", "home_path_resolved": r"C:\Users\demo\.ag", "collect_message": "LS 进程未运行"},
            ],
            "alerts": alerts,
            "active_alerts": alerts,
            "daily_usage": {
                "days": 7,
                "total_tokens": 12500,
                "cost_usd": 0.42,
                "by_day": [{"day": "2026-12-28", "total_tokens": 12500, "cost_usd": 0.42}],
                "rows": [
                    {"day": "2026-12-28", "source": "opencode_db", "kind": "opencode", "model": "claude-sonnet", "granularity": "workspace_device_aggregate", "total_tokens": 4500, "cost_usd": 0.42},
                    {"day": "2026-12-28", "source": "codex_jsonl", "kind": "codex", "model": "__all__", "granularity": "config_home", "total_tokens": 8000, "cost_usd": None},
                ],
            },
            "settings": {"cloud_api_enabled": state["cloud_api_enabled"]},
        }

    class MockQuotaHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads((self.rfile.read(length) if length > 0 else b"{}").decode("utf-8"))
            if self.headers.get("Authorization", "") != f"Bearer {token}":
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            path_only = self.path.split("?", 1)[0]
            if path_only == "/_hub/admin/interop/room/quota-overview":
                with lock:
                    self._send_json(200, build_overview())
                return
            if path_only == "/_hub/admin/interop/room/quota-action":
                act = body.get("action")
                with lock:
                    state["actions"].append(body)
                    if act == "ack_alert" and body.get("alert_id") == "qa_test_10":
                        state["alert_acked"] = True
                        self._send_json(200, {"ok": True, "action": act, "acknowledged": True})
                        return
                    if act == "toggle_cloud_api":
                        state["cloud_api_enabled"] = bool(body.get("enabled", False))
                        self._send_json(200, {"ok": True, "action": act, "cloud_api_enabled": state["cloud_api_enabled"]})
                        return
                    if act == "collect_now":
                        self._send_json(200, {"ok": True, "collected": 8, "errors": 0})
                        return
                    if act == "manual_unblock":
                        self._send_json(200, {"ok": True, "action": act, "pool_key": body.get("pool_key")})
                        return
                    if act == "manual_disable":
                        self._send_json(200, {"ok": True, "action": act, "manual_disabled": bool(body.get("enabled", True))})
                        return
                self._send_json(400, {"ok": False, "error": "bad_action"})
                return
            self._send_json(200, {"ok": True, "rooms": [], "pending_invites": []})

        do_GET = do_POST

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockQuotaHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    port = int(srv.server_address[1])

    try:
        hub_runtime = tmp_path / "hub-runtime.json"
        hub_runtime.write_text(json.dumps({"port": port, "local_token": token}), encoding="utf-8")
        fixture_exe = _compile_harness(tmp_path)

        env = dict(os.environ)
        for k in list(env.keys()):
            if k.startswith("GEMINI_MCP_") and k != "GEMINI_MCP_HUB_RUNTIME_PATH":
                env.pop(k, None)
        env["GEMINI_MCP_HUB_RUNTIME_PATH"] = str(hub_runtime)
        env["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "harness_state")
        env["OCU_HARNESS_VIEW_XAML"] = str(ROOT / "desktop" / "View.xaml")

        run = subprocess.run(
            [str(fixture_exe), str(quota_desktop_exe), "e2e"],
            capture_output=True, text=True, errors="replace", timeout=90, env=env,
        )
        assert run.returncode == 0, "STDOUT:\n" + run.stdout[-4000:] + "\nSTDERR:\n" + run.stderr[-4000:]
        assert "PASS Quota WPF E2E checks" in run.stdout

        with lock:
            acts = list(state["actions"])
        by_name = {a["action"]: a for a in acts}
        assert "ack_alert" in by_name and by_name["ack_alert"]["alert_id"] == "qa_test_10"
        assert "toggle_cloud_api" in by_name and by_name["toggle_cloud_api"]["enabled"] is True
        assert "collect_now" in by_name
        assert "manual_unblock" in by_name and by_name["manual_unblock"]["pool_key"] == "qpool_exh0" and by_name["manual_unblock"]["minutes"] == 30
        assert "manual_disable" in by_name and by_name["manual_disable"]["enabled"] is True
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_quota_overview_real_backend_payload_compatibility(quota_desktop_exe, tmp_path):
    st = LocalState(folder=tmp_path / "state")
    ctl = Controls(state=st)
    try:
        from open_computeruse.room_admin import get_room_bus

        bus = get_room_bus(ctl, st)
        qm = bus.get_quota_monitor()
        now = time.time()

        # Real collector-shaped results fed into QuotaMonitor.apply_collect_result.
        qm.apply_collect_result(
            {
                "member_key": "inst:codex:warn18",
                "kind": "codex",
                "pool_key": "qpool_real_warn",
                "identity_basis": "account_id",
                "home_path_resolved": str(tmp_path / "codex_warn"),
                "home_source": "env",
                "collector_kind": "codex_jsonl",
                "capability": "direct_remaining",
                "collect_status": "ok",
                "collect_message": "",
                "windows": [
                    {
                        "window_key": "codex:primary",
                        "remaining_pct": 18.0,
                        "resets_at": now + 3600,
                        "is_estimated": 0,
                        "source": "direct_file",
                        "confidence": "high",
                        "observed_at": now,
                        "sampled_at": now,
                    }
                ],
                "daily_usage": [],
                "cursors": [],
            },
            now=now,
        )
        qm.apply_collect_result(
            {
                "member_key": "inst:claude-code:nologin",
                "kind": "claude-code",
                "pool_key": "",
                "identity_basis": "home_dir_assumed",
                "home_path_resolved": str(tmp_path / "claude_nl"),
                "home_source": "default",
                "collector_kind": "claude_local",
                "capability": "not_logged_in",
                "collect_status": "not_logged_in",
                "collect_message": "未登录",
                "windows": [],
                "daily_usage": [],
                "cursors": [],
            },
            now=now,
        )
        qm.apply_collect_result(
            {
                "member_key": "inst:antigravity:lsdown",
                "kind": "antigravity",
                "pool_key": "",
                "identity_basis": "home_dir_assumed",
                "home_path_resolved": str(tmp_path / "ag_ls"),
                "home_source": "default",
                "collector_kind": "ag_ls",
                "capability": "direct_when_observed",
                "collect_status": "ls_not_running",
                "collect_message": "LS 未运行",
                "windows": [],
                "daily_usage": [],
                "cursors": [],
            },
            now=now,
        )
        qm.apply_collect_result(
            {
                "member_key": "inst:codex:estzero",
                "kind": "codex",
                "pool_key": "qpool_real_est0",
                "identity_basis": "home_dir_assumed",
                "home_path_resolved": str(tmp_path / "codex_est"),
                "home_source": "default",
                "collector_kind": "codex_jsonl",
                "capability": "consumption_only",
                "collect_status": "ok",
                "collect_message": "",
                "windows": [
                    {
                        "window_key": "codex:budget",
                        "remaining_pct": 0.0,
                        "is_estimated": 1,
                        "estimate_basis": "local_budget",
                        "source": "estimated_budget",
                        "confidence": "low",
                        "observed_at": now,
                        "sampled_at": now,
                    }
                ],
                "daily_usage": [
                    {
                        "upsert_mode": "snapshot",
                        "day": "2026-12-28",
                        "source": "opencode_db",
                        "home_key_hash": "hk_test_1",
                        "kind": "opencode",
                        "model": "sonnet",
                        "granularity": "workspace_device_aggregate",
                        "total_tokens": 5000,
                        "cost_usd": 0.1234,
                    }
                ],
                "cursors": [],
            },
            now=now,
        )

        status, payload = room_admin_dispatch("room/quota-overview", {"days": 7}, controls=ctl, state=st)
        assert status == 200 and payload["ok"] is True

        payload_path = tmp_path / "real_quota_overview.json"
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        fixture_exe = _compile_harness(tmp_path)
        env = dict(os.environ)
        env["OCU_HARNESS_VIEW_XAML"] = str(ROOT / "desktop" / "View.xaml")
        run = subprocess.run(
            [str(fixture_exe), str(quota_desktop_exe), "real_payload", str(payload_path)],
            capture_output=True, text=True, errors="replace", timeout=60, env=env,
        )
        assert run.returncode == 0, "STDOUT:\n" + run.stdout[-4000:] + "\nSTDERR:\n" + run.stderr[-4000:]
        assert "PASS real_payload WPF schema compatibility" in run.stdout
    finally:
        close_all_room_buses()
        try:
            if getattr(ctl, "interop", None) is not None and getattr(ctl.interop, "_conn", None) is not None:
                ctl.interop._conn.close()
        except Exception:
            pass
