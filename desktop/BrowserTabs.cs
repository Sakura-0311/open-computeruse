using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Controls;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private bool? tabMode;
        private int tabRead;
        private Dictionary<string, object> tabChecks;

        private void InitializeTabs()
        {
            Find<Button>("TabSave").Click += delegate { LoadTabs("save"); };
            Find<Button>("TabRegister").Click += delegate { LoadTabs("register"); };
            Find<Button>("TabRefresh").Click += delegate { LoadTabs("read"); };
            Find<Button>("TabDisable").Click += delegate { LoadTabs("disable"); };
            Find<ComboBox>("TabBrowser").SelectionChanged += delegate { LoadTabs("read"); };
        }

        private void TranslateTabs()
        {
            Find<TextBlock>("TabTitle").Text = I18n.T("tabs.title");
            Find<TextBlock>("TabHelp").Text = I18n.T("tabs.help");
            foreach (var key in new[] {"Save", "Register", "Refresh", "Disable"})
                Find<Button>("Tab" + key).Content = I18n.T("tabs." + key.ToLowerInvariant());
            UpdateTabStatus();
        }

        private async void LoadTabs(string action)
        {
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
            if (action == "read") tabChecks = null;
            UpdateTabStatus();
            try
            {
                if (String.IsNullOrEmpty(root)) throw new InvalidDataException();
                // The initial read can start in the window constructor, before Application.Run.
                // Resume on the UI dispatcher so the worker continuation can update WPF controls.
                if (!(System.Threading.SynchronizationContext.Current is System.Windows.Threading.DispatcherSynchronizationContext))
                    await System.Windows.Threading.Dispatcher.Yield();
                if (serial != tabRead || closing) return;
                var result = await Task.Run(() => new ApprovalScopeSettingsStore(root).Tabs(full, action, value, browser));
                if (serial != tabRead || closing) return;
                if (result.ContainsKey("error"))
                {
                    feedback.Text = I18n.T("tabs.invalid");
                    return;
                }
                tabChecks = result;
                if (action != "register") sites.Text = (string)result["sites"];
                if (action == "save" || action == "disable") feedback.Text = I18n.T("tabs.restart");
                UpdateTabStatus();
            }
            catch (Exception error)
            {
                if (!ApprovalScopeSettingsStore.IsSettingsError(error)) throw;
                if (serial == tabRead) feedback.Text = I18n.T("tabs.failed");
            }
            finally
            {
                if (serial == tabRead) card.IsEnabled = true;
            }
        }

        private void UpdateTabStatus()
        {
            var view = Find<TextBlock>("TabStatus");
            var state = tabChecks;
            if (state == null)
            {
                view.Text = "";
                Find<Button>("TabSave").IsEnabled = true;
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
                    File.GetLastWriteTimeUtc(marker) > DateTime.UtcNow.AddSeconds(-6);
            }
            catch (IOException) { connected = false; }
            catch (UnauthorizedAccessException) { connected = false; }
            var reason = missing.Count > 0 ? I18n.T("tabs.missing") + " " + String.Join(", ", missing)
                : !live ? I18n.T("tabs.service") : I18n.T("tabs.extension");
            view.Text = connected && missing.Count == 0 ? I18n.T("tabs.connected")
                : I18n.T("tabs.offline") + " · " + reason;
            Find<Button>("TabRegister").IsEnabled = !(bool)state["host"] || !live;
            Find<Button>("TabDisable").IsEnabled = (bool)state["profile"];
            Find<Button>("TabSave").IsEnabled = !(bool)state["override"];
        }
    }
}
