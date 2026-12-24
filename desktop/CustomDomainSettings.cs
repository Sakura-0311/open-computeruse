using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    public sealed class CustomDomainConfig
    {
        public bool enabled { get; set; }
        public string url { get; set; }
        public bool migrated_from_env { get; set; }
        public string migrated_source { get; set; }

        public CustomDomainConfig()
        {
            enabled = false;
            url = "";
            migrated_from_env = false;
            migrated_source = "";
        }
    }

    internal sealed class CustomDomainProbeResult
    {
        internal bool Ok { get; set; }
        internal bool TunnelConnected { get; set; }
        internal bool EntryVerified { get; set; }
        internal string Category { get; set; }
        internal string Reason { get; set; }
        internal int StatusCode { get; set; }
        internal int LatencyMs { get; set; }
        internal string McpUrl { get; set; }
        internal bool ProxyDetected { get; set; }

        internal CustomDomainProbeResult()
        {
            Category = "unconfigured";
            Reason = "";
            McpUrl = "";
        }
    }

    internal static class CustomDomainSettings
    {
        private static readonly Regex LabelPattern = new Regex(@"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", RegexOptions.Compiled);
        private static readonly Regex ConfigTomlPublicUrlPattern = new Regex(@"^\s*public_url\s*=\s*""([^""]+)""\s*$", RegexOptions.Multiline | RegexOptions.Compiled);
        private static readonly object LogLock = new object();
        private const int TunnelLogMaxBytes = 256 * 1024;
        private static readonly string[] LegacyEnvVars = new[] { "OPEN_COMPUTERUSE_PUBLIC_URL", "GEMINI_MCP_PUBLIC_URL" };

        internal static string ConfigPath
        {
            get { return Path.Combine(AppPaths.GetUserDataDir(), "custom-domain.json"); }
        }

        internal static bool IsCustomDomainEnabled(string overridePath = null)
        {
            var cfg = Read(overridePath);
            return cfg.enabled && !String.IsNullOrEmpty(cfg.url);
        }

        internal static CustomDomainConfig Read(string overridePath = null)
        {
            var path = String.IsNullOrEmpty(overridePath) ? ConfigPath : overridePath;
            try
            {
                if (!File.Exists(path))
                    return new CustomDomainConfig();
                var raw = File.ReadAllText(path, Encoding.UTF8);
                var cfg = new JavaScriptSerializer().Deserialize<CustomDomainConfig>(raw);
                if (cfg == null)
                    return new CustomDomainConfig();
                string normalizedUrl;
                string hostHeader;
                string err;
                if (!String.IsNullOrEmpty(cfg.url) && TryNormalizeUrl(cfg.url, out normalizedUrl, out hostHeader, out err))
                    cfg.url = normalizedUrl;
                else
                    cfg.url = "";
                cfg.enabled = cfg.enabled && !String.IsNullOrEmpty(cfg.url);
                cfg.migrated_source = cfg.migrated_source ?? "";
                return cfg;
            }
            catch
            {
                return new CustomDomainConfig();
            }
        }

        internal static CustomDomainConfig Save(CustomDomainConfig cfg, string overridePath = null)
        {
            if (cfg == null)
                cfg = new CustomDomainConfig();
            var normalizedUrl = "";
            if (!String.IsNullOrEmpty(cfg.url) && cfg.url.Trim().Length > 0)
            {
                string hostHeader;
                string err;
                if (!TryNormalizeUrl(cfg.url, out normalizedUrl, out hostHeader, out err))
                    throw new InvalidOperationException(err);
            }
            if (cfg.enabled && String.IsNullOrEmpty(normalizedUrl))
                throw new InvalidOperationException(I18n.T("cd.err_invalid_url"));

            var clean = new CustomDomainConfig
            {
                enabled = cfg.enabled,
                url = normalizedUrl,
                migrated_from_env = cfg.migrated_from_env,
                migrated_source = cfg.migrated_source ?? ""
            };

            var path = String.IsNullOrEmpty(overridePath) ? ConfigPath : overridePath;
            var dir = Path.GetDirectoryName(path);
            if (!String.IsNullOrEmpty(dir))
                Directory.CreateDirectory(dir);
            var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                var json = new JavaScriptSerializer().Serialize(clean) + "\n";
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                if (File.Exists(path))
                    File.Replace(tmp, path, null);
                else
                    File.Move(tmp, path);
            }
            finally
            {
                if (File.Exists(tmp))
                    try { File.Delete(tmp); } catch { }
            }
            return clean;
        }

        internal static bool TryNormalizeUrl(string input, out string mcpUrl, out string hostHeader, out string errorMessage)
        {
            mcpUrl = "";
            hostHeader = "";
            errorMessage = "";
            if (String.IsNullOrEmpty(input))
            {
                errorMessage = I18n.T("cd.err_invalid_url");
                return false;
            }
            var cleaned = input.Trim();
            if (cleaned.Length == 0 || cleaned.Length > 255)
            {
                errorMessage = I18n.T("cd.err_invalid_url");
                return false;
            }
            for (int i = 0; i < cleaned.Length; i++)
            {
                char ch = cleaned[i];
                if (ch <= 32 || ch >= 127 || ch == '?' || ch == '#' || ch == '\\' || ch == '*')
                {
                    errorMessage = I18n.T("cd.err_invalid_url");
                    return false;
                }
            }
            Uri parsed;
            if (!Uri.TryCreate(cleaned, UriKind.Absolute, out parsed))
            {
                errorMessage = I18n.T("cd.err_https_required");
                return false;
            }
            if (!String.Equals(parsed.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
            {
                errorMessage = I18n.T("cd.err_https_required");
                return false;
            }
            if (!String.IsNullOrEmpty(parsed.UserInfo))
            {
                errorMessage = I18n.T("cd.err_invalid_url");
                return false;
            }
            var host = (parsed.Host ?? "").TrimEnd('.').ToLowerInvariant();
            if (!IsValidCustomHostname(host))
            {
                errorMessage = I18n.T("cd.err_invalid_host");
                return false;
            }
            int port = parsed.Port;
            if (port < 1 || port > 65535)
            {
                errorMessage = I18n.T("cd.err_invalid_url");
                return false;
            }

            hostHeader = (parsed.IsDefaultPort || port == 443)
                ? host
                : host + ":" + port.ToString(CultureInfo.InvariantCulture);
            var origin = "https://" + hostHeader;

            var rawPath = (parsed.AbsolutePath ?? "").TrimEnd('/');
            if (rawPath.IndexOf("//", StringComparison.Ordinal) >= 0)
            {
                errorMessage = I18n.T("cd.err_invalid_url");
                return false;
            }
            string mcpPath;
            if (String.IsNullOrEmpty(rawPath))
                mcpPath = "/mcp";
            else if (rawPath.EndsWith("/mcp", StringComparison.Ordinal))
                mcpPath = rawPath;
            else
                mcpPath = rawPath + "/mcp";

            mcpUrl = origin + mcpPath;
            return true;
        }

        private static bool IsValidCustomHostname(string host)
        {
            if (String.IsNullOrEmpty(host) || host.Length > 253 ||
                host == "localhost" || host == "localhost.localdomain")
                return false;
            IPAddress ip;
            if (IPAddress.TryParse(host, out ip))
                return false;
            var labels = host.Split('.');
            if (labels.Length < 2)
                return false;
            for (int i = 0; i < labels.Length; i++)
            {
                if (!LabelPattern.IsMatch(labels[i]))
                    return false;
            }
            return true;
        }

        internal static CustomDomainConfig MigrateFromLegacyEnv(
            string rootDir = null,
            string overridePath = null,
            Func<string, string> envLookup = null,
            bool skipTailscaleCheck = false)
        {
            var path = String.IsNullOrEmpty(overridePath) ? ConfigPath : overridePath;
            if (File.Exists(path))
                return Read(path);

            if (!skipTailscaleCheck && RuntimeController.IsExtensionModeEnabled())
                return new CustomDomainConfig();

            var candidates = new List<KeyValuePair<string, string>>();
            for (int i = 0; i < LegacyEnvVars.Length; i++)
            {
                var key = LegacyEnvVars[i];
                var val = LookupEnv(key, envLookup);
                if (!String.IsNullOrEmpty(val))
                    candidates.Add(new KeyValuePair<string, string>(key, val));
            }
            if (!String.IsNullOrEmpty(rootDir))
            {
                var configToml = Path.Combine(rootDir, ".state", "config.toml");
                if (File.Exists(configToml))
                {
                    try
                    {
                        var rawToml = File.ReadAllText(configToml, Encoding.UTF8);
                        var m = ConfigTomlPublicUrlPattern.Match(rawToml);
                        if (m.Success && m.Groups.Count > 1)
                        {
                            var v = (m.Groups[1].Value ?? "").Trim();
                            if (!String.IsNullOrEmpty(v))
                                candidates.Add(new KeyValuePair<string, string>("config.toml:public_url", v));
                        }
                    }
                    catch { }
                }
            }

            for (int i = 0; i < candidates.Count; i++)
            {
                var sourceName = candidates[i].Key;
                var rawUrl = candidates[i].Value;
                string mcpUrl;
                string hostHeader;
                string err;
                if (!TryNormalizeUrl(rawUrl, out mcpUrl, out hostHeader, out err))
                    continue;
                var hostOnly = hostHeader.Split(':')[0];
                if (hostOnly.EndsWith(".ts.net", StringComparison.OrdinalIgnoreCase))
                    continue;

                var migrated = Save(new CustomDomainConfig
                {
                    enabled = true,
                    url = mcpUrl,
                    migrated_from_env = true,
                    migrated_source = sourceName
                }, path);
                AppendTunnelLog(rootDir, "已自动从旧配置 " + sourceName + " 迁移自有域名入口：" + mcpUrl);
                return migrated;
            }

            return new CustomDomainConfig();
        }

        private static string LookupEnv(string name, Func<string, string> envLookup)
        {
            if (envLookup != null)
            {
                var v = envLookup(name);
                return v == null ? "" : v.Trim();
            }
            try
            {
                var proc = Environment.GetEnvironmentVariable(name, EnvironmentVariableTarget.Process);
                if (!String.IsNullOrEmpty(proc) && proc.Trim().Length > 0) return proc.Trim();
                var user = Environment.GetEnvironmentVariable(name, EnvironmentVariableTarget.User);
                if (!String.IsNullOrEmpty(user) && user.Trim().Length > 0) return user.Trim();
                var machine = Environment.GetEnvironmentVariable(name, EnvironmentVariableTarget.Machine);
                if (!String.IsNullOrEmpty(machine) && machine.Trim().Length > 0) return machine.Trim();
            }
            catch { }
            return "";
        }

        internal static string Diagnostic(string category)
        {
            switch (category)
            {
                case "dns-failed": return I18n.T("cd.err_dns");
                case "connect-timeout": return I18n.T("cd.err_timeout");
                case "proxy-blocked": return I18n.T("cd.err_proxy");
                case "tls-failed": return I18n.T("cd.err_tls");
                case "backend-unresponsive": return I18n.T("cd.err_backend");
                case "remote-disabled": return I18n.T("cd.err_remote_disabled");
                case "ok": return I18n.T("cd.status_connected");
                default: return I18n.T("cd.err_backend");
            }
        }

        internal static string ShortCategoryLabel(string category)
        {
            switch (category)
            {
                case "dns-failed": return I18n.T("cd.short_dns");
                case "connect-timeout": return I18n.T("cd.short_timeout");
                case "proxy-blocked": return I18n.T("cd.short_proxy");
                case "tls-failed": return I18n.T("cd.short_tls");
                case "backend-unresponsive": return I18n.T("cd.short_backend");
                case "remote-disabled": return I18n.T("cd.short_remote_disabled");
                default: return I18n.T("state.disconnected");
            }
        }

        internal static string ClassifyHttpStatus(int statusCode, string responseBody, bool proxyDetected)
        {
            var body = (responseBody ?? "").ToLowerInvariant();
            if (statusCode == 403 && (body.IndexOf("remote_access_disabled", StringComparison.Ordinal) >= 0 ||
                                      body.IndexOf("remote_access_expired", StringComparison.Ordinal) >= 0))
                return "remote-disabled";
            if (statusCode == 407 || statusCode == 451)
                return "proxy-blocked";
            if (statusCode == 525 || statusCode == 526)
                return "tls-failed";
            if (statusCode == 408 || statusCode == 504 || statusCode == 522 || statusCode == 524)
                return "connect-timeout";
            if (statusCode == 403 && proxyDetected &&
                (body.IndexOf("proxy", StringComparison.Ordinal) >= 0 || body.IndexOf("blocked", StringComparison.Ordinal) >= 0))
                return "proxy-blocked";
            return "backend-unresponsive";
        }

        internal static string ClassifyException(Exception ex, bool proxyDetected)
        {
            if (ex == null)
                return "backend-unresponsive";

            var webEx = ex as WebException;
            if (webEx != null)
            {
                if (webEx.Status == WebExceptionStatus.NameResolutionFailure)
                    return "dns-failed";
                if (webEx.Status == WebExceptionStatus.Timeout)
                    return "connect-timeout";
                if (webEx.Status == WebExceptionStatus.ProxyNameResolutionFailure)
                    return "proxy-blocked";
                if (webEx.Status == WebExceptionStatus.TrustFailure ||
                    webEx.Status == WebExceptionStatus.SecureChannelFailure)
                    return "tls-failed";
            }

            Exception cur = ex;
            var allText = new StringBuilder();
            while (cur != null)
            {
                if (cur is AuthenticationException)
                    return "tls-failed";
                var sock = cur as SocketException;
                if (sock != null)
                {
                    if (sock.SocketErrorCode == SocketError.HostNotFound ||
                        sock.SocketErrorCode == SocketError.NoData ||
                        sock.SocketErrorCode == SocketError.TryAgain)
                        return "dns-failed";
                    if (sock.SocketErrorCode == SocketError.TimedOut)
                        return "connect-timeout";
                    if (sock.SocketErrorCode == SocketError.ConnectionRefused ||
                        sock.SocketErrorCode == SocketError.ConnectionReset)
                        return proxyDetected ? "proxy-blocked" : "backend-unresponsive";
                }
                if (!String.IsNullOrEmpty(cur.Message))
                    allText.Append(' ').Append(cur.Message.ToLowerInvariant());
                cur = cur.InnerException;
            }

            var text = allText.ToString();
            if (text.IndexOf("407", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("proxy", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("tunnel connection failed", StringComparison.Ordinal) >= 0)
                return "proxy-blocked";
            if (text.IndexOf("ssl", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("tls", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("certificate", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("trust", StringComparison.Ordinal) >= 0)
                return "tls-failed";
            if (text.IndexOf("resolve", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("no such host", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("getaddrinfo", StringComparison.Ordinal) >= 0)
                return "dns-failed";
            if (text.IndexOf("timed out", StringComparison.Ordinal) >= 0 ||
                text.IndexOf("timeout", StringComparison.Ordinal) >= 0)
                return "connect-timeout";
            return proxyDetected ? "proxy-blocked" : "backend-unresponsive";
        }

        internal static void AppendTunnelLog(string rootDir, string message)
        {
            if (String.IsNullOrEmpty(rootDir) || String.IsNullOrEmpty(message))
                return;
            try
            {
                var logPath = Path.Combine(rootDir, ".state", "ssh-v2", "tunnel.log");
                var safeMsg = message.Replace("\r", " ").Replace("\n", " ").Trim();
                if (safeMsg.Length > 512) safeMsg = safeMsg.Substring(0, 512);
                var line = "[" + DateTimeOffset.Now.ToString("yyyy-MM-ddTHH:mm:sszzz", CultureInfo.InvariantCulture) +
                           "] [custom-domain] " + safeMsg + "\n";
                lock (LogLock)
                {
                    var dir = Path.GetDirectoryName(logPath);
                    if (!String.IsNullOrEmpty(dir))
                        Directory.CreateDirectory(dir);
                    if (File.Exists(logPath))
                    {
                        var info = new FileInfo(logPath);
                        if (info.Length > TunnelLogMaxBytes)
                        {
                            var bytes = File.ReadAllBytes(logPath);
                            int keep = TunnelLogMaxBytes / 2;
                            int start = Math.Max(0, bytes.Length - keep);
                            while (start < bytes.Length && bytes[start] != (byte)'\n') start++;
                            if (start < bytes.Length) start++;
                            var trimmed = new byte[bytes.Length - start];
                            Buffer.BlockCopy(bytes, start, trimmed, 0, trimmed.Length);
                            File.WriteAllBytes(logPath, trimmed);
                        }
                    }
                    File.AppendAllText(logPath, line, new UTF8Encoding(false));
                }
            }
            catch { }
        }

        internal static CustomDomainProbeResult Probe(
            string url,
            string rootDir = null,
            int timeoutMs = 4000,
            IWebProxy explicitProxy = null)
        {
            string mcpUrl;
            string hostHeader;
            string errMsg;
            if (!TryNormalizeUrl(url, out mcpUrl, out hostHeader, out errMsg))
            {
                return new CustomDomainProbeResult
                {
                    Ok = false,
                    TunnelConnected = false,
                    EntryVerified = false,
                    Category = "unconfigured",
                    Reason = errMsg,
                    McpUrl = ""
                };
            }

            try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch { }

            var endpoint = new Uri(mcpUrl);
            var proxy = explicitProxy ?? WebRequest.DefaultWebProxy;
            bool proxyDetected = false;
            if (proxy != null)
            {
                try
                {
                    if (!proxy.IsBypassed(endpoint))
                    {
                        var proxyUri = proxy.GetProxy(endpoint);
                        if (proxyUri != null && !Uri.Equals(proxyUri, endpoint))
                            proxyDetected = true;
                    }
                }
                catch { }
            }

            var sw = Stopwatch.StartNew();
            try
            {
                var request = (HttpWebRequest)WebRequest.Create(endpoint);
                request.Method = "GET";
                request.Timeout = timeoutMs;
                request.ReadWriteTimeout = timeoutMs;
                request.KeepAlive = false;
                request.AllowAutoRedirect = false;
                request.Proxy = proxy;
                request.UserAgent = "Open-Computer-Use-Custom-Domain-Check/1.0";
                request.Accept = "application/json";

                HttpWebResponse response = null;
                try
                {
                    response = (HttpWebResponse)request.GetResponse();
                }
                catch (WebException webEx)
                {
                    response = webEx.Response as HttpWebResponse;
                    if (response == null)
                    {
                        sw.Stop();
                        var category = ClassifyException(webEx, proxyDetected);
                        var reason = Diagnostic(category);
                        AppendTunnelLog(rootDir, "探测失败 (" + hostHeader + ") [" + category + "] " + reason);
                        return new CustomDomainProbeResult
                        {
                            Ok = false,
                            TunnelConnected = false,
                            EntryVerified = false,
                            Category = category,
                            Reason = reason,
                            StatusCode = 0,
                            LatencyMs = (int)sw.ElapsedMilliseconds,
                            McpUrl = mcpUrl,
                            ProxyDetected = proxyDetected
                        };
                    }
                }

                using (response)
                {
                    sw.Stop();
                    int code = (int)response.StatusCode;
                    string challenge = response.Headers["WWW-Authenticate"] ?? "";
                    string body = "";
                    try
                    {
                        using (var stream = response.GetResponseStream())
                        {
                            if (stream != null)
                            {
                                using (var reader = new StreamReader(stream, Encoding.UTF8))
                                {
                                    var buf = new char[2048];
                                    int n = reader.Read(buf, 0, buf.Length);
                                    if (n > 0) body = new string(buf, 0, n);
                                }
                            }
                        }
                    }
                    catch { }

                    if (code == 401 && challenge.IndexOf("Bearer", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return new CustomDomainProbeResult
                        {
                            Ok = true,
                            TunnelConnected = true,
                            EntryVerified = true,
                            Category = "ok",
                            Reason = I18n.F("cd.status_connected_ms", (int)sw.ElapsedMilliseconds),
                            StatusCode = code,
                            LatencyMs = (int)sw.ElapsedMilliseconds,
                            McpUrl = mcpUrl,
                            ProxyDetected = proxyDetected
                        };
                    }

                    var cat = ClassifyHttpStatus(code, body, proxyDetected);
                    var diag = Diagnostic(cat);
                    AppendTunnelLog(rootDir, "探测异常 (" + hostHeader + ") HTTP " + code.ToString(CultureInfo.InvariantCulture) + " [" + cat + "] " + diag);
                    return new CustomDomainProbeResult
                    {
                        Ok = false,
                        TunnelConnected = (cat == "remote-disabled"),
                        EntryVerified = false,
                        Category = cat,
                        Reason = diag,
                        StatusCode = code,
                        LatencyMs = (int)sw.ElapsedMilliseconds,
                        McpUrl = mcpUrl,
                        ProxyDetected = proxyDetected
                    };
                }
            }
            catch (Exception ex)
            {
                sw.Stop();
                var category = ClassifyException(ex, proxyDetected);
                var reason = Diagnostic(category);
                AppendTunnelLog(rootDir, "探测失败 (" + hostHeader + ") [" + category + "] " + reason);
                return new CustomDomainProbeResult
                {
                    Ok = false,
                    TunnelConnected = false,
                    EntryVerified = false,
                    Category = category,
                    Reason = reason,
                    StatusCode = 0,
                    LatencyMs = (int)sw.ElapsedMilliseconds,
                    McpUrl = mcpUrl,
                    ProxyDetected = proxyDetected
                };
            }
        }
    }
}
