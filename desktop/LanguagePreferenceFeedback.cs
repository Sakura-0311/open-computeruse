using System;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Threading;
namespace OpenComputerUseDesktop {
    internal sealed class LanguagePreferenceFeedback : IDisposable {
        private readonly Window owner;
        private readonly ComboBox picker;
        private ToolTip activeTip;
        private int revision;
        private bool disposed;
        internal LanguagePreferenceFeedback(Window owner, ComboBox picker) {
            if (owner == null || picker == null) throw new ArgumentNullException();
            this.owner = owner; this.picker = picker;
            owner.Closed += OnClosed;
            RefreshLabels();
        }
        internal bool ChangeLocale(string code) {
            if (disposed) return false;
            int requested = ++revision;
            CloseTip();
            bool saved = I18n.SetLocale(code, true);
            string selectedCode = I18n.CurrentLocale;
            RefreshLabels();
            if (!saved && !owner.Dispatcher.HasShutdownStarted && !owner.Dispatcher.HasShutdownFinished)
                owner.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(delegate {
                    if (disposed || revision != requested || owner.Dispatcher.HasShutdownStarted ||
                        owner.Dispatcher.HasShutdownFinished || !owner.IsVisible || !picker.IsLoaded ||
                        !picker.IsVisible || !I18n.LastPersistFailed ||
                        !String.Equals(I18n.CurrentLocale, selectedCode, StringComparison.OrdinalIgnoreCase))
                        return;
                    CloseTip();
                    var tip = new ToolTip {
                        Content = new TextBlock { Text = I18n.T("app.lang_persist_failed"),
                            TextWrapping = TextWrapping.Wrap, MaxWidth = 320 },
                        PlacementTarget = picker, StaysOpen = false
                    };
                    activeTip = tip;
                    picker.ToolTip = tip;
                    tip.IsOpen = true;
                }));
            return saved;
        }
        internal void RefreshLabels() {
            if (disposed) return;
            bool failed = I18n.LastPersistFailed;
            AutomationProperties.SetHelpText(picker, failed ? I18n.T("app.lang_persist_failed") : "");
            if (activeTip == null)
                picker.ToolTip = I18n.T(failed ? "app.lang_persist_failed" : "app.lang_tooltip");
        }
        private void CloseTip() {
            if (activeTip == null) return;
            activeTip.IsOpen = false;
            activeTip = null;
        }
        private void OnClosed(object sender, EventArgs e) { Dispose(); }
        public void Dispose() {
            if (disposed) return;
            disposed = true;
            revision++;
            CloseTip();
            AutomationProperties.SetHelpText(picker, "");
            picker.ToolTip = null;
            owner.Closed -= OnClosed;
        }
    }
}
