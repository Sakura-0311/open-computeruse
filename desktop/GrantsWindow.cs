using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed class GrantsWindow : Window
    {
        private readonly ApprovalScopeSettingsStore store;
        private readonly StackPanel rows = new StackPanel();
        private readonly TextBlock notice = Line("", 12);
        private readonly CheckBox enabled = new CheckBox { FontSize = 15, FontWeight = FontWeights.SemiBold };
        private readonly DockPanel page = new DockPanel { Margin = new Thickness(22) };

        private static string T(string key) { return I18n.T("grants." + key); }
        private static TextBlock Line(string value, int size)
        {
            return new TextBlock { Text = value, TextWrapping = TextWrapping.Wrap, FontSize = size,
                Margin = new Thickness(0, 3, 0, 3), Foreground = Paint.Brush("#284940") };
        }

        private static Button Command(string title)
        {
            return new Button { Content = title, Padding = new Thickness(12, 7, 12, 7),
                Margin = new Thickness(0, 5, 10, 5), BorderThickness = new Thickness(0),
                Background = Paint.Brush("#E3ECE5"), Foreground = Paint.Brush("#193E32") };
        }

        internal GrantsWindow(Window owner, string root)
        {
            Owner = owner;
            store = new ApprovalScopeSettingsStore(root);
            Title = I18n.T("bar.remember");
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Background = Paint.Brush("#F5F6F2");
            Width = Math.Min(760, SystemParameters.WorkArea.Width - 32);
            Height = Math.Min(610, SystemParameters.WorkArea.Height - 32);
            FontFamily = owner.FontFamily;
            var heading = new StackPanel();
            enabled.Content = T("enable");
            enabled.Click += delegate { LoadEntries(enabled.IsChecked == true ? "enable" : "disable", null); };
            heading.Children.Add(enabled);
            heading.Children.Add(Line(T("help"), 13));
            var buttons = new WrapPanel();
            var refresh = Command(T("refresh"));
            refresh.Click += delegate { LoadEntries("list", null); };
            buttons.Children.Add(refresh);
            var clear = Command(T("clear"));
            clear.Foreground = Paint.Brush("#9B3027");
            clear.Click += delegate {
                if (MessageBox.Show(this, T("confirm"), Title, MessageBoxButton.YesNo,
                                    MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
                    LoadEntries("clear", null);
            };
            buttons.Children.Add(clear);
            heading.Children.Add(buttons);
            heading.Children.Add(notice);
            DockPanel.SetDock(heading, Dock.Top);
            page.Children.Add(heading);
            var audit = new TextBox { Text = T("audit") + "  " + Path.Combine(AppPaths.GetUserDataDir(), "scope-grants.jsonl"),
                IsReadOnly = true, BorderThickness = new Thickness(0), Background = Brushes.Transparent,
                TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 10, 0, 0) };
            DockPanel.SetDock(audit, Dock.Bottom);
            page.Children.Add(audit);
            page.Children.Add(new ScrollViewer { Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
            Content = page;
            Loaded += delegate { LoadEntries("list", null); };
        }

        private static DateTime Local(object seconds)
        {
            return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(Convert.ToDouble(seconds)).ToLocalTime();
        }

        private Border Entry(Dictionary<string, object> entry)
        {
            var scope = (Dictionary<string, object>)entry["scope"];
            var card = new StackPanel();
            var head = new DockPanel();
            var revoke = Command(I18n.T("tokens.revoke"));
            revoke.Click += delegate { LoadEntries("revoke", (string)entry["id"]); };
            DockPanel.SetDock(revoke, Dock.Right);
            head.Children.Add(revoke);
            var app = Path.GetFileName((string)scope["path"]);
            var label = app + "   ·   " + T((string)scope["action"]) + "   ·   " + scope["risk"];
            var title = Line(label, 15);
            title.FontWeight = FontWeights.Bold;
            title.VerticalAlignment = VerticalAlignment.Center;
            head.Children.Add(title);
            card.Children.Add(head);
            var duration = T((string)entry["duration"]);
            if (entry["expires"] != null) {
                var until = Local(entry["expires"]);
                duration += " → " + until.ToString("g");
                if (until <= DateTime.Now) duration += " · " + T("expired");
            }
            card.Children.Add(Line(duration, 13));
            card.Children.Add(Line(T("created") + "  " + Local(entry["created"]).ToString("g")
                + "     " + T("used") + "  " + Local(entry["last_used"]).ToString("g"), 13));
            card.Children.Add(Line(scope["path"] + "   " + scope["boundary"], 12));
            card.Children.Add(Line(scope["source"] + "   ·   ID  " + entry["id"], 12));
            card.Children.Add(Line("SHA-256  " + scope["sha256"], 11));
            return new Border { Background = Brushes.White, CornerRadius = new CornerRadius(7),
                                Padding = new Thickness(14, 8, 14, 10), Margin = new Thickness(0, 6, 4, 3), Child = card };
        }

        private async void LoadEntries(string operation, string id)
        {
            page.IsEnabled = false;
            rows.Children.Clear();
            notice.Text = "…";
            try {
                var data = await Task.Run(() => store.Grants(operation, id));
                enabled.IsChecked = (bool)data["enabled"];
                foreach (Dictionary<string, object> item in (IEnumerable)data["grants"])
                    rows.Children.Add(Entry(item));
                notice.Text = rows.Children.Count == 0 ? T("empty") : "";
            } catch (Exception) {
                enabled.IsChecked = null;
                notice.Text = T("error");
            } finally { page.IsEnabled = true; }
        }
    }
}
