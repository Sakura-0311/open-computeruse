using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private bool? tabMode;
        private int tabRead;
        private Dictionary<string, object> tabChecks;
        private bool updatingTabControls;
        private bool tabBusy;
        private bool tabRefreshPending;
        private string tabFeedbackKey;

        private void InitializeTabs()
        {
            Find<Button>("TabSave").Click += delegate { LoadTabs("save"); };
            Find<Button>("TabRegister").Click += delegate { LoadTabs("register"); };
            Find<Button>("TabRefresh").Click += delegate { LoadTabs("read"); };
            Find<Button>("TabDisable").Click += delegate { LoadTabs("disable"); };
            Find<ComboBox>("TabBrowser").SelectionChanged += delegate { LoadTabs("read"); };
            Find<CheckBox>("TabEnabled").Click += delegate { ChangeTabSwitches(false); };
            Find<CheckBox>("TabFullEnabled").Click += delegate { ChangeTabSwitches(true); };
            Find<ComboBox>("TabConfirmation").SelectionChanged += delegate { ChangeTabSwitches(false); };
        }

        private static bool TabFlag(Dictionary<string, object> result, string name)
        {
            object value;
            return result != null && result.TryGetValue(name, out value) && value is bool && (bool)value;
        }

        private void ChangeTabSwitches(bool fromFullSwitch)
        {
            if (updatingTabControls || tabChecks == null) return;
            var enabled = Find<CheckBox>("TabEnabled").IsChecked == true;
            var fullEnabled = enabled && Find<CheckBox>("TabFullEnabled").IsChecked == true;
            var confirmed = false;
            if (fullEnabled && !TabFlag(tabChecks, "full_access_enabled"))
            {
                confirmed = fromFullSwitch &&
                    MessageBox.Show(window, I18n.T("tabs.full_warning"), I18n.T("tabs.full"),
                        MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
                if (!confirmed) { UpdateTabStatus(); return; }
            }
            LoadTabs("set_switches", enabled, fullEnabled, confirmed,
                Find<ComboBox>("TabConfirmation").SelectedIndex == 1 ? "deny" : "local");
        }

        private void TranslateTabs()
        {
            Find<TextBlock>("TabTitle").Text = I18n.T("tabs.title");
            Find<TextBlock>("TabHelp").Text = I18n.T("tabs.help") + " " + I18n.T("tabs.optional_site") + " " + I18n.T("tabs.os_boundary");
            foreach (var key in new[] {"Save", "Register", "Refresh", "Disable"})
                Find<Button>("Tab" + key).Content = I18n.T("tabs." + key.ToLowerInvariant());
            Find<CheckBox>("TabEnabled").Content = I18n.T("tabs.master");
            Find<CheckBox>("TabFullEnabled").Content = I18n.T("tabs.full");
            Find<TextBlock>("TabConfirmationLabel").Text = I18n.T("tabs.confirmation_label");
            Find<ComboBoxItem>("TabLocalConfirmation").Content = I18n.T("tabs.confirmation_local");
            Find<ComboBoxItem>("TabDenyConfirmation").Content = I18n.T("tabs.confirmation_deny");
            if (!String.IsNullOrEmpty(tabFeedbackKey)) Find<TextBlock>("TabFeedback").Text = I18n.T(tabFeedbackKey);
            UpdateTabStatus();
        }

        private async void LoadTabs(string action, bool enabled = false, bool fullEnabled = false, bool confirmed = false, string method = "local")
        {
            if (closing) return;
            if (tabBusy) { if (action == "read") tabRefreshPending = true; return; }
            tabBusy = true;
            var reconcile = false;
            var full = FullAccess;
            if (tabMode != full) Find<TextBox>("TabSites").Clear();
            tabMode = full;
            var serial = ++tabRead;
            var root = runtime.Root;
            var sites = Find<TextBox>("TabSites");
            var value = sites.Text;
            var browser = Find<ComboBox>("TabBrowser").SelectedIndex == 0 ? "edge" : "chrome";
            var feedback = Find<TextBlock>("TabFeedback");
            var card = Find<Border>("TabCard");
            card.IsEnabled = false;
            feedback.Text = "";
            if (action != "verify") tabFeedbackKey = null;
            if (action == "read" || action == "verify") tabChecks = null;
            UpdateTabStatus();
            try
            {
                if (String.IsNullOrEmpty(root)) throw new InvalidDataException();
                // The initial read can start in the window constructor, before Application.Run.
                // Resume on the UI dispatcher so the worker continuation can update WPF controls.
                if (!(System.Threading.SynchronizationContext.Current is System.Windows.Threading.DispatcherSynchronizationContext))
                    await System.Windows.Threading.Dispatcher.Yield();
                if (serial != tabRead || closing) return;
                var result = await Task.Run(() => new ApprovalScopeSettingsStore(root).Tabs(full, action == "verify" ? "read" : action, value, browser, enabled, fullEnabled, confirmed, method));
                if (serial != tabRead || closing) return;
                object errorCode;
                if (result.TryGetValue("error", out errorCode))
                {
                    tabFeedbackKey = String.Equals(errorCode as string, "invalid", StringComparison.Ordinal) && action == "save" ?
                        "tabs.invalid" : String.Equals(errorCode as string, "confirm_full", StringComparison.Ordinal) ?
                        "tabs.confirm_required" : "tabs.failed";
                    tabChecks = null;
                    reconcile = action != "read" && action != "verify";
                    return;
                }
                // Auto-prepare only on user/environment read if prerequisites are missing; this
                // never enables the profile, grants origins or approves full access.
                if (action == "read" && (!TabFlag(result, "host") || !TabFlag(result, "extension_present")))
                {
                    try
                    {
                        var prepared = await Task.Run(() => new ApprovalScopeSettingsStore(root).Tabs(full, "auto", value, browser));
                        if (serial != tabRead || closing) return;
                        if (!prepared.ContainsKey("error")) result = prepared;
                        else tabFeedbackKey = "tabs.registration_failed";
                    }
                    catch (Exception exception)
                    {
                        if (!ApprovalScopeSettingsStore.IsSettingsError(exception)) throw;
                        tabFeedbackKey = "tabs.registration_failed";
                    }
                }
                tabChecks = result;
                if (action != "register") sites.Text = (string)result["sites"];
                if (action == "save") tabFeedbackKey = "tabs.restart";
                else if (action == "disable")
                    tabFeedbackKey = "tabs.profile_restored";
                else if (action == "set_switches")
                {
                    object actualMethod;
                    var matched = result.TryGetValue("confirmation_method", out actualMethod) &&
                        String.Equals(actualMethod as string, method, StringComparison.Ordinal) &&
                        TabFlag(result, "enabled") == enabled && TabFlag(result, "full_access_enabled") == fullEnabled;
                    tabFeedbackKey = !matched ? "tabs.failed" :
                        !enabled ? "tabs.revoked_now" : (full && !fullEnabled) || method == "deny" ? "tabs.restriction_now" : "tabs.restart";
                }
                UpdateTabStatus();
            }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                if (serial == tabRead)
                {
                    tabChecks = null; tabFeedbackKey = "tabs.failed";
                    reconcile = action != "read" && action != "verify";
                }
            }
            finally
            {
                tabBusy = false;
                if (serial == tabRead)
                {
                    card.IsEnabled = true; UpdateTabStatus(); feedback.Text = String.IsNullOrEmpty(tabFeedbackKey) ? "" : I18n.T(tabFeedbackKey);
                    if (reconcile && !closing)
                    {
                        // Verify what is persisted even if the write response was lost.
                        LoadTabs("verify");
                    }
                    else if (tabRefreshPending && !closing)
                    {
                        tabRefreshPending = false;
                        LoadTabs("read");
                    }
                }
            }
        }

        private void UpdateTabStatus()
        {
            var view = Find<TextBlock>("TabStatus");
            var state = tabChecks;
            Find<TextBlock>("TabHostStatus").Text = "";
            var configStatus = Find<TextBlock>("TabConfigStatus");
            object configError;
            var configInvalid = state != null && state.TryGetValue("config_error", out configError) &&
                !String.IsNullOrEmpty(configError as string);
            configStatus.Text = configInvalid ? I18n.T("tabs.mode_config_invalid") : "";
            updatingTabControls = true;
            try
            {
                var master = Find<CheckBox>("TabEnabled");
                var fullSwitch = Find<CheckBox>("TabFullEnabled");
                var confirmation = Find<ComboBox>("TabConfirmation");
                master.IsChecked = TabFlag(state, "enabled");
                master.IsEnabled = state != null && state.ContainsKey("enabled") && (!configInvalid || master.IsChecked == true);
                fullSwitch.IsChecked = TabFlag(state, "full_access_enabled");
                fullSwitch.IsEnabled = FullAccess && master.IsEnabled && master.IsChecked == true && (!configInvalid || fullSwitch.IsChecked == true);
                object option;
                confirmation.SelectedIndex = state != null && state.TryGetValue("confirmation_method", out option) &&
                    String.Equals(option as string, "deny", StringComparison.Ordinal) ? 1 : 0;
                confirmation.IsEnabled = master.IsEnabled && master.IsChecked == true;
            }
            finally { updatingTabControls = false; }
            if (state == null)
            {
                view.Text = I18n.T("tabs.status_unknown");
                Find<Button>("TabSave").IsEnabled = false;
                Find<Button>("TabRegister").IsEnabled = true;
                Find<Button>("TabDisable").IsEnabled = false;
                return;
            }
            var missing = new List<string>();
            if ((bool)state["override"]) missing.Add("GEMINI_MCP_TOOL_PROFILE");
            else if (!(bool)state["profile"]) missing.Add("tool_profile");
            if (!(bool)state["origins"]) missing.Add("real_tab_allowed_origins");
            if (!(bool)state["host"]) missing.Add("Native Host");
            var directory = (string)state["directory"];
            var live = File.Exists(Path.Combine(directory, "instance.json"));
            var marker = Path.Combine(directory, "connected-" + (string)state["browser"]);
            bool connected;
            try
            {
                connected = live && File.Exists(marker) &&
                    File.GetLastWriteTimeUtc(marker) > DateTime.UtcNow.AddSeconds(-5);
            }
            catch (IOException) { connected = false; }
            catch (UnauthorizedAccessException) { connected = false; }
            object autoError;
            state.TryGetValue("auto_error", out autoError);
            if (String.Equals(autoError as string, "browser_missing", StringComparison.Ordinal))
                Find<TextBlock>("TabHostStatus").Text = I18n.T("tabs.browser_missing");
            else if (String.Equals(autoError as string, "registration_failed", StringComparison.Ordinal))
                Find<TextBlock>("TabHostStatus").Text = I18n.T("tabs.registration_failed");
            else if (state.ContainsKey("extension_present") && !TabFlag(state, "extension_present"))
                Find<TextBlock>("TabHostStatus").Text = I18n.T("tabs.bundle_missing");
            else if (TabFlag(state, "host") && !connected)
                Find<TextBlock>("TabHostStatus").Text = I18n.T("tabs.host_ready");
            var reason = missing.Count > 0 ? I18n.T("tabs.missing") + " " + String.Join(", ", missing)
                : !live ? I18n.T("tabs.service") : I18n.T("tabs.extension");
            var missingSuffix = missing.Count > 0 ? " · " + I18n.T("tabs.missing") + " " + String.Join(", ", missing) : "";
            view.Text = !TabFlag(state, "enabled") ? I18n.T("tabs.master_off") + missingSuffix : FullAccess && !TabFlag(state, "full_access_enabled") ? I18n.T("tabs.full_off") + missingSuffix : connected && missing.Count == 0 ? I18n.T("tabs.connected")
                : I18n.T("tabs.offline") + " · " + reason;
            Find<Button>("TabRegister").IsEnabled = !(bool)state["host"] || !live || !TabFlag(state, "extension_present");
            Find<Button>("TabDisable").IsEnabled = !configInvalid && ((bool)state["profile"] || (bool)state["origins"]);
            Find<Button>("TabSave").IsEnabled = !configInvalid && !(bool)state["override"];
        }
    }
}
