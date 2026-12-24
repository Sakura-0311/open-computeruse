using System;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

// Load the actual console and its management page without registering a second tray instance.
class GrantsProbe
{
    const BindingFlags Inner = BindingFlags.NonPublic | BindingFlags.Instance;
    const BindingFlags Shared = BindingFlags.NonPublic | BindingFlags.Static;

    [STAThread]
    static int Main(string[] args)
    {
        var folder = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
        if (String.IsNullOrEmpty(folder) || !File.Exists(Path.Combine(folder, "scope-grants.dpapi"))) return 2;
        var code = Assembly.LoadFile(Path.GetFullPath("Open Computer Use.exe"));
        var app = new Application();
        var console = code.GetType("OpenComputerUseDesktop.DesktopApp");
        var main = (Window)console.GetMethod("LoadWindow", Shared).Invoke(null, null);
        var viewType = code.GetType("OpenComputerUseDesktop.DesktopView");
        var view = Activator.CreateInstance(viewType, Inner, null, new object[] { main, null }, null);
        main.Show();
        code.GetType("OpenComputerUseDesktop.I18n").GetMethod("SetLocale", Shared).Invoke(null, new object[] { "zh-CN", false });
        var type = code.GetType("OpenComputerUseDesktop.GrantsWindow");
        var page = (Window)Activator.CreateInstance(type, Inner, null, new object[] { main, Environment.CurrentDirectory }, null);
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(250) };
        int tick = 0;
        int result = 1;
        timer.Tick += delegate {
            var entries = (StackPanel)type.GetField("rows", Inner).GetValue(page);
            var enabled = (CheckBox)type.GetField("enabled", Inner).GetValue(page);
            if (++tick < 36 && entries.Children.Count != 2) return;
            timer.Stop();
            Console.WriteLine("pid {0}, enabled {1}, grants {2}", System.Diagnostics.Process.GetCurrentProcess().Id,
                              enabled.IsChecked, entries.Children.Count);
            page.UpdateLayout();
            var target = new RenderTargetBitmap((int)page.ActualWidth, (int)page.ActualHeight, 96, 96, PixelFormats.Pbgra32);
            target.Render(page);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(target));
            using (var output = File.Create(args[0])) png.Save(output);
            if (entries.Children.Count == 2 && enabled.IsChecked == true) result = 0;
            page.Close();
            viewType.GetMethod("HandleSessionEnding", Inner).Invoke(view, null);
            app.Shutdown();
        };
        timer.Start();
        page.Show();
        app.Run();
        return result;
    }
}
