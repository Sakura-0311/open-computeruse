using System;
using System.IO;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string,object>;
namespace OpenComputerUseDesktop {
    internal enum LocalAgentConfigState { NotConfigured, ConfiguredUnverified, Connected, ConfigError }
    internal enum LocalAgentKind { Codex }
    internal sealed class LocalAgentDescriptor { internal LocalAgentKind Kind = LocalAgentKind.Codex; internal string DisplayName; internal LocalAgentConfigState State; }
    internal static class I18n { internal static string T(string k) { return k; } internal static string F(string k, params object[] a) { return k; } }
    internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port, out string bearer) { port=0; bearer=""; return false; } }
}
internal static class AcpTextPlannerFixture {
    static JavaScriptSerializer J = new JavaScriptSerializer();
    static Json O(params object[] a) { var d=new Json(); for(int i=0;i<a.Length;i+=2)d.Add((string)a[i],a[i+1]);return d; }
    static void Check(bool ok,string label) { if(!ok) throw new Exception(label); }
    static Json R(){return J.Deserialize<Json>(Console.ReadLine());}
    static void W(Json d){Console.WriteLine(J.Serialize(d));Console.Out.Flush();}
    static void Result(int id,Json data){W(O("jsonrpc","2.0","id",id,"result",data));}
    static int Child(string mode) {
        var init=R();Check((string)init["method"]=="initialize","init");
        Check(Environment.GetEnvironmentVariable("OCU_QA_FAKE_SECRET")==null,"secret inherited");
        Result(1,O("protocolVersion",1));
        var session=R();var p=(Json)session["params"];
        Check((string)session["method"]=="session/new" && ((System.Collections.IList)p["mcpServers"]).Count==0,"unexpected MCP");
        Check((string)p["cwd"]==Environment.CurrentDirectory && Directory.GetFileSystemEntries(Environment.CurrentDirectory).Length==0,"nonempty cwd");
        Result(2,O("sessionId","integration"));
        var prompt=R();Check((string)prompt["method"]=="session/prompt","prompt");
        var pp=(Json)prompt["params"];var parts=(System.Collections.IList)pp["prompt"];
        Check(parts.Count==1 && ((Json)parts[0])["text"].ToString().Contains("fixture-control"),"missing synthetic control");
        if(mode=="tool"){
            W(O("jsonrpc","2.0","id",10,"method","session/request_permission","params",O("sessionId","integration")));
            var denial=R();Check((string)((Json)((Json)denial["result"])["outcome"])["outcome"]=="cancelled","permission granted");
            return 0;
        }
        if(mode=="stall"){
            File.WriteAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"prompt-arrived"),"yes");
            Thread.Sleep(20000);return 0;
        }
        string answer=mode=="valid"?"{\"element_ref\":\"fixture-control\"}":mode=="extra"?"{\"element_ref\":\"fixture-control\",\"key\":\"enter\"}":mode=="invalid"?"{\"shell\":\"no\"}":mode=="turn"?"{\"mode\":\"step\",\"speech\":\"Next\",\"candidate\":{\"element_ref\":\"fixture-control\"}}":mode=="turnbad"?"{\"mode\":\"answer\",\"speech\":\"No\",\"candidate\":{\"element_ref\":\"fixture-control\"}}":"Fixture answer.";
        W(O("jsonrpc","2.0","method","session/update","params",O("sessionId","integration","update",O("sessionUpdate","agent_message_chunk","content",O("type","text","text",answer)))));
        Result(3,O("stopReason","end_turn"));Console.ReadLine();return 0;
    }
    static PlannerSettings Bind(string name) {
        PlannerSettings.ClearLocked();
        string path=Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),name+".exe");
        bool priorConsentRevoked; var saved=PlannerSettings.SaveAcpLocal(PlannerSettings.ReadLocal(),"custom",path,AcpAgentClient.Fingerprint(path),out priorConsentRevoked); Check(priorConsentRevoked,"synthetic previous consent cleanup");
        string failure;var effective=PlannerSettings.ResolveEffective(out failure);
        Check(effective!=null && effective.IsAcp && effective.PlannerId==saved.PlannerId,"effective binding");
        return effective;
    }
    static void Reject(Action action,string name){try{action();}catch(Exception e){if(e is InvalidDataException || e is PlannerConnectionException || e is OperationCanceledException || (name=="tool" && e.GetType().Name=="ProtocolFailure" && e.Message=="ACP: agent requested client activity")){Console.WriteLine("PASS rejected "+name);return;}throw;}throw new Exception("accepted "+name);}
    public static int Main(string[] args) {
        string mode=Path.GetFileNameWithoutExtension(Assembly.GetExecutingAssembly().Location);
        try {
            if(mode!="AcpTextPlannerFixture")return Child(mode);
            string state=Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            Check(!String.IsNullOrEmpty(state) && File.Exists(Path.Combine(state,"synthetic.marker")) && AppPaths.GetUserDataDir()==state,"fixture state required");
            Environment.SetEnvironmentVariable("OCU_QA_FAKE_SECRET","synthetic-no-forward");
            var view=O("title","Synthetic target","controls",new object[]{O("ref","fixture-control","name","Show details")});
            var valid=Bind("valid");
            Check(TextPlanner.Plan(valid,"fixture-control",view,CancellationToken.None).GetAwaiter().GetResult()=="{\"element_ref\":\"fixture-control\"}","candidate");
            valid.SaveLocked();string failure;var locked=PlannerSettings.ResolveEffective(out failure);
            Check(locked!=null && locked.IsAcp && PlannerSettings.AcpEffectiveAllowed(locked),"effective lock");
            Check(TextPlanner.Plan(locked,"fixture-control",view,CancellationToken.None).GetAwaiter().GetResult()=="{\"element_ref\":\"fixture-control\"}","locked candidate");
            Console.WriteLine("PASS persisted selection and lock");
            foreach(string bad in new[]{"extra","invalid","tool"}){var selected=Bind(bad);Reject(()=>TextPlanner.Plan(selected,"fixture-control",view,CancellationToken.None).GetAwaiter().GetResult(),bad);}
            var turn=Bind("turn");var result=TextPlanner.PlanNextStep(turn,"fixture-control",view,null,null,CancellationToken.None).GetAwaiter().GetResult();Check(result.Mode=="step" && result.CandidateJson=="{\"element_ref\":\"fixture-control\"}","turn");
            Console.WriteLine("PASS strict turn");
            var turnbad=Bind("turnbad");Reject(()=>TextPlanner.PlanNextStep(turnbad,"fixture-control",view,null,null,CancellationToken.None).GetAwaiter().GetResult(),"turnbad");
            var answer=Bind("answer");Check(TextPlanner.AnswerStream(answer,"fixture-control",view,null,null,CancellationToken.None).GetAwaiter().GetResult()=="Fixture answer.","answer");
            Console.WriteLine("PASS answer");
            var stall=Bind("stall");var pending=TextPlanner.Plan(stall,"fixture-control",view,CancellationToken.None);
            string marker=Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"prompt-arrived");
            Check(SpinWait.SpinUntil(()=>File.Exists(marker),5000),"child prompt not received");
            PlannerSettings.ClearLocal();
            Reject(()=>pending.GetAwaiter().GetResult(),"revoked in flight");
            Check(!PlannerSettings.AcpEffectiveAllowed(stall),"revoked route still effective");
            return 0;
        } catch(Exception ex){Console.Error.WriteLine(ex);return 1;}
    }
}
