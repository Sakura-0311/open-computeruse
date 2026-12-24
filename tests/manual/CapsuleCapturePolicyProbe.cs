using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;

// Native HWND/affinity and WPF render-state test. No physical input, no hub,
// no actual UI shown: create the native HWND without showing the test window.
internal static class CapsuleCapturePolicyProbe
{
    private const BindingFlags Flags=BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.Public;
    [DllImport("user32.dll")] private static extern bool GetWindowDisplayAffinity(IntPtr hwnd,out uint mode);
    [DllImport("kernel32.dll")] private static extern bool GetProcessTimes(IntPtr handle,out long created,out long exited,out long kernel,out long user);
    private static int checks;
    private static Window bar;
    private static Type type;
    private static IntPtr hwnd;
    private static object Call(string name,params object[] args){return type.GetMethod(name,Flags).Invoke(bar,args);}
    private static object Field(string name){return type.GetField(name,Flags).GetValue(bar);}
    private static void Set(string name,object value){type.GetField(name,Flags).SetValue(bar,value);}
    private static void Check(bool ok,string label){if(!ok)throw new Exception(label);checks++;}
    private static void Mode(uint expected){uint v;Check(GetWindowDisplayAffinity(hwnd,out v)&&v==expected,"physical affinity "+expected);}
    [STAThread] private static int Main(string[] args)
    {
        try {
            var asm=Assembly.LoadFrom(Path.GetFullPath(args[0]));
            var app=new Application();
            asm.GetType("OpenComputerUseDesktop.I18n").GetMethod("SetLocale",BindingFlags.Static|BindingFlags.NonPublic).Invoke(null,new object[]{"zh-CN",false});
            type=asm.GetType("OpenComputerUseDesktop.TextBar");
            bar=(Window)Activator.CreateInstance(type,Flags,null,new object[]{true},null);
            hwnd=new WindowInteropHelper(bar).EnsureHandle();
            Check(hwnd!=IntPtr.Zero&&!bar.IsVisible,"hidden native HWND");
            Mode(0);
            Check((bool)Call("Excluded"),"verified ordinary capture");
            Call("SetStatus","pick",null);
            object surface=Field("capsule");var t=surface.GetType();
            var phase=(TextBlock)t.GetField("Phase",Flags).GetValue(surface);
            var caption=(TextBlock)t.GetField("Caption",Flags).GetValue(surface);
            Check(phase.Text=="选择窗口"&&caption.Text.Contains("从列表选目标窗口"),"actual pick labels");
            Mode(0);
            Check((bool)Call("ApplyCapturePolicy",true),"protect native window");Mode(0x11);
            var pending=new CancellationTokenSource();Set("cancel",pending);
            Check(!(bool)Call("RestoreOrdinaryCapture"),"active task cannot restore capture");Mode(0x11);
            Set("cancel",null);pending.Dispose();
            var sub=Field("subtitle");var st=sub.GetType();
            st.GetMethod("ShowTrustedApproval",Flags).Invoke(sub,new object[]{"synthetic approval marker",null});
            Check(caption.Text.Contains("synthetic approval marker"),"protected caption is visible to real user");
            Check((bool)Call("RestoreOrdinaryCapture"),"retire restores ordinary capture");Mode(0);
            var history=(TextBlock)t.GetField("History",Flags).GetValue(surface);
            Check(!caption.Text.Contains("synthetic approval marker")&&!history.Text.Contains("synthetic approval marker"),"no private prompt retained");
            Check(!(bool)asm.GetType("OpenComputerUseDesktop.ProtectedRenderBarrier").GetMethod("Wait",BindingFlags.Static|BindingFlags.NonPublic).Invoke(null,new object[]{bar}),"hidden HWND cannot claim actual rendered frame");
            var choiceType=asm.GetType("OpenComputerUseDesktop.TargetWindowChoice");
            Func<object> choice=delegate{
                var o=Activator.CreateInstance(choiceType,true);
                choiceType.GetField("Hwnd",Flags).SetValue(o,new IntPtr(123)); choiceType.GetField("Pid",Flags).SetValue(o,(uint)12);
                choiceType.GetField("ThreadId",Flags).SetValue(o,(uint)34);choiceType.GetField("Started",Flags).SetValue(o,123456789L);
                choiceType.GetField("ClassName",Flags).SetValue(o,"fixture");choiceType.GetField("Title",Flags).SetValue(o,"title");return o;
            };
            var left=choice();var right=choice();var same=choiceType.GetMethod("Same",Flags);
            long created,exited,kernel,user;
            using(var process=System.Diagnostics.Process.GetCurrentProcess())
                Check(GetProcessTimes(process.Handle,out created,out exited,out kernel,out user)&&created==process.StartTime.ToFileTimeUtc(),"C# and backend native FILETIME wire units");
            var wire=(System.Collections.Generic.Dictionary<string,object>)choiceType.GetMethod("ToProtocolFields",Flags).Invoke(left,null);
            Check((string)wire["process_started"]=="123456789" && (long)wire["hwnd"]==123L && (uint)wire["pid"]==12U && !wire.ContainsKey("title") && ((string)wire["title_sha256"]).Length==64,"wire pin has exact decimal FILETIME and title digest only");
            Check((bool)same.Invoke(left,new object[]{right,true}),"pinned exact identity");
            foreach(var pair in new object[][]{new object[]{"Hwnd",new IntPtr(456)},new object[]{"Pid",(uint)13},new object[]{"ThreadId",(uint)35},new object[]{"Started",42L},new object[]{"ClassName","other"}})
            {right=choice();choiceType.GetField((string)pair[0],Flags).SetValue(right,pair[1]);Check(!(bool)same.Invoke(left,new object[]{right,false}),"identity mismatch "+pair[0]);}
            right=choice();choiceType.GetField("Title",Flags).SetValue(right,"changed");
            Check(!(bool)same.Invoke(left,new object[]{right,true})&&(bool)same.Invoke(left,new object[]{right,false}),"initial title must match; later task title may evolve");
            var viewport=new Canvas {Width=100,Height=60,ClipToBounds=true};
            var button=new Button {Width=40,Height=30};
            viewport.Children.Add(button);Canvas.SetLeft(button,20);Canvas.SetTop(button,10);
            viewport.Measure(new Size(100,60));viewport.Arrange(new Rect(0,0,100,60));
            var visibleBounds=type.GetMethod("GuideViewportContains",BindingFlags.Static|BindingFlags.NonPublic);
            Check((bool)visibleBounds.Invoke(null,new object[]{button}),"fully visible Guide button in synthetic layout");
            Canvas.SetTop(button,45);viewport.Arrange(new Rect(0,0,100,60));viewport.UpdateLayout();
            Check(!(bool)visibleBounds.Invoke(null,new object[]{button}),"partly clipped Guide button rejected");
            Call("Configure");Mode(0x11);
            Call("ShowMain");Mode(0);
            Console.WriteLine("PASS native HWND and WPF capture-policy checks: "+checks);
            bar.Close();return 0;
        } catch(Exception e){Console.WriteLine("FAIL "+e.GetBaseException().Message);return 2;}
    }
}