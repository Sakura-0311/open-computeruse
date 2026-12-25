using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal sealed class UpdateStatusSnapshot
    {
        public string CurrentVersion;
        public string LatestVersion;
        public string TagName;
        public string ReleaseSource;
        public bool UpdateAvailable;
        public string ReleaseUrl;
        public string ZipUrl;
        public string ZipName;
        public string Sha256Url;
        public string ETag;
        public string Locale;
        public long LastCheckedAt;
        public bool NotModified;
    }

    internal enum UpdateCheckErrorKind
    {
        None,
        RateLimited,
        Timeout,
        NetworkUnreachable,
        ProxyError,
        ValidationFailed,
        Unknown
    }

    internal sealed class UpdateCheckException : Exception
    {
        internal UpdateCheckErrorKind Kind { get; private set; }
        internal string Detail { get; private set; }

        internal UpdateCheckException(UpdateCheckErrorKind kind, string detail, Exception inner = null)
            : base(string.IsNullOrEmpty(detail) ? kind.ToString() : detail, inner)
        {
            Kind = kind;
            Detail = detail ?? "";
        }
    }

    internal sealed class UpdateManager
    {
        private const string DefaultRepo = "Sakura-0311/open-computeruse";
        private const string UserAgent = "Open-Computer-Use-Updater/1.0";
        private const int CheckTimeoutMs = 15000;
        private const int CheckRetryBackoffMs = 800;
        private const long UpdateLogLimitBytes = 256L * 1024;
        private const int DownloadTimeoutMs = 120000;
        private const long MetadataLimit = 4L * 1024 * 1024;
        private const long ChecksumLimit = 65536;
        private const long ZipLimit = 512L * 1024 * 1024;
        private const long ExpandedLimit = 1024L * 1024 * 1024;
        private const int EntryLimit = 10000;

        private readonly string rootDir;
        private readonly string userDataDir;
        private readonly string stateFilePath;
        private readonly string logFilePath;
        private readonly object sync = new object();
        private UpdateStatusSnapshot current;

        internal UpdateManager(string rootDir)
        {
            this.rootDir = rootDir;
            userDataDir = AppPaths.GetUserDataDir();
            stateFilePath = Path.Combine(userDataDir, "update-state.json");
            logFilePath = Path.Combine(userDataDir, "update.log");
            current = LoadCachedSnapshot();
        }

        internal event EventHandler Updated;

        internal string UserDataDir { get { return userDataDir; } }

        internal UpdateStatusSnapshot Snapshot
        {
            get { lock (sync) { return Clone(current); } }
        }

        internal bool IsCheckDisabled()
        {
            string envFlag = Environment.GetEnvironmentVariable("OCU_DISABLE_UPDATE_CHECK")
                ?? Environment.GetEnvironmentVariable("GEMINI_MCP_DISABLE_UPDATE_CHECK");
            if (!string.IsNullOrEmpty(envFlag))
            {
                string trimmed = envFlag.Trim().ToLowerInvariant();
                if (trimmed == "1" || trimmed == "true" || trimmed == "yes" || trimmed == "on")
                    return true;
            }
            if (ConfigDisablesUpdateCheck(Path.Combine(userDataDir, "config.toml")))
                return true;
            if (!string.IsNullOrEmpty(rootDir) && ConfigDisablesUpdateCheck(Path.Combine(rootDir, ".state", "config.toml")))
                return true;
            return false;
        }

        internal static bool CanTriggerUpdate(ControlActivity activity, bool backendRunning, out string reason)
        {
            if (backendRunning && activity != ControlActivity.Idle)
            {
                reason = I18n.F("update.busy_activity", activity.ToString().ToLowerInvariant());
                return false;
            }
            reason = null;
            return true;
        }

        internal Task<UpdateStatusSnapshot> CheckSilentAsync()
        {
            return Task.Run(delegate
            {
                if (IsCheckDisabled())
                    return Snapshot;
                try
                {
                    var latest = CheckWithETag();
                    var handler = Updated;
                    if (handler != null)
                        handler(this, EventArgs.Empty);
                    return latest;
                }
                catch (Exception)
                {
                    return Snapshot;
                }
            });
        }

        // Unlike the timer, manual checks never substitute stale data for a
        // failed request. Null means the owner has disabled update checks.
        internal Task<UpdateStatusSnapshot> CheckManuallyAsync()
        {
            return Task.Run(delegate
            {
                return IsCheckDisabled() ? null : CheckWithETag();
            });
        }

        internal bool HasVerifiedUpdateAssets(UpdateStatusSnapshot snapshot)
        {
            if (snapshot == null || !snapshot.UpdateAvailable) return false;
            try { ValidateSnapshot(snapshot, TrustedRepo()); return true; }
            catch (InvalidDataException) { return false; }
        }

        internal static bool SameReleaseAssets(UpdateStatusSnapshot confirmed, UpdateStatusSnapshot latest)
        {
            return confirmed != null && latest != null && confirmed.UpdateAvailable && latest.UpdateAvailable &&
                !string.IsNullOrEmpty(confirmed.LatestVersion) && !string.IsNullOrEmpty(confirmed.ZipName) &&
                !string.IsNullOrEmpty(confirmed.ZipUrl) && !string.IsNullOrEmpty(confirmed.Sha256Url) &&
                string.Equals(confirmed.LatestVersion, latest.LatestVersion, StringComparison.Ordinal) &&
                string.Equals(confirmed.ZipName, latest.ZipName, StringComparison.Ordinal) &&
                string.Equals(confirmed.ZipUrl, latest.ZipUrl, StringComparison.Ordinal) &&
                string.Equals(confirmed.Sha256Url, latest.Sha256Url, StringComparison.Ordinal);
        }

        internal string DefaultReleasesPageUrl()
        {
            string repo = DefaultRepo;
            try { repo = TrustedRepo(); } catch (Exception) { }
            return "https://github.com/" + repo + "/releases/latest";
        }

        internal static IWebProxy ResolveWebProxy(Uri target)
        {
            try
            {
                string noProxy = Environment.GetEnvironmentVariable("NO_PROXY")
                    ?? Environment.GetEnvironmentVariable("no_proxy");
                if (!string.IsNullOrWhiteSpace(noProxy) && target != null && ShouldBypassProxy(target.Host, noProxy))
                    return null;

                string[] envKeys = (target != null && string.Equals(target.Scheme, "https", StringComparison.OrdinalIgnoreCase))
                    ? new[] { "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy" }
                    : new[] { "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy" };
                foreach (string key in envKeys)
                {
                    string raw = Environment.GetEnvironmentVariable(key);
                    if (string.IsNullOrWhiteSpace(raw)) continue;
                    string candidate = raw.Trim();
                    if (candidate.IndexOf("://", StringComparison.Ordinal) < 0)
                        candidate = "http://" + candidate;
                    Uri proxyUri;
                    if (Uri.TryCreate(candidate, UriKind.Absolute, out proxyUri) &&
                        (proxyUri.Scheme == Uri.UriSchemeHttp || proxyUri.Scheme == Uri.UriSchemeHttps))
                    {
                        var proxy = new WebProxy(proxyUri);
                        if (!string.IsNullOrEmpty(proxyUri.UserInfo))
                        {
                            int colon = proxyUri.UserInfo.IndexOf(':');
                            string user = colon >= 0 ? Uri.UnescapeDataString(proxyUri.UserInfo.Substring(0, colon)) : Uri.UnescapeDataString(proxyUri.UserInfo);
                            string pass = colon >= 0 ? Uri.UnescapeDataString(proxyUri.UserInfo.Substring(colon + 1)) : "";
                            proxy.Credentials = new NetworkCredential(user, pass);
                        }
                        return proxy;
                    }
                }
            }
            catch (Exception) { }
            return WebRequest.DefaultWebProxy;
        }

        private static bool ShouldBypassProxy(string host, string noProxy)
        {
            if (string.IsNullOrEmpty(host)) return false;
            string[] items = noProxy.Split(new[] { ',', ';', ' ' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (string rawItem in items)
            {
                string item = rawItem.Trim().TrimStart('.');
                if (item == "*") return true;
                if (string.Equals(host, item, StringComparison.OrdinalIgnoreCase) ||
                    host.EndsWith("." + item, StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        private void LogUpdateCheckFailure(string mode, UpdateCheckErrorKind kind, string detail)
        {
            try
            {
                Directory.CreateDirectory(userDataDir);
                string sanitized = Regex.Replace(detail ?? "", @"(?i)(https?://)[^/@\s]+@", "$1***@");
                if (sanitized.Length > 400) sanitized = sanitized.Substring(0, 400);
                string line = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", System.Globalization.CultureInfo.InvariantCulture)
                    + " [" + mode + "] kind=" + kind + " detail=" + sanitized + Environment.NewLine;
                if (File.Exists(logFilePath))
                {
                    var info = new FileInfo(logFilePath);
                    if (info.Length > UpdateLogLimitBytes)
                    {
                        string text = File.ReadAllText(logFilePath, Encoding.UTF8);
                        if (text.Length > 131072) text = text.Substring(text.Length - 131072);
                        File.WriteAllText(logFilePath, text + line, new UTF8Encoding(false));
                        return;
                    }
                }
                File.AppendAllText(logFilePath, line, new UTF8Encoding(false));
            }
            catch (Exception) { }
        }

        private static bool IsRateLimitResponse(HttpWebResponse resp, out string bodyHint)
        {
            bodyHint = "";
            if (resp == null) return false;
            int code = (int)resp.StatusCode;
            if (code == 429) return true;
            if (code != 403) return false;
            string remaining = resp.Headers["X-RateLimit-Remaining"];
            if (string.Equals(remaining, "0", StringComparison.Ordinal)) return true;
            try
            {
                bodyHint = ReadBoundedText(resp, 65536, CheckTimeoutMs);
                if (bodyHint.IndexOf("rate limit", StringComparison.OrdinalIgnoreCase) >= 0)
                    return true;
            }
            catch (Exception) { }
            return false;
        }

        private static UpdateCheckException ClassifyWebException(WebException ex)
        {
            using (var httpResp = ex.Response as HttpWebResponse)
            {
                if (httpResp != null)
                {
                    int status = (int)httpResp.StatusCode;
                    if (status == 407)
                        return new UpdateCheckException(UpdateCheckErrorKind.ProxyError, "HTTP 407 Proxy Authentication Required", ex);
                    string hint;
                    if (IsRateLimitResponse(httpResp, out hint))
                        return new UpdateCheckException(UpdateCheckErrorKind.RateLimited, "HTTP " + status + " GitHub API rate limit exceeded", ex);
                    return new UpdateCheckException(UpdateCheckErrorKind.Unknown, "HTTP " + status + " " + httpResp.StatusDescription, ex);
                }
            }
            if (ex.Status == WebExceptionStatus.Timeout || ex.Status == WebExceptionStatus.RequestCanceled)
                return new UpdateCheckException(UpdateCheckErrorKind.Timeout, ex.Message, ex);
            if (ex.Status == WebExceptionStatus.ProxyNameResolutionFailure)
                return new UpdateCheckException(UpdateCheckErrorKind.ProxyError, ex.Message, ex);
            if (ex.Status == WebExceptionStatus.NameResolutionFailure ||
                ex.Status == WebExceptionStatus.ConnectFailure ||
                ex.Status == WebExceptionStatus.ConnectionClosed ||
                ex.Status == WebExceptionStatus.SendFailure ||
                ex.Status == WebExceptionStatus.ReceiveFailure ||
                ex.Status == WebExceptionStatus.SecureChannelFailure ||
                ex.Status == WebExceptionStatus.TrustFailure ||
                ex.Status == WebExceptionStatus.KeepAliveFailure)
                return new UpdateCheckException(UpdateCheckErrorKind.NetworkUnreachable, ex.Status + ": " + ex.Message, ex);
            return new UpdateCheckException(UpdateCheckErrorKind.Unknown, ex.Status + ": " + ex.Message, ex);
        }

        internal UpdateStatusSnapshot CheckWithETag()
        {
            EnsureTls12();
            var cached = LoadCachedSnapshot();
            string repo = TrustedRepo();
            string apiUrl = "https://api.github.com/repos/" + repo + "/releases/latest";
            string activeLocale = I18n.CurrentLocale;
            long nowEpoch = DateTimeOffset.UtcNow.ToUnixTimeSeconds();

            for (int attempt = 0; attempt < 2; attempt++)
            {
                try
                {
                    var parsed = CheckApiOnce(apiUrl, cached, activeLocale, nowEpoch);
                    SaveCachedSnapshot(parsed);
                    lock (sync) { current = parsed; }
                    return Clone(parsed);
                }
                catch (UpdateCheckException uce)
                {
                    if (uce.Kind == UpdateCheckErrorKind.RateLimited)
                    {
                        LogUpdateCheckFailure("check", uce.Kind, uce.Detail + "; trying web fallback");
                        try
                        {
                            var fallback = CheckViaWebRedirect(repo, activeLocale, nowEpoch);
                            SaveCachedSnapshot(fallback);
                            lock (sync) { current = fallback; }
                            return Clone(fallback);
                        }
                        catch (UpdateCheckException fbErr)
                        {
                            LogUpdateCheckFailure("fallback", fbErr.Kind, fbErr.Detail);
                            throw uce; // Surface rate-limit clearly if fallback also fails
                        }
                        catch (Exception fbEx)
                        {
                            LogUpdateCheckFailure("fallback", UpdateCheckErrorKind.Unknown, fbEx.Message);
                            throw uce;
                        }
                    }
                    bool transient = (uce.Kind == UpdateCheckErrorKind.Timeout || uce.Kind == UpdateCheckErrorKind.NetworkUnreachable);
                    if (attempt == 0 && transient)
                    {
                        Thread.Sleep(CheckRetryBackoffMs);
                        continue;
                    }
                    LogUpdateCheckFailure("check", uce.Kind, uce.Detail);
                    throw;
                }
                catch (InvalidDataException ide)
                {
                    var valErr = new UpdateCheckException(UpdateCheckErrorKind.ValidationFailed, ide.Message, ide);
                    LogUpdateCheckFailure("check", valErr.Kind, valErr.Detail);
                    throw valErr;
                }
                catch (Exception ex)
                {
                    var unkErr = new UpdateCheckException(UpdateCheckErrorKind.Unknown, ex.Message, ex);
                    LogUpdateCheckFailure("check", unkErr.Kind, unkErr.Detail);
                    throw unkErr;
                }
            }
            throw new UpdateCheckException(UpdateCheckErrorKind.Unknown, "Exhausted update check retries");
        }

        private UpdateStatusSnapshot BuildNotModifiedSnapshot(UpdateStatusSnapshot cached, string apiUrl, long nowEpoch, string activeLocale)
        {
            if (cached == null || string.IsNullOrEmpty(cached.LatestVersion))
                throw new InvalidDataException("Unexpected update cache response");
            ValidateSnapshot(cached, TrustedRepo());
            cached.LastCheckedAt = nowEpoch;
            cached.NotModified = true;
            cached.CurrentVersion = GetLocalVersion();
            cached.UpdateAvailable = IsNewerVersion(cached.LatestVersion, cached.CurrentVersion);
            if (string.IsNullOrEmpty(cached.TagName))
                cached.TagName = "v" + cached.LatestVersion;
            if (string.IsNullOrEmpty(cached.ReleaseSource))
                cached.ReleaseSource = apiUrl;
            if (string.IsNullOrEmpty(cached.Locale))
                cached.Locale = activeLocale;
            return cached;
        }

        private UpdateStatusSnapshot CheckApiOnce(string apiUrl, UpdateStatusSnapshot cached, string activeLocale, long nowEpoch)
        {
            var req = (HttpWebRequest)WebRequest.Create(apiUrl);
            req.Method = "GET";
            req.Accept = "application/vnd.github+json";
            req.AllowAutoRedirect = false;
            req.UserAgent = UserAgent;
            req.Timeout = CheckTimeoutMs;
            req.ReadWriteTimeout = CheckTimeoutMs;
            req.Proxy = ResolveWebProxy(new Uri(apiUrl));
            bool sameSource = string.IsNullOrEmpty(cached.ReleaseSource) ||
                string.Equals(cached.ReleaseSource, apiUrl, StringComparison.Ordinal);
            if (!string.IsNullOrEmpty(cached.ETag) &&
                string.Equals(cached.Locale ?? "", activeLocale, StringComparison.OrdinalIgnoreCase) &&
                sameSource)
                req.Headers[HttpRequestHeader.IfNoneMatch] = cached.ETag;

            try
            {
                using (var deadline = new Timer(_ => { try { req.Abort(); } catch { } }, null, CheckTimeoutMs, Timeout.Infinite))
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    if (resp.StatusCode == HttpStatusCode.NotModified)
                        return BuildNotModifiedSnapshot(cached, apiUrl, nowEpoch, activeLocale);
                    if (resp.StatusCode != HttpStatusCode.OK)
                        throw new InvalidDataException("Unexpected release metadata status: " + (int)resp.StatusCode);
                    string body = ReadBoundedText(resp, MetadataLimit, CheckTimeoutMs);
                    string newEtag = resp.Headers["ETag"];
                    var parsed = ParseReleaseResponse(body, string.IsNullOrEmpty(newEtag) ? cached.ETag : newEtag, nowEpoch, activeLocale);
                    parsed.ReleaseSource = apiUrl;
                    return parsed;
                }
            }
            catch (WebException ex)
            {
                using (var httpResp = ex.Response as HttpWebResponse)
                {
                    if (httpResp != null && httpResp.StatusCode == HttpStatusCode.NotModified)
                        return BuildNotModifiedSnapshot(cached, apiUrl, nowEpoch, activeLocale);
                    throw ClassifyWebException(ex);
                }
            }
        }

        internal UpdateStatusSnapshot CheckViaWebRedirect(string repo, string activeLocale, long nowEpoch)
        {
            string webLatestUrl = "https://github.com/" + repo + "/releases/latest";
            var req = (HttpWebRequest)WebRequest.Create(webLatestUrl);
            req.Method = "GET";
            req.AllowAutoRedirect = false;
            req.UserAgent = UserAgent;
            req.Timeout = CheckTimeoutMs;
            req.ReadWriteTimeout = CheckTimeoutMs;
            req.Proxy = ResolveWebProxy(new Uri(webLatestUrl));

            string location;
            try
            {
                using (var deadline = new Timer(_ => { try { req.Abort(); } catch { } }, null, CheckTimeoutMs, Timeout.Infinite))
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    location = resp.Headers["Location"];
                }
            }
            catch (WebException ex)
            {
                using (var httpResp = ex.Response as HttpWebResponse)
                {
                    int status = httpResp != null ? (int)httpResp.StatusCode : 0;
                    if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308)
                        location = httpResp.Headers["Location"];
                    else
                        throw ClassifyWebException(ex);
                }
            }

            if (string.IsNullOrEmpty(location))
                throw new UpdateCheckException(UpdateCheckErrorKind.ValidationFailed, "Missing redirect location from releases/latest");

            Uri locUri;
            if (!Uri.TryCreate(new Uri(webLatestUrl), location, out locUri) || !SecureUri(locUri) ||
                !string.Equals(locUri.Host, "github.com", StringComparison.OrdinalIgnoreCase))
                throw new UpdateCheckException(UpdateCheckErrorKind.ValidationFailed, "Untrusted redirect target: " + location);

            string expectedPrefix = "/" + repo + "/releases/tag/";
            if (!locUri.AbsolutePath.StartsWith(expectedPrefix, StringComparison.OrdinalIgnoreCase))
                throw new UpdateCheckException(UpdateCheckErrorKind.ValidationFailed, "Unexpected release redirect path");

            string tag = locUri.AbsolutePath.Substring(expectedPrefix.Length).Trim().TrimEnd('/');
            if (!Regex.IsMatch(tag, @"^[vV]?\d+\.\d+\.\d+$"))
                throw new UpdateCheckException(UpdateCheckErrorKind.ValidationFailed, "Invalid release tag in redirect: " + tag);

            string latestVersion = tag.TrimStart('v', 'V');
            string releaseUrl = "https://github.com/" + repo + "/releases/tag/" + tag;
            string shaUrl = "https://github.com/" + repo + "/releases/download/" + tag + "/SHA256SUMS.txt";
            string zipName = null;
            string zipUrl = null;

            // Fetch official SHA256SUMS.txt (no API rate limit) to discover exact verified ZIP filenames.
            try
            {
                string shaText = DownloadString(shaUrl, CheckTimeoutMs);
                var zipAssets = new List<KeyValuePair<string, string>>();
                foreach (string rawLine in shaText.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string[] parts = rawLine.Trim().Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                    if (parts.Length < 2 || !Regex.IsMatch(parts[0], "^[0-9a-fA-F]{64}$")) continue;
                    string assetName = parts[parts.Length - 1].TrimStart('*');
                    if (Regex.IsMatch(assetName.ToLowerInvariant(), @"-win64(?:-[a-z]{2}-[a-z]{2})?\.zip$"))
                    {
                        string dl = "https://github.com/" + repo + "/releases/download/" + tag + "/" + assetName;
                        if (IsReleaseAssetUrl(dl, repo, tag, assetName))
                            zipAssets.Add(new KeyValuePair<string, string>(assetName, dl));
                    }
                }
                SelectBestZipAsset(zipAssets, I18n.NormalizeSupportedLocale(activeLocale) ?? I18n.CurrentLocale, out zipName, out zipUrl);
            }
            catch (Exception ex)
            {
                LogUpdateCheckFailure("fallback-sums", UpdateCheckErrorKind.NetworkUnreachable, ex.Message);
            }

            string localVer = GetLocalVersion();
            return new UpdateStatusSnapshot
            {
                CurrentVersion = localVer,
                LatestVersion = latestVersion,
                TagName = tag,
                ReleaseSource = webLatestUrl,
                UpdateAvailable = IsNewerVersion(latestVersion, localVer),
                ReleaseUrl = releaseUrl,
                ZipUrl = zipUrl,
                ZipName = zipName,
                Sha256Url = zipName != null ? shaUrl : null,
                ETag = "",
                Locale = I18n.NormalizeSupportedLocale(activeLocale) ?? I18n.CurrentLocale,
                LastCheckedAt = nowEpoch,
                NotModified = false
            };
        }

        internal static bool IsGitWorkingTree(string directory)
        {
            if (string.IsNullOrEmpty(directory))
                return false;
            try
            {
                string gitMarker = Path.Combine(directory, ".git");
                return Directory.Exists(gitMarker) || File.Exists(gitMarker);
            }
            catch (Exception)
            {
                return false;
            }
        }

        internal bool IsInstallDirGitRepo()
        {
            return IsGitWorkingTree(rootDir);
        }

        internal async Task<string> StageAndLaunchUpdateAsync(
            UpdateStatusSnapshot confirmed,
            Func<Task<bool>> retireSidekickAsync,
            Func<bool, string> getBlockReason,
            Func<Task> stopServicesAsync,
            Action exitForRestart,
            bool allowGitOverwrite)
        {
            if (IsGitWorkingTree(rootDir) && !allowGitOverwrite)
                return I18n.F("update.git_repo_blocked", rootDir);

            // Recheck before retiring Sidekick, preparing staging, or downloading
            // any asset. The confirmation is for these particular official
            // release assets, not permission to install whatever is latest.
            UpdateStatusSnapshot snapshot;
            try { snapshot = await CheckManuallyAsync(); }
            catch (Exception) { return I18n.T("update.check_failed"); }
            if (snapshot == null)
                return I18n.T("update.check_disabled");
            if (!SameReleaseAssets(confirmed, snapshot) || !HasVerifiedUpdateAssets(snapshot))
                return I18n.T("update.release_changed");

            if (string.IsNullOrEmpty(rootDir) || !Directory.Exists(rootDir))
                return I18n.T("update.no_install_dir");

            string exeLocation = Assembly.GetExecutingAssembly().Location;
            string desktopEntry;
            if (!TryClassifyRunningEntry(rootDir, exeLocation,
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), out desktopEntry))
                return I18n.T("update.unsupported_entry");

            string blockReason = getBlockReason(false);
            if (blockReason != null)
                return blockReason;
            if (!await retireSidekickAsync())
                return I18n.T("capsule.stop_unconfirmed");
            blockReason = getBlockReason(true);
            if (blockReason != null)
                return blockReason;

            string stagingDir = null;
            ProcessStartInfo worker = null;
            string error = await UpdateHandoff.RunAsync(
                async delegate
                {
                    ValidateSnapshot(snapshot, TrustedRepo());
                    stagingDir = Path.Combine(Path.GetTempPath(), "gcu-update-" + snapshot.LatestVersion + "-" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(stagingDir);
                    string payloadDir = await Task.Run(delegate
                    {
                        EnsureTls12();
                        string repo = TrustedRepo();
                        ValidateSnapshot(snapshot, repo);
                        string shaText = DownloadString(snapshot.Sha256Url, DownloadTimeoutMs);
                        string expectedHash = ParseSha256(shaText, snapshot.ZipName);
                        ValidateArchiveName(snapshot.ZipName);
                        if (snapshot.ZipName.IndexOf('/') >= 0) throw new InvalidDataException("Unsafe asset filename");
                        string zipPath = Path.Combine(stagingDir, snapshot.ZipName);
                        DownloadFile(snapshot.ZipUrl, zipPath, DownloadTimeoutMs);

                        if (!VerifySha256(zipPath, expectedHash))
                            throw new InvalidOperationException(I18n.T("update.sha_mismatch"));

                        string extractRoot = Path.Combine(stagingDir, "extracted");
                        Directory.CreateDirectory(extractRoot);
                        ValidateArchive(zipPath);
                        ExtractBoundedArchive(zipPath, extractRoot);
                        string[] subDirs = Directory.GetDirectories(extractRoot);
                        string[] subFiles = Directory.GetFiles(extractRoot);
                        return (subDirs.Length == 1 && subFiles.Length == 0) ? subDirs[0] : extractRoot;
                    });

                    if (desktopEntry != null && !File.Exists(Path.Combine(payloadDir, AppPaths.CanonicalExeName)))
                        throw new InvalidDataException(I18n.T("update.unsupported_entry"));
                    string workerScript = BuildWorkerScript(
                        Process.GetCurrentProcess().Id, rootDir, payloadDir, stagingDir,
                        Path.Combine(stagingDir, "backup"), logFilePath, exeLocation, desktopEntry);
                    string workerPath = Path.Combine(stagingDir, "update-worker.ps1");
                    File.WriteAllText(workerPath, workerScript, new UTF8Encoding(true));
                    Directory.CreateDirectory(userDataDir);
                    worker = new ProcessStartInfo
                    {
                        FileName = "powershell.exe",
                        Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + workerPath + "\"",
                        WorkingDirectory = userDataDir,
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };
                },
                delegate { return getBlockReason(true); },
                stopServicesAsync,
                delegate
                {
                    var process = Process.Start(worker);
                    if (process == null) return false;
                    // Once started, the worker owns staging. Handle disposal must
                    // not report a false launch failure or remove its files.
                    try { process.Dispose(); } catch (Exception) { }
                    return true;
                },
                delegate { if (stagingDir != null && Directory.Exists(stagingDir)) Directory.Delete(stagingDir, true); });
            if (error != null)
                return error;

            if (exitForRestart != null)
                exitForRestart();
            return null;
        }

        private UpdateStatusSnapshot ParseReleaseResponse(string jsonBody, string etag, long nowEpoch, string preferredLocale)
        {
            var serializer = new JavaScriptSerializer();
            var root = serializer.Deserialize<Dictionary<string, object>>(jsonBody);
            if (root == null)
                throw new InvalidDataException("Empty release JSON.");

            string tag = root.ContainsKey("tag_name") && root["tag_name"] != null ? root["tag_name"].ToString().Trim() : "";
            string latestVersion = tag.TrimStart('v', 'V');
            if (!Regex.IsMatch(tag, @"^[vV]?\d+\.\d+\.\d+$")) throw new InvalidDataException("Invalid release version");
            string trustedRepo = TrustedRepo();
            string htmlUrl = "https://github.com/" + trustedRepo + "/releases/tag/" + tag;

            string activeLocale = I18n.NormalizeSupportedLocale(preferredLocale) ?? I18n.CurrentLocale;
            var zipAssets = new List<KeyValuePair<string, string>>();
            string shaUrl = null;
            var checksums = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);

            if (root.ContainsKey("assets") && root["assets"] is IEnumerable)
            {
                foreach (object item in (IEnumerable)root["assets"])
                {
                    var asset = item as Dictionary<string, object>;
                    if (asset == null) continue;
                    string name = asset.ContainsKey("name") && asset["name"] != null ? asset["name"].ToString() : "";
                    string dl = asset.ContainsKey("browser_download_url") && asset["browser_download_url"] != null
                        ? asset["browser_download_url"].ToString() : "";
                    if (!IsReleaseAssetUrl(dl, trustedRepo, tag, name)) continue;
                    string lower = name.ToLowerInvariant();
                    if (Regex.IsMatch(lower, @"-win64(?:-[a-z]{2}-[a-z]{2})?\.zip$") && !string.IsNullOrEmpty(dl))
                    {
                        zipAssets.Add(new KeyValuePair<string, string>(name, dl));
                    }
                    else if ((lower == "sha256sums.txt" || lower == "sha256sums" || lower.EndsWith(".sha256")) && !string.IsNullOrEmpty(dl))
                        checksums[lower] = dl;
                }
            }

            string zipUrl = null;
            string zipName = null;
            SelectBestZipAsset(zipAssets, activeLocale, out zipName, out zipUrl);
            if (!checksums.TryGetValue("sha256sums.txt", out shaUrl) && !checksums.TryGetValue("sha256sums", out shaUrl) && zipName != null)
                checksums.TryGetValue(zipName + ".sha256", out shaUrl);

            string localVer = GetLocalVersion();
            return new UpdateStatusSnapshot
            {
                CurrentVersion = localVer,
                LatestVersion = latestVersion,
                TagName = tag,
                UpdateAvailable = !string.IsNullOrEmpty(latestVersion) && IsNewerVersion(latestVersion, localVer),
                ReleaseUrl = htmlUrl,
                ZipUrl = zipUrl,
                ZipName = zipName,
                Sha256Url = shaUrl,
                ETag = etag,
                Locale = activeLocale,
                LastCheckedAt = nowEpoch,
                NotModified = false
            };
        }

        private static void SelectBestZipAsset(
            List<KeyValuePair<string, string>> zipAssets,
            string activeLocale,
            out string zipName,
            out string zipUrl)
        {
            zipName = null;
            zipUrl = null;
            if (zipAssets == null || zipAssets.Count == 0)
                return;

            var suffixes = new List<string>();
            if (!string.IsNullOrEmpty(activeLocale))
                suffixes.Add("-win64-" + activeLocale.ToLowerInvariant() + ".zip");
            suffixes.Add("-win64-en-us.zip");
            suffixes.Add("-win64-zh-cn.zip");
            suffixes.Add("-win64.zip");

            for (int s = 0; s < suffixes.Count; s++)
            {
                string suffix = suffixes[s];
                for (int i = 0; i < zipAssets.Count; i++)
                {
                    if (zipAssets[i].Key.ToLowerInvariant().EndsWith(suffix, StringComparison.Ordinal))
                    {
                        zipName = zipAssets[i].Key;
                        zipUrl = zipAssets[i].Value;
                        return;
                    }
                }
            }

            zipName = zipAssets[0].Key;
            zipUrl = zipAssets[0].Value;
        }

        // A desktop copy can run against an independently updated backend.
        // Update the actual Windows console version rather than trusting Python metadata.
        private string GetLocalVersion()
        {
            var version = typeof(UpdateManager).Assembly.GetName().Version;
            return version == null ? "0.0.0" : version.ToString(3);
        }

        internal static bool TryClassifyRunningEntry(string root, string exe, string desktop, out string entry)
        {
            entry = null;
            if (String.IsNullOrEmpty(root) || String.IsNullOrEmpty(exe)) return false;
            try
            {
                string parent = Path.GetDirectoryName(Path.GetFullPath(exe));
                string install = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar);
                if ((parent + Path.DirectorySeparatorChar).StartsWith(install + Path.DirectorySeparatorChar,
                    StringComparison.OrdinalIgnoreCase)) return true;
                if (String.IsNullOrWhiteSpace(desktop) || !String.Equals(parent,
                    Path.GetFullPath(desktop).TrimEnd(Path.DirectorySeparatorChar), StringComparison.OrdinalIgnoreCase))
                    return false;
                string leaf = Path.GetFileName(exe);
                if (!String.Equals(leaf, AppPaths.CanonicalExeName, StringComparison.OrdinalIgnoreCase) &&
                    !String.Equals(leaf, AppPaths.PreviousExeName, StringComparison.OrdinalIgnoreCase) &&
                    !String.Equals(leaf, AppPaths.LegacyExeName, StringComparison.OrdinalIgnoreCase))
                    return false;
                string full = Path.GetFullPath(exe);
                if (full.StartsWith(@"\\", StringComparison.Ordinal)) return false;
                for (string path = full; !String.IsNullOrEmpty(path); path = Path.GetDirectoryName(path))
                {
                    var attrs = File.GetAttributes(path);
                    if ((attrs & FileAttributes.ReparsePoint) != 0 ||
                        (path == full && (attrs & FileAttributes.Directory) != 0)) return false;
                }
                entry = full;
                return true;
            }
            catch (Exception) { return false; }
        }

        private static bool IsNewerVersion(string remote, string local)
        {
            int[] r = ParseVerParts(remote);
            int[] l = ParseVerParts(local);
            if (r == null || l == null) return false;
            int len = Math.Max(r.Length, l.Length);
            for (int i = 0; i < len; i++)
            {
                int rv = i < r.Length ? r[i] : 0;
                int lv = i < l.Length ? l[i] : 0;
                if (rv != lv) return rv > lv;
            }
            return false;
        }

        private static int[] ParseVerParts(string ver)
        {
            if (string.IsNullOrEmpty(ver)) return null;
            var m = Regex.Match(ver.Trim(), @"^v?(\d+(?:\.\d+)*)");
            if (!m.Success) return null;
            string[] parts = m.Groups[1].Value.Split('.');
            var nums = new int[parts.Length];
            for (int i = 0; i < parts.Length; i++)
                nums[i] = int.Parse(parts[i], System.Globalization.CultureInfo.InvariantCulture);
            return nums;
        }

        private static bool ConfigDisablesUpdateCheck(string path)
        {
            if (!File.Exists(path)) return false;
            try
            {
                string text = File.ReadAllText(path, Encoding.UTF8);
                return Regex.IsMatch(text, @"(?m)^\s*disable_update_check\s*=\s*true\b");
            }
            catch (Exception)
            {
                return false;
            }
        }

        private UpdateStatusSnapshot LoadCachedSnapshot()
        {
            string localVer = GetLocalVersion();
            var empty = new UpdateStatusSnapshot { CurrentVersion = localVer };
            if (!File.Exists(stateFilePath))
                return empty;
            try
            {
                var serializer = new JavaScriptSerializer();
                var dict = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(stateFilePath, Encoding.UTF8));
                if (dict == null) return empty;
                string latest = dict.ContainsKey("latest_version") && dict["latest_version"] != null ? dict["latest_version"].ToString() : null;
                var cached = new UpdateStatusSnapshot
                {
                    CurrentVersion = localVer,
                    LatestVersion = latest,
                    TagName = dict.ContainsKey("tag_name") && dict["tag_name"] != null ? dict["tag_name"].ToString() : null,
                    ReleaseSource = dict.ContainsKey("release_source") && dict["release_source"] != null ? dict["release_source"].ToString() : null,
                    UpdateAvailable = !string.IsNullOrEmpty(latest) && IsNewerVersion(latest, localVer),
                    ReleaseUrl = dict.ContainsKey("release_url") && dict["release_url"] != null ? dict["release_url"].ToString() : null,
                    ZipUrl = dict.ContainsKey("zip_url") && dict["zip_url"] != null ? dict["zip_url"].ToString() : null,
                    ZipName = dict.ContainsKey("zip_name") && dict["zip_name"] != null ? dict["zip_name"].ToString() : null,
                    Sha256Url = dict.ContainsKey("sha256_url") && dict["sha256_url"] != null ? dict["sha256_url"].ToString() : null,
                    ETag = dict.ContainsKey("etag") && dict["etag"] != null ? dict["etag"].ToString() : null,
                    Locale = dict.ContainsKey("locale") && dict["locale"] != null ? dict["locale"].ToString() : null,
                    LastCheckedAt = dict.ContainsKey("last_checked_at") && dict["last_checked_at"] != null ? Convert.ToInt64(dict["last_checked_at"]) : 0
                };
                ValidateSnapshot(cached, TrustedRepo());
                return cached;
            }
            catch (Exception)
            {
                return empty;
            }
        }

        private void SaveCachedSnapshot(UpdateStatusSnapshot snap)
        {
            try
            {
                Directory.CreateDirectory(userDataDir);
                var payload = new Dictionary<string, object>
                {
                    { "etag", snap.ETag ?? "" },
                    { "release_source", snap.ReleaseSource ?? "" },
                    { "locale", snap.Locale ?? "" },
                    { "last_checked_at", snap.LastCheckedAt },
                    { "latest_version", snap.LatestVersion },
                    { "tag_name", snap.TagName ?? (string.IsNullOrEmpty(snap.LatestVersion) ? "" : "v" + snap.LatestVersion) },
                    { "update_available", snap.UpdateAvailable },
                    { "release_url", snap.ReleaseUrl },
                    { "zip_url", snap.ZipUrl },
                    { "zip_name", snap.ZipName },
                    { "sha256_url", snap.Sha256Url }
                };
                string json = new JavaScriptSerializer().Serialize(payload);
                string tmp = Path.Combine(userDataDir, ".update-state-" + Guid.NewGuid().ToString("N") + ".tmp");
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                if (File.Exists(stateFilePath))
                    File.Replace(tmp, stateFilePath, null);
                else
                    File.Move(tmp, stateFilePath);
            }
            catch (Exception) { }
        }

        private static string TrustedRepo()
        {
            string repo = Environment.GetEnvironmentVariable("OCU_GITHUB_REPO")
                ?? Environment.GetEnvironmentVariable("GEMINI_MCP_GITHUB_REPO");
            if (String.IsNullOrWhiteSpace(repo)) return DefaultRepo;
            // A local, explicitly configured GitHub repository is the only alternative trust root.
            repo = repo.Trim();
            if (!Regex.IsMatch(repo, @"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$") ||
                repo.EndsWith("/.") || repo.EndsWith("/..")) throw new InvalidDataException("Invalid updater repository");
            return repo;
        }

        private static bool SecureUri(Uri uri)
        {
            return uri != null && uri.IsAbsoluteUri && uri.Scheme == Uri.UriSchemeHttps && uri.Port == 443 &&
                String.IsNullOrEmpty(uri.UserInfo) && String.IsNullOrEmpty(uri.Fragment);
        }

        private static bool IsReleaseAssetUrl(string url, string repo, string tag, string name)
        {
            Uri uri;
            if (!Uri.TryCreate(url, UriKind.Absolute, out uri) || !SecureUri(uri) ||
                !String.Equals(uri.Host, "github.com", StringComparison.OrdinalIgnoreCase) ||
                !String.IsNullOrEmpty(uri.Query) || !Regex.IsMatch(name ?? "", @"^[A-Za-z0-9_.-]{1,180}$")) return false;
            string prefix = "/" + repo + "/releases/download/";
            return uri.AbsolutePath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) &&
                String.Equals(uri.AbsolutePath.Substring(prefix.Length), tag + "/" + name, StringComparison.Ordinal);
        }

        private static bool IsReleaseCdn(Uri uri)
        {
            return SecureUri(uri) &&
                (uri.Host == "release-assets.githubusercontent.com" || uri.Host == "objects.githubusercontent.com") &&
                Regex.IsMatch(uri.AbsolutePath, @"^/github-production-release-asset(?:-[A-Za-z0-9]+)?/[A-Za-z0-9/_.-]+$");
        }

        private static void ValidateSnapshot(UpdateStatusSnapshot snapshot, string repo)
        {
            string version = snapshot.LatestVersion;
            if (String.IsNullOrEmpty(version) || !Regex.IsMatch(version, @"^\d+\.\d+\.\d+$") ||
                String.IsNullOrEmpty(snapshot.ZipName) ||
                !Regex.IsMatch(snapshot.ZipName, @"(?i)-win64(?:-[a-z]{2}-[a-z]{2})?\.zip$"))
                throw new InvalidDataException("Invalid update metadata");
            bool valid = false;
            foreach (string tag in new[] { "v" + version, "V" + version, version })
            {
                if (!IsReleaseAssetUrl(snapshot.ZipUrl, repo, tag, snapshot.ZipName)) continue;
                Uri checksumUri;
                if (!Uri.TryCreate(snapshot.Sha256Url, UriKind.Absolute, out checksumUri)) continue;
                string checksum = Path.GetFileName(checksumUri.AbsolutePath);
                if (Array.Exists(new[] { "SHA256SUMS.txt", "SHA256SUMS", snapshot.ZipName + ".sha256" },
                    name => String.Equals(checksum, name, StringComparison.OrdinalIgnoreCase)) &&
                    IsReleaseAssetUrl(snapshot.Sha256Url, repo, tag, checksum))
                {
                    snapshot.ReleaseUrl = "https://github.com/" + repo + "/releases/tag/" + tag;
                    valid = true;
                }
            }
            if (!valid) throw new InvalidDataException("Update assets are outside the trusted release");
        }

        private static void CopyBounded(Stream source, Stream dest, long limit, long expected, Stopwatch clock, int timeoutMs)
        {
            if (expected > limit) throw new InvalidDataException("Update resource exceeds size limit");
            var buffer = new byte[65536];
            long copied = 0;
            for (;;)
            {
                if (clock != null && clock.ElapsedMilliseconds >= timeoutMs) throw new TimeoutException("Update deadline exceeded");
                int n = source.Read(buffer, 0, buffer.Length);
                if (clock != null && clock.ElapsedMilliseconds >= timeoutMs) throw new TimeoutException("Update deadline exceeded");
                if (n == 0) break;
                copied += n;
                if (copied > limit || (expected >= 0 && copied > expected))
                    throw new InvalidDataException("Update resource exceeds size limit");
                dest.Write(buffer, 0, n);
            }
            if (expected >= 0 && copied != expected) throw new InvalidDataException("Truncated update resource");
        }

        private static string ReadBoundedText(HttpWebResponse response, long limit, int timeoutMs)
        {
            using (var input = response.GetResponseStream())
            using (var output = new MemoryStream())
            {
                CopyBounded(input, output, limit, response.ContentLength, Stopwatch.StartNew(), timeoutMs);
                return new UTF8Encoding(false, true).GetString(output.ToArray()).TrimStart('\uFEFF');
            }
        }

        private static void DownloadBounded(string url, Stream output, long limit, int timeoutMs)
        {
            Uri uri = new Uri(url);
            var elapsed = Stopwatch.StartNew();
            // StageAndLaunch validates the first URL against the exact repository, tag and asset.
            for (int i = 0; i <= 3; i++)
            {
                if (!SecureUri(uri) || (i == 0 ? uri.Host != "github.com" : !IsReleaseCdn(uri)))
                    throw new InvalidDataException("Untrusted update download");
                int remaining = timeoutMs - (int)elapsed.ElapsedMilliseconds;
                if (remaining <= 0) throw new TimeoutException("Update deadline exceeded");
                var request = (HttpWebRequest)WebRequest.Create(uri);
                request.Method = "GET";
                request.AllowAutoRedirect = false;
                request.UserAgent = UserAgent;
                request.Timeout = remaining;
                request.ReadWriteTimeout = remaining;
                request.Proxy = ResolveWebProxy(uri);
                using (var deadline = new Timer(_ => { try { request.Abort(); } catch { } }, null, remaining, Timeout.Infinite))
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    int status = (int)response.StatusCode;
                    if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308)
                    {
                        Uri next;
                        if (i == 3 || !Uri.TryCreate(uri, response.Headers["Location"], out next) || !IsReleaseCdn(next))
                            throw new InvalidDataException("Untrusted update redirect");
                        uri = next;
                        continue;
                    }
                    if (status != 200) throw new InvalidDataException("Update download failed");
                    using (var source = response.GetResponseStream())
                        CopyBounded(source, output, limit, response.ContentLength, elapsed, timeoutMs);
                    return;
                }
            }
            throw new InvalidDataException("Update redirect limit exceeded");
        }

        private static string DownloadString(string url, int timeoutMs)
        {
            using (var output = new MemoryStream())
            {
                DownloadBounded(url, output, ChecksumLimit, timeoutMs);
                return new UTF8Encoding(false, true).GetString(output.ToArray()).TrimStart('\uFEFF');
            }
        }

        private static void DownloadFile(string url, string destPath, int timeoutMs)
        {
            using (var output = new FileStream(destPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                DownloadBounded(url, output, ZipLimit, timeoutMs);
        }

        private static string[] ValidateArchiveName(string name)
        {
            if (String.IsNullOrEmpty(name) || name.Length > 220 || name.StartsWith("/") || name.Contains("\\")) throw new InvalidDataException("Unsafe archive name");
            var parts = name.TrimEnd('/').Split('/');
            foreach (var part in parts)
                if (String.IsNullOrEmpty(part) || part == "." || part == ".." || part.EndsWith(".") || part.EndsWith(" ") ||
                    Regex.IsMatch(part, "[<>:\"|?*\\x00-\\x1f]") || Regex.IsMatch(part, @"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", RegexOptions.IgnoreCase))
                    throw new InvalidDataException("Unsafe archive name");
            return parts;
        }

        private static void ValidateArchive(string path)
        {
            var entries = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var known = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            using (var archive = ZipFile.OpenRead(path))
            {
            if (archive.Entries.Count == 0 || archive.Entries.Count > EntryLimit) throw new InvalidDataException("Update archive entry limit exceeded");
            long total = 0;
            foreach (var entry in archive.Entries)
            {
                if (entry.Length < 0 || entry.Length > ZipLimit || entry.Length > ExpandedLimit - total ||
                    (entry.Length > 10L * 1024 * 1024 && (entry.CompressedLength <= 0 || entry.Length / (double)entry.CompressedLength > 500)))
                    throw new InvalidDataException("Update archive size limit exceeded");
                total += entry.Length;
                var parts = ValidateArchiveName(entry.FullName);
                var key = String.Join("/", parts);
                if (!entries.Add(key)) throw new InvalidDataException("Duplicate archive entry");
                bool directory = entry.FullName.EndsWith("/");
                if (directory && entry.Length != 0) throw new InvalidDataException("Invalid directory entry");
                int mode = (entry.ExternalAttributes >> 16) & 0xf000;
                if ((mode != 0 && mode != 0x8000 && mode != 0x4000) || (entry.ExternalAttributes & 0x400) != 0 ||
                    (mode == 0x4000 && !directory) || (mode == 0x8000 && directory)) throw new InvalidDataException("Unsafe archive entry type");
                for (int i = 1; i <= parts.Length; i++)
                {
                    var prefix = String.Join("/", parts, 0, i);
                    var value = prefix + ((i < parts.Length || directory) ? "/" : "");
                    string previous;
                    if (known.TryGetValue(prefix, out previous) && !String.Equals(previous,value,StringComparison.Ordinal)) throw new InvalidDataException("Conflicting archive entries");
                    known[prefix] = value;
                }
            }
            }
        }

        private static void ExtractBoundedArchive(string path, string root)
        {
            string prefix = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            using (var archive = ZipFile.OpenRead(path))
            foreach (var entry in archive.Entries)
            {
                string target = Path.GetFullPath(Path.Combine(root, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Unsafe archive path");
                if (entry.FullName.EndsWith("/")) { Directory.CreateDirectory(target); continue; }
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (var input = entry.Open())
                using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    CopyBounded(input, output, Math.Min(ZipLimit, entry.Length), entry.Length, null, 0);
            }
        }

        private static string ParseSha256(string text, string targetFileName)
        {
            string bareFallback = null;
            string match = null;
            int bareCount = 0;
            bool sawNamedEntry = false;
            string[] lines = text.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (string rawLine in lines)
            {
                string[] parts = rawLine.Trim().Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length == 0) continue;
                string digest = parts[0].ToLowerInvariant();
                if (!Regex.IsMatch(digest, "^[0-9a-f]{64}$")) continue;
                if (parts.Length == 1 || string.IsNullOrEmpty(targetFileName))
                {
                    if (string.IsNullOrEmpty(targetFileName))
                        return digest;
                    bareCount++;
                    if (bareFallback == null) bareFallback = digest;
                    continue;
                }
                sawNamedEntry = true;
                string listed = parts[parts.Length - 1].TrimStart('*');
                int slash = Math.Max(listed.LastIndexOf('/'), listed.LastIndexOf('\\'));
                if (slash >= 0) listed = listed.Substring(slash + 1);
                if (string.Equals(listed, targetFileName, StringComparison.OrdinalIgnoreCase))
                {
                    if (match != null && match != digest) throw new InvalidDataException(I18n.T("update.sha_missing"));
                    match = digest;
                }
            }
            if (match != null) return match;
            if (!sawNamedEntry && bareCount == 1 && bareFallback != null)
                return bareFallback;
            throw new InvalidDataException(I18n.T("update.sha_missing"));
        }

        private static bool VerifySha256(string filePath, string expectedHex)
        {
            using (var sha = SHA256.Create())
            using (var stream = File.OpenRead(filePath))
            {
                byte[] hash = sha.ComputeHash(stream);
                var sb = new StringBuilder(64);
                foreach (byte b in hash)
                    sb.Append(b.ToString("x2"));
                return string.Equals(sb.ToString(), expectedHex.Trim(), StringComparison.OrdinalIgnoreCase);
            }
        }

        private static string BuildWorkerScript(
            int targetPid, string installDir, string payloadDir,
            string stagingDir, string backupDir, string logPath, string restartExe, string desktopEntry)
        {
            var sb = new StringBuilder();
            sb.AppendLine("param([switch]$RecoverOnly)");
            sb.AppendLine("$ErrorActionPreference = 'Stop'");
            sb.AppendLine("$TargetPid = " + targetPid);
            sb.AppendLine("$InstallDir = '" + installDir.Replace("'", "''") + "'");
            sb.AppendLine("$PayloadDir = '" + payloadDir.Replace("'", "''") + "'");
            sb.AppendLine("$StagingDir = '" + stagingDir.Replace("'", "''") + "'");
            sb.AppendLine("$BackupDir = '" + backupDir.Replace("'", "''") + "'");
            sb.AppendLine("$LogPath = '" + logPath.Replace("'", "''") + "'");
            sb.AppendLine("$RestartExe = '" + restartExe.Replace("'", "''") + "'");
            sb.AppendLine("$PreservedDirs = @('.git', '.state', '.venv', '.venv-external-attempt', 'dist', 'work')");
            sb.AppendLine("$PreservedFiles = @('policy.json', 'mcp-endpoint.json', 'oauth-clients.json', 'oauth-access-tokens.json', 'tunnel-extension.json', 'custom-domain.json', '.env')");
            sb.AppendLine("$PreservedSuffixes = @('.dpapi', '.log', '.key', '.pem', '.sqlite', '.sqlite3', '.db')");
            sb.AppendLine("$DesktopEntry = '" + (desktopEntry ?? "").Replace("'", "''") + "'");
            sb.AppendLine("$RestartArgs = @()");
            sb.AppendLine("$TimeoutSec = 30");
            using (var stream = typeof(UpdateManager).Assembly.GetManifestResourceStream("OpenComputerUseDesktop.update-worker.ps1"))
            {
                if (stream == null) throw new InvalidOperationException("Missing update worker resource");
                using (var reader = new StreamReader(stream, Encoding.UTF8)) sb.Append(reader.ReadToEnd());
            }
            return sb.ToString();
        }

        private static void EnsureTls12()
        {
            try { ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072; }
            catch (Exception) { }
        }

        private static UpdateStatusSnapshot Clone(UpdateStatusSnapshot s)
        {
            return new UpdateStatusSnapshot
            {
                CurrentVersion = s.CurrentVersion,
                LatestVersion = s.LatestVersion,
                TagName = s.TagName,
                ReleaseSource = s.ReleaseSource,
                UpdateAvailable = s.UpdateAvailable,
                ReleaseUrl = s.ReleaseUrl,
                ZipUrl = s.ZipUrl,
                ZipName = s.ZipName,
                Sha256Url = s.Sha256Url,
                ETag = s.ETag,
                Locale = s.Locale,
                LastCheckedAt = s.LastCheckedAt,
                NotModified = s.NotModified
            };
        }
    }
}
