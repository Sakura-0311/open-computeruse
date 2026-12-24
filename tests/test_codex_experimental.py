"""Native Codex experimental protocol: synthetic child only, never real account/model."""
from __future__ import annotations
import os
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
HARNESS = r'''
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
using Json=System.Collections.Generic.Dictionary<string,object>;
namespace OpenComputerUseDesktop { internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port,out string token) { port=0;token="";return false; } } }
class Program {
    static JavaScriptSerializer js=new JavaScriptSerializer();
    static void Check(bool b,string s) {if(!b)throw new Exception(s);}
    static Json J(Json j,string k){return (Json)j[k];}
    static string S(Json j,string k){return Convert.ToString(j[k]);}
    static void Emit(object o){Console.WriteLine(js.Serialize(o));Console.Out.Flush();}
    static void Reply(Json req,object body){Emit(new Json{{"id",req["id"]},{"result",body}});}
    static int Fake(string scenario){
      if(scenario=="orphan"){Thread.Sleep(30000);return 0;}
      File.WriteAllText("fixture-spawned","yes");
      string line;int n=0;
      while((line=Console.ReadLine())!=null){
        var req=js.Deserialize<Json>(line);string method=S(req,"method");
        if(method=="initialize") {Reply(req,new{});}
        else if(method=="initialized"){}
        else if(method=="account/read"){n++; Reply(req,new {account=new {type=scenario=="api" || (scenario=="post-api"&&n>=3)?"apiKey":"chatgpt",email="fixture@example.invalid"}});}
        else if(method=="thread/start"){
          var p=J(req,"params");Check(S(p,"sandbox")=="read-only"&&S(p,"approvalPolicy")=="never"&&Object.Equals(p["ephemeral"],true),"thread controls");
          foreach(var k in new[]{"environments","dynamicTools","runtimeWorkspaceRoots","selectedCapabilityRoots"})Check(((IList)p[k]).Count==0,"empty "+k);
          Check(Object.Equals(J(p,"config")["features.shell_tool"],false),"shell off");
          Check(Object.Equals(J(p,"config")["features.hooks"],false),"hooks off");
          Reply(req,new {thread=new{id="fixture-thread"},modelProvider="openai",approvalPolicy="never",sandbox=new{type="readOnly",networkAccess=false}});
        }else if(method=="turn/start"){
          var p=J(req,"params");Check(S(p,"threadId")=="fixture-thread"&&J(p,"outputSchema").ContainsKey("required"),"structured request");
          Reply(req,new {turn=new{id="fixture-turn"}});
          if(scenario=="wait"){
              var desc=Process.Start(new ProcessStartInfo(System.Reflection.Assembly.GetExecutingAssembly().Location,"fake orphan"){UseShellExecute=false,CreateNoWindow=true});
              File.WriteAllText("fixture-descendant",desc.Id.ToString()); File.WriteAllText("fixture-waiting","yes");Thread.Sleep(30000);return 0;
          }
          if(scenario=="account-change"){Emit(new {method="account/updated",@params=new{authMode="apiKey"}});Thread.Sleep(30000);return 0;}
          if(scenario=="approval"){Emit(new Json{{"id",777},{"method","item/commandExecution/requestApproval"},{"params",new{}}});Thread.Sleep(30000);return 0;}
          if(scenario=="tool"){Emit(new {method="item/started",@params=new{threadId="fixture-thread",turnId="fixture-turn",item=new{type="commandExecution"}}});Thread.Sleep(30000);return 0;}
          string value=js.Serialize(new{result="{\"mode\":\"step\",\"candidate\":{\"invoke_element_ref\":\"fixture-button\"},\"speech\":\"fixture\"}"});
          Emit(new {method="item/completed",@params=new{threadId="fixture-thread",turnId="fixture-turn", item=new{type="agentMessage",text=value}}});
          var items=new object[]{new{type="agentMessage",text=value}};
          if(scenario=="final-tool")items=new object[]{new{type="commandExecution"}};
          if(scenario=="final-conflict")items=new object[]{new{type="agentMessage",text="contradictory"}};
          Emit(new {method="turn/completed",@params=new{threadId="fixture-thread",turn=new{id="fixture-turn",status="completed",items=items,itemsView="full"}}});
        }else throw new Exception("unexpected request");
      }
      return 0;
    }
    static Task<string> Run(PlannerSettings s,string scenario){
      var p=new ProcessStartInfo(System.Reflection.Assembly.GetExecutingAssembly().Location,"fake "+scenario){WorkingDirectory=Environment.CurrentDirectory,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true};
      return CodexExperimental.RunProtocol(s,p,Environment.CurrentDirectory,"fixed fixture","fixture text",CancellationToken.None,false);
    }
    static void Reject(Task<string> task,string key){
      try{task.GetAwaiter().GetResult();throw new Exception("request unexpectedly succeeded");}
      catch(PlannerConnectionException e){Check(e.ErrorKey==key,"wrong category: "+e.ErrorKey);}
    }
    static void Invalid(Action action){try{action();throw new Exception("invalid candidate accepted");}catch(InvalidDataException){}}
    static int Main(string[] args){
      try{
        if(args.Length>0 && args[0]=="fresh-off"){
            string reason;Check(CodexExperimental.CurrentGeneration()==null && PlannerSettings.ResolveEffective(out reason)==null && reason=="model_connection.codex_disabled","fresh process resurrected consent");
            Console.WriteLine("fresh process OFF");return 0;
        }
        if(args.Length>0)return Fake(args[1]);
        string failure;Check(CodexExperimental.CurrentGeneration()==null&&PlannerSettings.ResolveEffective(out failure)==null,"default OFF");
        var s=new PlannerSettings{Provider=6,Model="Codex",Endpoint="",Key="",Pixels=false,CodexGeneration=Guid.NewGuid().ToString("N")};
        Reject(Run(s,"good"),"model_connection.codex_disabled");
        Check(!File.Exists("fixture-spawned"),"OFF spawned child");
        s.CodexGeneration=CodexExperimental.Enable();s.SaveLocal();
        s=PlannerSettings.ResolveEffective(out failure);Check(s!=null&&s.IsNativeCodex&&!s.Pixels&&s.Key=="","native route");
        var read=Run(s,"good").GetAwaiter().GetResult();
        var plan=CodexExperimental.ValidateTurn(read);Check(plan.Mode=="step"&&plan.CandidateJson.Contains("fixture-button")&&plan.CandidateJson.Contains("invoke_element_ref"),"typed semantic proposal");
        // A native result is still only a candidate: no desktop side-effect occurs here.
        Invalid(()=>CodexExperimental.ValidateCandidate("{\"click\":[1,2]}"));
        Invalid(()=>CodexExperimental.ValidateCandidate("{\"element_ref\":\"x\",\"element_ref\":\"y\"}"));
        Check(CodexExperimental.ValidateCandidate("{\"invoke_element_ref\":\"x\"}").Contains("invoke_element_ref"), "semantic candidate shared host parser");
        Invalid(()=>CodexExperimental.ValidateCandidate("{\"invoke_element_ref\":\"x\",\"element_ref\":\"y\"}"));
        Invalid(()=>CodexExperimental.ValidateCandidate("{\"invoke_element_ref\":42}"));
        Invalid(()=>CodexExperimental.ValidateTurn("{\"mode\":\"step\",\"candidate\":{\"element_ref\":\"x\",\"key\":\"enter\"}}"));
        Reject(Run(s,"api"),"model_connection.codex_login");
        Reject(Run(s,"approval"),"model_connection.codex_protocol");
        Reject(Run(s,"tool"),"model_connection.codex_protocol");
        Reject(Run(s,"account-change"),"model_connection.codex_protocol");
        Reject(Run(s,"final-tool"),"model_connection.codex_protocol");
        Reject(Run(s,"final-conflict"),"model_connection.codex_protocol");
        Reject(Run(s,"post-api"),"model_connection.codex_login");
        var run=Run(s,"wait");
        for(int i=0;i<100&&!File.Exists("fixture-waiting");i++)Thread.Sleep(50);
        Check(File.Exists("fixture-waiting"),"wait child not reached");
        var watch=Stopwatch.StartNew();CodexExperimental.Disable();
        Reject(run,"model_connection.codex_disabled");
        Check(watch.ElapsedMilliseconds<2500,"revocation timeout");
        int pid=Int32.Parse(File.ReadAllText("fixture-descendant"));try{using(var desc=Process.GetProcessById(pid)){Check(desc.WaitForExit(1500),"descendant escaped job");}}catch(ArgumentException){}
        Check(PlannerSettings.ResolveEffective(out failure)==null&&failure=="model_connection.codex_disabled","no fallback");
        string generation=CodexExperimental.Enable();
        Check(generation!=s.CodexGeneration,"generation rotation");
        Reject(Run(s,"good"),"model_connection.codex_disabled");
        // Lock the actual consent file so File.Delete fails. The registry tombstone
        // must remain enough to deny the old route after process restart.
        s.CodexGeneration=generation;s.SaveLocal();
        string consent=Path.Combine(Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR"),"native-codex-consent.dpapi");
        using(var locked=new FileStream(consent,FileMode.Open,FileAccess.Read,FileShare.Read))CodexExperimental.Disable();
        Check(File.Exists(consent),"fixture did not prevent deletion");
        using(var key=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(CodexExperimental.ConsentRegistryPath))
          Check(Convert.ToString(key.GetValue("Generation"))=="revoked","durable tombstone");
        var freshStart=new ProcessStartInfo(System.Reflection.Assembly.GetExecutingAssembly().Location,"fresh-off") {UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
        using(var fresh=Process.Start(freshStart)){
          Check(fresh.WaitForExit(5000)&&fresh.ExitCode==0&&fresh.StandardOutput.ReadToEnd().Contains("fresh process OFF"),"fresh process did not reject locked consent");
        }
        File.Delete(consent);
        Console.WriteLine("native Codex fixture OK");return 0;
      }catch(Exception e){Console.Error.WriteLine(e.GetType().Name+": "+e.Message);return 1;}
    }
}
'''
class CodexExperimentalTests(unittest.TestCase):
    @unittest.skipUnless(os.name=="nt" and CSC.exists(),"Windows C# harness")
    def test_protocol_and_revocation_with_fake_child(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp); exe=path/"Fixture.exe"; code=path/"Fixture.cs"; state=path/"state";state.mkdir()
            code.write_text(HARNESS,encoding="utf-8")
            cmd=[str(CSC),"/nologo","/target:exe","/platform:x64","/langversion:5","/codepage:65001",f"/out:{exe}",*[f"/reference:{CSC.parent / n}" for n in ("System.Net.Http.dll","System.Security.dll","System.Web.Extensions.dll")],str(code),str(ROOT/"desktop/AppPaths.cs"),str(ROOT/"desktop/TextPlanner.cs"),str(ROOT/"desktop/AcpAgentClient.cs"),str(ROOT/"desktop/CandidateUnicode.cs"),str(ROOT/"desktop/DshHostClient.cs")]
            result=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            env=dict(os.environ,GEMINI_MCP_STATE_DIR=str(state))
            import winreg
            marker=chr(92).join(("Software","OpenComputerUse","ExperimentalNativeCodex",hashlib.sha256(str(state.resolve()).rstrip(chr(92)+"/").upper().encode("utf-8")).hexdigest().upper()))
            try:
                result=subprocess.run([str(exe)],env=env,cwd=tmp,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=35)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn("native Codex fixture OK",result.stdout)
            finally:
                try: winreg.DeleteKey(winreg.HKEY_CURRENT_USER,marker)
                except FileNotFoundError: pass
    def test_experimental_is_bounded_and_not_automatic(self):
        code=(ROOT/"desktop/TextPlanner.cs").read_text(encoding="utf-8")
        native=code[code.index("internal static class CodexExperimental"):]
        for forbidden in ("config/read","mcpServerStatus/list","mcp list","auth.json","OPENAI_API_KEY"):
            self.assertNotIn(forbidden,native)
        self.assertIn("p.EnvironmentVariables.Clear()",native)
        self.assertIn('Str(Obj(account,"account"),"type") != "chatgpt"',native)
        self.assertIn('environments = new object[0]',native)
        self.assertIn('dynamicTools = new object[0]',native)
        self.assertIn('JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE',native)
        self.assertLess(native.index('AssignProcessToJobObject(job,process)'),native.index('ResumeThread(pi.Thread)'))
        self.assertLess(native.index('QueryFullProcessImageNameW(process,1'),native.index('ResumeThread(pi.Thread)'))
        self.assertIn('SelectedCapabilityRoots'.lower(),native.lower())
        ui=(ROOT/"desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        self.assertIn("MessageBoxResult.No",ui)
        self.assertIn("CodexExperimental.Disable()",ui)
