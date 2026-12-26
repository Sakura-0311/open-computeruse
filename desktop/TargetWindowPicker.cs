using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed class TargetWindowSelectionException : TimeoutException
    {
        internal readonly string MessageKey;
        internal TargetWindowSelectionException(string key) { MessageKey=key; }
    }

    // Window identity is pinned locally; a local explicit name/current-window
    // command or a confirmed row may choose it. A spontaneous focus transition never does.
    internal sealed class TargetWindowChoice
    {
        internal IntPtr Hwnd;
        internal uint Pid, ThreadId;
        internal int ExtendedStyle;
        internal long Started;
        internal string Title, ClassName, ProcessName;
        internal int ScreenX, ScreenY;
        public string Display { get { return CapsuleText.Safe(Title,180)+"  ("+CapsuleText.Safe(ProcessName,60)+" / "+Pid+" / 0x"+Hwnd.ToInt64().ToString("X",CultureInfo.InvariantCulture)+")"; } }
        internal Dictionary<string,object> ToProtocolFields()
        {
            string titleHash;
            using(var sha=SHA256.Create())titleHash=BitConverter.ToString(sha.ComputeHash(new UnicodeEncoding(false,false,true).GetBytes(Title))).Replace("-","").ToLowerInvariant();
            return new Dictionary<string,object>{{"hwnd",Hwnd.ToInt64()},{"pid",Pid},{"thread_id",ThreadId},
                {"process_started",Started.ToString(CultureInfo.InvariantCulture)},{"class_name",ClassName},{"title_sha256",titleHash}};
        }
        internal bool Same(TargetWindowChoice other,bool exactTitle)
        {
            return other!=null && Hwnd==other.Hwnd && Pid==other.Pid && ThreadId==other.ThreadId &&
                Started==other.Started && ClassName==other.ClassName && (!exactTitle || Title==other.Title);
        }
    }

    internal static class TargetWindowPicker
    {
        private delegate bool EnumProc(IntPtr hwnd, IntPtr data);
        [DllImport("user32.dll")] private static extern bool EnumWindows(EnumProc proc, IntPtr data);
        [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr hwnd);
        [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hwnd);
        [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr hwnd);
        [DllImport("user32.dll",EntryPoint="GetWindowLongW")] private static extern int GetWindowLong(IntPtr hwnd,int index);
        [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr hwnd,uint flags);
        [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern int GetWindowText(IntPtr hwnd,StringBuilder value,int max);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern int GetWindowTextLength(IntPtr hwnd);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern int GetClassName(IntPtr hwnd,StringBuilder value,int max);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr hwnd);
        [DllImport("user32.dll")] private static extern bool ShowWindowAsync(IntPtr hwnd,int command);
        [StructLayout(LayoutKind.Sequential)] private struct Rect { internal int Left, Top, Right, Bottom; }
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hwnd,out Rect rect);
        [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(IntPtr hwnd,int attr,out uint value,int size);
        private const int WindowSelectionMilliseconds=15000;
        private const int AutomaticScanMilliseconds=1400;
        internal const int AutomaticPreviewMilliseconds=400;
        internal const int TargetMemoryMilliseconds=120000;

        // Capture only at the user interaction boundary; never cache all open
        // windows or let the later foreground pick a target after async work.
        internal static TargetWindowChoice CaptureForeground()
        {
            var hwnd=GetForegroundWindow();
            var self=(uint)Process.GetCurrentProcess().Id;
            var candidate=Read(hwnd,self);
            return candidate!=null&&GetForegroundWindow()==hwnd?candidate:null;
        }
        internal static long CaptureTimestamp(){return Stopwatch.GetTimestamp();}
        internal static bool Fresh(long tick)
        {
            var now=Stopwatch.GetTimestamp();
            return tick>0&&now>=tick&&(now-tick)*1000.0/Stopwatch.Frequency<=TargetMemoryMilliseconds;
        }

        internal static TargetWindowChoice Read(IntPtr hwnd,uint self)
        {
            if(hwnd==IntPtr.Zero || !IsWindow(hwnd) || !IsWindowVisible(hwnd) || GetAncestor(hwnd,2)!=hwnd)return null;
            uint pid,cloaked;
            uint thread=GetWindowThreadProcessId(hwnd,out pid);
            if(thread==0 || pid==0 || pid==self)return null;
            try{if(DwmGetWindowAttribute(hwnd,14,out cloaked,4)==0 && cloaked!=0)return null;}catch{return null;}
            string name=ReadCompleteTitle(hwnd),className=ReadCompleteClass(hwnd);
            if(name==null || className==null)return null;
            try
            {
                using(var proc=Process.GetProcessById((int)pid))
                {
                    long started=proc.StartTime.ToFileTimeUtc();
                    string processName=proc.ProcessName;
                    int style=GetWindowLong(hwnd,-20);
                    uint again;
                    if(GetWindowThreadProcessId(hwnd,out again)!=thread || again!=pid || !IsWindowVisible(hwnd) || GetAncestor(hwnd,2)!=hwnd
                        || ReadCompleteTitle(hwnd)!=name || ReadCompleteClass(hwnd)!=className || GetWindowLong(hwnd,-20)!=style)return null;
                    return new TargetWindowChoice{Hwnd=hwnd,Pid=pid,ThreadId=thread,Started=started,
                        Title=name,ClassName=className,ProcessName=processName,ExtendedStyle=style};
                }
            }
            catch { return null; }
        }

        // Read the entire bounded UTF-16 value, never a matching prefix. Both
        // the native count and length probes must agree; a second read detects
        // same-length changes. Refuse overlong, malformed or changing titles.
        private static string ReadCompleteTitle(IntPtr hwnd)
        {
            int n=GetWindowTextLength(hwnd);
            if(n<=0 || n>256)return null;
            var a=new StringBuilder(257);var b=new StringBuilder(257);
            if(GetWindowText(hwnd,a,a.Capacity)!=n || GetWindowTextLength(hwnd)!=n || GetWindowText(hwnd,b,b.Capacity)!=n || GetWindowTextLength(hwnd)!=n)return null;
            string text=a.ToString();if(text.Length!=n || text!=b.ToString() || String.IsNullOrWhiteSpace(text))return null;
            try{new UnicodeEncoding(false,false,true).GetBytes(text);}catch{return null;}
            return text;
        }

        private static string ReadCompleteClass(IntPtr hwnd)
        {
            var buffer=new StringBuilder(257);int n=GetClassName(hwnd,buffer,buffer.Capacity);
            string text=buffer.ToString();
            if(n<=0 || n>127 || text.Length!=n)return null;
            try{new UnicodeEncoding(false,false,true).GetBytes(text);}catch{return null;}
            return text;
        }

        internal static bool IsCurrent(TargetWindowChoice selected,bool exactTitle=false)
        {
            return ObservationPin(selected,exactTitle)!=null;
        }

        internal static TargetWindowChoice ObservationPin(TargetWindowChoice selected,bool exactTitle)
        {
            if(selected==null || GetForegroundWindow()!=selected.Hwnd)return null;
            var self=(uint)Process.GetCurrentProcess().Id;
            var current=Read(selected.Hwnd,self);
            return selected.Same(current,exactTitle) && GetForegroundWindow()==selected.Hwnd ? current : null;
        }

        private static List<TargetWindowChoice> Enumerate(uint self,Stopwatch clock,long deadline,CancellationToken token,out bool complete)
        {
            var items=new List<TargetWindowChoice>();
            complete=EnumWindows(delegate(IntPtr hwnd,IntPtr data){
                if(token.IsCancellationRequested||clock.ElapsedMilliseconds>=deadline)return false;
                try{var item=Read(hwnd,self);if(item!=null&&clock.ElapsedMilliseconds<deadline)items.Add(item);}catch{}
                return true;
            },IntPtr.Zero)&&clock.ElapsedMilliseconds<deadline;
            token.ThrowIfCancellationRequested();
            return items;
        }

        internal static TargetWindowChoice ProposeAutomatic(string goal,TargetWindowChoice foreground,TargetWindowChoice recent,CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            bool complete;
            var items=Enumerate((uint)Process.GetCurrentProcess().Id,Stopwatch.StartNew(),AutomaticScanMilliseconds,token,out complete);
            // An incomplete scan must not make a duplicate title seem unique.
            return complete?TargetAutoSelection.Choose(goal,items,foreground,recent):null;
        }

        internal static async Task<TargetWindowChoice> Select(Window owner,CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            var clock=Stopwatch.StartNew();
            var self=(uint)Process.GetCurrentProcess().Id;
            var dialog=new Window{Owner=owner,Title=I18n.T("bar.pick_dialog"),Width=500,Height=385,
                MinWidth=380,MinHeight=280,WindowStartupLocation=WindowStartupLocation.CenterScreen,
                ResizeMode=ResizeMode.CanResizeWithGrip,ShowInTaskbar=false,Topmost=true};
            var panel=new DockPanel{Margin=new Thickness(14)};dialog.Content=panel;
            var intro=new TextBlock{Text=I18n.T("bar.pick_dialog_hint"),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,10)};
            DockPanel.SetDock(intro,Dock.Top);panel.Children.Add(intro);
            var row=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Right,Margin=new Thickness(0,10,0,0)};
            var refresh=new Button{Content=I18n.T("bar.pick_refresh"),Padding=new Thickness(8,4,8,4)};
            var confirm=new Button{Content=I18n.T("bar.pick_confirm"),Padding=new Thickness(10,4,10,4),IsEnabled=false,Margin=new Thickness(8,0,0,0),IsDefault=true};
            var cancel=new Button{Content=I18n.T("bar.pick_cancel"),Padding=new Thickness(8,4,8,4),Margin=new Thickness(8,0,0,0),IsCancel=true};
            row.Children.Add(refresh);row.Children.Add(confirm);row.Children.Add(cancel);
            DockPanel.SetDock(row,Dock.Bottom);panel.Children.Add(row);
            var list=new ListBox{DisplayMemberPath="Display",SelectionMode=SelectionMode.Single};panel.Children.Add(list);
            TargetWindowChoice selected=null;
            bool timedOut=false, stale=false, confirmed=false;
            Action update=delegate{
                bool complete;
                var items=Enumerate(self,clock,WindowSelectionMilliseconds,CancellationToken.None,out complete);
                items.RemoveAll(item=>!TargetAutoSelection.IsSelectable(item));
                items.Sort((a,b)=>StringComparer.CurrentCultureIgnoreCase.Compare(a.Display,b.Display));
                list.ItemsSource=items;list.SelectedIndex=-1;confirm.IsEnabled=false;
            };
            update();refresh.Click+=delegate{update();};
            list.SelectionChanged+=delegate{confirm.IsEnabled=list.SelectedItem is TargetWindowChoice && clock.ElapsedMilliseconds<WindowSelectionMilliseconds;};
            confirm.Click+=delegate{
                if(clock.ElapsedMilliseconds>=WindowSelectionMilliseconds){timedOut=true;dialog.Close();return;}
                var choice=list.SelectedItem as TargetWindowChoice;
                if(choice==null)return;
                var current=Read(choice.Hwnd,self);if(!choice.Same(current,true)||!TargetAutoSelection.IsSelectable(current)){stale=true;dialog.Close();return;}
                if(clock.ElapsedMilliseconds>=WindowSelectionMilliseconds){timedOut=true;dialog.Close();return;}
                selected=choice;
                dialog.DialogResult=true;
            };
            var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(100)};
            timer.Tick+=delegate{if(clock.ElapsedMilliseconds>=WindowSelectionMilliseconds){timedOut=true;dialog.Close();}};
            timer.Start();
            try
            {
                using(token.Register(delegate{dialog.Dispatcher.BeginInvoke(new Action(delegate{if(dialog.IsVisible)dialog.Close();}));}))
                {
                    token.ThrowIfCancellationRequested();
                    if(clock.ElapsedMilliseconds>=WindowSelectionMilliseconds)timedOut=true;
                    else confirmed=dialog.ShowDialog()==true;
                }
            }
            finally {timer.Stop();}
            token.ThrowIfCancellationRequested();
            if(timedOut || clock.ElapsedMilliseconds>=WindowSelectionMilliseconds)throw new TargetWindowSelectionException("pick_timeout");
            if(stale)throw new TargetWindowSelectionException("pick_stale");
            if(!confirmed || selected==null)throw new TargetWindowSelectionException("pick_cancelled");
            return await ActivateConfirmed(selected,true,clock,WindowSelectionMilliseconds,token);
        }

        internal static TargetWindowChoice MatchApplication(string name,string image,bool only,CancellationToken token)
        {
            bool complete;
            var items=Enumerate((uint)Process.GetCurrentProcess().Id,Stopwatch.StartNew(),AutomaticScanMilliseconds,token,out complete);
            if(!complete)throw new TargetWindowSelectionException("pick_scan_timeout");
            TargetWindowChoice result=null;
            foreach(var item in items)
            {
                if(!TargetAutoSelection.IsSelectable(item))continue;
                bool messaging=TargetAutoSelection.AppProcess("微信",item.ProcessName)||TargetAutoSelection.AppProcess("QQ",item.ProcessName);
                if(image==null)
                {
                    if(!TargetAutoSelection.AppProcess(name,item.ProcessName))continue;
                }
                else
                {
                    // A single-instance app can reuse an existing process or HWND.
                    // Match the verified executable, never just a newly visible title.
                    try
                    {
                        using(var proc=Process.GetProcessById((int)item.Pid))
                        {
                            if(proc.StartTime.ToFileTimeUtc()!=item.Started)continue;
                            if(!String.Equals(proc.MainModule.FileName,image,StringComparison.OrdinalIgnoreCase))
                            {
                                string stem=System.IO.Path.GetFileNameWithoutExtension(image).ToLowerInvariant();
                                if((stem!="notepad"&&stem!="calc"&&stem!="mspaint")||
                                    !TargetAutoSelection.AppProcess(stem,item.ProcessName)||
                                    !proc.MainModule.FileName.StartsWith(System.IO.Path.Combine(
                                        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"WindowsApps") + "\\",
                                        StringComparison.OrdinalIgnoreCase))continue;
                            }
                        }
                    }
                    catch(Exception){continue;}
                }
                // A private app may be brought forward explicitly. This never
                // authorizes reading its UI or grants it ordinary trust.
                if(!TargetAutoSelection.IsAutomatic(item) && !(only && messaging))
                    throw new TargetWindowSelectionException("pick_blocked");
                if(result!=null)throw new TargetWindowSelectionException("pick_ambiguous");
                result=item;
            }
            return result;
        }

        internal static async Task<TargetWindowChoice> OpenApplication(string name,string image,bool only,
            IntPtr before,CancellationToken token)
        {
            var clock=Stopwatch.StartNew();
            do
            {
                token.ThrowIfCancellationRequested();
                var selected=await Task.Run(()=>MatchApplication(name,image,only,token),token);
                if(selected!=null)
                {
                    token.ThrowIfCancellationRequested();
                    var actual=GetForegroundWindow();
                    if(actual!=selected.Hwnd && actual!=before)
                        throw new TargetWindowSelectionException("pick_stale");
                    return await ActivateConfirmed(selected,true,Stopwatch.StartNew(),1500,token,before);
                }
                if(image==null)return null;
                await Task.Delay(120,token);
            }while(clock.ElapsedMilliseconds<8000);
            throw new TargetWindowSelectionException("pick_launch_timeout");
        }

        internal static async Task<TargetWindowChoice> ActivateAutomatic(TargetWindowChoice selected,IntPtr before,CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            var actual=GetForegroundWindow();
            if(selected==null||(actual!=before&&actual!=selected.Hwnd))throw new TargetWindowSelectionException("pick_stale");
            var current=Read(selected.Hwnd,(uint)Process.GetCurrentProcess().Id);
            if(!selected.Same(current,true)||!TargetAutoSelection.IsAutomatic(current))throw new TargetWindowSelectionException("pick_stale");
            return await ActivateConfirmed(selected,true,Stopwatch.StartNew(),900,token,before);
        }

        // Candidate labels for model-driven target selection. Returns empty on
        // incomplete enumeration; never returns self-process or non-selectable UI.
        internal static List<TargetWindowChoice> EnumerateCandidates(CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            bool complete;
            var all=Enumerate((uint)Process.GetCurrentProcess().Id,Stopwatch.StartNew(),4000,token,out complete);
            var result=new List<TargetWindowChoice>();
            if(!complete)return result;
            foreach(var item in all)
            {
                if(!TargetAutoSelection.IsSelectable(item))continue;
                Rect r;
                if(GetWindowRect(item.Hwnd,out r)){item.ScreenX=r.Left;item.ScreenY=r.Top;}
                result.Add(item);
            }
            result.Sort(delegate(TargetWindowChoice a,TargetWindowChoice b){return a.Hwnd.ToInt64().CompareTo(b.Hwnd.ToInt64());});
            return result;
        }

        // Explicit local user click on a model-proposed row or confirm button:
        // exact identity is revalidated and target must become foreground.
        internal static Task<TargetWindowChoice> ActivateUserPicked(TargetWindowChoice selected,CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            return ActivateConfirmed(selected,true,Stopwatch.StartNew(),9000,token);
        }

        internal static Task<TargetWindowChoice> Resume(TargetWindowChoice selected,CancellationToken token)
        {
            // Resume is an explicit request for the previously pinned identity,
            // not an invitation to choose whichever app is now in front.
            return ActivateConfirmed(selected,false,Stopwatch.StartNew(),900,token);
        }

        private static async Task<TargetWindowChoice> ActivateConfirmed(TargetWindowChoice selected,bool exactTitle,Stopwatch clock,long deadline,CancellationToken token,IntPtr? automaticOrigin=null)
        {
            token.ThrowIfCancellationRequested();
            var self=(uint)Process.GetCurrentProcess().Id;
            if(selected==null || !selected.Same(Read(selected.Hwnd,self),exactTitle) || clock.ElapsedMilliseconds>=deadline)throw new TargetWindowSelectionException("pick_stale");
            if(automaticOrigin.HasValue)
            {
                var actual=GetForegroundWindow();
                if(actual!=automaticOrigin.Value&&actual!=selected.Hwnd)throw new TargetWindowSelectionException("pick_stale");
            }
            if(IsIconic(selected.Hwnd))ShowWindowAsync(selected.Hwnd,9);
            if(clock.ElapsedMilliseconds>=deadline)throw new TargetWindowSelectionException("pick_stale");
            token.ThrowIfCancellationRequested();
            if(automaticOrigin.HasValue)
            {
                var actual=GetForegroundWindow();
                if(actual!=automaticOrigin.Value&&actual!=selected.Hwnd)throw new TargetWindowSelectionException("pick_stale");
            }
            SetForegroundWindow(selected.Hwnd);
            // Actual foreground is a validation of the confirmed choice, never
            // the selection signal. Recheck the exact identity and spend at most
            // the remaining absolute deadline (no accumulating sleeps).
            long activateDeadline=Math.Min(deadline,clock.ElapsedMilliseconds+900);
            while(clock.ElapsedMilliseconds<activateDeadline)
            {
                token.ThrowIfCancellationRequested();
                if(IsCurrent(selected,exactTitle) && clock.ElapsedMilliseconds<activateDeadline && clock.ElapsedMilliseconds<deadline)return selected;
                if(!selected.Same(Read(selected.Hwnd,self),exactTitle))break;
                int remaining=(int)(activateDeadline-clock.ElapsedMilliseconds);
                if(remaining>0)await Task.Delay(Math.Min(40,remaining),token);
            }
            throw new TargetWindowSelectionException("pick_stale");
        }
    }
}
