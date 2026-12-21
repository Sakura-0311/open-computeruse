using System;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal sealed class TextBar : Window
    {
        [DllImport("user32.dll")] private static extern bool SetWindowDisplayAffinity(IntPtr hwnd, uint affinity);
        [DllImport("user32.dll")] private static extern bool GetWindowDisplayAffinity(IntPtr hwnd, out uint affinity);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int w, int h, uint flags);
        [DllImport("user32.dll")] private static extern uint GetDpiForWindow(IntPtr hwnd);

        private readonly TextBox instruction = new TextBox { MaxLength = 1200, MinWidth = 180 };
        private readonly TextBlock state = Label("");
        private readonly Border statusPanel = new Border { CornerRadius = new CornerRadius(8),
            BorderThickness = new Thickness(3, 0, 0, 0), Padding = new Thickness(9, 7, 9, 7),
            Margin = new Thickness(0, 9, 0, 0) };
        private readonly Button start = Button("run");
        private readonly Button pause = Button("pause");
        private readonly Button stop = Button("stop");
        private readonly Button settings = Button("settings");
        private readonly StackPanel main = new StackPanel();
        private readonly StackPanel config = new StackPanel();
        private readonly ComboBox provider = new ComboBox();
        private readonly TextBox endpoint = new TextBox { MaxLength = 400 };
        private readonly TextBox model = new TextBox { MaxLength = 120 };
        private readonly PasswordBox password = new PasswordBox { MaxLength = 1024 };
        private readonly CheckBox pixels = new CheckBox { Content = T("pixels") };
        internal string RuntimeRoot { get; set; }
        private readonly System.Windows.Threading.DispatcherTimer inbox = new System.Windows.Threading.DispatcherTimer();
        private readonly TextBlock modelLabel = Label(T("model"));
        private bool checking;
        private string incoming;
        private string proposal;
        private readonly TextBlock destination = Label("");
        private PlannerSettings saved;
        private TextPlanner session;
        private CancellationTokenSource cancel;
        private Task<Json> stopping;
        private string lastState;
        private bool closing;

        private static string T(string key) { return I18n.T("bar." + key); }
        private static Brush ColorOf(string hex) { return (Brush)new BrushConverter().ConvertFromString(hex); }
        private static TextBlock Label(string text)
        {
            return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, FontSize = 13,
                Foreground = ColorOf("#334E45"), VerticalAlignment = VerticalAlignment.Center };
        }
        private static Button Button(string key)
        {
            return new Button { Content = T(key), Padding = new Thickness(11, 6, 11, 6),
                MinHeight = 32, Margin = new Thickness(5, 0, 0, 0), Cursor = Cursors.Hand,
                BorderThickness = new Thickness(0), Background = ColorOf("#E4EDE8"), Foreground = ColorOf("#1A4838") };
        }
        private static StackPanel Row(params UIElement[] children)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            foreach (var child in children) row.Children.Add(child);
            return row;
        }

        internal TextBar()
        {
            Title = "Open Computer Use · " + T("title");
            Topmost = true;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            SizeToContent = SizeToContent.Height;
            Width = 562;
            FontFamily = new FontFamily("Segoe UI, Microsoft YaHei UI");
            Background = ColorOf("#FBFCF9");
            var panel = new StackPanel { Margin = new Thickness(14, 10, 14, 12) };
            Content = new Border { Child = panel, BorderBrush = ColorOf("#C9DAD0"), BorderThickness = new Thickness(1) };
            var header = new DockPanel { LastChildFill = true, Margin = new Thickness(0, 0, 0, 10) };
            var close = Button("close");
            close.Content = "×";
            close.ToolTip = T("close");
            close.FontSize = 16;
            close.Click += delegate { Close(); };
            var tools = Row(settings, close);
            DockPanel.SetDock(tools, Dock.Right);
            header.Children.Add(tools);
            var grip = Label("⠿   " + Title);
            grip.FontWeight = FontWeights.SemiBold;
            grip.Cursor = Cursors.SizeAll;
            grip.MouseLeftButtonDown += delegate { DragMove(); };
            header.Children.Add(grip);
            panel.Children.Add(header);
            panel.Children.Add(main);
            panel.Children.Add(config);
            var input = new DockPanel();
            var buttons = Row(start, pause, stop);
            DockPanel.SetDock(buttons, Dock.Right);
            input.Children.Add(buttons);
            instruction.FontSize = 14;
            instruction.Padding = new Thickness(7, 6, 7, 6);
            instruction.VerticalContentAlignment = VerticalAlignment.Center;
            instruction.ToolTip = T("title");
            input.Children.Add(instruction);
            main.Children.Add(input);
            statusPanel.Child = state;
            panel.Children.Add(statusPanel);
            state.Margin = new Thickness(0);
            start.Background = ColorOf("#195A45");
            start.Foreground = Brushes.White;
            stop.Background = ColorOf("#FBE7DD");
            stop.Foreground = ColorOf("#902E19");
            settings.Click += delegate { Configure(); };
            start.Click += delegate { Begin(); };
            instruction.KeyDown += delegate(object sender, KeyEventArgs args) {
                if (args.Key == Key.Enter) { args.Handled = true; Begin(); }
            };
            pause.Click += delegate { Interrupt("pause"); };
            stop.Click += delegate {
                if (cancel != null) Interrupt("stop");
                else Dismiss();
            };
            BuildSettings();
            try { saved = PlannerSettings.Read(); }
            catch { saved = new PlannerSettings(); }
            ShowMain();
            inbox.Interval = TimeSpan.FromSeconds(1);
            inbox.Tick += delegate { CheckInbox(); };
            inbox.Start();
            Closed += delegate { inbox.Stop(); };
            SourceInitialized += delegate {
                var handle = new WindowInteropHelper(this).Handle;
                if (!SetWindowDisplayAffinity(handle, 0x11) || !Excluded()) {
                    start.IsEnabled = false;
                    SetStatus("excluded");
                }
                Place(handle);
            };
            Closing += delegate(object sender, System.ComponentModel.CancelEventArgs args) {
                if (cancel != null) {
                    args.Cancel = true;
                    closing = true;
                    Interrupt("stop");
                }
            };
        }

        private bool Excluded()
        {
            uint value;
            return GetWindowDisplayAffinity(new WindowInteropHelper(this).Handle, out value) && value == 0x11;
        }

        private void Place(IntPtr handle)
        {
            var area = System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position).WorkingArea;
            // Win32 monitor bounds already include the signed virtual desktop offset.
            SetWindowPos(handle, IntPtr.Zero, area.Left + 12, area.Top + 12, 0, 0, 0x15);
            var width = (int)Math.Ceiling(Width * GetDpiForWindow(handle) / 96.0);
            SetWindowPos(handle, IntPtr.Zero, area.Left + Math.Max(0, (area.Width - width) / 2),
                         area.Top + 12, 0, 0, 0x15);
        }

        private void Field(string title, Control field)
        {
            config.Children.Add(Label(title));
            field.Margin = new Thickness(0, 3, 0, 9);
            field.Padding = new Thickness(7, 5, 7, 5);
            config.Children.Add(field);
        }

        private void BuildSettings()
        {
            provider.ItemsSource = new[] { "—", "OpenAI", "DeepSeek", "Alibaba Cloud · 百炼", "OpenAI compatible", T("agent") };
            provider.SelectionChanged += delegate {
                if (provider.SelectedIndex < 0) return;
                password.Clear();
                bool local = provider.SelectedIndex == 5;
                endpoint.IsEnabled = password.IsEnabled = !local;
                modelLabel.Text = T(local ? "code" : "model");
                model.Clear();
                pixels.IsChecked = false;
                endpoint.Text = new[] { "", "https://api.openai.com/v1/chat/completions",
                    "https://api.deepseek.com/chat/completions",
                    "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
                    "", "" }[provider.SelectedIndex];
                Disclosure();
            };
            endpoint.TextChanged += delegate { password.Clear(); Disclosure(); };
            pixels.Checked += delegate { Disclosure(); };
            pixels.Unchecked += delegate { Disclosure(); };
            Field(T("provider"), provider);
            Field("URL · /chat/completions", endpoint);
            config.Children.Add(modelLabel);
            model.Margin = new Thickness(0, 3, 0, 9);
            model.Padding = new Thickness(7, 5, 7, 5);
            model.TextChanged += delegate { Disclosure(); };
            config.Children.Add(model);
            Field("API key · DPAPI", password);
            config.Children.Add(pixels);
            var grants = Button("remember");
            grants.HorizontalAlignment = HorizontalAlignment.Left;
            grants.Margin = new Thickness(0, 7, 0, 0);
            grants.Click += delegate { new GrantsWindow(this, RuntimeRoot).ShowDialog(); };
            config.Children.Add(grants);
            destination.Margin = new Thickness(0, 10, 0, 12);
            config.Children.Add(destination);
            var save = Button("save");
            var back = Button("back");
            var remove = Button("remove");
            save.Click += delegate {
                var next = new PlannerSettings { Provider = provider.SelectedIndex, Endpoint = endpoint.Text.Trim(),
                    Model = model.Text.Trim(), Key = password.Password.Trim(), Pixels = pixels.IsChecked == true };
                if (next.Provider == saved.Provider && next.Endpoint == saved.Endpoint && next.Key.Length == 0)
                    next.Key = saved.Key;
                try {
                    bool same = next.Provider == saved.Provider && next.Endpoint == saved.Endpoint
                        && next.Model == saved.Model && next.Pixels == saved.Pixels && next.Key == saved.Key;
                    if (same) next.PlannerId = saved.PlannerId;
                    if (!next.Valid()) { SetStatus("invalid"); return; }
                    next.Save();
                    saved = next;
                    ShowMain();
                } catch { SetStatus("invalid"); }
            };
            remove.Click += delegate {
                try { PlannerSettings.Clear(); saved = new PlannerSettings(); ShowMain(); }
                catch { SetStatus("invalid"); }
            };
            back.Click += delegate { ShowMain(); };
            config.Children.Add(Row(save, back, remove));
        }

        private void Disclosure()
        {
            string target = provider.SelectedIndex == 5 ? T("agent") + " " + model.Text : endpoint.Text.Trim();
            destination.Text = I18n.F(pixels.IsChecked == true ? "bar.shareImage" : "bar.shareText", target);
            if (provider.SelectedIndex == 5) destination.Text += " " + T("agentNotice");
            SetStatus("configure", T(provider.SelectedIndex == 5 ? "agentHint" : "keyHint"));
        }

        private void Configure()
        {
            main.Visibility = Visibility.Collapsed;
            config.Visibility = Visibility.Visible;
            settings.IsEnabled = false;
            provider.SelectedIndex = saved.Provider;
            endpoint.Text = saved.Endpoint ?? "";
            password.Clear();
            model.Text = saved.Model ?? "";
            pixels.IsChecked = saved.Pixels;
            Disclosure();
            Place(new WindowInteropHelper(this).Handle);
        }

        private void SetStatus(string phase, string text = null)
        {
            string background = "#EDF4EF", stroke = "#56866D", foreground = "#244C3A";
            if (phase == "waiting" || phase == "paused" || phase == "pick" || phase == "request"
                || phase == "configure" || phase == "stale" || phase == "busy") {
                background = "#FFF3D9"; stroke = "#C38D38"; foreground = "#694812";
            } else if (phase == "observing" || phase == "planning" || phase == "executing" || phase == "feedback") {
                background = "#E8F1F8"; stroke = "#5488B0"; foreground = "#244F71";
            } else if (phase == "unknown" || phase == "rejected" || phase == "failed" || phase == "offline"
                       || phase == "invalid" || phase == "excluded" || phase == "disconnected"
                       || phase == "unpaired" || phase == "stopped") {
                background = "#FCEDE7"; stroke = "#C36B54"; foreground = "#782F24";
            }
            statusPanel.Background = SystemParameters.HighContrast ? SystemColors.WindowBrush : ColorOf(background);
            statusPanel.BorderBrush = SystemParameters.HighContrast ? SystemColors.WindowTextBrush : ColorOf(stroke);
            state.Foreground = SystemParameters.HighContrast ? SystemColors.WindowTextBrush : ColorOf(foreground);
            state.Text = text ?? T(phase);
        }

        private void ShowMain()
        {
            password.Clear();
            config.Visibility = Visibility.Collapsed;
            main.Visibility = Visibility.Visible;
            settings.IsEnabled = true;
            pause.IsEnabled = stop.IsEnabled = false;
            if (incoming != null) instruction.Clear();
            incoming = null;
            SetStatus(saved.Valid() ? "idle" : "configure", saved.Valid() ? T("idle") + " · " +
                (saved.IsAgent ? T("agent") + " " + saved.Model : new Uri(saved.Endpoint).Host) : T("configure"));
        }

        private async void CheckInbox()
        {
            if (checking || !saved.IsAgent || !IsVisible || cancel != null || config.IsVisible
                || incoming != null || instruction.Text.Length != 0) return;
            var profile = saved;
            checking = true;
            try {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) return;
                var client = new TextPlanner(port, bearer);
                var reply = await client.Call("inbox", CancellationToken.None, new Json { { "code", profile.Model } });
                if (profile != saved || cancel != null || config.IsVisible || instruction.Text.Length != 0) return;
                if ((string)reply["state"] == "unpaired") { SetStatus("unpaired"); return; }
                if ((string)reply["state"] != "request") return;
                incoming = (string)reply["instruction"];
                instruction.Text = incoming;
                SetStatus("request", T("request") + " " + incoming);
                stop.IsEnabled = true;
            } catch { SetStatus("offline"); }
            finally { checking = false; }
        }

        private async void Dismiss()
        {
            instruction.Clear();
            stop.IsEnabled = false;
            SetStatus("stopped");
            if (incoming == null) return;
            try {
                int port;
                string bearer;
                if (DesktopView.TryReadHubEndpoint(out port, out bearer))
                    await new TextPlanner(port, bearer).Call("decline", CancellationToken.None,
                        new Json { { "code", saved.Model } });
            } catch { SetStatus("offline"); }
            finally { incoming = null; }
        }

        private void Interrupt(string op)
        {
            if (cancel == null || stopping != null) return;
            lastState = op == "pause" ? "paused" : "stopped";
            if (op == "stop") instruction.Clear();
            stopping = session == null ? Task.FromResult(new Json()) : session.Call(op, CancellationToken.None);
            cancel.Cancel();
        }

        private async Task<long> PickTarget(CancellationToken token)
        {
            SetStatus("pick");
            var self = (uint)System.Diagnostics.Process.GetCurrentProcess().Id;
            for (int i = 0; i < 150; i++) {
                await Task.Delay(100, token);
                IntPtr target = GetForegroundWindow();
                uint pid;
                if (target != IntPtr.Zero && GetWindowThreadProcessId(target, out pid) != 0 && pid != self) {
                    await Task.Delay(350, token);
                    if (target == GetForegroundWindow()) return target.ToInt64();
                }
            }
            throw new TimeoutException();
        }

        private async Task Poll(TextPlanner client, CancellationToken token)
        {
            try {
                while (!token.IsCancellationRequested) {
                    await Task.Delay(300, token);
                    var report = await client.Call("status", token);
                    token.ThrowIfCancellationRequested();
                    string code = (string)report["state"];
                    if (report.ContainsKey("candidate")) proposal = (string)report["candidate"];
                    if (code == "finished" || code == "expired") continue;
                    if (code == "paused" || code == "stale" || code == "disconnected" || code == "stopped") {
                        Interrupt("pause");
                        lastState = code;
                        return;
                    }
                    SetStatus(code);
                }
            } catch {
                if (!token.IsCancellationRequested) { Interrupt("pause"); lastState = "unknown"; }
            }
        }

        private async void Begin()
        {
            if (cancel != null || String.IsNullOrWhiteSpace(instruction.Text)) return;
            if (!saved.Valid()) { SetStatus("configure"); return; }
            if (!Excluded()) { SetStatus("excluded"); return; }
            start.IsEnabled = settings.IsEnabled = instruction.IsEnabled = false;
            pause.IsEnabled = stop.IsEnabled = true;
            polling = null;
            proposal = null;
            incoming = null;
            cancel = new CancellationTokenSource();
            lastState = "rejected";
            detail = "";
            await Run(cancel.Token);
            await Finish();
        }

        private Task polling;
        private string detail;

        private async Task Run(CancellationToken token)
        {
            try {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer)) { lastState = "offline"; return; }
                long handle = await PickTarget(token);
                token.ThrowIfCancellationRequested();
                session = new TextPlanner(port, bearer);
                polling = Poll(session, token);
                SetStatus("observing");
                var fields = new Json { { "hwnd", handle }, { "pixels", saved.Pixels }, { "planner_id", saved.PlannerId } };
                if (saved.IsAgent) {
                    fields["code"] = saved.Model;
                    fields["instruction"] = instruction.Text.Trim();
                }
                var snapshot = await session.Call("observe", token, fields);
                token.ThrowIfCancellationRequested();
                if ((string)snapshot["state"] != "planning") { lastState = (string)snapshot["state"]; return; }
                if (!Excluded() || GetForegroundWindow().ToInt64() != handle) { lastState = "stale"; return; }
                SetStatus("planning");
                string action;
                if (saved.IsAgent) {
                    while (proposal == null) await Task.Delay(50, token);
                    action = proposal;
                }
                else action = await TextPlanner.Plan(saved, instruction.Text.Trim(), (Json)snapshot["view"], token);
                token.ThrowIfCancellationRequested();
                lastState = "unknown";
                SetStatus("executing");
                var result = await session.Call("execute", token, new Json {
                    { "snapshot", snapshot["snapshot"] }, { "candidate", action }
                });
                token.ThrowIfCancellationRequested();
                lastState = (string)result["state"];
                if (lastState == "observed") {
                    lastState = (bool)result["changed"] ? "changed" : "unchanged";
                    var ms = (Json)result["ms"];
                    detail = I18n.F("bar.times", ms["observe"], ms["plan"], ms["execute"], ms["feedback"]);
                } else if (result.ContainsKey("unknown") && (bool)result["unknown"]) lastState = "unknown";
            }
            catch (TimeoutException) { lastState = "idle"; }
            catch (OperationCanceledException) { }
            catch (Exception) { if (!token.IsCancellationRequested && lastState != "unknown") lastState = "failed"; }
        }

        private async Task Finish()
        {
            cancel.Cancel();
            if (polling != null) await polling;
            try {
                if (session != null) {
                    var ack = await (stopping ?? session.Call("stop", CancellationToken.None));
                    if (ack.ContainsKey("unknown") && (bool)ack["unknown"]) detail = " · " + T("unknown");
                }
            } catch { lastState = "unknown"; }
            cancel.Dispose();
            cancel = null;
            session = null;
            stopping = null;
            start.IsEnabled = settings.IsEnabled = instruction.IsEnabled = true;
            pause.IsEnabled = false;
            stop.IsEnabled = lastState == "paused";
            if (saved.IsAgent && (lastState == "changed" || lastState == "unchanged")) instruction.Clear();
            SetStatus(lastState, T(lastState) + detail);
            if (closing) Close();
        }
    }
}
