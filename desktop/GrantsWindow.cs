using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed class GrantsWindow : Window
    {
        private readonly ApprovalScopeSettingsStore store;
        private readonly StackPanel rows = new StackPanel();
        private readonly TextBlock notice = Line("", 13);
        private readonly TextBlock count = Line("", 13);
        private readonly TextBlock mode = Line("", 12);
        private readonly Border modeBadge = new Border { CornerRadius = new CornerRadius(10), Padding = new Thickness(10, 4, 10, 4) };
        private readonly CheckBox enabled = new CheckBox { FontSize = 15, FontWeight = FontWeights.SemiBold };
        private readonly DockPanel page = new DockPanel { Margin = new Thickness(24, 20, 24, 18) };

        private static string T(string key) { return I18n.T("grants." + key); }
        private static Brush Ink(string hex) { return SystemParameters.HighContrast ? SystemColors.WindowTextBrush : Paint.Brush(hex); }
        private static Brush Surface(string hex) { return SystemParameters.HighContrast ? SystemColors.WindowBrush : Paint.Brush(hex); }
        private static Brush Edge(string hex) { return SystemParameters.HighContrast ? SystemColors.WindowTextBrush : Paint.Brush(hex); }

        private static TextBlock Line(string value, int size)
        {
            return new TextBlock { Text = value, TextWrapping = TextWrapping.Wrap, FontSize = size,
                Margin = new Thickness(0, 2, 0, 2), Foreground = Ink("#203F35") };
        }

        private static TextBox Copyable(string value, int size)
        {
            return new TextBox { Text = value, TextWrapping = TextWrapping.Wrap, FontSize = size,
                IsReadOnly = true, BorderThickness = new Thickness(0), Background = Brushes.Transparent,
                Foreground = Ink("#415D53"), Padding = new Thickness(1, 3, 1, 3) };
        }

        private static Button Command(string title, bool danger = false)
        {
            var button = new Button { Content = title, Padding = new Thickness(15, 7, 15, 7),
                MinHeight = 34, Margin = new Thickness(0, 0, 8, 0), BorderThickness = new Thickness(1),
                BorderBrush = Edge(danger ? "#E6C2B7" : "#C4D9CC"),
                Background = Surface(danger ? "#FCEDE7" : "#E8F1EC"),
                Foreground = Ink(danger ? "#872F23" : "#174B38"), Cursor = Cursors.Hand };
            AutomationProperties.SetName(button, title);
            return button;
        }

        private static Border Card(UIElement child, string background, Thickness margin)
        {
            return new Border { Background = Surface(background), BorderBrush = Edge("#DCE7DF"),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(12),
                Padding = new Thickness(16, 10, 16, 10), Margin = margin, Child = child };
        }

        private static Border Badge(string label, string background, string color)
        {
            var text = Line(label, 12);
            text.Foreground = Ink(color);
            text.FontWeight = FontWeights.SemiBold;
            text.Margin = new Thickness(0);
            return new Border { Background = Surface(background), BorderBrush = Edge("#DCE7DF"),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(8),
                Padding = new Thickness(9, 4, 9, 4), Margin = new Thickness(0, 0, 7, 5), Child = text };
        }

        internal GrantsWindow(Window owner, string root)
        {
            if (owner != null) Owner = owner;
            store = new ApprovalScopeSettingsStore(root);
            Title = I18n.T("bar.remember");
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Background = Surface("#F4F7F4");
            Width = Math.Min(800, SystemParameters.WorkArea.Width - 32);
            Height = Math.Min(720, SystemParameters.WorkArea.Height - 32);
            FontFamily = owner == null ? new FontFamily("Segoe UI, Microsoft YaHei UI") : owner.FontFamily;

            var heading = new StackPanel();
            var title = Line(Title, 24);
            title.FontWeight = FontWeights.SemiBold;
            heading.Children.Add(title);
            heading.Children.Add(Line("Open Computer Use  /  DPAPI", 12));
            var switchBox = new StackPanel();
            var switchRow = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 8) };
            mode.Margin = new Thickness(0);
            mode.FontWeight = FontWeights.SemiBold;
            modeBadge.Child = mode;
            DockPanel.SetDock(modeBadge, Dock.Right);
            switchRow.Children.Add(modeBadge);
            enabled.Content = T("enable");
            enabled.VerticalAlignment = VerticalAlignment.Center;
            enabled.Foreground = Ink("#203F35");
            enabled.Click += delegate { LoadEntries(enabled.IsChecked == true ? "enable" : "disable", null); };
            switchRow.Children.Add(enabled);
            switchBox.Children.Add(switchRow);
            switchBox.Children.Add(Line(T("help"), 13));
            heading.Children.Add(Card(switchBox, "#EAF3ED", new Thickness(0, 12, 0, 14)));

            var tools = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 8) };
            var buttons = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right };
            var refresh = Command(T("refresh"));
            refresh.Click += delegate { LoadEntries("list", null); };
            buttons.Children.Add(refresh);
            var clear = Command(T("clear"), true);
            clear.Click += delegate {
                if (MessageBox.Show(this, T("confirm"), Title, MessageBoxButton.YesNo,
                                    MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
                    LoadEntries("clear", null);
            };
            buttons.Children.Add(clear);
            DockPanel.SetDock(buttons, Dock.Right);
            tools.Children.Add(buttons);
            count.FontWeight = FontWeights.SemiBold;
            count.VerticalAlignment = VerticalAlignment.Center;
            tools.Children.Add(count);
            heading.Children.Add(tools);
            notice.Foreground = Ink("#6A4A20");
            heading.Children.Add(notice);
            DockPanel.SetDock(heading, Dock.Top);
            page.Children.Add(heading);

            var footer = new StackPanel { Margin = new Thickness(0, 10, 0, 0) };
            var audit = Line(T("audit"), 12);
            audit.FontWeight = FontWeights.SemiBold;
            footer.Children.Add(audit);
            footer.Children.Add(Copyable(Path.Combine(AppPaths.GetUserDataDir(), "scope-grants.jsonl"), 11));
            DockPanel.SetDock(footer, Dock.Bottom);
            page.Children.Add(footer);

            page.Children.Add(new ScrollViewer { Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Padding = new Thickness(0, 1, 3, 1) });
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
            var body = new StackPanel();
            var head = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 5) };
            var revoke = Command(I18n.T("tokens.revoke"), true);
            revoke.Margin = new Thickness(8, 0, 0, 0);
            revoke.VerticalAlignment = VerticalAlignment.Top;
            revoke.Click += delegate { LoadEntries("revoke", (string)entry["id"]); };
            DockPanel.SetDock(revoke, Dock.Right);
            head.Children.Add(revoke);
            var title = Line(Path.GetFileName((string)scope["path"]), 17);
            title.FontWeight = FontWeights.SemiBold;
            title.VerticalAlignment = VerticalAlignment.Center;
            head.Children.Add(title);
            body.Children.Add(head);

            var badges = new WrapPanel { Margin = new Thickness(0, 0, 0, 3) };
            badges.Children.Add(Badge(T((string)scope["action"]), "#EDF6EF", "#20563F"));
            var risk = (string)scope["risk"];
            badges.Children.Add(Badge(risk, risk == "L1" ? "#EDF6EF" : "#FFF0D4", risk == "L1" ? "#20563F" : "#805514"));
            var duration = T((string)entry["duration"]);
            bool expired = false;
            if (entry["expires"] != null) {
                var until = Local(entry["expires"]);
                duration += " → " + until.ToString("g");
                expired = until <= DateTime.Now;
            }
            if (expired) duration += " · " + T("expired");
            badges.Children.Add(Badge(duration, expired ? "#FCEDE7" : "#EEF2F7", expired ? "#872F23" : "#344F72"));
            body.Children.Add(badges);

            var timestamps = Line(T("created") + "  " + Local(entry["created"]).ToString("g")
                + "     " + T("used") + "  " + Local(entry["last_used"]).ToString("g"), 12);
            timestamps.Foreground = Ink("#5C7168");
            body.Children.Add(timestamps);
            body.Children.Add(Copyable((string)scope["path"], 12));
            body.Children.Add(Line(T("boundary") + "  " + scope["boundary"] + "  ·  " + scope["source"], 12));

            var detail = new StackPanel { Margin = new Thickness(9, 5, 0, 0) };
            detail.Children.Add(Copyable("ID  " + entry["id"], 11));
            detail.Children.Add(Copyable("SHA-256  " + scope["sha256"], 11));
            var more = new Expander { Header = T("details"), IsExpanded = false,
                Foreground = Ink("#355D4D"), Margin = new Thickness(0, 4, 0, 0), Content = detail };
            body.Children.Add(more);
            return Card(body, "#FFFFFF", new Thickness(0, 0, 2, 10));
        }

        private void RenderEntries(Dictionary<string, object> data)
        {
            rows.Children.Clear();
            enabled.IsChecked = (bool)data["enabled"];
            mode.Text = T(enabled.IsChecked == true ? "state_on" : "state_off");
            mode.Foreground = Ink(enabled.IsChecked == true ? "#20563F" : "#54615B");
            modeBadge.Background = Surface(enabled.IsChecked == true ? "#D6ECDB" : "#E8EDE9");
            foreach (Dictionary<string, object> item in (IEnumerable)data["grants"])
                rows.Children.Add(Entry(item));
            count.Text = String.Format(T("count"), rows.Children.Count);
            notice.Text = rows.Children.Count == 0 ? T("empty") : "";
            notice.Visibility = rows.Children.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        }

        private async void LoadEntries(string operation, string id)
        {
            page.IsEnabled = false;
            notice.Visibility = Visibility.Visible;
            notice.Text = "…";
            try {
                var data = await Task.Run(() => store.Grants(operation, id));
                RenderEntries(data);
            } catch (Exception) {
                enabled.IsChecked = null;
                rows.Children.Clear();
                count.Text = "";
                mode.Text = "—";
                modeBadge.Background = Surface("#E8EDE9");
                notice.Text = T("error");
                notice.Visibility = Visibility.Visible;
            } finally { page.IsEnabled = true; }
        }
    }
}
