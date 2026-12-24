using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal sealed class ScopedTokenInfo
    {
        public bool Active;
        public string Preview;
        public double? LastUsedAt;
        public double? RevokedAt;
        public double? CreatedAt;
        public double? RotatedAt;
        public string LastSource;
        public string LastTool;
    }

    internal sealed class FullAccessTokensSnapshot
    {
        public bool RemoteEnabled;
        public bool RemoteAllowed;
        public string RemoteReason;
        public double AutoCloseHours = 8.0;
        public int RemoteRemainingSeconds;
        public bool RemotePermanent;
        public string RemoteGeneration;
        public bool CredentialRecoveryRequired;
        public bool CredentialsUnissued;
        public ScopedTokenInfo LocalHttp = new ScopedTokenInfo();
        public ScopedTokenInfo PublicTunnel = new ScopedTokenInfo();
    }

    /// <summary>
    /// Reads and manages Full Access DPAPI-encrypted scoped tokens and the Remote Access Master Switch.
    /// Talks to /_hub/admin/tokens/* when the local backend is online, and falls back directly to the
    /// DPAPI-encrypted state files when offline so token operations work seamlessly before startup.
    /// </summary>
    internal static class FullAccessTokenClient
    {
        private const string SecretsFileName = "full-access-tokens.dpapi";
        private const string MetaFileName = "full-access-tokens-meta.json";
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
        private static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);

        private static string DecodeStorage(byte[] bytes)
        {
            string text = StrictUtf8.GetString(bytes);
            // Python's strict UTF-8 JSON parser rejects a BOM; never silently strip it.
            if (text.Length > 0 && text[0] == '\uFEFF') throw new InvalidDataException();
            return text;
        }

        private static string SecretsPath() { return Path.Combine(AppPaths.GetUserDataDir(), SecretsFileName); }
        private static string MetaPath() { return Path.Combine(AppPaths.GetUserDataDir(), MetaFileName); }

        private static string NewToken(string prefix)
        {
            var buf = new byte[32];
            using (var rng = RandomNumberGenerator.Create())
                rng.GetBytes(buf);
            string b64 = Convert.ToBase64String(buf).Replace('+', '-').Replace('/', '_').TrimEnd('=');
            return prefix + b64;
        }

        private static string Mask(string token)
        {
            if (string.IsNullOrEmpty(token)) return "";
            int dot = token.IndexOf('.');
            if (dot > 0 && token.Length > dot + 5)
                return token.Substring(0, dot + 1) + "••••" + token.Substring(token.Length - 4);
            return token.Length >= 4 ? "••••" + token.Substring(token.Length - 4) : "••••";
        }

        private static Dictionary<string, string> ReadSecretsOffline(bool strict = false)
        {
            var res = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                { "local_http", null },
                { "public_tunnel", null }
            };
            string path = SecretsPath();
            if (!strict && !File.Exists(path))
                return res;
            byte[] plain = null;
            try
            {
                byte[] cipher = File.ReadAllBytes(path);
                if (cipher.Length == 0) { if (strict) throw new InvalidDataException(); return res; }
                plain = ProtectedData.Unprotect(cipher, null, DataProtectionScope.CurrentUser);
                var dict = new JavaScriptSerializer().DeserializeObject(DecodeStorage(plain)) as Dictionary<string, object>;
                if (strict && (dict == null || !dict.ContainsKey("local_http") || !dict.ContainsKey("public_tunnel"))) throw new InvalidDataException();
                if (dict != null)
                {
                    object lv, pv;
                    if (strict && ((dict.TryGetValue("local_http", out lv) && lv != null && !(lv is string)) ||
                        (dict.TryGetValue("public_tunnel", out pv) && pv != null && !(pv is string))))
                        throw new InvalidDataException();
                    if (dict.TryGetValue("local_http", out lv) && lv is string) res["local_http"] = (string)lv;
                    if (dict.TryGetValue("public_tunnel", out pv) && pv is string) res["public_tunnel"] = (string)pv;
                }
            }
            catch (FileNotFoundException) { if (strict) throw; }
            catch (DirectoryNotFoundException) { if (strict) throw; }
            catch (Exception) { if (strict) throw; }
            finally { if (plain != null) Array.Clear(plain, 0, plain.Length); }
            return res;
        }

        private static void WriteSecretsOffline(Dictionary<string, string> tokens)
        {
            string dir = AppPaths.GetUserDataDir();
            Directory.CreateDirectory(dir);
            string json = new JavaScriptSerializer().Serialize(tokens);
            byte[] plain = Utf8NoBom.GetBytes(json);
            try
            {
                byte[] cipher = ProtectedData.Protect(plain, null, DataProtectionScope.CurrentUser);
                AtomicWriteBytes(SecretsPath(), cipher);
            }
            finally { Array.Clear(plain, 0, plain.Length); }
        }

        // Same byte-range lock as the Python token store. Never hold it while sending an admin request.
        private static FileStream AcquireMetaLock()
        {
            string path = MetaPath() + ".lock";
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var stream = new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite);
            try
            {
                for (int i = 0; ; i++)
                {
                    try { stream.Lock(0, 1); return stream; }
                    catch (IOException) { if (i >= 100) throw; System.Threading.Thread.Sleep(20); }
                }
            }
            catch { stream.Dispose(); throw; }
        }

        private static Dictionary<string, object> ReadMetaOffline(bool strict = false)
        {
            string path = MetaPath();
            if (strict || File.Exists(path))
            {
                try
                {
                    var d = new JavaScriptSerializer().DeserializeObject(DecodeStorage(File.ReadAllBytes(path))) as Dictionary<string, object>;
                    if (d != null)
                    {
                        object enabled, scopes;
                        if (strict && (!d.TryGetValue("remote_enabled", out enabled) || !(enabled is bool) ||
                            !d.TryGetValue("scopes", out scopes) || !(scopes is Dictionary<string, object>)))
                            throw new InvalidDataException();
                        return d;
                    }
                    if (strict) throw new InvalidDataException();
                }
                catch (FileNotFoundException) { if (strict) throw; }
                catch (DirectoryNotFoundException) { if (strict) throw; }
                catch (Exception) { if (strict) throw; }
            }
            return new Dictionary<string, object>
            {
                { "schema_version", 1 },
                { "remote_enabled", false },
                { "auto_close_hours", 8.0 },
                { "scopes", new Dictionary<string, object>() }
            };
        }

        private static void WriteMetaOffline(Dictionary<string, object> meta)
        {
            string dir = AppPaths.GetUserDataDir();
            Directory.CreateDirectory(dir);
            string json = new JavaScriptSerializer().Serialize(meta);
            AtomicWriteBytes(MetaPath(), Utf8NoBom.GetBytes(json + "\n"));
        }

        private static void AtomicWriteBytes(string target, byte[] data)
        {
            string tmp = target + ".gcu-tmp-" + Guid.NewGuid().ToString("N").Substring(0, 8);
            try
            {
                File.WriteAllBytes(tmp, data);
                if (File.Exists(target)) File.Replace(tmp, target, null);
                else File.Move(tmp, target);
            }
            finally
            {
                if (File.Exists(tmp)) { try { File.Delete(tmp); } catch (Exception) { } }
            }
        }

        private static Dictionary<string, object> EnsureScopeMeta(Dictionary<string, object> meta, string scope)
        {
            object scopesObj;
            Dictionary<string, object> scopes;
            if (!meta.TryGetValue("scopes", out scopesObj) || !(scopesObj is Dictionary<string, object>))
            {
                scopes = new Dictionary<string, object>();
                meta["scopes"] = scopes;
            }
            else
            {
                scopes = (Dictionary<string, object>)scopesObj;
            }
            object entryObj;
            if (!scopes.TryGetValue(scope, out entryObj) || !(entryObj is Dictionary<string, object>))
            {
                var entry = new Dictionary<string, object>
                {
                    { "active", false }, { "preview", "" }, { "created_at", null },
                    { "rotated_at", null }, { "revoked_at", null },
                    { "last_used_at", null }, { "last_source", "" }, { "last_tool", "" }
                };
                scopes[scope] = entry;
                return entry;
            }
            return (Dictionary<string, object>)entryObj;
        }

        private static bool IsMissing(string path)
        {
            try { File.GetAttributes(path); return false; }
            catch (FileNotFoundException) { return true; }
            catch (DirectoryNotFoundException) { return true; }
        }

        internal static FullAccessTokensSnapshot EnsureAndLoadStatus(bool ensure = true)
        {
            using (AcquireMetaLock())
            {
                // Only completely absent storage represents first issue. A corrupt
                // or partially present pair cannot silently resurrect a revoked token.
                bool firstIssue = IsMissing(SecretsPath()) && IsMissing(MetaPath());
                if (firstIssue && !ensure)
                    return new FullAccessTokensSnapshot { CredentialsUnissued = true };
                Dictionary<string, object> meta;
                Dictionary<string, string> secrets;
                try
                {
                    // Read-only observation distinguishes an unissued pair, a
                    // durable veto and detectable corruption. It never repairs.
                    object recovery;
                    if (!ensure)
                    {
                        var rawMeta = ReadMetaOffline(strict: false);
                        if (rawMeta.TryGetValue("credential_recovery_required", out recovery) && !Equals(recovery, false))
                            return ParseSnapshot(rawMeta, null);
                    }
                    meta = ReadMetaOffline(strict: !firstIssue);
                    secrets = ReadSecretsOffline(strict: !firstIssue);
                    if (!firstIssue) ValidateReadSnapshot(meta, secrets);
                }
                catch (Exception error)
                {
                    // An inaccessible or locked store is unknown, not a fresh
                    // install. Only known parse/decryption/partial-file errors
                    // are classified as requiring recovery.
                    if (!ensure && (error is InvalidDataException || error is CryptographicException ||
                        error is ArgumentException || error is InvalidOperationException ||
                        error is FileNotFoundException || error is DirectoryNotFoundException))
                        return new FullAccessTokensSnapshot { CredentialRecoveryRequired = true };
                    throw;
                }
                // A refresh after an uncertain request is read-only, including token creation.
                if (!ensure) return ParseSnapshot(meta, secrets);
                if (!firstIssue)
                {
                    foreach (var scope in new[] { "local_http", "public_tunnel" })
                    {
                        var history = EnsureScopeMeta(meta, scope);
                        if (!history.ContainsKey("created_at") || !history.ContainsKey("rotated_at") || !history.ContainsKey("revoked_at") ||
                            Equals(history["active"], false) && history["revoked_at"] == null &&
                            (history["created_at"] != null || history["rotated_at"] != null)) throw new InvalidDataException();
                    }
                }
                bool changed = false;
                object remoteGeneration;
                if ((!meta.TryGetValue("remote_generation", out remoteGeneration) || remoteGeneration == null) && Equals(meta["remote_enabled"], false))
                { meta["remote_generation"] = Guid.NewGuid().ToString("N"); changed = true; }
                double now = UnixNowSeconds();
                foreach (string scope in new string[] { "local_http", "public_tunnel" })
                {
                    var sm = EnsureScopeMeta(meta, scope);
                    object revObj;
                    bool wasRevoked = sm.TryGetValue("revoked_at", out revObj) && revObj != null;
                    if (string.IsNullOrEmpty(secrets[scope]) && !wasRevoked)
                    {
                        secrets[scope] = NewToken(scope == "local_http" ? "gcu-fal." : "gcu-fap.");
                        sm["active"] = true;
                        sm["preview"] = Mask(secrets[scope]);
                        sm["created_at"] = now;
                        changed = true;
                    }
                }
                if (changed)
                {
                    WriteSecretsOffline(secrets);
                    WriteMetaOffline(meta);
                }
                return ParseSnapshot(meta, secrets);
            }
        }

        internal static string GetActiveToken(string scope)
        {
            try
            {
                using (AcquireMetaLock())
                {
                    if (scope != "local_http" && scope != "public_tunnel") return null;
                    var meta = ReadMetaOffline(strict: true);
                    var secrets = ReadSecretsOffline(strict: true);
                    ValidateReadSnapshot(meta, secrets);
                    return secrets[scope];
                }
            }
            catch (Exception) { return null; } // no credential export on any uncertain read
        }

        private static void PreserveRecoveryVeto(Dictionary<string, object> meta, bool fresh)
        {
            if (fresh)
            {
                foreach (var scope in new[] { "local_http", "public_tunnel" }) EnsureScopeMeta(meta, scope);
                return;
            }
            try { ValidateReadSnapshot(ReadMetaOffline(strict: true), ReadSecretsOffline(strict: true)); }
            catch (Exception) { meta["credential_recovery_required"] = true; }
        }

        private static void PersistRecoveryVetoBeforeSecretWrite(Dictionary<string, object> meta)
        {
            object recovery;
            if (!meta.TryGetValue("credential_recovery_required", out recovery) || Equals(recovery, false)) return;
            meta["credential_recovery_required"] = true;
            meta["remote_enabled"] = false;
            meta["remote_expires_at"] = null;
            meta["remote_permanent_confirmed"] = false;
            meta["remote_generation"] = Guid.NewGuid().ToString("N");
            WriteMetaOffline(meta); // under the existing lock; fail before modifying any secret
        }

        internal static FullAccessTokensSnapshot Rotate(string scope)
        {
            var adminResp = TryAdminPost("/_hub/admin/tokens/rotate", "{\"scope\":\"" + scope + "\"}");
            if (adminResp != null)
            {
                var snap = ParseSnapshotFromApi(adminResp);
                if (snap != null) return snap;
                throw new InvalidDataException("Local service response could not be verified; refresh status before retrying.");
            }
            using (AcquireMetaLock())
            {
                bool fresh = IsMissing(SecretsPath()) && IsMissing(MetaPath());
                // Never substitute empty credentials for an existing unreadable pair.
                // Refuse to modify either scope until both files are readable.
                var secrets = ReadSecretsOffline(strict: !fresh);
                var meta = ReadMetaOffline(strict: !fresh);
                PreserveRecoveryVeto(meta, fresh);
                PersistRecoveryVetoBeforeSecretWrite(meta);
                object recovery;
                if (meta.TryGetValue("credential_recovery_required", out recovery) && !Equals(recovery, false))
                    throw new InvalidDataException("Credential storage requires recovery; no replacement was created.");
                double now = UnixNowSeconds();
                string[] targets = scope == "both" ? new string[] { "local_http", "public_tunnel" } : new string[] { scope };
                foreach (string t in targets)
                {
                    string tok = NewToken(t == "local_http" ? "gcu-fal." : "gcu-fap.");
                    secrets[t] = tok;
                    var sm = EnsureScopeMeta(meta, t);
                    sm["active"] = true;
                    sm["preview"] = Mask(tok);
                    sm["rotated_at"] = now;
                    sm["revoked_at"] = null;
                }
                WriteSecretsOffline(secrets);
                WriteMetaOffline(meta);
                return ParseSnapshot(meta, secrets);
            }
        }

        internal static string ReadConfirmedRotationToken(FullAccessTokensSnapshot snapshot, string scope, double requestedAt)
        {
            if (snapshot == null || snapshot.CredentialsUnissued || snapshot.CredentialRecoveryRequired ||
                (scope != "local_http" && scope != "public_tunnel")) return null;
            var expected = scope == "local_http" ? snapshot.LocalHttp : snapshot.PublicTunnel;
            if (expected == null || !expected.Active || expected.RevokedAt.HasValue ||
                !expected.RotatedAt.HasValue || expected.RotatedAt.Value < requestedAt ||
                expected.RotatedAt.Value > UnixNowSeconds() + 1) return null;
            try
            {
                using (AcquireMetaLock())
                {
                    var meta = ReadMetaOffline(strict: true);
                    var secrets = ReadSecretsOffline(strict: true);
                    ValidateReadSnapshot(meta, secrets);
                    var current = ParseScope(meta, scope, secrets);
                    if (!current.Active || current.RevokedAt.HasValue || current.CreatedAt != expected.CreatedAt ||
                        current.RotatedAt != expected.RotatedAt || current.Preview != expected.Preview) return null;
                    return secrets[scope];
                }
            }
            catch (Exception) { return null; }
        }

        internal static bool RevocationConfirmed(FullAccessTokensSnapshot snapshot, string scope, double requestedAt)
        {
            if (snapshot == null || snapshot.CredentialsUnissued || snapshot.CredentialRecoveryRequired ||
                (scope != "local_http" && scope != "public_tunnel")) return false;
            var target = scope == "local_http" ? snapshot.LocalHttp : snapshot.PublicTunnel;
            return target != null && !target.Active && target.Preview == "" && target.RevokedAt.HasValue &&
                target.RevokedAt.Value >= requestedAt && target.RevokedAt.Value <= UnixNowSeconds() + 1;
        }

        internal static FullAccessTokensSnapshot Revoke(string scope)
        {
            var adminResp = TryAdminPost("/_hub/admin/tokens/revoke", "{\"scope\":\"" + scope + "\"}");
            if (adminResp != null)
            {
                var snap = ParseSnapshotFromApi(adminResp);
                if (snap != null) return snap;
                throw new InvalidDataException("Local service response could not be verified; refresh status before retrying.");
            }
            using (AcquireMetaLock())
            {
                bool fresh = IsMissing(SecretsPath()) && IsMissing(MetaPath());
                // Never substitute empty credentials for an existing unreadable pair.
                // Refuse to modify either scope until both files are readable.
                var secrets = ReadSecretsOffline(strict: !fresh);
                var meta = ReadMetaOffline(strict: !fresh);
                PreserveRecoveryVeto(meta, fresh);
                PersistRecoveryVetoBeforeSecretWrite(meta);
                double now = UnixNowSeconds();
                string[] targets = scope == "both" ? new string[] { "local_http", "public_tunnel" } : new string[] { scope };
                foreach (string t in targets)
                {
                    secrets[t] = null;
                    var sm = EnsureScopeMeta(meta, t);
                    sm["active"] = false;
                    sm["preview"] = "";
                    sm["revoked_at"] = now;
                }
                WriteSecretsOffline(secrets);
                WriteMetaOffline(meta);
                return ParseSnapshot(meta, secrets);
            }
        }

        internal static FullAccessTokensSnapshot SetRemoteSwitch(bool enabled, double autoCloseHours, bool confirmPermanent = false)
        {
            return ChangeRemoteSwitch(enabled, autoCloseHours, confirmPermanent, false, null, false);
        }

        internal static FullAccessTokensSnapshot SetRemoteSwitchCas(bool enabled, double autoCloseHours, bool confirmPermanent,
            string expectedGeneration, bool expectedAllowed)
        {
            return ChangeRemoteSwitch(enabled, autoCloseHours, confirmPermanent, enabled, expectedGeneration, expectedAllowed);
        }

        private static FullAccessTokensSnapshot ChangeRemoteSwitch(bool enabled, double autoCloseHours, bool confirmPermanent,
            bool compare, string expectedGeneration, bool expectedAllowed)
        {
            if (double.IsNaN(autoCloseHours) || double.IsInfinity(autoCloseHours) || autoCloseHours < 0 || autoCloseHours > 720)
                throw new ArgumentOutOfRangeException("autoCloseHours");
            bool permanent = autoCloseHours == 0;
            if (enabled && permanent && !confirmPermanent)
                throw new InvalidOperationException("Permanent remote access requires explicit confirmation.");
            if (compare && (expectedGeneration == null || !ValidRemoteGeneration(expectedGeneration))) throw new InvalidDataException();
            var fields = new Dictionary<string, object> { { "enabled", enabled }, { "auto_close_hours", autoCloseHours },
                { "confirm_permanent", confirmPermanent } };
            if (compare) { fields["expected_generation"] = expectedGeneration; fields["expected_allowed"] = expectedAllowed; }
            string body = new JavaScriptSerializer().Serialize(fields);
            // A legacy server returns 404 for the new action. Never retry an old
            // endpoint without its precondition; refusal before send may use locked offline CAS.
            var adminResp = TryAdminPost(compare ? "/_hub/admin/tokens/remote-switch-cas" : "/_hub/admin/tokens/remote-switch", body, true);
            if (adminResp != null)
            {
                var snap = ParseSnapshotFromApi(adminResp);
                if (snap != null) return snap;
                throw new InvalidDataException("Local service response could not be verified; refresh status before retrying.");
            }
            using (AcquireMetaLock())
            {
                bool freshClose = IsMissing(SecretsPath()) && IsMissing(MetaPath());
                var secrets = ReadSecretsOffline(strict: compare);
                var meta = ReadMetaOffline(strict: compare);
                PreserveRecoveryVeto(meta, freshClose);
                object recovery;
                if (enabled && meta.TryGetValue("credential_recovery_required", out recovery) && !Equals(recovery, false)) throw new InvalidDataException();
                double now = UnixNowSeconds();
                if (compare)
                {
                    ValidateReadSnapshot(meta, secrets, now);
                    var current = ParseSnapshot(meta, secrets, now);
                    if (!String.Equals(current.RemoteGeneration, expectedGeneration, StringComparison.Ordinal) ||
                        current.RemoteAllowed != expectedAllowed) throw new RemoteSwitchConflictException();
                }
                meta["auto_close_hours"] = autoCloseHours;
                meta["remote_enabled"] = enabled;
                // Match the online store: every explicit switch change revokes
                // pending public requests from the old authorization epoch.
                meta["remote_generation"] = Guid.NewGuid().ToString("N");
                meta["remote_auto_close_mode"] = permanent ? "permanent" : "timed";
                meta["remote_permanent_confirmed"] = enabled && permanent;
                meta["remote_auto_closed_at"] = null;
                if (enabled)
                {
                    meta["remote_enabled_at"] = now;
                    meta["remote_expires_at"] = permanent ? (object)null : now + autoCloseHours * 3600.0;
                    meta["remote_auto_closed_at"] = null;
                }
                else
                {
                    meta["remote_expires_at"] = null;
                }
                if (freshClose)
                {
                    foreach (var scope in new[] { "local_http", "public_tunnel" }) EnsureScopeMeta(meta, scope);
                    WriteSecretsOffline(secrets);
                }
                WriteMetaOffline(meta);
                return ParseSnapshot(meta, secrets);
            }
        }

        internal sealed class RemoteSwitchConflictException : InvalidOperationException { }

        private static string TryAdminPost(string path, string jsonBody, bool rejectHttpErrors = false)
        {
            try
            {
                string rtPath = Environment.GetEnvironmentVariable("GEMINI_MCP_HUB_RUNTIME_PATH");
                if (string.IsNullOrEmpty(rtPath))
                    rtPath = Path.Combine(AppPaths.GetUserDataDir(), "hub-runtime.json");
                if (!File.Exists(rtPath))
                    return null;
                var rt = new JavaScriptSerializer().DeserializeObject(DecodeStorage(File.ReadAllBytes(rtPath))) as Dictionary<string, object>;
                if (rt == null || !rt.ContainsKey("port") || !rt.ContainsKey("local_token"))
                    throw new InvalidDataException("Invalid local service runtime metadata.");
                int port = Convert.ToInt32(rt["port"]);
                string tok = rt["local_token"] as string;
                if (port <= 0 || port > 65535 || string.IsNullOrEmpty(tok))
                    throw new InvalidDataException("Invalid local service endpoint.");

                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + path);
                req.Proxy = null;
                req.AllowAutoRedirect = false;
                req.Method = "POST";
                req.ContentType = "application/json";
                req.Headers["Authorization"] = "Bearer " + tok;
                req.Timeout = 2000;
                req.ReadWriteTimeout = 2000;
                byte[] bytes = Utf8NoBom.GetBytes(jsonBody);
                req.ContentLength = bytes.Length;
                using (var s = req.GetRequestStream()) s.Write(bytes, 0, bytes.Length);
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var stream = resp.GetResponseStream())
                using (var payload = new MemoryStream())
                {
                    stream.CopyTo(payload);
                    return DecodeStorage(payload.ToArray());
                }
            }
            catch (WebException ex)
            {
                // Only an explicit TCP refusal proves the request did not reach the hub.
                // Timeouts, responses and possible partial sends must never trigger an offline overwrite.
                if (String.Equals(path, "/_hub/admin/tokens/remote-switch-cas", StringComparison.Ordinal) &&
                    ex.Response is HttpWebResponse && ((HttpWebResponse)ex.Response).StatusCode == HttpStatusCode.Conflict)
                { ex.Response.Dispose(); throw new RemoteSwitchConflictException(); }
                var socket = ex.InnerException as System.Net.Sockets.SocketException;
                if (ex.Status == WebExceptionStatus.ConnectFailure && socket != null &&
                    socket.SocketErrorCode == System.Net.Sockets.SocketError.ConnectionRefused) return null;
                throw;
            }
        }

        private static FullAccessTokensSnapshot ParseSnapshotFromApi(string json)
        {
            try
            {
                var root = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
                if (root == null) return null;
                object ok;
                if (root.TryGetValue("ok", out ok) && !Equals(ok, true)) return null;
                object inner;
                var src = (root.TryGetValue("full_access_tokens", out inner) && inner is Dictionary<string, object>)
                    ? (Dictionary<string, object>)inner
                    : root;
                object recovery;
                if (src.TryGetValue("credential_recovery_required", out recovery))
                {
                    if (!(recovery is bool)) return null;
                    if ((bool)recovery) return ParseSnapshot(src, null);
                }
                var now = UnixNowSeconds();
                ValidateRemoteSnapshot(src, now);
                object scopes;
                if (!src.TryGetValue("scopes", out scopes) || !(scopes is Dictionary<string, object>)) throw new InvalidDataException();
                foreach (var scope in new[] { "local_http", "public_tunnel" })
                {
                    object entry, active;
                    if (!((Dictionary<string, object>)scopes).TryGetValue(scope, out entry) || !(entry is Dictionary<string, object>) ||
                        !((Dictionary<string, object>)entry).TryGetValue("active", out active) || !(active is bool)) throw new InvalidDataException();
                    var item = (Dictionary<string, object>)entry;
                    object preview;
                    if (!item.TryGetValue("preview", out preview) || !(preview is string) ||
                        ((bool)active ? !System.Text.RegularExpressions.Regex.IsMatch((string)preview,
                            scope == "local_http" ? @"\Agcu-fal\.••••[A-Za-z0-9_-]{4}\z" : @"\Agcu-fap\.••••[A-Za-z0-9_-]{4}\z") : (string)preview != ""))
                        throw new InvalidDataException();
                    foreach (var field in new[] { "created_at", "rotated_at", "revoked_at", "last_used_at" })
                    {
                        object stamp;
                        if (!item.TryGetValue(field, out stamp)) throw new InvalidDataException();
                        if (stamp != null) { var timestamp = StrictNumber(stamp); if (timestamp < 0 || timestamp > 253402300799d) throw new InvalidDataException(); }
                    }
                    foreach (var field in new[] { "last_source", "last_tool" })
                        if (!item.ContainsKey(field) || !(item[field] is string)) throw new InvalidDataException();
                    bool issued = item["created_at"] != null || item["rotated_at"] != null;
                    if ((bool)active ? !issued || item["revoked_at"] != null : issued && item["revoked_at"] == null)
                        throw new InvalidDataException();
                }
                var snapshot = ParseSnapshot(src, null, now);
                object allowed;
                if (!src.TryGetValue("remote_allowed", out allowed) || !(allowed is bool) || snapshot.RemoteAllowed != (bool)allowed)
                    throw new InvalidDataException();
                return snapshot;
            }
            catch (Exception) { return null; }
        }

        private static bool ValidRemoteGeneration(string generation)
        {
            return generation == null || System.Text.RegularExpressions.Regex.IsMatch(generation, @"\A[0-9a-f]{32}\z");
        }

        private static double UnixNowSeconds()
        { return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }

        private static double StrictNumber(object raw)
        {
            if (!(raw is int || raw is long || raw is double || raw is decimal || raw is float)) throw new InvalidDataException();
            var value = raw is decimal
                ? double.Parse(((decimal)raw).ToString(System.Globalization.CultureInfo.InvariantCulture), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture)
                : Convert.ToDouble(raw, System.Globalization.CultureInfo.InvariantCulture);
            if (Double.IsNaN(value) || Double.IsInfinity(value)) throw new InvalidDataException();
            return value;
        }

        private static void ValidateReadSnapshot(Dictionary<string, object> meta, Dictionary<string, string> secrets, double? sampledNow = null)
        {
            object raw;
            if (!meta.TryGetValue("schema_version", out raw) || !Equals(raw, 1) ||
                meta.TryGetValue("credential_recovery_required", out raw) && !Equals(raw, false)) throw new InvalidDataException();
            var scopes = meta["scopes"] as Dictionary<string, object>;
            if (scopes == null) throw new InvalidDataException();
            foreach (string scope in new[] { "local_http", "public_tunnel" })
            {
                object entry, active;
                if (!scopes.TryGetValue(scope, out entry)) throw new InvalidDataException();
                var item = entry as Dictionary<string, object>;
                var token = secrets[scope];
                if (item == null || !item.TryGetValue("active", out active) || !(active is bool) ||
                    (bool)active != (token != null) || token != null && (token.Length < 24 || token.Length > 256 ||
                    !System.Text.RegularExpressions.Regex.IsMatch(token, scope == "local_http" ? @"\Agcu-fal\.[A-Za-z0-9_-]+\z" : @"\Agcu-fap\.[A-Za-z0-9_-]+\z"))) throw new InvalidDataException();
                object preview;
                if (!item.TryGetValue("preview", out preview) || !(preview is string) || !String.Equals((string)preview, Mask(token), StringComparison.Ordinal)) throw new InvalidDataException();
                foreach (var field in new[] { "created_at", "rotated_at", "revoked_at" })
                {
                    object stamp;
                    if (!item.TryGetValue(field, out stamp)) throw new InvalidDataException();
                    if (stamp != null) StrictNumber(stamp);
                }
                bool issued = item["created_at"] != null || item["rotated_at"] != null;
                if (token != null && (!issued || item["revoked_at"] != null) || token == null && issued && item["revoked_at"] == null)
                    throw new InvalidDataException();
            }
            var now = sampledNow ?? UnixNowSeconds();
            ValidateRemoteSnapshot(meta, now);
            ParseSnapshot(meta, secrets, now);
        }

        private static void ValidateRemoteSnapshot(Dictionary<string, object> meta, double? sampledNow = null)
        {
            object raw;
            if (!meta.TryGetValue("remote_enabled", out raw) || !(raw is bool)) throw new InvalidDataException();
            if (!meta.TryGetValue("auto_close_hours", out raw)) throw new InvalidDataException();
            double hours = StrictNumber(raw);
            if (hours < 0 || hours > 720) throw new InvalidDataException();
            object generation, mode, confirmed, expiry;
            meta.TryGetValue("remote_generation", out generation);
            meta.TryGetValue("remote_auto_close_mode", out mode);
            meta.TryGetValue("remote_permanent_confirmed", out confirmed);
            meta.TryGetValue("remote_expires_at", out expiry);
            if (generation != null && (!(generation is string) || !ValidRemoteGeneration((string)generation))) throw new InvalidDataException();
            double? expires = expiry == null ? (double?)null : StrictNumber(expiry);
            if (expires.HasValue && (expires.Value < 0 || expires.Value > 253402300799d ||
                expires.Value - (sampledNow ?? UnixNowSeconds()) > 720 * 3600 + 60)) throw new InvalidDataException();
            if (Equals(meta["remote_enabled"], true))
            {
                if (generation == null || !(hours == 0 && Equals(mode, "permanent") && Equals(confirmed, true) && !expires.HasValue ||
                    hours > 0 && Equals(mode, "timed") && expires.HasValue)) throw new InvalidDataException();
            }
        }

        private static FullAccessTokensSnapshot ParseSnapshot(Dictionary<string, object> meta, Dictionary<string, string> secrets, double? sampledNow = null)
        {
            var snap = new FullAccessTokensSnapshot();
            object v;
            if (meta.TryGetValue("credential_recovery_required", out v) && !Equals(v, false))
            {
                snap.CredentialRecoveryRequired = true;
                snap.RemoteReason = "token_storage_unavailable";
                return snap;
            }
            if (meta.TryGetValue("remote_enabled", out v) && v is bool) snap.RemoteEnabled = (bool)v;
            if (meta.TryGetValue("auto_close_hours", out v) && v != null) snap.AutoCloseHours = Convert.ToDouble(v);
            if (meta.TryGetValue("remote_reason", out v) && v is string) snap.RemoteReason = (string)v;
            if (meta.TryGetValue("remote_generation", out v) && v is string) snap.RemoteGeneration = (string)v;

            double now = sampledNow ?? UnixNowSeconds();
            double? expiresAt = null;
            if (meta.TryGetValue("remote_expires_at", out v) && v != null) expiresAt = Convert.ToDouble(v);
            object mode, confirmed;
            snap.RemotePermanent = snap.AutoCloseHours == 0 && !expiresAt.HasValue &&
                meta.TryGetValue("remote_auto_close_mode", out mode) && Equals(mode, "permanent") &&
                meta.TryGetValue("remote_permanent_confirmed", out confirmed) && Equals(confirmed, true);
            if (snap.RemoteEnabled && snap.RemotePermanent)
                snap.RemoteAllowed = true;
            else if (snap.RemoteEnabled && snap.AutoCloseHours > 0 && meta.TryGetValue("remote_auto_close_mode", out mode) &&
                Equals(mode, "timed") && expiresAt.HasValue && now < expiresAt.Value && expiresAt.Value - now <= Int32.MaxValue)
            {
                snap.RemoteAllowed = true;
                snap.RemoteRemainingSeconds = (int)Math.Max(0, expiresAt.Value - now);
            }
            else if (snap.RemoteEnabled && expiresAt.HasValue && now >= expiresAt.Value)
            {
                snap.RemoteEnabled = false;
                snap.RemoteReason = "remote_access_expired";
            }
            else
                snap.RemoteEnabled = false;

            snap.LocalHttp = ParseScope(meta, "local_http", secrets);
            snap.PublicTunnel = ParseScope(meta, "public_tunnel", secrets);
            return snap;
        }

        private static ScopedTokenInfo ParseScope(Dictionary<string, object> meta, string scope, Dictionary<string, string> secrets)
        {
            var info = new ScopedTokenInfo();
            var sm = EnsureScopeMeta(meta, scope);
            object v;
            if (sm.TryGetValue("active", out v) && v is bool) info.Active = (bool)v;
            if (sm.TryGetValue("preview", out v) && v is string) info.Preview = (string)v;
            if (sm.TryGetValue("created_at", out v) && v != null) info.CreatedAt = StrictNumber(v);
            if (sm.TryGetValue("rotated_at", out v) && v != null) info.RotatedAt = StrictNumber(v);
            if (sm.TryGetValue("revoked_at", out v) && v != null)
            {
                double stamp = StrictNumber(v);
                if (stamp < 0 || stamp > 253402300799d) throw new InvalidDataException();
                info.RevokedAt = stamp;
            }
            if (sm.TryGetValue("last_used_at", out v) && v != null)
            {
                double stamp = StrictNumber(v);
                if (Double.IsNaN(stamp) || Double.IsInfinity(stamp) || stamp < -62135596800d || stamp > 253402300799d)
                    throw new InvalidDataException();
                info.LastUsedAt = stamp;
            }
            if (sm.TryGetValue("last_source", out v) && v is string) info.LastSource = (string)v;
            if (sm.TryGetValue("last_tool", out v) && v is string) info.LastTool = (string)v;
            if (secrets != null)
            {
                string raw;
                if (secrets.TryGetValue(scope, out raw) && !string.IsNullOrEmpty(raw))
                {
                    info.Active = true;
                    info.Preview = Mask(raw);
                }
                else
                {
                    info.Active = false;
                    info.Preview = "";
                }
            }
            return info;
        }
    }
}
