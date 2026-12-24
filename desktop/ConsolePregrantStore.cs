using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    // This is a trusted local desktop writer, not an MCP authorization endpoint.
    // Runtime consumers only read the DPAPI file, and independently enforce the master switch and risk.
    internal sealed class ConsolePregrantStore
    {
        internal const int MaxBytes = 128 * 1024, MaxRules = 256;
        internal static readonly string[] Actions = { "observe", "click", "input", "file_read", "file_write", "command", "launch", "drag", "navigate", "window", "clipboard", "file_delete", "clipboard_read", "clipboard_write", "browser_download" };
        // Keep the legacy clipboard key readable/revocable, but not selectable:
        // every new clipboard action has a distinct read/write authorization.
        internal static readonly string[] SelectableActions = Array.FindAll(Actions, action => action != "clipboard");
        internal static readonly string[] SafeSources = { "sidekick", "local_stdio", "spark-web", "gemini-windows" };
        internal static readonly string[] FullSources = { "full-access-local_http", "full-access-public_tunnel", "full-access-oauth-local_http", "full-access-oauth-public_tunnel" };
        internal static readonly string[] Risks = { "L1", "L2", "L3" };
        internal static readonly string[] Durations = { "7d", "30d", "forever" };
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly string folder, path;
        private readonly bool full;
        internal sealed class Rule
        {
            public string id { get; set; }
            public string action { get; set; }
            public string source { get; set; }
            public string max_risk { get; set; }
            public string duration { get; set; }
            public long created { get; set; }
            public long? expires { get; set; }
        }
        internal sealed class State
        {
            public int version { get; set; }
            public string revision { get; set; }
            public List<Rule> rules { get; set; }
        }
        internal static ConsolePregrantStore ForMode(bool full)
        { return new ConsolePregrantStore(full ? AppPaths.GetFullAccessDataDir() : AppPaths.GetUserDataDir(), full); }
        // Only production ForMode uses the fixed application locations. Synthetic tests inject isolated directories.
        internal ConsolePregrantStore(string folder, bool full)
        {
            this.folder = Path.GetFullPath(folder); this.full = full;
            path = Path.Combine(this.folder, "console-pregrants.dpapi");
        }
        internal static long Now() { return DateTimeOffset.UtcNow.ToUnixTimeSeconds(); }
        private static bool Contains(string[] values, string value) { return Array.IndexOf(values, value) >= 0; }
        private bool AllowedSource(string source) { return Contains(full ? FullSources : SafeSources, source); }
        private static bool CanonicalSource(string source) { return Contains(SafeSources, source) || Contains(FullSources, source); }
        private static bool Hex(string text)
        {
            if (text == null || text.Length != 32) return false;
            foreach (char c in text) if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f')) return false;
            return true;
        }
        internal static bool RequiresRiskAcknowledgment(string risk) { return risk == "L3"; }
        internal static bool ValidDraft(bool enabled, bool full, string source, IEnumerable<string> actions, string risk, string duration, bool acknowledged)
        {
            if (!enabled || !Contains(full ? FullSources : SafeSources, source) || !Contains(Risks, risk) || !Contains(Durations, duration) ||
                (RequiresRiskAcknowledgment(risk) && !acknowledged) || actions == null) return false;
            var unique = new HashSet<string>(StringComparer.Ordinal);
            foreach (string action in actions) if (!Contains(SelectableActions, action) || !unique.Add(action)) return false;
            return unique.Count > 0;
        }
        private static long? Expiry(string duration, long created)
        {
            if (duration == "forever") return null;
            checked { return created + (duration == "7d" ? 7L : 30L) * 86400L; }
        }
        private static void CheckFolder(string directory)
        {
            for (var item = new DirectoryInfo(directory); item != null; item = item.Parent)
            {
                if (item.Exists && (item.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("Redirected grant folder");
            }
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct FileIdentity
        {
            internal uint Attributes, CreationLow, CreationHigh, AccessLow, AccessHigh, WriteLow, WriteHigh,
                Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileIdentity information);
        private static void CheckHandle(FileStream stream)
        {
            FileIdentity info;
            if (!GetFileInformationByHandle(stream.SafeFileHandle, out info) || info.Links != 1 ||
                (info.Attributes & (uint)(FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0) throw new InvalidDataException("Non-regular or linked authorization file");
        }
        private static byte[] ReadBounded(string file, int max)
        {
            try
            {
                if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("Redirected grant file");
                using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
                {
                    CheckHandle(stream);
                    if (stream.Length <= 0 || stream.Length > max) throw new InvalidDataException("Grant file size");
                    var bytes = new byte[(int)stream.Length]; int offset = 0;
                    while (offset < bytes.Length) { int n = stream.Read(bytes, offset, bytes.Length - offset); if (n <= 0) throw new InvalidDataException(); offset += n; }
                    if (stream.ReadByte() != -1) throw new InvalidDataException();
                    return bytes;
                }
            }
            catch (FileNotFoundException) { return null; }
            catch (DirectoryNotFoundException) { return null; }
        }
        private static Dictionary<string, object> Map(object value) { var map = value as Dictionary<string, object>; if (map == null) throw new InvalidDataException(); return map; }
        private static void Keys(Dictionary<string, object> map, params string[] expected)
        { if (map.Count != expected.Length) throw new InvalidDataException(); foreach (string key in expected) if (!map.ContainsKey(key)) throw new InvalidDataException(); }
        private static string Str(Dictionary<string, object> map, string key) { var value = map[key] as string; if (value == null) throw new InvalidDataException(); return value; }
        private static long Int(object value) { if (!(value is long)) throw new InvalidDataException(); return (long)value; }
        internal static State Parse(string text)
        {
            if (text == null || Utf8.GetByteCount(text) > MaxBytes) throw new InvalidDataException();
            var root = Map(new StrictJson(text).Parse());
            Keys(root, "version", "revision", "rules");
            if (Int(root["version"]) != 1 || !Hex(Str(root, "revision"))) throw new InvalidDataException();
            var items = root["rules"] as List<object>;
            if (items == null || items.Count > MaxRules) throw new InvalidDataException();
            var result = new State { version = 1, revision = Str(root, "revision"), rules = new List<Rule>() };
            var ids = new HashSet<string>(StringComparer.Ordinal); var pairs = new HashSet<string>(StringComparer.Ordinal);
            foreach (var item in items)
            {
                var map = Map(item); Keys(map, "id", "action", "source", "max_risk", "duration", "created", "expires");
                var rule = new Rule { id = Str(map, "id"), action = Str(map, "action"), source = Str(map, "source"), max_risk = Str(map, "max_risk"), duration = Str(map, "duration"), created = Int(map["created"]), expires = map["expires"] == null ? (long?)null : Int(map["expires"]) };
                if (!Hex(rule.id) || !ids.Add(rule.id) || !Contains(Actions, rule.action) || !CanonicalSource(rule.source) || !pairs.Add(rule.action + "\0" + rule.source) ||
                    !Contains(Risks, rule.max_risk) || !Contains(Durations, rule.duration) || rule.created <= 0 || rule.created > Now() ||
                    (rule.expires.HasValue && rule.expires.Value > 253402300799L) || rule.expires != Expiry(rule.duration, rule.created)) throw new InvalidDataException();
                result.rules.Add(rule);
            }
            return result;
        }
        internal State Read()
        {
            CheckFolder(folder);
            var encrypted = ReadBounded(path, MaxBytes);
            if (encrypted == null) return new State { version = 1, revision = "", rules = new List<Rule>() };
            var plain = ProtectedData.Unprotect(encrypted, null, DataProtectionScope.CurrentUser);
            try { if (plain.Length > MaxBytes) throw new InvalidDataException(); return Parse(Utf8.GetString(plain)); }
            finally { Array.Clear(plain, 0, plain.Length); }
        }
        internal enum MasterState { Disabled, Enabled, RevocationPending }
        internal bool MasterEnabled() { return MasterStatus() == MasterState.Enabled; }
        internal MasterState MasterStatus()
        {
            CheckFolder(folder);
            // Legacy scope store is separately owned by the existing approval manager.
            // Strictly require its actual enabled boolean, never trust UI checkbox state.
            var encrypted = ReadBounded(Path.Combine(folder, "scope-grants.dpapi"), 4 * 1024 * 1024);
            if (encrypted == null) return MasterState.Disabled;
            var plain = ProtectedData.Unprotect(encrypted, null, DataProtectionScope.CurrentUser);
            try
            {
                if (plain.Length > 4 * 1024 * 1024) throw new InvalidDataException();
                var state = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024, RecursionLimit = 20 }.DeserializeObject(Utf8.GetString(plain)) as Dictionary<string, object>;
                object enabled = null, revision, grants, launch, sidekick, pending;
                bool valid = state != null && state.TryGetValue("enabled", out enabled) && enabled is bool && state.TryGetValue("revision", out revision) && revision is string && state.TryGetValue("grants", out grants) && grants is System.Collections.IList &&
                    (!state.TryGetValue("allow_remembered_launch", out launch) || launch is bool) &&
                    (!state.TryGetValue("allow_trusted_sidekick", out sidekick) || sidekick is bool) &&
                    (!state.TryGetValue("console_revoke_pending", out pending) || pending is bool);
                if (!valid) return MasterState.Disabled;
                // The Python revocation barrier is authoritative even when the
                // legacy master remains checked after an interrupted clear.
                return state.TryGetValue("console_revoke_pending", out pending) && Object.Equals(pending, true)
                    ? MasterState.RevocationPending : Object.Equals(enabled, true) ? MasterState.Enabled : MasterState.Disabled;
            }
            finally { Array.Clear(plain, 0, plain.Length); }
        }
        internal State Save(string revision, string source, IEnumerable<string> actions, string risk, string duration, bool acknowledged)
        {
            var selected = actions == null ? null : new List<string>(actions);
            if (!ValidDraft(true, full, source, selected, risk, duration, acknowledged)) throw new InvalidDataException("Invalid authorization draft");
            return Mutate(revision, state => {
                if (!MasterEnabled()) throw new InvalidOperationException("Scope store is disabled or revocation is pending");
                var now = Now();
                foreach (var action in selected)
                {
                    state.rules.RemoveAll(rule => rule.source == source && rule.action == action);
                    state.rules.Add(new Rule { id = Guid.NewGuid().ToString("N"), source = source, action = action, max_risk = risk, duration = duration, created = now, expires = Expiry(duration, now) });
                }
            });
        }
        internal State Revoke(string revision, string id)
        {
            if (!Hex(id)) throw new InvalidDataException();
            return Mutate(revision, state => { if (state.rules.RemoveAll(rule => rule.id == id) != 1) throw new InvalidOperationException("Stale grant"); });
        }
        internal State Clear(string revision) { return Mutate(revision, state => state.rules.Clear()); }
        private State Mutate(string expected, Action<State> change)
        {
            CheckFolder(folder); Directory.CreateDirectory(folder); CheckFolder(folder);
            // Match the runtime revocation lock: msvcrt/LockFile byte [0,1).
            // Never acquire the legacy scope-grants.lock while holding this lock.
            var lockPath = Path.Combine(folder, "console-pregrants.lock");
            if (File.Exists(lockPath) && (File.GetAttributes(lockPath) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
            using (var gate = new FileStream(lockPath, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite))
            {
                CheckHandle(gate);
                bool locked = false;
                try
                {
                    for (int attempt = 0; attempt < 30 && !locked; attempt++)
                    {
                        try { gate.Lock(0, 1); locked = true; }
                        catch (IOException) { Thread.Sleep(50); }
                    }
                    if (!locked) throw new IOException("Authorization store busy");
                    var current = Read();
                    if (expected == null || current.revision != expected) throw new InvalidOperationException("Stale authorization editor");
                    change(current); current.revision = Guid.NewGuid().ToString("N");
                    Write(current); return current;
                }
                finally { if (locked) gate.Unlock(0, 1); }
            }
        }
        private void Write(State state)
        {
            CheckFolder(folder); Directory.CreateDirectory(folder); CheckFolder(folder);
            var text = new JavaScriptSerializer { MaxJsonLength = MaxBytes, RecursionLimit = 8 }.Serialize(state);
            Parse(text); // Enforce the same bounded, canonical schema on writes as reads.
            var plain = Utf8.GetBytes(text); byte[] cipher;
            try { cipher = ProtectedData.Protect(plain, null, DataProtectionScope.CurrentUser); }
            finally { Array.Clear(plain, 0, plain.Length); }
            if (cipher.Length > MaxBytes) throw new InvalidDataException();
            var temporary = Path.Combine(folder, ".console-pregrants-" + Guid.NewGuid().ToString("N") + ".tmp");
            try
            {
                using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { output.Write(cipher, 0, cipher.Length); output.Flush(true); }
                CheckFolder(folder);
                if (File.Exists(path))
                {
                    if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
                    using (var existing = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) CheckHandle(existing);
                    File.Replace(temporary, path, null);
                }
                else File.Move(temporary, path);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }
        // Minimal strict JSON reader for the fixed schema. No duplicate keys,
        // comments, unquoted members, floats, trailing commas or coercion.
        private sealed class StrictJson
        {
            private readonly string text; private int pos;
            internal StrictJson(string text) { this.text = text; }
            private void Ws() { while (pos < text.Length && (text[pos] == ' ' || text[pos] == '\t' || text[pos] == '\r' || text[pos] == '\n')) pos++; }
            private bool Eat(char c) { Ws(); if (pos >= text.Length || text[pos] != c) return false; pos++; return true; }
            private void Need(char c) { if (!Eat(c)) throw new InvalidDataException(); }
            internal object Parse() { var item = Value(0); Ws(); if (pos != text.Length) throw new InvalidDataException(); return item; }
            private string StringValue()
            {
                Ws(); int start = pos; Need('"');
                while (pos < text.Length)
                {
                    char c = text[pos++];
                    if (c < 32) throw new InvalidDataException();
                    if (c == '"') return new JavaScriptSerializer().Deserialize<string>(text.Substring(start, pos - start));
                    if (c == '\\')
                    {
                        if (pos >= text.Length) throw new InvalidDataException();
                        c = text[pos++];
                        if (c == 'u') { for (int i = 0; i < 4; i++) if (pos >= text.Length || !Uri.IsHexDigit(text[pos++])) throw new InvalidDataException(); }
                        else if ("\"\\/bfnrt".IndexOf(c) < 0) throw new InvalidDataException();
                    }
                }
                throw new InvalidDataException();
            }
            private object Value(int depth)
            {
                if (depth > 8) throw new InvalidDataException(); Ws(); if (pos >= text.Length) throw new InvalidDataException();
                char c = text[pos];
                if (c == '{')
                {
                    pos++; var map = new Dictionary<string, object>(StringComparer.Ordinal); if (Eat('}')) return map;
                    do { string key = StringValue(); Need(':'); if (map.ContainsKey(key)) throw new InvalidDataException(); map.Add(key, Value(depth + 1)); } while (Eat(',')); Need('}'); return map;
                }
                if (c == '[')
                {
                    pos++; var list = new List<object>(); if (Eat(']')) return list;
                    do { if (list.Count >= MaxRules) throw new InvalidDataException(); list.Add(Value(depth + 1)); } while (Eat(',')); Need(']'); return list;
                }
                if (c == '"') return StringValue();
                if (pos + 4 <= text.Length && text.Substring(pos, 4) == "null") { pos += 4; return null; }
                int start = pos; if (c == '-') pos++;
                if (pos >= text.Length || text[pos] < '0' || text[pos] > '9') throw new InvalidDataException();
                if (text[pos] == '0') pos++; else while (pos < text.Length && text[pos] >= '0' && text[pos] <= '9') pos++;
                long number; if (!Int64.TryParse(text.Substring(start, pos - start), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out number)) throw new InvalidDataException(); return number;
            }
        }
    }
}
