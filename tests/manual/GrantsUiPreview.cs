using System;
using System.IO;
using System.Collections.Generic;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

// Render only synthetic cards with the actual WPF view. Never call the grant store or show a window.
class GrantsUiPreview
{
    static Dictionary<string,object> Sample(string app, string action, string risk, string id, bool expired)
    {
        var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        return new Dictionary<string,object> {
            {"id",new string(id[0],32)}, {"duration","30d"}, {"created",now-86400},
            {"last_used",now-120}, {"expires",expired ? now-120 : now+86400*29},
            {"scope",new Dictionary<string,object> {
                {"path","C:\\Preview\\"+app+".exe"}, {"action",action}, {"risk",risk},
                {"boundary","foreground"}, {"source","MCP preview"}, {"sha256",new string(id[0],64)}
            }}
        };
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 2) return 2;
        var isolated = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
        if (String.IsNullOrEmpty(isolated) || !isolated.EndsWith("preview-only-state")) return 3;
        var code=Assembly.LoadFile(Path.GetFullPath(args[0]));
        var app=new Application();
        var t=code.GetType("OpenComputerUseDesktop.GrantsWindow");
        code.GetType("OpenComputerUseDesktop.I18n").GetMethod("SetLocale",BindingFlags.Static|BindingFlags.NonPublic)
            .Invoke(null,new object[]{"zh-CN",false});
        var view=(Window)Activator.CreateInstance(t,BindingFlags.NonPublic|BindingFlags.Instance,
                    null,new object[]{null,Path.GetDirectoryName(args[0])},null);
        var data=new Dictionary<string,object> {{"enabled",true},
            {"grants",new object[]{Sample("DemoNotes","observe","L1","a",false),
                                    Sample("DemoEditor","click","L2","b",true)}}};
        t.GetMethod("RenderEntries",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(view,new object[]{data});
        var content=(UIElement)view.Content;
        view.Content=null;
        var root=new Border { Background=new SolidColorBrush(Color.FromRgb(244,247,244)),Child=content };
        var size=new Size(780,700);
        root.Measure(size);
        root.Arrange(new Rect(size));
        root.UpdateLayout();
        var bitmap=new RenderTargetBitmap(780,700,96,96,PixelFormats.Pbgra32);
        bitmap.Render(root);
        var encoder=new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(bitmap));
        using(var output=File.Create(args[1])) encoder.Save(output);
        Console.WriteLine("Synthetic WPF preview rendered; no window shown and no grant store read.");
        app.Shutdown();
        return 0;
    }
}
