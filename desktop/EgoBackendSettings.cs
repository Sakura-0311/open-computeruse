using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography.X509Certificates;
using System.Security.Cryptography;
using System.Text;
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

        internal static bool Enabled(string path)
        {
            try
            {
                if (String.IsNullOrEmpty(path) || !File.Exists(path)) return false;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object schema, enabled, risk, generation;
                Guid parsed;
                return data != null && data.TryGetValue("schema", out schema) && schema is int && (int)schema == 1 &&
                    data.TryGetValue("enabled", out enabled) && enabled is bool && (bool)enabled &&
                    data.TryGetValue("risk_acknowledged", out risk) && risk is bool && (bool)risk &&
                    data.TryGetValue("generation", out generation) && generation is string &&
                    Guid.TryParse((string)generation, out parsed) && parsed != Guid.Empty;
            }
            catch (Exception ex) { if (!ApprovalScopeSettingsStore.IsSettingsError(ex)) throw; return false; }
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

        internal static void Save(string path, bool enabled, bool acknowledged)
        {
            if (String.IsNullOrWhiteSpace(path) || (enabled && !acknowledged)) throw new InvalidOperationException();
            var dir = Path.GetDirectoryName(path);
            Directory.CreateDirectory(dir);
            var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                var json = new JavaScriptSerializer().Serialize(new { schema = 1, enabled = enabled,
                    risk_acknowledged = enabled && acknowledged, generation = Guid.NewGuid().ToString("D") });
                File.WriteAllText(tmp, json + "\n", new UTF8Encoding(false));
                if (File.Exists(path)) File.Replace(tmp, path, null);
                else File.Move(tmp, path);
            }
            finally { if (File.Exists(tmp)) File.Delete(tmp); }
        }
    }

    internal sealed partial class DesktopView
    {
        private bool egoControlsUpdating;
        private bool egoControlsReady;
        private string egoLastPath;
        private DateTime egoLastRefresh;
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
            if (!egoControlsReady) return;
            var path = EgoBackendPreference.ResolvePath(runtime.Root, FullAccess);
            var samePath = String.Equals(egoLastPath, path, StringComparison.Ordinal);
            if (!force && samePath && DateTime.UtcNow < egoLastRefresh.AddSeconds(5)) return;
            if (!samePath) egoFeedbackKey = null;
            if (!samePath) Find<TextBlock>("EgoFeedback").Text = "";
            egoLastPath = path;
            egoLastRefresh = DateTime.UtcNow;
            var detection = EgoBackendPreference.DetectRuntime();
            var installed = detection == "available";
            var active = EgoBackendPreference.Enabled(path);
            egoControlsUpdating = true;
            try
            {
                Find<ComboBoxItem>("EgoExternalOption").IsEnabled = installed;
                Find<ComboBox>("EgoBackend").IsEnabled = !String.IsNullOrWhiteSpace(path);
                Find<ComboBox>("EgoBackend").SelectedIndex = active ? 1 : 0;
                Find<TextBlock>("EgoStatus").Text = I18n.T(active ?
                    (installed ? "ego.active" : "ego.unavailable_active") :
                    (installed ? "ego.available" : "ego." + detection));
                if (active && detection != "missing" && !installed)
                    Find<TextBlock>("EgoStatus").Text += " " + I18n.T("ego." + detection);
            }
            finally { egoControlsUpdating = false; }
        }

        private void OnEgoBackendChanged()
        {
            if (egoControlsUpdating || !egoControlsReady) return;
            var path = EgoBackendPreference.ResolvePath(runtime.Root, FullAccess);
            var enable = Find<ComboBox>("EgoBackend").SelectedIndex == 1;
            var confirmed = enable && EgoBackendPreference.DetectRuntime() == "available" &&
                MessageBox.Show(window, I18n.T("ego.warning"), I18n.T("ego.external"),
                    MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
            if (enable && !confirmed) { RefreshEgoBackend(true); return; }
            var feedback = Find<TextBlock>("EgoFeedback");
            try
            {
                EgoBackendPreference.Save(path, enable, confirmed);
                egoFeedbackKey = EgoBackendPreference.Enabled(path) == enable ? (enable ? "ego.enabled_feedback" : "ego.disabled_feedback") : "ego.failed";
                feedback.Text = I18n.T(egoFeedbackKey);
            }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                egoFeedbackKey = "ego.failed";
                feedback.Text = I18n.T(egoFeedbackKey);
            }
            finally { RefreshEgoBackend(true); }
        }
    }
}
