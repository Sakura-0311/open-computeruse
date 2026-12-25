"""Synthetic port observation lifecycle; never connects a network or launches OCU."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
HARNESS = r'''
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;
using OpenComputerUseDesktop;
class Fixture {
    static Dispatcher ui;
    static int ticks, reads, live, maxLive, accepted;
    static bool? observed;
    static object owner, mode;
    static bool closed, stopping;
    static MethodInfo guard;
    static Type modeType;
    static object Mode(string value){return Enum.Parse(modeType,value);}
    static void Check(bool ok,string reason){if(!ok)throw new Exception(reason);}
    static bool Accept(object oldOwner,object oldMode){
        return (bool)guard.Invoke(null,new object[]{owner,oldOwner,mode,oldMode,closed,stopping});
    }
    static void Pump(Func<bool> condition,int ms){
        var frame=new DispatcherFrame();var clock=Stopwatch.StartNew();
        var t=new DispatcherTimer(DispatcherPriority.Background){Interval=TimeSpan.FromMilliseconds(10)};
        t.Tick+=(s,e)=>{if(condition()||clock.ElapsedMilliseconds>ms)frame.Continue=false;};
        t.Start();Dispatcher.PushFrame(frame);t.Stop();Check(condition(),"deadline");
    }
    static bool? Read(bool? result){
        Interlocked.Increment(ref reads);var n=Interlocked.Increment(ref live);
        maxLive=Math.Max(maxLive,n);try{Thread.Sleep(350);return result;}finally{Interlocked.Decrement(ref live);}
    }
    static void Request(LatestReadRefresh<bool?> gate,bool? result){
        var process=owner;var phase=mode;
        gate.Refresh(()=>Read(result), value=>{
          Check(ui.CheckAccess(),"callback not on owner dispatcher");
          if(Accept(process,phase)){accepted++;observed=value;}
        },()=>{if(Accept(process,phase)){accepted++;observed=null;}});
    }
    [STAThread] static int Main(string[] args){
      try {
        var assembly=Assembly.LoadFrom(args[0]);var controller=assembly.GetType("OpenComputerUseDesktop.FullAccessController");
        var ego=assembly.GetType("OpenComputerUseDesktop.EgoBackendPreference");
        var resolveTarget=ego.GetMethod("TryResolveMutationTarget",BindingFlags.Static|BindingFlags.NonPublic);
        var hasTarget=ego.GetMethod("HasMutationTarget",BindingFlags.Static|BindingFlags.NonPublic);
        var oldStateDir=Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
        try {
          Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR",null);
          var absent=resolveTarget.Invoke(null,new object[]{null,false});
          Check(!(bool)hasTarget.Invoke(null,new object[]{absent}),"null root unexpectedly allowed off mutation");
          var ready=resolveTarget.Invoke(null,new object[]{Path.GetDirectoryName(args[0]),false});
          Check((bool)hasTarget.Invoke(null,new object[]{ready}),"ready root did not allow off for unknown target");
        } finally { Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR",oldStateDir); }
        var save=ego.GetMethod("Save",BindingFlags.Static|BindingFlags.NonPublic);
        var enabled=ego.GetMethod("Enabled",BindingFlags.Static|BindingFlags.NonPublic,null,new[]{typeof(string),typeof(bool),typeof(string).MakeByRefType()},null);
        string pref=Path.Combine(Path.GetDirectoryName(args[0]),"fixture-ego.json");
        if(args.Length>1){save.Invoke(null,new object[]{pref,false,false,"ignored"});return 0;}
        var before=new object[]{pref,true,null};enabled.Invoke(null,before);
        using(var child=Process.Start(new ProcessStartInfo(Process.GetCurrentProcess().MainModule.FileName, "\""+args[0]+"\" close"){UseShellExecute=false,CreateNoWindow=true})){
          Check(child.WaitForExit(5000)&&child.ExitCode==0,"cross-process Ego close failed");
        }
        bool conflict=false;
        try{save.Invoke(null,new object[]{pref,true,true,before[2]});}
        catch(TargetInvocationException e){conflict=e.InnerException is InvalidOperationException;}
        Check(conflict,"stale Ego enable overwrote close");
        var after=new object[]{pref,true,null};Check(!(bool)enabled.Invoke(null,after),"Ego not disabled");
        save.Invoke(null,new object[]{pref,true,true,after[2]});
        Check((bool)enabled.Invoke(null,after),"fresh Ego enable rejected");
        save.Invoke(null,new object[]{pref,false,false,"stale"});
        Check(!(bool)enabled.Invoke(null,after),"unconditional Ego close rejected");
        var guarded=ego.GetMethod("SaveWithGuard",BindingFlags.Static|BindingFlags.NonPublic);
        int guardCalls=0; bool lateConflict=false;
        try { guarded.Invoke(null,new object[]{pref,true,true,after[2],new Func<bool>(()=>++guardCalls==1)}); }
        catch(TargetInvocationException e){lateConflict=e.InnerException is InvalidOperationException;}
        Check(lateConflict && guardCalls==2 && !(bool)enabled.Invoke(null,after),"obsolete intent committed after temporary write");
        Console.WriteLine("PASS Ego cross-process CAS");
        guard=controller.GetMethod("AcceptPortObservation",BindingFlags.Static|BindingFlags.NonPublic);
        modeType=assembly.GetType("OpenComputerUseDesktop.FullAccessMode");
        ui=Dispatcher.CurrentDispatcher;
        // The actual controller uses no endpoint in this fixture; its rejected
        // launch publisher must retire old false observations and notify even
        // when the already-Faulted mode/reason does not change.
        var controllerFixture=Activator.CreateInstance(controller,BindingFlags.Instance|BindingFlags.NonPublic,null,new object[]{ui,null},null);
        var cache=controller.GetField("portListeningCached",BindingFlags.Instance|BindingFlags.NonPublic);
        var observation=controller.GetField("portObservationTicks",BindingFlags.Instance|BindingFlags.NonPublic);
        var known=controller.GetProperty("PortStatusKnown",BindingFlags.Instance|BindingFlags.NonPublic);
        var listeningProp=controller.GetProperty("IsPortListening",BindingFlags.Instance|BindingFlags.NonPublic);
        var publish=controller.GetMethod("PublishRejectedLaunchProbe",BindingFlags.Instance|BindingFlags.NonPublic);
        int changes=0; EventHandler changed=(s,e)=>changes++;
        controller.GetEvent("Changed",BindingFlags.Instance|BindingFlags.NonPublic).GetAddMethod(true).Invoke(controllerFixture,new object[]{changed});
        foreach(bool? fresh in new bool?[]{null,null,true}){
          cache.SetValue(controllerFixture,(bool?)false); observation.SetValue(controllerFixture,Stopwatch.GetTimestamp());
          Check((bool)known.GetValue(controllerFixture,null),"fixture old false not known");
          publish.Invoke(controllerFixture,new object[]{fresh,Stopwatch.GetTimestamp()});
          Check((bool)known.GetValue(controllerFixture,null)==fresh.HasValue,"old false survived rejected launch");
          Check((bool)listeningProp.GetValue(controllerFixture,null)==(fresh==true),"fresh busy not published");
        }
        Check(changes==3,"repeated rejected launch did not notify UI");
        var timer=new DispatcherTimer(DispatcherPriority.Normal){Interval=TimeSpan.FromMilliseconds(20)};
        timer.Tick+=(s,e)=>ticks++;timer.Start();
        int startTicks=ticks;
        var waitForExit=ego.GetMethod("WaitForExitAsync",BindingFlags.Static|BindingFlags.NonPublic);
        int pendingDisable=1; bool disableFailed=false;
        SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext(ui));
        var exit=(Task<bool>)waitForExit.Invoke(null,new object[]{new Func<int>(()=>pendingDisable),new Func<bool>(()=>disableFailed)});
        Task waiting;
        using(var held=new FileStream(pref+".lock",FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite)){
          held.Lock(0,1);
          waiting=Task.Run(()=>save.Invoke(null,new object[]{pref,false,false,"ignored"}));
          Pump(()=>ticks-startTicks>=10,1000);
          Check(!waiting.IsCompleted && !exit.IsCompleted,"normal exit dropped contended disable");
          held.Unlock(0,1);
        }
        Pump(()=>waiting.IsCompleted,2000);Check(!waiting.IsFaulted,"contended disable failed");
        pendingDisable=0; Pump(()=>exit.IsCompleted,1000); Check(exit.Result,"completed disable did not permit exit");
        disableFailed=true;
        var failedExit=(Task<bool>)waitForExit.Invoke(null,new object[]{new Func<int>(()=>0),new Func<bool>(()=>disableFailed)});
        Check(failedExit.IsCompleted && !failedExit.Result,"failed disable permitted silent exit");
        Console.WriteLine("PASS preference contention dispatcher pulses="+(ticks-startTicks));
        var gate=new LatestReadRefresh<bool?>(a=>ui.BeginInvoke(DispatcherPriority.Background,a),TimeSpan.FromSeconds(2));
        owner=new object();mode=Mode("Launching");var first=owner;
        var watch=Stopwatch.StartNew();Request(gate,true);
        for(int x=0;x<50;x++)Request(gate,true);
        stopping=true;mode=Mode("Stopping");gate.Invalidate();
        Check(!Accept(first,Mode("Launching")),"accepted stopping callback");
        owner=null;mode=Mode("Idle");gate.Invalidate();Request(gate,true);
        owner=new object();stopping=false;mode=Mode("Launching");gate.Invalidate();Request(gate,null);
        for(int x=0;x<50;x++)Request(gate,null);
        Check(watch.ElapsedMilliseconds<200,"UI probe request blocked");
        Check(!Accept(first,Mode("Launching")),"accepted previous process");
        Check(!Accept(owner,Mode("Idle")),"accepted old mode");
        Pump(()=>accepted==1,2300);
        Check(!observed.HasValue&&maxLive==1&&reads==2&&ticks>=10,"unknown result or overlapping read");
        Request(gate,true);Pump(()=>accepted==2,1200);Check(observed==true,"fresh listener not delivered");
        Request(gate,true);closed=true;gate.Dispose();
        Check(!Accept(owner,mode),"closed guard");
        Pump(()=>!gate.IsRunning,1200);timer.Stop();
        Check(accepted==2&&live==0&&reads==4,"late close callback");
        Console.WriteLine("PASS port lifecycle pulses="+ticks+" reads="+reads+" maxLive="+maxLive);
        return 0;
      }catch(Exception e){Console.Error.WriteLine(e);return 1;}
    }
}
'''


class PortProbeTests(unittest.TestCase):
    def test_launch_stop_and_update_checks_retained(self):
        code = (ROOT / "desktop/FullAccessController.cs").read_text(encoding="utf-8-sig")
        start = code.split("internal void Start()", 1)[1].split("private void Sample", 1)[0]
        sample = code.split("private void Sample()", 1)[1].split("private int SafeExitCode", 1)[0]
        apply = code.split("private void ApplyPortObservation", 1)[1].split("private static bool Elevated", 1)[0]
        self.assertIn("if (launchPort != false)", start)
        self.assertIn("PublishRejectedLaunchProbe(launchPort, launchObservation)", start)
        self.assertIn("GetActiveTcpListeners()", code)
        self.assertNotIn("PortInUse()", sample)
        self.assertIn("RefreshPortListeningAsync()", sample)
        self.assertIn("owner.HasExited", apply)
        self.assertIn("StartTunnelSupervisor()", apply)
        self.assertIn("portProbe.Dispose()", code)
        self.assertIn("idlePortPoll.Start()", code)
        self.assertIn("idlePortPoll.Stop()", code)
        app = (ROOT / "desktop/DesktopApp.cs").read_text(encoding="utf-8-sig")
        self.assertIn("var locked = running || closing || portChecking", app)
        self.assertIn("fullAccess.CanStartEnvironment && !portUnknown", app)
        # The decorative radar signal stays gone, but the connection indicator keeps its
        # status feedback: breathing while connecting, one completion beat when connected.
        self.assertNotIn("lastFullSignal", app)
        self.assertNotIn("route.ShowSignal", app)
        self.assertNotIn("new RouteDrawing()", app)
        self.assertNotIn("UpdateBreathing(", app)
        self.assertIn("ApplyConnectionMotion(", app)
        self.assertIn("statusBreathing", app)
        self.assertIn("PlayConnectedFeedback(", app)
        self.assertIn("ReducedMotionEnabled()", app)
        closing = app.split("private async void OnClosing", 1)[1].split("private sealed class", 1)[0]
        self.assertLess(closing.index("Interlocked.Increment(ref egoMutationEpoch)"), closing.index("if (textBar != null)"))
        self.assertLess(closing.index("WaitForExitAsync"), closing.index("if (closeApproved ||"))
        self.assertIn("explicitExitRequested = false", closing)
        self.assertIn("closeApproved = false", closing)
        self.assertIn("egoMutationPending != 0 || egoDisableFailed", app)
        self.assertNotIn("DisposeTrayIcon", app.split("private void RequestExplicitExit",1)[1].split("internal void HandleSessionEnding",1)[0])
        ego = (ROOT / "desktop/EgoBackendSettings.cs").read_text(encoding="utf-8-sig")
        self.assertIn("Interlocked.Read(ref egoMutationEpoch) != modalIntent", ego)
        self.assertIn("egoFailedDisablePath", ego)
        self.assertIn("if (!EgoBackendPreference.HasMutationTarget(path)) { RenderUnknownEgo(); return; }", ego)
        self.assertIn("if (!enable && EgoBackendPreference.HasMutationTarget(path))", ego)
        self.assertIn("EgoBackendPreference.TryResolveMutationTarget(runtime.Root, false)", ego)
        self.assertIn("ReferenceEquals(currentOwner, observedOwner)", apply)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF dispatcher")
    def test_injected_350ms_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            app = folder / "OCU.exe"
            fixture = folder / "fixture.cs"
            exe = folder / "fixture.exe"
            build = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(ROOT / "desktop/build.ps1"), "-OutputPath", str(app)],
                capture_output=True, text=True, errors="replace", timeout=45)
            self.assertEqual(build.returncode,0,build.stdout+build.stderr)
            fixture.write_text(HARNESS,encoding="utf-8")
            compile = subprocess.run([str(CSC),"/nologo","/target:exe","/langversion:5","/platform:x64",
                f"/out:{exe}",f"/reference:{CSC.parent / 'WPF/WindowsBase.dll'}",
                str(ROOT / "desktop/LatestReadRefresh.cs"),str(fixture)],capture_output=True,text=True,errors="replace",timeout=20)
            self.assertEqual(compile.returncode,0,compile.stdout+compile.stderr)
            result = subprocess.run([str(exe),str(app)],capture_output=True,text=True,errors="replace",timeout=25)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn("PASS port lifecycle",result.stdout)
            self.assertIn("PASS Ego cross-process CAS",result.stdout)
            self.assertIn("PASS preference contention dispatcher pulses",result.stdout)
            print(result.stdout.strip())
