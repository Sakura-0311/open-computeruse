using System;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Runtime.InteropServices;
using System.Text;

class BarProbe
{
    private const BindingFlags Fields = BindingFlags.Instance | BindingFlags.NonPublic;
    private static Window bar;
    private static Type type;
    private static string root;

    private static T Field<T>(string key)
    {
        return (T)type.GetField(key, Fields).GetValue(bar);
    }

    private static void Call(string method)
    {
        type.GetMethod(method, Fields).Invoke(bar, null);
    }

    private static void Render(string path)
    {
        bar.UpdateLayout();
        var target = new RenderTargetBitmap((int)bar.ActualWidth, (int)bar.ActualHeight, 96, 96, PixelFormats.Pbgra32);
        target.Render(bar);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(target));
        using (var output = File.Create(path)) png.Save(output);
    }

    [STAThread]
    static int Main(string[] args)
    {
        AppContext.SetSwitch("Switch.System.Windows.DoNotScaleForDpiChanges", false);
        root = args[0];
        bool agent = args.Length > 2;
        bool request = agent && args[2] == "request";
        bool running = false;
        var assembly = Assembly.LoadFile(Path.GetFullPath("Open Computer Use.exe"));
        var app = new Application();
        assembly.GetType("OpenComputerUseDesktop.I18n").GetMethod("SetLocale", BindingFlags.Static | BindingFlags.NonPublic)
            .Invoke(null, new object[] { "zh-CN", false });
        type = assembly.GetType("OpenComputerUseDesktop.TextBar");
        bar = (Window)Activator.CreateInstance(type, true);
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(200) };
        int tick = 0;
        timer.Tick += delegate {
            try {
                tick++;
                if (tick == 1) {
                    if (!(bool)type.GetMethod("Excluded", Fields).Invoke(bar, null)) throw new Exception("affinity");
                    Field<TextBox>("instruction").Text = "Click Increment once";
                    Call("Begin");
                    if (Field<object>("cancel") != null) throw new Exception("no key");
                    Render(Path.Combine(root, "idle.png"));
                    Call("Configure");
                    Field<ComboBox>("provider").SelectedIndex = agent ? 5 : 4;
                    Field<TextBox>("endpoint").Text = agent ? "" : args[1];
                    Field<TextBox>("model").Text = agent ? args[1] : "fixture";
                    Field<CheckBox>("pixels").IsChecked = true;
                    string key = Guid.NewGuid().ToString("N");
                    if (!agent) Field<PasswordBox>("password").Password = key;
                    var panel = Field<StackPanel>("config");
                    var row = (StackPanel)panel.Children[panel.Children.Count - 1];
                    ((Button)row.Children[0]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                    var data = File.ReadAllBytes(Path.Combine(root, "text-planner.dpapi"));
                    if (Encoding.UTF8.GetString(data).Contains(key)) throw new Exception("plaintext");
                    var saved = assembly.GetType("OpenComputerUseDesktop.PlannerSettings");
                    var reloaded = saved.GetMethod("Read", BindingFlags.Static | BindingFlags.NonPublic).Invoke(null, null);
                    if (!agent && (string)saved.GetProperty("Key").GetValue(reloaded) != key) throw new Exception("DPAPI");
                    Call("Configure");
                    Render(Path.Combine(root, "settings.png"));
                    Call("ShowMain");
                    if (request) Field<TextBox>("instruction").Clear();
                }
                if (!running && (!request || Field<string>("incoming") != null)) {
                    if (request && Field<TextBox>("instruction").Text != "Click Increment once") throw new Exception("instruction");
                    running = true;
                    Field<TextBlock>("state").Background = Brushes.Magenta;
                    Call("Begin");
                    File.WriteAllText(Path.Combine(root, "ready"), new WindowInteropHelper(bar).Handle.ToInt64().ToString());
                }
                if (running && tick > 1 && Field<object>("cancel") == null) {
                    File.WriteAllText(Path.Combine(root, "result"), Field<TextBlock>("state").Text);
                    timer.Stop();
                    bar.Close();
                }
            } catch (Exception e) {
                File.WriteAllText(Path.Combine(root, "failure"), e.GetBaseException().GetType().Name + " " + e.StackTrace);
                Environment.Exit(2);
            }
        };
        timer.Start();
        return app.Run(bar);
    }
}
