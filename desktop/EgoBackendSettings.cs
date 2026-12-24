using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography.X509Certificates;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;

namespace OpenComputerUseDesktop
{
    // A local UI preference, never an agent tool or a source of a command path.
    internal static class EgoBackendPreference
    {
        internal static string ResolvePath(string root, bool full)
        {
            if (full)
                return Path.Combine(AppPaths.GetFullAccessDataDir(), "ego-backend.json");
            var specified = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            if (String.IsNullOrWhiteSpace(specified) && String.IsNullOrWhiteSpace(root))
                return null;
            return Path.Combine(String.IsNullOrWhiteSpace(specified) ? Path.Combine(root, ".state") :
                specified.Trim(), "ego-backend.json");
        }

        internal static bool HasMutationTarget(string path)
        { return !String.IsNullOrWhiteSpace(path); }

        internal static string TryResolveMutationTarget(string root, bool full)
        {
            try { return ResolvePath(root, full); }
            catch (Exception error) { if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw; return null; }
        }

        internal static bool Enabled(string path, bool strict = false)
        {
            string generation;
            return Enabled(path, strict, out generation);
        }
        internal static bool Enabled(string path, bool strict, out string preferenceGeneration)
        {
            preferenceGeneration = null;
            try
            {
                if (String.IsNullOrEmpty(path) || (!strict && !File.Exists(path))) return false;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object schema, enabled = null, risk = null, generation = null;
                Guid parsed;
                bool valid = data != null && data.TryGetValue("schema", out schema) && schema is int && (int)schema == 1 &&
                    data.TryGetValue("enabled", out enabled) && enabled is bool &&
                    data.TryGetValue("risk_acknowledged", out risk) && risk is bool &&
                    data.TryGetValue("generation", out generation) && generation is string &&
                    Guid.TryParse((string)generation, out parsed) && parsed != Guid.Empty;
                if (strict && (!valid || (Equals(enabled, true) && !Equals(risk, true)))) throw new InvalidDataException();
                if (valid) preferenceGeneration = Guid.Parse((string)generation).ToString("D");
                return valid && Equals(enabled, true) && Equals(risk, true);
            }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
            catch (Exception ex) { if (strict || !ApprovalScopeSettingsStore.IsSettingsError(ex)) throw; return false; }
        }

        // Detection is advisory only: the backend independently verifies the executable signature.
        internal static bool IsInstalled() { return DetectRuntime(false) == "available"; }

        internal static string DetectRuntime(bool checkEmbeddedSigner = true)
        {
            try
            {
                var programFiles = Environment.GetEnvironmentVariable("ProgramW6432");
                if (String.IsNullOrWhiteSpace(programFiles))
                    programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
                var app = Path.Combine(programFiles, "Citro Labs", "ego lite", "Application");
                if (!Directory.Exists(app)) return "missing";
                Version highest = null;
                string highestExe = null;
                foreach (var dir in Directory.GetDirectories(app))
                {
                    Version version;
                    var name = Path.GetFileName(dir);
                    if (name.Split('.').Length != 4 || !Version.TryParse(name, out version)) continue;
                    if (!File.Exists(Path.Combine(dir, "ego-browser.exe"))) continue;
                    if (highest == null || version.CompareTo(highest) > 0) { highest = version; highestExe = Path.Combine(dir, "ego-browser.exe"); }
                }
                if (highest == null) return "missing";
                if (!new Version(0, 6, 5, 39).Equals(highest)) return "version_unverified";
                if (checkEmbeddedSigner)
                {
                    for (string path = highestExe; !String.IsNullOrEmpty(path); path = Path.GetDirectoryName(path))
                        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return "signature_unverified";
                    try
                    {
                        using (var cert = new X509Certificate2(X509Certificate.CreateFromSignedFile(highestExe)))
                            if (!System.Text.RegularExpressions.Regex.IsMatch(cert.Subject, @"^CN=CITRO LABS PTE\. LIMITED(?:,|$)")) return "signature_unverified";
                    }
                    catch (CryptographicException) { return "signature_unverified"; }
                }
                // Embedded signer is only advisory; execution repeats full Authenticode validation.
                return "available";
            }
            catch (Exception ex) { if (!ApprovalScopeSettingsStore.IsSettingsError(ex)) throw; }
            return "signature_unverified";
        }

        private static FileStream AcquirePreferenceLock(string path)
        {
            var stream = new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite);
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

        // Called by accepted normal window close on the Dispatcher. Never
        // synchronously block its message pump or cancel an explicit disable.
        internal static async Task<bool> WaitForExitAsync(Func<int> pending, Func<bool> failed)
        {
            while (pending() != 0) await Task.Delay(50);
            return !failed();
        }

        internal sealed class PreferenceConflictException : InvalidOperationException { }

        internal static void Save(string path, bool enabled, bool acknowledged, string expectedGeneration)
        { SaveWithGuard(path, enabled, acknowledged, expectedGeneration, () => true); }

        internal static void SaveWithGuard(string path, bool enabled, bool acknowledged, string expectedGeneration, Func<bool> stillCurrent)
        {
            if (String.IsNullOrWhiteSpace(path) || (enabled && !acknowledged)) throw new InvalidOperationException();
            var dir = Path.GetDirectoryName(path);
            Directory.CreateDirectory(dir);
            // All 4.0 preference writers serialize here. An older desktop or
            // manual file writer does not participate in this transaction.
            using (AcquirePreferenceLock(path))
            {
                if (enabled)
                {
                    string liveGeneration;
                    Enabled(path, true, out liveGeneration);
                    if (!stillCurrent() || !String.Equals(expectedGeneration, liveGeneration, StringComparison.Ordinal))
                        throw new PreferenceConflictException();
                }
                var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    var json = new JavaScriptSerializer().Serialize(new { schema = 1, enabled = enabled,
                        risk_acknowledged = enabled && acknowledged, generation = Guid.NewGuid().ToString("D") });
                    File.WriteAllText(tmp, json + "\n", new UTF8Encoding(false));
                    // Linearize the confirmed enable immediately before the atomic replacement, under the writer lock.
                    if (enabled && !stillCurrent()) throw new PreferenceConflictException();
                    if (File.Exists(path)) File.Replace(tmp, path, null);
                    else File.Move(tmp, path);
                }
                finally { if (File.Exists(tmp)) File.Delete(tmp); }
            }
        }
    }

    internal sealed partial class DesktopView
    {
        private bool egoControlsUpdating;
        private bool egoControlsReady;
        private string egoLastKey;
        private long egoLastRefresh;
        private string egoPreferenceGeneration;
        private long egoLastApplied;
        private bool egoStatusKnown;
        private long egoMutationEpoch;
        private int egoMutationPending;
        private bool egoDisableFailed;
        private string egoFailedDisablePath;
        private bool egoExitWaiting;
        private LatestReadRefresh<EgoDisplaySnapshot> egoStatusRefresh;
        private sealed class EgoDisplaySnapshot
        {
            internal string Path, Detection, Generation;
            internal bool Active;
        }
        private string egoFeedbackKey;

        private void InitializeEgoBackend()
        {
            Find<ComboBox>("EgoBackend").SelectionChanged += delegate { OnEgoBackendChanged(); };
            Find<Button>("EgoRefresh").Click += delegate { RefreshEgoBackend(true); };
            Find<Button>("EgoInstall").Click += delegate
            {
                // Link only: installation and any migration are the user's choice.
                try { Process.Start(new ProcessStartInfo("https://www.egolite.ai/download") { UseShellExecute = true }); }
                catch (Exception error)
                {
                    if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                    egoFeedbackKey = "ego.failed";
                    Find<TextBlock>("EgoFeedback").Text = I18n.T(egoFeedbackKey);
                }
            };
            egoControlsReady = true;
            TranslateEgoBackend();
            RefreshEgoBackend(true);
        }

        private void TranslateEgoBackend()
        {
            if (!egoControlsReady) return;
            Find<TextBlock>("EgoTitle").Text = I18n.T("ego.title");
            Find<TextBlock>("EgoHelp").Text = I18n.T("ego.help") + " " + I18n.T("ego.mode_scope");
            Find<ComboBoxItem>("EgoBuiltinOption").Content = I18n.T("ego.builtin");
            Find<ComboBoxItem>("EgoExternalOption").Content = I18n.T("ego.external");
            Find<Button>("EgoInstall").Content = I18n.T("ego.install");
            Find<Button>("EgoRefresh").Content = I18n.T("ego.refresh");
            RefreshEgoBackend(true);
            Find<TextBlock>("EgoFeedback").Text = String.IsNullOrEmpty(egoFeedbackKey) ? "" : I18n.T(egoFeedbackKey);
        }

        private void RefreshEgoBackend(bool force)
        {
            if (!egoControlsReady || closing || egoMutationPending != 0) return;
            var root = runtime.Root;
            var full = FullAccess;
            var key = (full ? "full:" : "safe:") + (root ?? "");
            if (egoStatusRefresh == null)
                egoStatusRefresh = new LatestReadRefresh<EgoDisplaySnapshot>(work =>
                    window.Dispatcher.BeginInvoke(System.Windows.Threading.DispatcherPriority.Background, work), TimeSpan.FromSeconds(5));
            var sameKey = String.Equals(egoLastKey, key, StringComparison.Ordinal);
            if (!sameKey)
            {
                egoFeedbackKey = null;
                Find<TextBlock>("EgoFeedback").Text = "";
            }
            if (force || !sameKey)
            {
                egoStatusRefresh.Invalidate();
                RenderUnknownEgo();
            }
            if (!egoStatusKnown || Stopwatch.GetTimestamp() - egoLastApplied > 5 * Stopwatch.Frequency)
                RenderUnknownEgo();
            if (!force && sameKey && Stopwatch.GetTimestamp() - egoLastRefresh < 2 * Stopwatch.Frequency) return;
            egoLastKey = key;
            egoLastRefresh = Stopwatch.GetTimestamp();
            egoStatusRefresh.Refresh(() =>
            {
                var path = EgoBackendPreference.ResolvePath(root, full);
                string generation;
                bool active = EgoBackendPreference.Enabled(path, true, out generation);
                return new EgoDisplaySnapshot { Path = path, Detection = EgoBackendPreference.DetectRuntime(),
                    Active = active, Generation = generation };
            }, snapshot =>
            {
                if (closing || FullAccess != full || !String.Equals(runtime.Root, root, StringComparison.Ordinal)) return;
                RenderEgoSnapshot(snapshot, egoStatusRefresh.LastObservation);
            }, () =>
            {
                if (!closing && FullAccess == full && String.Equals(runtime.Root, root, StringComparison.Ordinal)) RenderUnknownEgo();
            });
        }

        private void RenderUnknownEgo()
        {
            egoStatusKnown = false;
            egoControlsUpdating = true;
            try
            {
                Find<ComboBoxItem>("EgoExternalOption").IsEnabled = false;
                // Full has a designated app-data target; resolve it only when
                // clicked or in the existing background refresh (migration may
                // be costly). Safe requires an actual root or explicit state dir.
                Find<ComboBox>("EgoBackend").IsEnabled = FullAccess || EgoBackendPreference.HasMutationTarget(
                    EgoBackendPreference.TryResolveMutationTarget(runtime.Root, false));
                Find<ComboBox>("EgoBackend").SelectedIndex = -1;
                Find<TextBlock>("EgoStatus").Text = I18n.T("ego.status_unknown");
            }
            finally { egoControlsUpdating = false; }
        }

        private void RenderEgoSnapshot(EgoDisplaySnapshot snapshot, long observed)
        {
            if (snapshot == null || Stopwatch.GetTimestamp() - observed > 5 * Stopwatch.Frequency)
            { RenderUnknownEgo(); return; }
            egoStatusKnown = false;
            var installed = snapshot.Detection == "available";
            if (egoDisableFailed && EgoBackendPreference.HasMutationTarget(snapshot.Path) && !snapshot.Active && String.Equals(egoFailedDisablePath, snapshot.Path, StringComparison.OrdinalIgnoreCase))
            { egoDisableFailed = false; egoFailedDisablePath = null; UpdateModeControls(); RefreshUpdateButton(); }
            egoControlsUpdating = true;
            try
            {
                Find<ComboBoxItem>("EgoExternalOption").IsEnabled = EgoBackendPreference.HasMutationTarget(snapshot.Path) && installed && !egoDisableFailed && !updateInProgress && !egoExitWaiting && !explicitExitRequested;
                Find<ComboBox>("EgoBackend").IsEnabled = EgoBackendPreference.HasMutationTarget(snapshot.Path);
                Find<ComboBox>("EgoBackend").SelectedIndex = !EgoBackendPreference.HasMutationTarget(snapshot.Path) ? -1 : snapshot.Active ? 1 : 0;
                Find<TextBlock>("EgoStatus").Text = I18n.T(snapshot.Active ?
                    (installed ? "ego.active" : "ego.unavailable_active") :
                    (installed ? "ego.available" : "ego." + snapshot.Detection));
                if (snapshot.Active && snapshot.Detection != "missing" && !installed)
                    Find<TextBlock>("EgoStatus").Text += " " + I18n.T("ego." + snapshot.Detection);
                egoPreferenceGeneration = snapshot.Generation; egoLastApplied = observed; egoStatusKnown = true;
            }
            finally { egoControlsUpdating = false; }
        }

        private void OnEgoBackendChanged()
        {
            if (closing || egoControlsUpdating || !egoControlsReady || Find<ComboBox>("EgoBackend").SelectedIndex < 0) return;
            var root = runtime.Root; var full = FullAccess;
            var path = EgoBackendPreference.TryResolveMutationTarget(root, full);
            if (!EgoBackendPreference.HasMutationTarget(path)) { RenderUnknownEgo(); return; }
            var generation = egoStatusRefresh.Generation;
            var modalIntent = Interlocked.Read(ref egoMutationEpoch);
            var preferenceGeneration = egoPreferenceGeneration;
            var enable = Find<ComboBox>("EgoBackend").SelectedIndex == 1;
            if (enable && (egoDisableFailed || updateInProgress || egoExitWaiting || explicitExitRequested || closeApproved || !egoStatusKnown || Stopwatch.GetTimestamp() - egoLastApplied > 5 * Stopwatch.Frequency))
            {
                egoFeedbackKey = "settings.reconfirm";
                Find<TextBlock>("EgoFeedback").Text = I18n.T(egoFeedbackKey);
                RefreshEgoBackend(true);
                return;
            }
            var confirmed = enable &&
                MessageBox.Show(window, I18n.T("ego.warning"), I18n.T("ego.external"),
                    MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
            if (enable && !confirmed) { RefreshEgoBackend(true); return; }
            var feedback = Find<TextBlock>("EgoFeedback");
            try
            {
                if (closing || FullAccess != full || !String.Equals(runtime.Root, root, StringComparison.Ordinal) ||
                    !String.Equals(EgoBackendPreference.ResolvePath(root, full), path, StringComparison.Ordinal))
                    return;
                if (enable && (egoDisableFailed || updateInProgress || egoExitWaiting || explicitExitRequested || closeApproved ||
                    Interlocked.Read(ref egoMutationEpoch) != modalIntent || egoStatusRefresh.Generation != generation || !egoStatusKnown || Stopwatch.GetTimestamp() - egoLastApplied > 5 * Stopwatch.Frequency ||
                    !String.Equals(preferenceGeneration, egoPreferenceGeneration, StringComparison.Ordinal)))
                {
                    egoFeedbackKey = "settings.reconfirm";
                    feedback.Text = I18n.T(egoFeedbackKey);
                    RenderUnknownEgo(); RefreshEgoBackend(true);
                    return;
                }
                if (egoStatusRefresh != null) egoStatusRefresh.Invalidate();
                var confirmedObservation = egoLastApplied;
                var intent = Interlocked.Increment(ref egoMutationEpoch);
                egoMutationPending++;
                RenderUnknownEgo(); UpdateModeControls(); RefreshUpdateButton();
                Task.Run(() =>
                {
                    string result;
                    try
                    {
                        if (enable && (Interlocked.Read(ref egoMutationEpoch) != intent || EgoBackendPreference.DetectRuntime() != "available"))
                            throw new EgoBackendPreference.PreferenceConflictException();
                        EgoBackendPreference.SaveWithGuard(path, enable, confirmed, preferenceGeneration,
                            () => Interlocked.Read(ref egoMutationEpoch) == intent &&
                                Stopwatch.GetTimestamp() - confirmedObservation <= 5 * Stopwatch.Frequency);
                        result = EgoBackendPreference.Enabled(path, true) == enable ? (enable ? "ego.enabled_feedback" : "ego.disabled_feedback") : "ego.failed";
                    }
                    catch (EgoBackendPreference.PreferenceConflictException) { result = "settings.reconfirm"; }
                    catch (Exception) { result = "ego.failed"; }
                    try { window.Dispatcher.BeginInvoke(new Action(() =>
                    {
                        egoMutationPending--;
                        if (!enable && EgoBackendPreference.HasMutationTarget(path))
                        {
                            if (result != "ego.disabled_feedback") { egoDisableFailed = true; egoFailedDisablePath = path; }
                            else if (String.Equals(egoFailedDisablePath, path, StringComparison.OrdinalIgnoreCase))
                            { egoDisableFailed = false; egoFailedDisablePath = null; }
                        }
                        if (!closing) { UpdateModeControls(); RefreshUpdateButton(); }
                        if (closing || FullAccess != full || !String.Equals(runtime.Root, root, StringComparison.Ordinal)) return;
                        if (Interlocked.Read(ref egoMutationEpoch) == intent)
                        {
                            egoFeedbackKey = result;
                            Find<TextBlock>("EgoFeedback").Text = I18n.T(result);
                        }
                        if (egoMutationPending == 0) RefreshEgoBackend(true);
                    })); }
                    catch (InvalidOperationException) { }
                });
            }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                egoFeedbackKey = "ego.failed";
                feedback.Text = I18n.T(egoFeedbackKey);
                RefreshEgoBackend(true);
            }
        }
    }
}
