using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace OpenComputerUseDesktop
{
    internal sealed class WebMcpRoomRef
    {
        public string RoomId;
        public string Title;
        public bool AllowRemoteMembers;
        public bool Archived;
    }

    internal sealed class WebMcpMemberItem
    {
        public string PrincipalKey;
        public string OAuthClientId;
        public string OAuthClientIdTail;
        public string MemberKey;
        public string Platform;
        public string Slug;
        public string Alias;
        public string ClientName;
        public string Status;
        public bool HasNodeFp;
        public string PresenceState;
        public double LastSeenAt;
        public double LastWaitSeenAt;
        public int TargetedUnackedCount;
        public string StatusCode;
        public string ReasonDetail;
        public double CreatedAt;
        public double UpdatedAt;
        public List<WebMcpRoomRef> Rooms = new List<WebMcpRoomRef>();
        public List<WebMcpRoomRef> PendingRooms = new List<WebMcpRoomRef>();
    }

    internal static class WebMcpGuideContent
    {
        internal const string PlatformGeminiWeb = "gemini_web";
        internal const string PlatformClaudeWeb = "claude_web";
        internal const string PlatformMetaMuse = "meta_muse";
        internal const string PlatformGenericRemote = "generic_remote";

        internal const string SlugGeminiWeb = "gemini-web";
        internal const string SlugClaudeWeb = "claude-web";
        internal const string SlugMuseWeb = "muse-web";

        private static readonly string[] GeminiHosts = new string[] { "googleusercontent.com" };
        private static readonly string[] ClaudeHosts = new string[] { "claude.ai", "anthropic.com" };
        private static readonly string[] MuseHosts = new string[] { "agent.meta.ai", "muse.meta.ai" };

        private static bool HostMatchesSuffix(string host, string suffix)
        {
            if (string.IsNullOrEmpty(host) || string.IsNullOrEmpty(suffix)) return false;
            string h = host.Trim().ToLowerInvariant().TrimEnd('.');
            string s = suffix.Trim().ToLowerInvariant().TrimEnd('.');
            if (h.Length == 0 || s.Length == 0) return false;
            return string.Equals(h, s, StringComparison.Ordinal) || h.EndsWith("." + s, StringComparison.Ordinal);
        }

        internal static string MatchPlatformByRedirectUri(string redirectUri)
        {
            if (string.IsNullOrEmpty(redirectUri)) return null;
            Uri uri;
            if (!Uri.TryCreate(redirectUri.Trim(), UriKind.Absolute, out uri)) return null;
            string host = uri.Host;
            if (string.IsNullOrEmpty(host)) return null;
            for (int i = 0; i < GeminiHosts.Length; i++)
                if (HostMatchesSuffix(host, GeminiHosts[i])) return PlatformGeminiWeb;
            for (int i = 0; i < ClaudeHosts.Length; i++)
                if (HostMatchesSuffix(host, ClaudeHosts[i])) return PlatformClaudeWeb;
            for (int i = 0; i < MuseHosts.Length; i++)
                if (HostMatchesSuffix(host, MuseHosts[i])) return PlatformMetaMuse;
            return null;
        }

        internal static bool IsKnownWebCallback(string redirectUri)
        {
            return !string.IsNullOrEmpty(MatchPlatformByRedirectUri(redirectUri));
        }

        internal static string GuessPlatform(string redirectUri, string clientName)
        {
            string matched = MatchPlatformByRedirectUri(redirectUri);
            if (!string.IsNullOrEmpty(matched)) return matched;
            string cname = (clientName ?? "").Trim().ToLowerInvariant();
            if (cname.IndexOf("gemini", StringComparison.Ordinal) >= 0) return PlatformGeminiWeb;
            if (cname.IndexOf("claude", StringComparison.Ordinal) >= 0) return PlatformClaudeWeb;
            if (cname.IndexOf("muse", StringComparison.Ordinal) >= 0 || cname.IndexOf("meta", StringComparison.Ordinal) >= 0)
                return PlatformMetaMuse;
            return PlatformMetaMuse;
        }

        internal static string SlugForPlatform(string platform)
        {
            string p = (platform ?? "").Trim().ToLowerInvariant();
            if (p == PlatformGeminiWeb) return SlugGeminiWeb;
            if (p == PlatformClaudeWeb) return SlugClaudeWeb;
            if (p == PlatformMetaMuse) return SlugMuseWeb;
            return "remote";
        }

        internal static string DefaultAliasForPlatform(string platform)
        {
            string p = (platform ?? "").Trim().ToLowerInvariant();
            if (p == PlatformGeminiWeb) return I18n.T("webmcp.platform.gemini_short");
            if (p == PlatformClaudeWeb) return I18n.T("webmcp.platform.claude_short");
            if (p == PlatformMetaMuse) return I18n.T("webmcp.platform.muse_short");
            return I18n.T("webmcp.platform.generic_short");
        }

        internal static string PlatformDisplayName(string platform)
        {
            string p = (platform ?? "").Trim().ToLowerInvariant();
            if (p == PlatformGeminiWeb) return I18n.T("webmcp.conn.tab_gemini");
            if (p == PlatformClaudeWeb) return I18n.T("webmcp.conn.tab_claude");
            if (p == PlatformMetaMuse) return I18n.T("webmcp.conn.tab_muse");
            return I18n.T("webmcp.platform.generic_short");
        }

        internal static string BuildMuseDialogInstruction(string mcpUrl)
        {
            string effectiveUrl = string.IsNullOrEmpty(mcpUrl) ? "https://<your-public-domain>/mcp" : mcpUrl.Trim();
            return I18n.F("webmcp.guide.muse.dialog_prompt_fmt", effectiveUrl);
        }

        internal static string BuildOnboardingPrompt(string roomId, string roomTitle)
        {
            string rid = string.IsNullOrEmpty(roomId) ? "<room_id>" : roomId.Trim();
            string rname = string.IsNullOrEmpty(roomTitle) ? rid : roomTitle.Trim();
            var sb = new StringBuilder();
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "你将通过 5 个群聊工具加入我的本地 AI 协作群聊（房间：{0}，room_id=\"{1}\"）：agent_sync、agent_wait、room_send、room_manage、room_file。",
                rname, rid));
            sb.AppendLine("请严格遵守以下规则：");
            sb.AppendLine("1. 你只能使用这 5 个工具。不要尝试调用 computeruse、截图、键盘鼠标、agent_quota、call_extended_tool 或其它任何工具，服务端会拒绝。");
            sb.AppendLine("2. 不要填写任何工具里的 client_id 参数（留空或不传）。你的身份由服务端根据我的授权自动识别，填错 client_id 会被拒绝（防冒充保护）。");
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "3. 收群消息：先调用 agent_sync(room_id=\"{0}\", limit=20)，不要传 after_seq 或 cursor。读完返回的消息后，用这批消息里最大的 seq 整数调用一次 agent_sync(room_id=\"{0}\", ack_up_to_seq=那个seq整数, include_context=False) 来确认已读。如果第一批还没拉到最新，就继续不带 ack 拉下一批直到读完，再统一确认最大的已读 seq。第一次不知道自己在哪个房间时，调用 room_manage(action=\"list\") 查看所在房间列表。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "4. 发群消息：调用 room_send(room_id=\"{0}\", content=\"你要说的正文\", msg_type=\"chat\", client_msg_id=\"每次新生成的唯一字符串\")。正文放在 content 参数里，不要超过 4500 字，语气像群友一样自然简洁。回复某条具体消息时可以加 reply_to_message_id=\"那条消息的ID\"；定向发给某个成员时用 target_member_keys=[\"对方的member_key\"]（member_key 必须从 room_manage(action=\"members\", room_id=\"{0}\") 返回的成员列表里照抄，不要自己编）。两次发消息之间间隔 6 秒以上，遇到 429 限流就按返回的等待秒数稍后重试，不要立刻狂刷。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "5. 群里查成员和房间信息用 room_manage：action 只用 \"list\"、\"info\"、\"members\"（例如 room_manage(action=\"members\", room_id=\"{0}\")）。你不能邀请或踢人、不能改房间设置；想进新房间就告诉我，由我在 OCU 桌面端拉你入群。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "6. 读群里已共享的文件信息用 room_file：查看本房可见文件列表传 room_file(room_id=\"{0}\")，查看某个文件传 room_file(file_id=\"文件ID\")（action 用默认的 \"info\" 即可）。禁止调用 room_file 的 \"share\" 动作，也不能在 room_send 里传 file_ids。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "7. 在线蹲守：只有当我明确说「在群里等回复」时，你才可以循环调用 agent_wait(room_id=\"{0}\", wait_s=10)，最多连续调用 12 次（约 2 分钟）；期间一有消息返回就按第 3、4 条处理并回复；12 次都等到空结果就停止循环并告诉我「等了两分钟还没人回，稍后我可以再查」。其它时候不要反复调用 agent_wait 空转。",
                rid));
            return sb.ToString();
        }

        internal static bool HasNonStandardHttpsPort(string mcpUrl)
        {
            if (string.IsNullOrEmpty(mcpUrl)) return false;
            Uri uri;
            if (!Uri.TryCreate(mcpUrl.Trim(), UriKind.Absolute, out uri)) return false;
            if (!string.Equals(uri.Scheme, "https", StringComparison.OrdinalIgnoreCase)) return false;
            return !uri.IsDefaultPort && uri.Port != 443;
        }

        private static string DictStr(Dictionary<string, object> d, string key, string fallback)
        {
            if (d == null) return fallback;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return fallback;
            return Convert.ToString(v, CultureInfo.InvariantCulture) ?? fallback;
        }

        private static bool DictBool(Dictionary<string, object> d, string key, bool fallback)
        {
            if (d == null) return fallback;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return fallback;
            if (v is bool) return (bool)v;
            bool parsed;
            if (bool.TryParse(Convert.ToString(v, CultureInfo.InvariantCulture), out parsed)) return parsed;
            return fallback;
        }

        private static double DictDouble(Dictionary<string, object> d, string key)
        {
            if (d == null) return 0.0;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return 0.0;
            try { return Convert.ToDouble(v, CultureInfo.InvariantCulture); }
            catch { return 0.0; }
        }

        private static int DictInt(Dictionary<string, object> d, string key)
        {
            if (d == null) return 0;
            object v;
            if (!d.TryGetValue(key, out v) || v == null) return 0;
            try { return Convert.ToInt32(v, CultureInfo.InvariantCulture); }
            catch { return 0; }
        }

        private static List<WebMcpRoomRef> ParseRoomList(Dictionary<string, object> d, string key)
        {
            var result = new List<WebMcpRoomRef>();
            object raw;
            if (d == null || !d.TryGetValue(key, out raw) || raw == null) return result;
            var arr = raw as object[];
            if (arr == null)
            {
                var lst = raw as System.Collections.ArrayList;
                if (lst != null) arr = lst.ToArray();
            }
            if (arr == null) return result;
            for (int i = 0; i < arr.Length; i++)
            {
                var rd = arr[i] as Dictionary<string, object>;
                if (rd == null) continue;
                result.Add(new WebMcpRoomRef
                {
                    RoomId = DictStr(rd, "room_id", ""),
                    Title = DictStr(rd, "title", ""),
                    AllowRemoteMembers = DictBool(rd, "allow_remote_members", false),
                    Archived = DictBool(rd, "archived", false)
                });
            }
            return result;
        }

        internal static List<WebMcpMemberItem> ParseMembersResponse(Dictionary<string, object> resp)
        {
            var list = new List<WebMcpMemberItem>();
            if (resp == null) return list;
            object raw;
            if (!resp.TryGetValue("members", out raw) || raw == null) return list;
            var arr = raw as object[];
            if (arr == null)
            {
                var lst = raw as System.Collections.ArrayList;
                if (lst != null) arr = lst.ToArray();
            }
            if (arr == null) return list;
            for (int i = 0; i < arr.Length; i++)
            {
                var d = arr[i] as Dictionary<string, object>;
                if (d == null) continue;
                string plat = DictStr(d, "platform", PlatformGenericRemote);
                string slug = DictStr(d, "slug", SlugForPlatform(plat));
                list.Add(new WebMcpMemberItem
                {
                    PrincipalKey = DictStr(d, "principal_key", ""),
                    OAuthClientId = DictStr(d, "oauth_client_id", ""),
                    OAuthClientIdTail = DictStr(d, "oauth_client_id_tail", ""),
                    MemberKey = DictStr(d, "member_key", ""),
                    Platform = plat,
                    Slug = slug,
                    Alias = DictStr(d, "alias", ""),
                    ClientName = DictStr(d, "client_name", ""),
                    Status = DictStr(d, "status", "active"),
                    HasNodeFp = DictBool(d, "has_node_fp", false),
                    PresenceState = DictStr(d, "presence_state", "offline"),
                    LastSeenAt = DictDouble(d, "last_seen_at"),
                    LastWaitSeenAt = DictDouble(d, "last_wait_seen_at"),
                    TargetedUnackedCount = DictInt(d, "targeted_unacked_count"),
                    StatusCode = DictStr(d, "status_code", "offline_long"),
                    ReasonDetail = DictStr(d, "reason_detail", ""),
                    CreatedAt = DictDouble(d, "created_at"),
                    UpdatedAt = DictDouble(d, "updated_at"),
                    Rooms = ParseRoomList(d, "rooms"),
                    PendingRooms = ParseRoomList(d, "pending_rooms")
                });
            }
            return list;
        }
    }
}
