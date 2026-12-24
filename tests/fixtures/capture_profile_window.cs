// Synthetic fixture only: no input, network, profile, or other-window access.
using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Threading;

sealed class Fixture : Form {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams { get { var p=base.CreateParams; p.ExStyle |= 0x08000000; return p; } }
    Fixture(int w,int h,string token,Rectangle work) {
        Text="OCU-SYNTHETIC-"+token; FormBorderStyle=FormBorderStyle.None;
        AutoScaleMode=AutoScaleMode.None; StartPosition=FormStartPosition.Manual; Location=new Point(work.Left,work.Top); ClientSize=new Size(w,h); DoubleBuffered=true; ShowInTaskbar=true;
        SetStyle(ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.UserPaint,true);
        Shown += delegate {
            Console.WriteLine("READY|"+System.Diagnostics.Process.GetCurrentProcess().Id+"|"+Handle.ToInt64()+"|"+ClientSize.Width+"|"+ClientSize.Height); Console.Out.Flush();
            var stop = new Thread(delegate() { try { Console.ReadLine(); if (!IsDisposed && IsHandleCreated) BeginInvoke(new Action(Close)); } catch {} });
            stop.IsBackground=true; stop.Start();
        };
        var watchdog = new System.Windows.Forms.Timer(); watchdog.Interval=300000;
        watchdog.Tick += delegate { watchdog.Stop(); Close(); }; watchdog.Start();
    }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e); var g=e.Graphics; g.Clear(Color.FromArgb(18,32,50));
        Color[] palette={Color.Orange,Color.DodgerBlue,Color.LimeGreen,Color.Gold,Color.IndianRed,Color.White};
        using(var font=new Font("Segoe UI",16,FontStyle.Bold)) using(var small=new Font("Segoe UI",9)) {
            g.DrawString("SYNTHETIC WINDOW / OCU PROFILE",font,Brushes.White,10,8);
            for(int y=50;y<Height;y+=19) for(int x=0;x<Width;x+=23) {
                int k=(x/23+3*y/19)%palette.Length;
                using(var brush=new SolidBrush(palette[k])) g.FillRectangle(brush,x,y,19,15);
                if((x+y)%5==0) g.DrawString("0123",small,Brushes.Black,x,y);
            }
        }
    }
    [STAThread] public static int Main(string[] args) {
        int w,h; if(args.Length!=3 || !Int32.TryParse(args[0],out w) || !Int32.TryParse(args[1],out h) ||
            !((w==640&&h==360)||(w==1280&&h==720)||(w==1920&&h==1080)) || !System.Text.RegularExpressions.Regex.IsMatch(args[2],"^[a-f0-9]{32}$")) return 2;
        try { if(!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); } catch(EntryPointNotFoundException) {SetProcessDPIAware();}
        Rectangle work=Screen.PrimaryScreen.WorkingArea;
        if(w>work.Width || h>work.Height) { Console.WriteLine("SKIP|"+work.Width+"|"+work.Height); return 0; }
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        using(var fixture=new Fixture(w,h,args[2],work)) Application.Run(fixture);
        return 0;
    }
}
