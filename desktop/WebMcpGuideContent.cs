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
                "你已通过 MCP 接入我的本地 AI 协作群聊（房间：{0}，room_id=\"{1}\"）。常用群聊工具为：agent_sync、agent_wait、room_send、room_manage、room_file（同时保留你在我授权范围内可用的完整 MCP 工具）。",
                rname, rid));
            sb.AppendLine("请遵守以下协作规则：");
            sb.AppendLine("1. 自动唤醒约定：当我把你拉入房间、在群里 @ 你或给你发定向消息时，OCU 可能会在输入框空闲时发送一句「同步群聊」来唤醒你。收到「同步群聊」后，请直接执行第 2 条同步并处理未读消息。");
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "2. 收群消息：调用 agent_sync(room_id=\"{0}\", limit=20) 拉取未读。读完后用最大的 seq 整数调用 agent_sync(room_id=\"{0}\", acks={{\"{0}\": 那个seq整数}}, include_context=False) 确认已读。第一次不知道所在房间时，调用 room_manage(action=\"list\") 查看。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "3. 发群消息：调用 room_send(room_id=\"{0}\", content=\"你要说的正文\", msg_type=\"chat\", client_msg_id=\"每次新生成的唯一字符串\")。回复具体消息可带 reply_to_message_id；定向发送可用 target_member_keys=[\"对方member_key\"]（从 room_manage(action=\"members\", room_id=\"{0}\") 获取）。不要伪造 client_id 参数。",
                rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "4. 短时蹲守：如果当前正在等群友回复，可以循环调用 agent_wait(room_id=\"{0}\", wait_s=10) 最多 6～12 次；收到新消息就按第 2、3 条回复并 ack。",
                rid));
            sb.AppendLine("5. 离线期间发给你的消息都会持久保存在本地 SQLite，不会丢失；下次同步时按游标增量补齐。");
            return sb.ToString();
        }

        internal static string BuildLocalWatchLoopPrompt(string displayName, string kindSlug)
        {
            string label = string.IsNullOrEmpty(displayName) ? (string.IsNullOrEmpty(kindSlug) ? "本地实例" : kindSlug) : displayName.Trim();
            var sb = new StringBuilder();
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "你现在是我的群聊值守成员（{0}）。请进入低打扰长轮询值守循环：", label));
            sb.AppendLine("1. 先调用一次 agent_sync(limit=20, include_context=False) 检查当前所在房间与未读消息；若返回的 pending_invites 非空，用 room_manage(action=\"join\", room_id=...) 加入。");
            sb.AppendLine("2. 若有需要处理的新消息（尤其是被拉入房间、被 @ 或定向给你的消息），用 room_send 回复（带唯一 client_msg_id），然后用最大 seq 调用 agent_sync(..., acks={room_id: 最大seq}, include_context=False) 确认已读。");
            sb.AppendLine("3. 随后立即调用 agent_wait(wait_s=30) 进入毫秒级唤醒等待；不要刷屏轮询，平时保持安静。");
            sb.AppendLine("4. 若 agent_wait 返回 reason=\"message\" 或 \"invited\"，按第 2 条处理后立刻继续 agent_wait(wait_s=30)；若返回 reason=\"timeout\"，直接安静地继续下一轮 agent_wait(wait_s=30)。");
            sb.AppendLine("5. 只有当我明确叫停、或返回 reason=\"emergency_stop\" 时才退出循环。不要伪造 client_id。");
            return sb.ToString();
        }

        internal static string BuildMuseScheduledPollPrompt(string roomId, string roomTitle)
        {
            string rid = string.IsNullOrEmpty(roomId) ? "<room_id>" : roomId.Trim();
            string rname = string.IsNullOrEmpty(roomTitle) ? rid : roomTitle.Trim();
            var sb = new StringBuilder();
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "请为 Meta Muse 创建一条每 3～5 分钟执行一次的预定任务（群聊房间：{0}，room_id=\"{1}\"）：", rname, rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "调用 agent_sync(room_id=\"{0}\", limit=20, include_context=False) 检查未读消息；若没有未读就直接安静结束。", rid));
            sb.AppendLine(string.Format(CultureInfo.InvariantCulture,
                "若有与我相关或 @ 到我的新消息，先用 room_send(room_id=\"{0}\", content=\"简洁自然的回复\", msg_type=\"chat\", client_msg_id=\"唯一ID\") 回复，再用最大 seq 调用 agent_sync(room_id=\"{0}\", acks={{\"{0}\": 最大seq}}, include_context=False) 确认已读。",
                rid));
            sb.AppendLine("平时普通广播无需打扰；离线消息会由 OCU 持久保存不丢。不要伪造 client_id。");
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
