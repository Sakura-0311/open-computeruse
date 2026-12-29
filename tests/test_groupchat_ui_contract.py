"""P2-C GroupChat desktop UI static contract + real WPF STA runtime & C#->HTTP round-trip tests."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

ALLOWED_ROOM_SUBROUTES = {
    "room/list",
    "room/create",
    "room/candidate-instances",
    "room/grant-matrix",
    "room/revoke-matrix",
    "room/members",
    "room/messages",
    "room/post",
    "room/settings",
    "room/mark-read",
    "room/invite",
    "room/kick",
    "room/role",
    "room/revoke-message",
    "room/control",
    "room/remote-oauth-consent",
    "room/remote-principals",
    "room/remote-principal/bind",
    "room/remote-principal/revoke",
    "room/remote-allow",
    "room/file-ticket",
}


def read_new_cs() -> str:
    p = ROOT / "desktop" / "CollaborationView.GroupChat.cs"
    assert p.is_file(), f"missing {p}"
    return p.read_text(encoding="utf-8")


def strip_cs_comments(text: str) -> str:
    # Remove block and line comments outside string literals for syntax-only assertions.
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


def test_groupchat_partial_and_mount_one_line_contract():
    text = read_new_cs()
    assert "namespace OpenComputerUseDesktop" in text
    assert "internal sealed partial class DesktopView" in text
    assert "private void InitializeGroupChatRoomView()" in text
    assert "partial void InitializeGroupChatRoomView" not in text, "handoff 7.1 requires ordinary private method"

    collab = (ROOT / "desktop" / "CollaborationView.cs").read_text(encoding="utf-8-sig")
    assert collab.count("InitializeGroupChatRoomView();") == 1
    clines = collab.replace("\r\n", "\n").split("\n")
    mount_indices = [idx for idx, ln in enumerate(clines) if ln.strip() == "InitializeGroupChatRoomView();"]
    assert len(mount_indices) == 1
    mount_idx = mount_indices[0]
    assert 40 <= mount_idx + 1 <= 120
    # Must be inside InitializeCollaborationView right after UpdateCollabSidebarControls();
    assert clines[mount_idx - 1].strip() == "UpdateCollabSidebarControls();"
    assert clines[mount_idx - 2].strip() == "TranslateCollaborationView();"


def test_groupchat_csharp5_syntax_and_legacy_redlines():
    text = read_new_cs()
    # Raw-source hard redlines (zero occurrences anywhere, even comments).
    for tok in ('$"', "nameof(", "?.", "=>"):
        assert tok not in text, f"forbidden C#5 token present in raw source: {tok!r}"
    code_only = strip_cs_comments(text)
    for tok in ("nameof(", "?.", "=>", "$\""):
        assert tok not in code_only
    assert not re.search(r"\{\s*get;\s*(set;)?\s*\}\s*=", code_only), "auto-property initializer found"

    for forbidden in ("session/create", "/interject", "interject", "BuildChatBubble(", "另一 Agent", "以用户身份插话", "实时旁观"):
        assert forbidden.lower() not in text.lower(), f"forbidden legacy/旁观 substring present: {forbidden}"
    assert "room/quota" not in text

    required = [
        "room/candidate-instances",
        "room/grant-matrix",
        "room/revoke-matrix",
        "room/file-ticket",
        "room/mark-read",
        "room/post",
        "room/remote-allow",
        "room/remote-principals",
        "BuildGroupChatItem",
        "BuildGroupChatBubbleContent",
        "GetAgentBrandIcon",
        "IsImeComposing",
        "ImmGetContext",
        "ImmGetCompositionStringW",
        "ImmReleaseContext",
        "0x0008",
        "Key.Return",
        "ModifierKeys.Shift",
        "Key.ImeProcessed",
        "ExtractAssociatedIcon",
        "BitmapFrame.Create",
        "商标归各自权利人所有",
        "QuotaPlaceholder",
        "#4F6BFF",
        "client_msg_id",
        "file_ids",
        "target_member_keys",
        "ExpandFull",
        "unread_for_user",
        "99+",
        "99",
        "before_seq",
        "after_seq",
    ]
    for r in required:
        assert r in text, f"missing required token {r}"
    # No fake percent formatting for quota in capsules (literal % for progress is absent).
    assert "utilization" not in text


def test_groupchat_routes_and_legacy_zero_drift():
    text = read_new_cs()
    literals = re.findall(r'"([^"\n]*)"', text)
    found_subs = set()
    for lit in literals:
        for m in re.finditer(r"(?<![A-Za-z0-9_])(room/[A-Za-z0-9_\-]+)", lit):
            found_subs.add(m.group(1))
    illegal = sorted(found_subs - ALLOWED_ROOM_SUBROUTES)
    assert not illegal, f"illegal room/... routes used in new UI code: {illegal}"
    assert "room/candidate-instances" in found_subs
    assert "room/file-ticket" in found_subs

    # CI-safe structural & security contracts (no machine-specific hashes or local paths).
    required_files = [
        "desktop/build.ps1",
        "desktop/SettingsNavigation.cs",
        "desktop/DesktopApp.cs",
        "src/open_computeruse/interop.py",
        "pyproject.toml",
    ]
    for rel in required_files:
        assert (ROOT / rel).is_file(), f"missing required file: {rel}"
    assert len(list((ROOT / "desktop" / "locales").glob("*.json"))) == 9

    build_ps1 = (ROOT / "desktop" / "build.ps1").read_text(encoding="utf-8-sig")
    assert "/langversion:5" in build_ps1
    assert "locales" in build_ps1
    assert "-OutputPath" in build_ps1 or "OutputPath" in build_ps1

    settings_nav = (ROOT / "desktop" / "SettingsNavigation.cs").read_text(encoding="utf-8-sig")
    assert "SettingsNavigation" in settings_nav
    for route_name in ('"Home"', '"Sidekick"', '"LocalAgent"', '"Advanced"'):
        assert route_name in settings_nav, f"missing route {route_name} in SettingsNavigation.cs"

    desktop_app = (ROOT / "desktop" / "DesktopApp.cs").read_text(encoding="utf-8-sig")
    assert "InitializeCollaborationView" in desktop_app
    assert "/_hub/admin/status" in desktop_app
    assert "ApplyBackendEmergencyKeyStatus" in desktop_app
    assert "InitializeGroupChatRoomView(" not in desktop_app, "GroupChat mount must stay unique in CollaborationView.cs"

    interop_py = (ROOT / "src" / "open_computeruse" / "interop.py").read_text(encoding="utf-8")
    assert "RISK_CONFIRM_REQUIRED" in interop_py
    assert "DELEGATE_TIER_DISABLED" in interop_py
    assert "def disable_all_matrix(" in interop_py

    import tomllib
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == "open-computeruse"
    assert isinstance(pyproject["project"]["version"], str) and pyproject["project"]["version"].strip()

    expected_connectors = (
        "LocalAgentConnector.cs",
        "LocalAgentConnector.Profiles.cs",
        "LocalAgentConnector.ProfileGuard.cs",
        "LocalAgentConnector.Registry.cs",
        "LocalAgentConnector.TestConnection.cs",
    )
    for cname in expected_connectors:
        assert (ROOT / "desktop" / cname).is_file(), f"missing connector file: {cname}"
    assert "ReplaceFileAtomicWithRetry" in (ROOT / "desktop" / "LocalAgentConnector.cs").read_text(encoding="utf-8-sig")
    assert "class ProfileGuard" in (ROOT / "desktop" / "LocalAgentConnector.ProfileGuard.cs").read_text(encoding="utf-8-sig")


@pytest.fixture(scope="module")
def groupchat_desktop_exe(tmp_path_factory):
    root_exe = ROOT / "opencomputeruse.exe"
    before_sha = hashlib.sha256(root_exe.read_bytes()).hexdigest() if root_exe.is_file() else None
    folder = tmp_path_factory.mktemp("p2c_groupchat_desktop")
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
        assert hashlib.sha256(root_exe.read_bytes()).hexdigest() == before_sha, "temp build must not modify repo-root exe"
    return out


def test_groupchat_temp_wpf_build_0_error(groupchat_desktop_exe):
    assert groupchat_desktop_exe.is_file()


GROUPCHAT_RUNTIME_HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

class GroupChatRuntimeFixture
{
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }

    static BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic;
    static BindingFlags SF = BindingFlags.Static | BindingFlags.NonPublic;

    static void SetF(object obj, string name, object val) { obj.GetType().GetField(name, F).SetValue(obj, val); }
    static object GetF(object obj, string name) { return obj.GetType().GetField(name, F).GetValue(obj); }

    static void PumpFor(Dispatcher disp, int ms)
    {
        var frame = new DispatcherFrame();
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(ms) };
        timer.Tick += delegate(object s, EventArgs e) { timer.Stop(); frame.Continue = false; };
        timer.Start();
        Dispatcher.PushFrame(frame);
        timer.Stop();
    }

    static void PumpUntil(Dispatcher disp, Func<bool> pred, int timeoutMs, string label)
    {
        var sw = System.Diagnostics.Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < timeoutMs)
        {
            PumpFor(disp, 40);
            if (pred()) return;
        }
        Check(false, "timeout pumping for: " + label);
    }

    static void CollectTexts(DependencyObject root, List<string> texts, List<Button> buttons, List<Image> images, List<Border> borders)
    {
        if (root == null) return;
        var tb = root as TextBlock;
        if (tb != null) texts.Add(tb.Text ?? "");
        var btn = root as Button;
        if (btn != null) { buttons.Add(btn); if (btn.Content is string) texts.Add((string)btn.Content); }
        var img = root as Image;
        if (img != null) images.Add(img);
        var bd = root as Border;
        if (bd != null) borders.Add(bd);
        foreach (object child in LogicalTreeHelper.GetChildren(root))
        {
            var d = child as DependencyObject;
            if (d != null) CollectTexts(d, texts, buttons, images, borders);
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string asmPath = args[0];
            string uploadFile = args[1];
            string downloadDest = args[2];

            var asm = Assembly.LoadFrom(asmPath);
            var i18nType = asm.GetType("OpenComputerUseDesktop.I18n", true);
            var setLocale = i18nType.GetMethod("SetLocale", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
            setLocale.Invoke(null, new object[] { "zh-CN", false });
            var app = Application.Current ?? new Application();
            var desktopAppType = asm.GetType("OpenComputerUseDesktop.DesktopApp");
            var loadWindow = desktopAppType.GetMethod("LoadWindow", BindingFlags.Static | BindingFlags.NonPublic);
            var win = (Window)loadWindow.Invoke(null, null);

            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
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

            var chatPanel = (StackPanel)win.FindName("CollabChatPanel");
            Check(chatPanel != null, "CollabChatPanel exists in View.xaml");
            int oldChildCount = chatPanel.Children.Count;
            object oldFirst = oldChildCount > 0 ? chatPanel.Children[0] : null;
            var parentPanel = chatPanel.Parent as Panel;
            Check(parentPanel != null, "CollabChatPanel has Panel parent");
            int parentCountBefore = parentPanel.Children.Count;

            // 1. Mount new view via real private method.
            viewType.GetMethod("InitializeGroupChatRoomView", F).Invoke(view, null);
            PumpFor(win.Dispatcher, 300);

            var root = (Grid)win.FindName("roomChatRoot");
            Check(root != null, "roomChatRoot registered and FindName works");
            Check(root.Visibility == Visibility.Visible, "roomChatRoot visible on default Chat tab");
            Check(chatPanel.Visibility == Visibility.Collapsed, "legacy CollabChatPanel is Collapsed");
            Check(chatPanel.Children.Count == oldChildCount, "legacy CollabChatPanel.Children count unchanged (not cleared)");
            if (oldChildCount > 0) Check(ReferenceEquals(chatPanel.Children[0], oldFirst), "legacy first child object preserved");
            Check(parentPanel.Children.Count == parentCountBefore + 2, "parent gained roomChatRoot and legacy diagnostic bar");
            var lbl = (TextBlock)win.FindName("CollabSubTabChatLabel");
            Check(lbl != null && lbl.Text == "群聊", "CollabSubTabChatLabel.Text == 群聊");
            Check((string)GetF(view, "collabSubTab") == "Chat", "collabSubTab == Chat");

            // 2. Sub-tab switching hides/shows new root while legacy panel stays hidden.
            var selectTab = viewType.GetMethod("SelectCollabSubTab", F);
            selectTab.Invoke(view, new object[] { "Matrix" });
            viewType.GetMethod("SyncGroupChatMountVisibility", F).Invoke(view, null);
            Check(root.Visibility == Visibility.Collapsed, "roomChatRoot hidden on Matrix tab");
            var matrixTabBtn = (Button)win.FindName("CollabSubTabChat");
            selectTab.Invoke(view, new object[] { "Chat" });
            matrixTabBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PumpFor(win.Dispatcher, 100);
            Check(root.Visibility == Visibility.Visible, "roomChatRoot visible again on Chat tab click");
            Check(chatPanel.Visibility == Visibility.Collapsed, "legacy chatPanel remains Collapsed after Chat tab click");

            // 3. Brand icons: non-null, frozen, cached; Claude real exe icon differs from OCU fallback on this machine.
            var getIcon = viewType.GetMethod("GetAgentBrandIcon", SF);
            foreach (string kind in new string[] { "codex", "claude-code", "antigravity", "cursor", "ocu" })
            {
                var icon1 = getIcon.Invoke(null, new object[] { kind }) as ImageSource;
                var icon2 = getIcon.Invoke(null, new object[] { kind }) as ImageSource;
                Check(icon1 != null, "brand icon non-null for " + kind);
                Check(icon1.IsFrozen, "brand icon frozen for " + kind);
                Check(icon1.Width > 0 && icon1.Height > 0, "brand icon has size for " + kind);
                Check(ReferenceEquals(icon1, icon2), "brand icon cached reference for " + kind);
            }
            var claudeIcon = getIcon.Invoke(null, new object[] { "claude-code" }) as ImageSource;
            var ocuIcon = getIcon.Invoke(null, new object[] { "ocu" }) as ImageSource;
            if (Environment.GetEnvironmentVariable("OCU_HARNESS_EXPECT_REAL_BRAND") == "1")
            {
                Check(!ReferenceEquals(claudeIcon, ocuIcon), "claude.exe extracted icon is distinct from OCU icon");
            }

            // 4. Bubble rendering: Agent 900-char long message (no 180-char truncation), targeted tag, attachment card.
            string longBody = new string('群', 900) + "尾部校验尾巴ENDMARK";
            // BuildGroupChatItem >800 shows first 800 chars + expand button + tail hidden block in logical tree.
            var agentMsg = new Dictionary<string, object>
            {
                { "id", "m_long_1" }, { "message_id", "m_long_1" }, { "seq", 101L },
                { "sender_member_key", "inst:codex:aaa" }, { "sender_kind", "agent" }, { "sender_member_kind", "instance" },
                { "sender_alias", "Codex 后端" }, { "msg_type", "chat" }, { "visibility", "targeted" },
                { "target_member_keys", new string[] { "inst:claude:bbb" } }, { "text", longBody },
                { "created_at", 1782000000.0 },
                { "files", new object[] { new Dictionary<string, object> { { "file_id", "fref_1" }, { "display_name", "release_notes.txt" }, { "size_bytes", 2048.0 }, { "script_like", true } } } }
            };
            var itemAgent = viewType.GetMethod("BuildGroupChatItem", F).Invoke(view, new object[] { agentMsg }) as FrameworkElement;
            Check(itemAgent != null, "BuildGroupChatItem agent non-null");
            var texts = new List<string>(); var buttons = new List<Button>(); var images = new List<Image>(); var borders = new List<Border>();
            CollectTexts(itemAgent, texts, buttons, images, borders);
            string joined = string.Join("|", texts.ToArray());
            Check(joined.Contains(new string('群', 700)), "long agent message NOT truncated to 180 chars");
            Check(joined.Contains("展开全文"), "long message has expand button");
            Check(joined.Contains("release_notes.txt"), "attachment card filename rendered");
            Check(joined.Contains("脚本文件"), "script_like warning tag rendered");
            Check(joined.Contains("下载"), "attachment download button rendered");
            Check(joined.Contains("仅发给"), "targeted visibility pill rendered");
            Check(images.Count >= 1 && images[0].Source != null, "agent bubble uses brand Image avatar");
            Check(images[0].Source is BitmapSource && ((BitmapSource)images[0].Source).PixelWidth >= 16, "agent avatar is real bitmap icon, not letter text");

            // Expand button click reveals tail text visually.
            var expandBtn = buttons.FirstOrDefault(b => Convert.ToString(b.Content) == "展开全文");
            Check(expandBtn != null, "expand button instance found");
            expandBtn.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(Convert.ToString(expandBtn.Content) == "收起", "expand toggles to collapse");

            // Own message local_user -> purple #4F6BFF bubble + 「我」avatar.
            var ownMsg = new Dictionary<string, object>
            {
                { "id", "m_own_1" }, { "message_id", "m_own_1" }, { "seq", 102L },
                { "sender_member_key", "local_user" }, { "sender_kind", "local_user" },
                { "sender_alias", "本机用户" }, { "msg_type", "chat" }, { "visibility", "room" },
                { "text", "本机发出的消息正文" }, { "created_at", 1782000060.0 }, { "files", new object[0] }
            };
            var itemOwn = viewType.GetMethod("BuildGroupChatItem", F).Invoke(view, new object[] { ownMsg }) as FrameworkElement;
            texts.Clear(); buttons.Clear(); images.Clear(); borders.Clear();
            CollectTexts(itemOwn, texts, buttons, images, borders);
            Check(string.Join("|", texts.ToArray()).Contains("我"), "own row renders 我 avatar");
            bool foundBlue = borders.Any(b => {
                var sb = b.Background as SolidColorBrush;
                return sb != null && sb.Color.ToString().EndsWith("4F6BFF", StringComparison.OrdinalIgnoreCase);
            });
            Check(foundBlue, "own bubble uses #4F6BFF theme blue-purple");

            // Verify en-US localization renders English labels without hardcoded Chinese.
            setLocale.Invoke(null, new object[] { "en-US", false });
            var itemAgentEn = viewType.GetMethod("BuildGroupChatItem", F).Invoke(view, new object[] { agentMsg }) as FrameworkElement;
            texts.Clear(); buttons.Clear(); images.Clear(); borders.Clear();
            CollectTexts(itemAgentEn, texts, buttons, images, borders);
            string joinedEn = string.Join("|", texts.ToArray());
            Check(joinedEn.Contains("Show full text"), "en-US expand button label missing: " + joinedEn);
            Check(joinedEn.Contains("Script file"), "en-US script tag missing: " + joinedEn);
            Check(joinedEn.Contains("Download"), "en-US download label missing: " + joinedEn);
            Check(joinedEn.Contains("Only to:"), "en-US targeted pill missing: " + joinedEn);
            setLocale.Invoke(null, new object[] { "zh-CN", false });

            // System message centered.
            var sysMsg = new Dictionary<string, object> { { "id", "s1" }, { "msg_type", "system" }, { "sender_kind", "system" }, { "text", "测试系统消息入群" }, { "created_at", 1782000070.0 } };
            var itemSys = viewType.GetMethod("BuildGroupChatItem", F).Invoke(view, new object[] { sysMsg }) as FrameworkElement;
            Check(itemSys is Border && ((Border)itemSys).HorizontalAlignment == HorizontalAlignment.Center, "system message centered border");

            // IsImeComposing callable and safe false in non-composing harness thread.
            var imeMethod = viewType.GetMethod("IsImeComposing", F);
            object imeRes = imeMethod.Invoke(view, null);
            Check(imeRes is bool && !(bool)imeRes, "IsImeComposing returns false when not composing IME");

            // 5. Real C# -> Python mock Hub HTTP upload roundtrip (static method).
            var upMethod = viewType.GetMethod("UploadGroupChatFileStream", SF);
            Check(upMethod != null, "UploadGroupChatFileStream method exists");
            object[] upArgs = new object[] { uploadFile, "rm_e2e_room", null, null };
            bool upOk = (bool)upMethod.Invoke(null, upArgs);
            Check(upOk, "UploadGroupChatFileStream real HTTP succeeded: " + Convert.ToString(upArgs[3]));
            var upResp = upArgs[2] as Dictionary<string, object>;
            Check(upResp != null && Convert.ToBoolean(upResp["ok"]), "upload response ok=true");

            // 6. Real C# -> ticket exchange + local_token Bearer POST download roundtrip.
            var dlMethod = viewType.GetMethod("DownloadGroupChatFileCore", F);
            Check(dlMethod != null, "DownloadGroupChatFileCore method exists");
            object[] dlArgs = new object[] { "fref_e2e_download_1", downloadDest, null };
            bool dlOk = (bool)dlMethod.Invoke(view, dlArgs);
            Check(dlOk, "DownloadGroupChatFileCore real HTTP succeeded: " + Convert.ToString(dlArgs[2]));

            // 7. Real C# SendGroupChatMessage failure keeps input text, success clears it.
            // Disable timer to avoid background list refreshes during assertions.
            var timer = (DispatcherTimer)GetF(view, "roomChatTimer");
            timer.Stop();
            SetF(view, "currentRoomId", "rm_e2e_room");
            var inputBox = (TextBox)GetF(view, "roomInputText");
            var sendBtn = (Button)GetF(view, "roomSendButton");
            var sendMethod = viewType.GetMethod("SendGroupChatMessage", F);

            inputBox.Text = "FAIL_KEEP_ME：这行中文在发送失败时必须完整保留";
            sendMethod.Invoke(view, null);
            PumpUntil(win.Dispatcher, delegate { return !(bool)GetF(view, "roomSending"); }, 10000, "failed send completion");
            PumpFor(win.Dispatcher, 150);
            Check(inputBox.Text == "FAIL_KEEP_ME：这行中文在发送失败时必须完整保留", "failed send preserved full input text without losing characters");
            var errBanner = (Border)GetF(view, "roomInputErrorBanner");
            Check(errBanner.Visibility == Visibility.Visible, "failure shows red error banner");

            inputBox.Text = "成功消息一条E2E";
            sendMethod.Invoke(view, null);
            PumpUntil(win.Dispatcher, delegate { return !(bool)GetF(view, "roomSending"); }, 10000, "success send completion");
            PumpUntil(win.Dispatcher, delegate { return string.IsNullOrEmpty(inputBox.Text); }, 5000, "success clears input text");
            Check(inputBox.Text == "", "success send cleared input box");
            timer.Stop();

            Console.WriteLine("METRIC brand_icons_ok=5 long_msg_chars=900 send_fail_keep=1 upload_http=1 ticket_download_http=1");
            Console.WriteLine("PASS GroupChat UI runtime E2E checks");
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
def test_groupchat_runtime_wpf_and_real_csharp_http_e2e(groupchat_desktop_exe, tmp_path):
    expected_upload = ("中文文件名内容：品牌图标群聊 E2E 上传测试。\n".encode("utf-8") * 900) + b"\x00\xffbinarytail"
    expected_download = ("DOWNLOAD-BINARY-中文下载\x00\xff".encode("utf-8") * 3000)
    upload_path = tmp_path / "中文上传样本.txt"
    upload_path.write_bytes(expected_upload)
    download_path = tmp_path / "downloaded_out.bin"

    token = "e2e-local-token-" + hashlib.sha256(b"p2c").hexdigest()[:16]
    upload_sha = hashlib.sha256(expected_upload).hexdigest()
    download_sha = hashlib.sha256(expected_download).hexdigest()

    records: list[dict] = []
    lock = threading.Lock()

    class MockHubHandler(BaseHTTPRequestHandler):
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

        def _send_bytes(self, code: int, payload: bytes, ctype: str = "application/octet-stream") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            auth = self.headers.get("Authorization", "")
            entry = {
                "method": self.command, "path": self.path, "auth": auth,
                "body_sha256": hashlib.sha256(body).hexdigest(),
                "body_len": len(body), "headers": {k.lower(): v for k, v in self.headers.items()},
            }
            with lock:
                records.append(entry)

            path_only = self.path.split("?", 1)[0]
            if auth != f"Bearer {token}":
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return

            if path_only == "/_hub/admin/room-attachment/upload" and self.command == "POST":
                with lock:
                    entry["upload_body"] = body
                self._send_json(200, {"ok": True, "file": {
                    "file_id": "fref_uploaded_e2e", "display_name": "中文上传样本.txt", "size_bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(), "media_kind": "text", "script_like": False,
                    "expires_at": 1893456000.0,
                }})
                return
            if path_only == "/_hub/admin/interop/room/file-ticket" and self.command == "POST":
                req = json.loads(body.decode("utf-8") or "{}")
                if req.get("file_id") != "fref_e2e_download_1":
                    self._send_json(400, {"ok": False, "error": "bad_file"})
                    return
                self._send_json(200, {"ok": True, "ticket": "mock_ticket_e2e_abcdef0123456789", "expires_in": 300, "file_id": req["file_id"]})
                return
            if path_only == "/_hub/admin/room-attachment/download" and self.command == "POST":
                if "ticket=mock_ticket_e2e_abcdef0123456789" not in self.path:
                    self._send_json(403, {"ok": False, "error": "bad_ticket"})
                    return
                self._send_bytes(200, expected_download)
                return

            if not path_only.startswith("/_hub/admin/interop/room/"):
                self._send_json(200, {"ok": True, "interop": {"nodes": []}})
                return

            sub = path_only[len("/_hub/admin/interop/"):]
            req = json.loads(body.decode("utf-8") or "{}")
            if sub == "room/list":
                self._send_json(200, {"ok": True, "rooms": [{
                    "room_id": "rm_e2e_room", "title": "联调E2E群", "member_count": 2, "online_count": 2,
                    "unread_for_user": 0, "last_seq": 2, "last_message_preview": "hi", "updated_at": 1782000000.0,
                    "paused": False, "allow_remote_members": False, "shared_files_enabled": True,
                }], "ok": True})
                return
            if sub == "room/messages":
                self._send_json(200, {"ok": True, "room_id": "rm_e2e_room", "title": "联调E2E群", "messages": [], "has_more": False, "server_time": 1782000000.0})
                return
            if sub == "room/members":
                self._send_json(200, {"ok": True, "room_id": "rm_e2e_room", "members": [
                    {"member_key": "inst:codex:aaa", "member_kind": "instance", "alias": "Codex A", "role": "member", "active": True, "presence_state": "online"},
                ]})
                return
            if sub == "room/post":
                txt = req.get("text", "")
                with lock:
                    entry["post_json"] = req
                if "FAIL_KEEP_ME" in txt:
                    self._send_json(400, {"ok": False, "error": "INVALID_ARGUMENT", "code": "INVALID_ARGUMENT", "message": "mock reject keep-input 校验"})
                    return
                self._send_json(200, {"ok": True, "message_id": "rmsg_e2e_1", "room_id": req.get("room_id"), "seq": 3, "files": []})
                return
            self._send_json(200, {"ok": True})

        do_POST = _handle
        do_GET = _handle

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHubHandler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    port = int(srv.server_address[1])

    try:
        hub_runtime = tmp_path / "hub-runtime.json"
        hub_runtime.write_text(json.dumps({"port": port, "local_token": token}), encoding="utf-8")

        cs_file = tmp_path / "GroupChatRuntimeFixture.cs"
        cs_file.write_text(GROUPCHAT_RUNTIME_HARNESS, encoding="utf-8")
        fixture_exe = tmp_path / "GroupChatRuntimeFixture.exe"

        wpf = CSC.parent / "WPF"
        comp = subprocess.run(
            [
                str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                f"/out:{fixture_exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                "/reference:System.Xaml.dll",
                "/reference:System.Core.dll",
                str(cs_file),
            ],
            capture_output=True, text=True, errors="replace", timeout=40,
        )
        assert comp.returncode == 0, comp.stdout + comp.stderr

        claude_exe = Path.home() / ".local" / "bin" / "claude.exe"
        env = dict(os.environ)
        for k in list(env.keys()):
            if k.startswith("GEMINI_MCP_") and k != "GEMINI_MCP_HUB_RUNTIME_PATH":
                env.pop(k, None)
        env["GEMINI_MCP_HUB_RUNTIME_PATH"] = str(hub_runtime)
        env["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "harness_state")
        env["OCU_STOP_BROADCAST_FILE"] = str(tmp_path / "esc.json")
        env["OCU_HARNESS_EXPECT_REAL_BRAND"] = "1" if claude_exe.is_file() else "0"

        run = subprocess.run(
            [str(fixture_exe), str(groupchat_desktop_exe), str(upload_path), str(download_path)],
            capture_output=True, text=True, errors="replace", timeout=120, env=env,
        )
        assert run.returncode == 0, "STDOUT:\n" + run.stdout[-4000:] + "\nSTDERR:\n" + run.stderr[-4000:]
        assert "PASS GroupChat UI runtime E2E checks" in run.stdout

        # Verify server-side evidence of real HTTP round-trips issued by compiled C# code.
        with lock:
            up_recs = [r for r in records if r["path"] == "/_hub/admin/room-attachment/upload"]
            assert len(up_recs) >= 1
            up_r = up_recs[0]
            assert "upload_body" in up_r and hashlib.sha256(up_r["upload_body"]).hexdigest() == upload_sha
            b64h = up_r["headers"].get("x-file-name-b64", "")
            decoded_name = base64.urlsafe_b64decode(b64h + "=" * (-len(b64h) % 4)).decode("utf-8")
            assert decoded_name == "中文上传样本.txt"
            assert up_r["headers"].get("x-room-id") == "rm_e2e_room"
            assert up_r["auth"] == f"Bearer {token}"

            dl_recs = [r for r in records if r["path"].startswith("/_hub/admin/room-attachment/download")]
            assert len(dl_recs) == 1 and dl_recs[0]["method"] == "POST"
            assert dl_recs[0]["auth"] == f"Bearer {token}"
            assert dl_recs[0]["body_len"] == 0

            post_recs = [r for r in records if r["path"] == "/_hub/admin/interop/room/post"]
            fail_posts = [r for r in post_recs if "post_json" in r and "FAIL_KEEP_ME" in r["post_json"].get("text", "")]
            ok_posts = [r for r in post_recs if "post_json" in r and r["post_json"].get("text") == "成功消息一条E2E"]
            assert len(fail_posts) >= 1 and len(ok_posts) >= 1
            cmid = ok_posts[0]["post_json"].get("client_msg_id", "")
            assert len(cmid) == 32 and all(c in "0123456789abcdef" for c in cmid)

        assert download_path.is_file()
        assert hashlib.sha256(download_path.read_bytes()).hexdigest() == download_sha
    finally:
        srv.shutdown()
        srv.server_close()


def test_groupchat_review_fixes_static_contract():
    src = read_new_cs()
    code = strip_cs_comments(src)

    # B-P2-1: group chat route uses unlimited MaxJsonLength helper and never touches TryPostHubAdminJson.
    assert "private static bool PostGroupChatJsonUnlimited(" in code
    i_rt = code.index("private static bool PostGroupChatRoute(")
    rt_end = code.index("private static bool PostGroupChatJsonUnlimited(")
    rt_body = code[i_rt:rt_end]
    assert "PostGroupChatJsonUnlimited(" in rt_body
    assert "TryPostHubAdminJson" not in rt_body
    j_start = rt_end
    j_end = code.index("private static string RespGroupChatError(", j_start)
    j_body = code[j_start:j_end]
    assert "MaxJsonLength" in j_body and "int.MaxValue" in j_body

    # B-P2-9: timer tick re-entry guard set in try and cleared in finally.
    assert "roomTimerTickInProgress" in code
    ti = code.index("if (roomTimerTickInProgress) return;")
    win = code[max(0, ti - 120):ti + 360]
    assert "roomTimerTickInProgress = true;" in win and "GroupChatTimerTick();" in win
    assert "finally" in win and "roomTimerTickInProgress = false;" in win

    # B-P2-7/8: checked download core with sha256/size verification, legacy 3-arg signature preserved.
    assert "DownloadGroupChatFileCoreChecked(" in code
    assert "private bool DownloadGroupChatFileCore(string fileId, string targetPath, out string errMsg)" in code
    ci = code.index("private bool DownloadGroupChatFileCoreChecked(")
    cbody = code[ci:ci + 7000]
    assert "SHA256.Create()" in cbody and "size_bytes" in cbody and "sha256" in cbody

    # B-P2-2: local_user pending invites hint consumed from room/list and clickable.
    assert "UpdateGroupChatInviteHint(" in code and '"pending_invites"' in src
    hi = code.index("private void UpdateGroupChatInviteHint(")
    hbody = code[hi:hi + 2200]
    assert "Visibility.Visible" in hbody and "Visibility.Collapsed" in hbody

    # B-P2-3: IME query failure defaults to composing=true (never swallow Enter mid-composition).
    ime_i = code.index("bool IsImeComposing()")
    ime_body = code[ime_i:ime_i + 2200]
    assert "catch" in ime_body and "return true;" in ime_body

    # B-P2-4: invite mode hides permission/delegation controls and forces wantDelegate=false in invite mode.
    assert "!inviteMode && grantDelBox.IsChecked == true" in code
    assert "inviteMode" in code and "Visibility.Collapsed" in code


GROUPCHAT_REVIEW_REGRESSION_HARNESS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows;
using System.Windows.Threading;

class GroupChatReviewRegressionFixture
{
    static void Check(bool ok, string msg) { if (!ok) throw new Exception("CHECK FAILED: " + msg); }
    static BindingFlags F = BindingFlags.Instance | BindingFlags.NonPublic;
    static BindingFlags SF = BindingFlags.Static | BindingFlags.NonPublic;

    static string ShaHex(byte[] data)
    {
        using (var sha = SHA256.Create())
        {
            byte[] h = sha.ComputeHash(data);
            var sb = new System.Text.StringBuilder();
            foreach (byte b in h) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            string asmPath = args[0];
            string badDest1 = args[1];
            string badDest2 = args[2];
            string goodDest = args[3];
            string wrapDest = args[4];
            string expectedSha = args[5];
            int expectedLen = int.Parse(args[6]);

            var asm = Assembly.LoadFrom(asmPath);
            var i18nType = asm.GetType("OpenComputerUseDesktop.I18n", true);
            var setLocale = i18nType.GetMethod("SetLocale", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
            setLocale.Invoke(null, new object[] { "zh-CN", false });
            var app = Application.Current ?? new Application();
            var viewType = asm.GetType("OpenComputerUseDesktop.DesktopView");
            object view = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(viewType);

            // 1. >2MB JSON request AND >2MB JSON response through PostGroupChatRoute (room/post).
            int bigIn = 2300000;
            string padIn = new string('x', bigIn);
            var body = new Dictionary<string, object> { { "room_id", "rm_big_json" }, { "text", padIn } };
            object[] rArgs = new object[] { "room/post", body, null };
            bool okBig = (bool)viewType.GetMethod("PostGroupChatRoute", SF).Invoke(null, rArgs);
            Check(okBig, "PostGroupChatRoute failed on >2MB JSON body");
            var resp = rArgs[2] as Dictionary<string, object>;
            Check(resp != null && resp.ContainsKey("pad_back"), "resp missing pad_back");
            string padBack = Convert.ToString(resp["pad_back"]);
            Check(padBack.Length == 2250000, "pad_back length mismatch: " + padBack.Length);
            Console.WriteLine("METRIC big_json_in_chars=" + padIn.Length + " big_json_out_chars=" + padBack.Length);

            // 2. DownloadGroupChatFileCoreChecked: sha256 mismatch must refuse and leave no target file.
            MethodInfo mChecked = viewType.GetMethod("DownloadGroupChatFileCoreChecked", F);
            Check(mChecked != null, "DownloadGroupChatFileCoreChecked missing");
            var badShaMeta = new Dictionary<string, object> {
                { "size_bytes", (object)expectedLen }, { "sha256", new string('0', 64) }
            };
            object[] a1 = new object[] { "fref_reg_dl_1", badDest1, badShaMeta, null };
            bool rBadSha = (bool)mChecked.Invoke(view, a1);
            string err1 = a1[3] as string ?? "";
            Check(!rBadSha, "sha256 mismatch download unexpectedly succeeded");
            Check(!File.Exists(badDest1), "sha256 mismatch left target file on disk");
            Check(err1.Length > 0, "sha256 mismatch returned empty errMsg");

            // 3. size_bytes mismatch must also refuse even with right sha256.
            var badSizeMeta = new Dictionary<string, object> {
                { "size_bytes", (object)(expectedLen + 123) }, { "sha256", expectedSha }
            };
            object[] a2 = new object[] { "fref_reg_dl_1", badDest2, badSizeMeta, null };
            bool rBadSize = (bool)mChecked.Invoke(view, a2);
            Check(!rBadSize, "size mismatch download unexpectedly succeeded");
            Check(!File.Exists(badDest2), "size mismatch left target file on disk");

            // 4. Correct sha256 + size_bytes succeeds.
            var goodMeta = new Dictionary<string, object> {
                { "size_bytes", (object)expectedLen }, { "sha256", expectedSha }
            };
            object[] a3 = new object[] { "fref_reg_dl_1", goodDest, goodMeta, null };
            bool rGood = (bool)mChecked.Invoke(view, a3);
            Check(rGood, "valid download failed: " + (a3[3] as string));
            Check(File.Exists(goodDest) && ShaHex(File.ReadAllBytes(goodDest)) == expectedSha, "goodDest sha mismatch");

            // 5. Legacy 3-arg DownloadGroupChatFileCore still works via reflection.
            MethodInfo mWrap = viewType.GetMethod("DownloadGroupChatFileCore", F);
            Check(mWrap != null, "3-arg DownloadGroupChatFileCore missing");
            object[] a4 = new object[] { "fref_reg_dl_1", wrapDest, null };
            bool rWrap = (bool)mWrap.Invoke(view, a4);
            Check(rWrap && File.Exists(wrapDest), "legacy 3-arg DownloadGroupChatFileCore failed");

            Console.WriteLine("PASS GroupChat review UI regression checks");
            return 0;
        }
        catch (Exception ex)
        {
            Console.WriteLine("HARNESS FAIL: " + ex);
            return 2;
        }
    }
}
"""


@pytest.mark.skipif(os.name != "nt" or not CSC.exists(), reason="Windows WPF required")
def test_groupchat_review_fixes_runtime_regressions(groupchat_desktop_exe, tmp_path):
    expected_bytes = ("P2-UI-SHA256-CHECK-中文正文\x00\xff".encode("utf-8")) * 1500
    expected_sha = hashlib.sha256(expected_bytes).hexdigest()

    token = "reg-token-" + hashlib.sha256(b"p2-review-reg").hexdigest()[:16]
    big_post_text_lens: list[int] = []
    dl_hits: list[int] = []
    lock = threading.Lock()

    class RegMockHandler(BaseHTTPRequestHandler):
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
            body = self.rfile.read(length) if length > 0 else b""
            auth = self.headers.get("Authorization", "")
            path_only = self.path.split("?", 1)[0]
            if auth != f"Bearer {token}":
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if path_only == "/_hub/admin/interop/room/post":
                req = json.loads(body.decode("utf-8") or "{}")
                with lock:
                    big_post_text_lens.append(len(req.get("text", "")))
                self._send_json(200, {"ok": True, "message_id": "rmsg_big", "pad_back": "y" * 2250000})
                return
            if path_only == "/_hub/admin/interop/room/file-ticket":
                self._send_json(200, {"ok": True, "ticket": "mock_reg_ticket_0123456789abcdef", "expires_in": 300, "file_id": "fref_reg_dl_1"})
                return
            if path_only == "/_hub/admin/room-attachment/download":
                if "ticket=mock_reg_ticket_0123456789abcdef" not in self.path:
                    self._send_json(403, {"ok": False, "error": "bad_ticket"})
                    return
                with lock:
                    dl_hits.append(1)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(expected_bytes)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(expected_bytes)
                return
            self._send_json(200, {"ok": True})

        do_GET = do_POST

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RegMockHandler)
    srv.daemon_threads = True
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    port = int(srv.server_address[1])

    try:
        hub_runtime = tmp_path / "hub-runtime.json"
        hub_runtime.write_text(json.dumps({"port": port, "local_token": token}), encoding="utf-8")

        cs_file = tmp_path / "GroupChatReviewRegression.cs"
        cs_file.write_text(GROUPCHAT_REVIEW_REGRESSION_HARNESS, encoding="utf-8")
        fixture_exe = tmp_path / "GroupChatReviewRegression.exe"

        wpf = CSC.parent / "WPF"
        comp = subprocess.run(
            [
                str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                f"/out:{fixture_exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                "/reference:System.Xaml.dll",
                "/reference:System.Core.dll",
                str(cs_file),
            ],
            capture_output=True, text=True, errors="replace", timeout=40,
        )
        assert comp.returncode == 0, comp.stdout + comp.stderr

        env = dict(os.environ)
        for k in list(env.keys()):
            if k.startswith("GEMINI_MCP_") and k != "GEMINI_MCP_HUB_RUNTIME_PATH":
                env.pop(k, None)
        env["GEMINI_MCP_HUB_RUNTIME_PATH"] = str(hub_runtime)
        env["GEMINI_MCP_STATE_DIR"] = str(tmp_path / "harness_state")

        run = subprocess.run(
            [
                str(fixture_exe), str(groupchat_desktop_exe),
                str(tmp_path / "bad_sha.bin"), str(tmp_path / "bad_size.bin"),
                str(tmp_path / "good.bin"), str(tmp_path / "wrap.bin"),
                expected_sha, str(len(expected_bytes)),
            ],
            capture_output=True, text=True, errors="replace", timeout=90, env=env,
        )
        assert run.returncode == 0, "STDOUT:\n" + run.stdout[-4000:] + "\nSTDERR:\n" + run.stderr[-4000:]
        assert "PASS GroupChat review UI regression checks" in run.stdout
        with lock:
            assert big_post_text_lens and big_post_text_lens[0] == 2300000
            assert len(dl_hits) >= 4
    finally:
        srv.shutdown()
        srv.server_close()
