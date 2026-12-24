"""Isolated Windows model resolution and actual loopback planning regression."""
from __future__ import annotations
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
HARNESS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string, object>;
namespace OpenComputerUseDesktop { internal enum LocalAgentConfigState { NotConfigured, ConfiguredUnverified, Connected, ConfigError } internal enum LocalAgentKind { Codex } internal sealed class LocalAgentDescriptor { internal LocalAgentKind Kind = LocalAgentKind.Codex; internal string DisplayName; internal LocalAgentConfigState State; } internal static class DesktopView { internal static bool TryReadHubEndpoint(out int port, out string bearer) { port=0; bearer=""; return false; } } }
class Program
{
    static void Check(bool value, string where) { if (!value) throw new Exception(where); }
    static PlannerSettings Model(string model, string endpoint) { return new PlannerSettings { Provider=4, Model=model, Endpoint=endpoint, Key="sk-fake-local-only", Pixels=false }; }
    static Task Serve(HttpListener listener, string response, Action<HttpListenerRequest,string> check, string contentType="application/json")
    {
        return Task.Run(delegate {
            var ctx=listener.GetContext();
            try {
                string body=new StreamReader(ctx.Request.InputStream).ReadToEnd();
                check(ctx.Request,body);
                byte[] data=Encoding.UTF8.GetBytes(response);
                ctx.Response.ContentType=contentType;
                ctx.Response.OutputStream.Write(data,0,data.Length);
            } finally { ctx.Response.Close(); }
        });
    }
    // A synthetic stream with no EOF. A DONE marker has to terminate the
    // reader without needing to wait for the peer to close its body.
    sealed class OpenBody : MemoryStream {
        public OpenBody(string text) : base(Encoding.UTF8.GetBytes(text)) {}
        public override async Task<int> ReadAsync(byte[] bytes,int offset,int count,CancellationToken token) {
            if(Position < Length) return await base.ReadAsync(bytes,offset,Math.Min(count,7),token);
            await Task.Delay(Timeout.Infinite,token);return 0;
        }
    }
    static void CheckStreamingBoundaries() {
        string hello="data: {\"choices\":[{\"delta\":{\"content\":\"Hello!\"}}]}\r\n\r\n";
        using(var life=new CancellationTokenSource(1000))
        using(var body=new OpenBody(hello+"data: [DONE]\n")) {
            Check(TextPlanner.ReadAnswerSse(body,null,life.Token).GetAwaiter().GetResult()=="Hello!","DONE without EOF");
            Check(!life.IsCancellationRequested,"DONE returned before timeout");
        }
        using(var body=new MemoryStream(Encoding.UTF8.GetBytes(hello+"data: [DONE]\n"+hello)))
            Check(TextPlanner.ReadAnswerSse(body,null,CancellationToken.None).GetAwaiter().GetResult()=="Hello!","ignore trailing content after DONE");
        using(var body=new MemoryStream(new byte[128])) {
            try{TextPlanner.ReadAnswerSse(body,null,CancellationToken.None,32).GetAwaiter().GetResult();throw new Exception("oversize unterminated line accepted");}
            catch(InvalidDataException){}
        }
        using(var life=new CancellationTokenSource(100))using(var body=new OpenBody(hello)) {
            try{TextPlanner.ReadAnswerSse(body,null,life.Token).GetAwaiter().GetResult();throw new Exception("stalled stream returned");}
            catch(OperationCanceledException){}
        }
        using(var body=new MemoryStream(Encoding.UTF8.GetBytes("data: {\"choices\":[{\"delta\":{\"content\":\""+new string('x',128*1024+1)+"\"}}]}\n"))) {
            try{TextPlanner.ReadAnswerSse(body,null,CancellationToken.None).GetAwaiter().GetResult();throw new Exception("oversize answer accepted");}
            catch(InvalidDataException){}
        }
    }
    static string Completion(string content)
    {
        return new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(new { choices=new[]{new {message=new {content=content},finish_reason="stop"}}});
    }
    static void CheckPromptLanguage(string body, string locale)
    {
        var parsed = new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Json>(body);
        var messages=(System.Collections.IList)parsed["messages"];
        string systemPrompt=(string)((Json)messages[0])["content"];
        Check(systemPrompt.Contains(locale)&&systemPrompt.Contains("language of the user")&&!systemPrompt.Contains("Chinese"),"task/UI language prompt");
        Check(!System.Text.RegularExpressions.Regex.IsMatch(systemPrompt,@"[\u3400-\u9fff]"),"Chinese glyph leaked into non-Chinese system prompt");
    }
    static string CompletionEnvelope(string content, object toolCalls, object functionCall, string finishReason)
    {
        return new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(new {choices=new[]{new {message=new {content=content,tool_calls=toolCalls,function_call=functionCall},finish_reason=finishReason}}});
    }
    static PlannerSettings Effective(string model, string source) { string error; var value=PlannerSettings.ResolveEffective(out error); Check(value!=null && value.Model==model && value.ResolvedSource==source && String.IsNullOrEmpty(error),"priority "+source); return value; }
    static int Main(string[] args) {
        try {
            CheckStreamingBoundaries();
            var folder=Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            if (args.Length>0 && args[0]=="restart") { Check(Effective("default", "default").Key=="sk-fake-local-only", "DPAPI restart"); Console.WriteLine("restart OK"); return 0; }
            var capabilities=AgentPlannerCapability.FromExistingDetection(new[]{new LocalAgentDescriptor{DisplayName="First",State=LocalAgentConfigState.Connected},new LocalAgentDescriptor{DisplayName="Second",State=LocalAgentConfigState.ConfiguredUnverified},new LocalAgentDescriptor{DisplayName="Third",State=LocalAgentConfigState.NotConfigured}}); Check(capabilities.Count==3 && !capabilities[0].CanRunDirect && !capabilities[1].CanRunDirect && !capabilities[0].SupportsNativeAudio && capabilities[0].CanGuidePairing && capabilities[1].CanGuidePairing && capabilities[2].CanGuidePairing,"no detected provider automatically becomes direct planner");
            string error; Check(PlannerSettings.ResolveEffective(out error)==null && error=="model_connection.disconnected", "default off");
            string acpExe = System.Reflection.Assembly.GetExecutingAssembly().Location;
            string acpSha = AcpAgentClient.Fingerprint(acpExe);
            Check(acpSha != null && AcpAgentClient.ValidRoute("custom",acpExe,acpSha),"synthetic native executable fingerprint");
            var unconfirmed = new PlannerSettings{ Provider=8, Model="ACP", AcpKind="custom", AcpExecutable=acpExe, AcpSha=acpSha, AcpConsentId=Guid.NewGuid().ToString("N") };
            try { unconfirmed.SaveLocal(); throw new Exception("unguarded ACP save"); } catch(InvalidDataException){}
            bool cleanup; var acp = PlannerSettings.SaveAcpLocal(PlannerSettings.ReadLocal(),"custom",acpExe,acpSha,out cleanup); Check(cleanup,"no cleanup needed");
            Check(acp.IsAcp && !acp.Pixels && !acp.SupportsDirectAgentAudio && PlannerSettings.AcpEffectiveAllowed(acp),"confirmed ACP local route");
            Check(acp.DisplayModel.IndexOf(acpExe,StringComparison.Ordinal)<0,"ACP executable path masked");
            try { acp.Save(); throw new Exception("ACP default save accepted"); } catch(InvalidDataException){}
            var acpLock=Effective("ACP","local"); acpLock.SaveLocked();
            Check(PlannerSettings.AcpEffectiveAllowed(Effective("ACP","locked")),"ACP matching lock");
            var stale=PlannerSettings.ReadLocal();
            var preserved=PlannerSettings.SaveAcpLocal(stale,"custom",acpExe,acpSha,out cleanup);
            Check(preserved.PlannerId==stale.PlannerId && preserved.AcpConsentId==stale.AcpConsentId && PlannerSettings.AcpEffectiveAllowed(Effective("ACP","locked")),"unchanged consent and lock preserved");
            var alternate=Path.Combine(folder,"alternate.exe"); File.Copy(acpExe,alternate);
            var rebound=PlannerSettings.SaveAcpLocal(stale,"custom",alternate,AcpAgentClient.Fingerprint(alternate),out cleanup);
            try { PlannerSettings.ClearLocalExpected(stale); throw new Exception("stale clear accepted"); } catch(PlannerConnectionException){}
            Check(PlannerSettings.ResolveEffective(out error)==null && !PlannerSettings.AcpEffectiveAllowed(acp),"stale lock fails closed");
            PlannerSettings.ClearLocked(); Check(PlannerSettings.AcpEffectiveAllowed(rebound),"new consent active");
            PlannerSettings.ClearLocalExpected(rebound); Check(!PlannerSettings.AcpEffectiveAllowed(rebound) && PlannerSettings.ResolveEffective(out error)==null,"revoke blocks immediately");
            // Separate synthetic node.exe is fingerprinted only, never executed.
            var entry = Path.Combine(folder,"fixture.js"); File.WriteAllText(entry,"// synthetic ACP entry");
            var node = Path.Combine(Path.GetDirectoryName(acpExe),"node.exe");
            var entrySha=AcpAgentClient.FingerprintEntrypoint(entry); var nodeSha=AcpAgentClient.FingerprintNode(node);
            Check(entrySha!=null && nodeSha!=null,"dual pin fixture");
            var js = PlannerSettings.SaveAcpLocal(PlannerSettings.ReadLocal(),"custom",entry,entrySha,out cleanup,node,nodeSha);
            Check(js.Valid() && PlannerSettings.AcpEffectiveAllowed(js) && PlannerSettings.ReadLocal().AcpNodeSha==nodeSha,"persistent dual pin");
            using (var deniedRead=new FileStream(entry,FileMode.Open,FileAccess.Read,FileShare.None)) {
                Check(js.Valid() && PlannerSettings.SameRoute(js,Effective("ACP","local")) && !js.FullAcpValid(),"idle uses metadata and cannot acquire content read");
                Check(!TextPlanner.TestConnection(js,CancellationToken.None).GetAwaiter().GetResult().Ok,"probe refuses unavailable content");
            }
            var originalTime=File.GetLastWriteTimeUtc(entry); var originalBytes=File.ReadAllBytes(entry); originalBytes[3]=(byte)'X';
            File.WriteAllBytes(entry,originalBytes); File.SetLastWriteTimeUtc(entry,originalTime);
            Check(js.Valid() && !js.FullAcpValid(),"same metadata content mutation requires full pin proof");
            try { TextPlanner.Plan(js,"synthetic test",new Json{{"controls",new object[0]}},CancellationToken.None).GetAwaiter().GetResult(); throw new Exception("mutated script allowed planning"); }
            catch(PlannerConnectionException ex) { Check(ex.ErrorKey=="model_connection.acp_unavailable","mutated script refused before launch"); }
            File.AppendAllText(entry,"// changed"); Check(!js.Valid() && PlannerSettings.ResolveEffective(out error)==null,"changed metadata fails closed");
            PlannerSettings.ClearLocalExpected(js); Check(!PlannerSettings.AcpEffectiveAllowed(js),"changed script revocation");
            // Synthetic prior DSH stored route, injected cleanup failure: no HKCU or host access.
            var syntheticDsh=new PlannerSettings {Provider=7,PlannerId=Guid.NewGuid().ToString("N"),Model="DSH Host"};
            var localPath=Path.Combine(folder,"local-model-connection.dpapi");
            var packed=System.Security.Cryptography.ProtectedData.Protect(Encoding.UTF8.GetBytes(new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(syntheticDsh)),null,System.Security.Cryptography.DataProtectionScope.CurrentUser);
            File.WriteAllBytes(localPath,packed);
            var replacedDsh=PlannerSettings.SaveAcpLocalCore(syntheticDsh,"custom",acpExe,acpSha,out cleanup,null,null,()=>{throw new PlannerConnectionException("dsh.revoke_failed");});
            Check(!cleanup && PlannerSettings.AcpEffectiveAllowed(replacedDsh),"cleanup warning while confirmed ACP commit survives");
            PlannerSettings.ClearLocalExpected(replacedDsh);
            // Ask the OS for a free loopback socket instead of guessing in a range
            // that can overlap Windows dynamic exclusions. Retry only the bind race.
            HttpListener listener=null; string prefix=null; HttpListenerException lastBind=null;
            for (int attempt=0; attempt<12; attempt++) {
                var probe=new System.Net.Sockets.TcpListener(IPAddress.Loopback,0); probe.Start();
                int port=((IPEndPoint)probe.LocalEndpoint).Port; probe.Stop();
                var candidate=new HttpListener();
                string address="http://127.0.0.1:"+port+"/";
                candidate.Prefixes.Add(address);
                try { candidate.Start(); listener=candidate; prefix=address; break; }
                catch (HttpListenerException ex) {
                    candidate.Close(); lastBind=ex;
                    if (ex.NativeErrorCode!=32 && ex.NativeErrorCode!=10048 && ex.NativeErrorCode!=5) throw;
                }
            }
            if (listener==null) throw lastBind ?? new HttpListenerException();
            try {
                string endpoint=prefix+"v1/chat/completions"; var local=Model("local-one",endpoint); local.SaveLocal();
                var first=Effective("local-one","local"); Check(first.PlannerId==local.PlannerId,"local id");
                local.SaveLocal(); Check(local.PlannerId==first.PlannerId,"no-op id changes");
                var task=Task.Run(delegate { var ctx=listener.GetContext(); string body=new StreamReader(ctx.Request.InputStream).ReadToEnd(); Check(body.Contains("local-one") && ctx.Request.Headers["Authorization"]=="Bearer sk-fake-local-only", "actual planner routing"); byte[] data=Encoding.UTF8.GetBytes("{\"choices\":[{\"message\":{\"content\":\"{\\\"mode\\\":\\\"answer\\\",\\\"speech\\\":\\\"ok\\\"}\"}}]}"); ctx.Response.ContentType="application/json"; ctx.Response.OutputStream.Write(data,0,data.Length); ctx.Response.Close(); });
                var view=new Json { {"controls",new object[0]} }; var plan=TextPlanner.PlanNextStep(first,"fixture task",view,null,null,CancellationToken.None).GetAwaiter().GetResult(); task.GetAwaiter().GetResult(); Check(plan.Mode=="answer" && plan.Speech=="ok","real loopback plan");
                local.Model="local-two"; local.SaveLocal(); var second=Effective("local-two","local"); Check(!PlannerSettings.SameRoute(first,second),"rotated route id");
                PlannerSettings.ClearLocal(); Check(PlannerSettings.ResolveEffective(out error)==null && error=="model_connection.disconnected","disconnect no fallback"); local.SaveLocal();
                var def=Model("default",endpoint); def.Save(); var defaultRoute=Effective("default","default");
                local.Model="local-three"; local.SaveLocal(); Check(PlannerSettings.SameRoute(defaultRoute,Effective("default","default")),"default pinned despite local edit");
                var noKey=Model("no-key", "http://localhost:"+new Uri(prefix).Port+"/chat/completions"); noKey.Provider=4; noKey.Key="";
                Check(noKey.Valid() && noKey.RequestUri().Host=="127.0.0.1", "custom loopback without key");
                // Poison default proxy inside this fixture process only. All four
                // model paths must still reach loopback without an empty Bearer.
                IWebProxy previousProxy=WebRequest.DefaultWebProxy;
                WebRequest.DefaultWebProxy=new WebProxy("http://127.0.0.1:1",false);
                try {
                    string reply=Completion("{\"mode\":\"answer\",\"speech\":\"Hallo\"}");
                    Action<HttpListenerRequest,string> noAuth=(req,body)=>Check(String.IsNullOrEmpty(req.Headers["Authorization"]), "loopback sends no empty bearer");
                    var probeTask=Serve(listener,reply,noAuth);
                    Check(TextPlanner.TestConnection(noKey,CancellationToken.None).GetAwaiter().GetResult().Ok,"no-key probe");probeTask.GetAwaiter().GetResult();
                    var planTask=Serve(listener,reply,(req,body)=>{noAuth(req,body);CheckPromptLanguage(body,"de-DE");});
                    var noKeyPlan=TextPlanner.PlanNextStep(noKey,"Bitte zeige die Seite",view,null,null,CancellationToken.None,"de-DE").GetAwaiter().GetResult();
                    planTask.GetAwaiter().GetResult();Check(noKeyPlan.Speech=="Hallo","no-key German plan");
                    string zoomReply=Completion("{\"mode\":\"step\",\"candidate\":{\"element_ref\":\"fixture\"},\"speech\":\"Found\"}");
                    var zoomTask=Serve(listener,zoomReply,(req,body)=>{noAuth(req,body);CheckPromptLanguage(body,"en-US");});
                    var zoom=TextPlanner.RelocateInZoom(noKey,"Find the button","button",view,new[]{0,0,1000,1000},CancellationToken.None,"en-US").GetAwaiter().GetResult();
                    zoomTask.GetAwaiter().GetResult();Check(zoom.Mode=="step"&&zoom.Speech=="Found","no-key English zoom");
                    var streamTask=Serve(listener,"data: {\"choices\":[{\"delta\":{\"content\":\"Hello!\"}}]}\n\ndata: [DONE]\n\n",(req,body)=>{noAuth(req,body);CheckPromptLanguage(body,"en-US");},"text/event-stream");
                    Check(TextPlanner.AnswerStream(noKey,"Hello?",view,null,null,CancellationToken.None,"en-US").GetAwaiter().GetResult()=="Hello!","no-key stream");streamTask.GetAwaiter().GetResult();
                    foreach(string bad in new[]{"{\"choices\":[]}","{\"choices\":[{}]}",Completion(""),Completion("plain text"),Completion("{\"mode\":\"answer\",\"speech\":\"\"}"),"{not-json"}) {
                        var badTask=Serve(listener,bad,noAuth);
                        var check=TextPlanner.TestConnection(noKey,CancellationToken.None).GetAwaiter().GetResult();badTask.GetAwaiter().GetResult();
                        Check(!check.Ok&&check.MessageKey=="model_connection.invalid_response","malformed probe response rejected: "+bad);
                    }
                    string answer="{\"mode\":\"answer\",\"speech\":\"Hello\"}";
                    string fenced="```json\n"+answer+"\n```";
                    foreach(string accepted in new[]{CompletionEnvelope(fenced,null,null,"stop"),CompletionEnvelope(answer,new object[0],null,"stop"),
                        new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(new{choices=new[]{new{message=new{content=answer}}}})}) {
                        var ptask=Serve(listener,accepted,noAuth);Check(TextPlanner.TestConnection(noKey,CancellationToken.None).GetAwaiter().GetResult().Ok,"valid completion probe");ptask.GetAwaiter().GetResult();
                        var atask=Serve(listener,accepted,noAuth);Check(TextPlanner.PlanNextStep(noKey,"Hello",view,null,null,CancellationToken.None,"en-US").GetAwaiter().GetResult().Mode=="answer","same actual completion accepted");atask.GetAwaiter().GetResult();
                    }
                    foreach(string deniedCompletion in new[]{CompletionEnvelope(answer,new[]{new{id="fixture-call"}},null,"stop"),CompletionEnvelope(answer,null,new{name="fixture-fn"},"stop"),
                        CompletionEnvelope(answer,null,null,"length"),CompletionEnvelope(answer,null,null,null),CompletionEnvelope("{\"mode\":\"answer\",\"speech\":\"\"}",null,null,"stop")}) {
                        var ptask=Serve(listener,deniedCompletion,noAuth);Check(!TextPlanner.TestConnection(noKey,CancellationToken.None).GetAwaiter().GetResult().Ok,"bad completion probe rejected");ptask.GetAwaiter().GetResult();
                        var atask=Serve(listener,deniedCompletion,noAuth);
                        try {TextPlanner.PlanNextStep(noKey,"Hello",view,null,null,CancellationToken.None,"en-US").GetAwaiter().GetResult();throw new Exception("bad completion actual accepted");}
                        catch(InvalidDataException){}atask.GetAwaiter().GetResult();
                    }
                } finally { WebRequest.DefaultWebProxy=previousProxy; }
                var badEndpoint=Model("bad","http://192.168.0.1/chat/completions"); badEndpoint.Provider=4; Check(!badEndpoint.Valid(),"non-loopback HTTP rejected");
                badEndpoint.Endpoint="http://localhost.example.test/chat/completions"; Check(!badEndpoint.Valid(),"suffix spoof rejected");
                badEndpoint.Endpoint="https://api.example.test/chat/completions"; badEndpoint.Key=""; Check(!badEndpoint.Valid(),"public HTTPS requires key");
                var locked=Model("locked",endpoint); locked.SaveLocked(); Effective("locked","locked");
                def.Model="default"; def.Save(); Effective("locked","locked");
                PlannerSettings.ClearLocked(); Effective("default","default");
                foreach (var file in Directory.GetFiles(folder,"*.dpapi")) Check(!Encoding.UTF8.GetString(File.ReadAllBytes(file)).Contains("sk-fake-local-only"),"plaintext key");
                var fail=Task.Run(delegate { var ctx=listener.GetContext(); ctx.Response.StatusCode=401; ctx.Response.Close(); });
                try { TextPlanner.PlanNextStep(Effective("default","default"),"fixture",view,null,null,CancellationToken.None).GetAwaiter().GetResult(); throw new Exception("HTTP 401 not rejected"); }
                catch (PlannerConnectionException ex) { Check(ex.ErrorKey=="model_connection.auth_failed" && !ex.Message.Contains("sk-fake"),"safe auth error"); } fail.GetAwaiter().GetResult();
                File.WriteAllBytes(Path.Combine(folder,"text-planner-lock.dpapi"),new byte[]{1,2,3}); Check(PlannerSettings.ResolveEffective(out error)==null && error=="model_connection.invalid_saved","corrupt route fails closed"); PlannerSettings.ClearLocked(); Effective("default","default");
                Directory.CreateDirectory(Path.Combine(folder,"text-planner-lock.dpapi")); Check(PlannerSettings.ResolveEffective(out error)==null && error=="model_connection.invalid_saved", "directory in selected slot fails closed"); Directory.Delete(Path.Combine(folder,"text-planner-lock.dpapi")); Effective("default","default");
                var agent = Model("abcde1234567", ""); agent.Provider=5; agent.Key=""; agent.PairVendor="Known vendor"; agent.SaveLocked();
                Check(agent.IsAgent && agent.DisplayModel!="abcde1234567", "no pairing display");
                var retain=PlannerSettings.FromEditor(5,"","","",false,agent); Check(retain.Valid() && retain.Model==agent.Model && retain.Key=="" && retain.PairVendor==agent.PairVendor, "same pairing masked retain");
                var replace=PlannerSettings.FromEditor(5,"","","fedcb7654321",false,agent); Check(replace.Valid() && replace.Model=="fedcb7654321" && replace.Key=="" && String.IsNullOrEmpty(replace.PairVendor), "new pairing code resets label in generic default/lock editors");
                Check(!PlannerSettings.FromEditor(5,"","abcde1234567","",false,null).Valid(), "plain model text cannot bind agent");
                Check(!PlannerSettings.FromEditor(5,"","","",false,defaultRoute).Valid(), "no different-source credential reuse");
                PlannerSettings.ClearLocked();
                PlannerSettings.ClearLocal(); Effective("default","default");
                PlannerSettings.Clear(); agent.SaveLocal(); var paired=Effective(agent.Model,"local"); Check(paired.IsAgent && String.IsNullOrEmpty(paired.Key) && !paired.SupportsDirectAgentAudio, "paired local route no API key/audio claim");
                agent.Save(); agent.SaveLocked(); // duplicate selections must not survive local detach
                PlannerSettings.ClearLocalExpected(paired); Check(PlannerSettings.ResolveEffective(out error)==null && error=="model_connection.disconnected", "paired detach removes same-code local/default/lock even while hub unavailable");
                agent.SaveLocal(); var oldPair=PlannerSettings.ReadLocal(); replace.SaveLocalReplacing(oldPair);
                try { PlannerSettings.ClearLocalExpected(oldPair); throw new Exception("stale pair detach accepted"); } catch(PlannerConnectionException){}
                Check(PlannerSettings.ReadLocal().Model==replace.Model && String.IsNullOrEmpty(PlannerSettings.ReadLocal().PairVendor),"stale editor cannot detach new pair");
                PlannerSettings.ClearLocalExpected(replace); def.Save();
            } finally { listener.Stop(); }
            Console.WriteLine("planner resolution OK"); return 0;
        } catch(Exception ex) { Console.Error.WriteLine(ex.GetType().Name+": "+ex.Message); return 1; }
    }
}
"""

class PlannerResolutionTests(unittest.TestCase):
    def test_ui_pairing_mask_and_await_guards(self):
        bar=(ROOT/"desktop/TextBar.cs").read_text(encoding="utf-8-sig")
        page=(ROOT/"desktop/SidekickPage.cs").read_text(encoding="utf-8-sig")
        self.assertIn('model.Text = edit.IsAgent || edit.IsNativeCodex || edit.IsDsh || edit.IsAcp ? "" : edit.Model',bar)
        self.assertIn('plannerModel.Text = plannerSettings.IsAgent ? "" : plannerSettings.Model',page)
        self.assertNotIn('T("agent") + " " + saved.Model',bar)
        self.assertIn('pinnedSession.Call("observe_pinned"',bar)
        for operation in ('session.Call("execute"','session.Call("zoom_observe"','sess.Call("confirm_decision"'):
            for match in __import__("re").finditer(__import__("re").escape(operation),bar):
                self.assertIn("EnsurePinnedPlanner(",bar[max(0,match.start()-150):match.start()])
        self.assertIn("ReferenceEquals(qaGeneration, qaCancel)",bar)
        self.assertIn("String.Equals(instruction.Text, incoming, StringComparison.Ordinal)",bar)
    def test_effective_lock_probe_and_proxy_contract(self):
        page=(ROOT/"desktop/SidekickPage.cs").read_text(encoding="utf-8-sig")
        planner=(ROOT/"desktop/TextPlanner.cs").read_text(encoding="utf-8-sig")
        dsh=(ROOT/"desktop/DshHostClient.cs").read_text(encoding="utf-8-sig")
        self.assertIn("active.SaveLocked()",page)
        probe=page.split("private async void TestPlannerConnection()",1)[1].split("private ",1)[0]
        self.assertIn("PlannerSettings.ResolveEffective(out failure)",probe)
        self.assertNotIn("ReadLocal()",probe)
        self.assertIn("UseProxy = true",planner)
        self.assertIn("UseProxy = false",planner)
        self.assertIn("AllowAutoRedirect = false",planner)
        self.assertIn("ForEndpoint(request.RequestUri).SendAsync",planner)
        self.assertIn("if(!IsAllowed(settings))throw Error",dsh.split("Task<PlannerTestResult> Probe(",1)[1].split("private static void CheckRoute",1)[0])
        for lang in (ROOT/"desktop/locales").glob("*.json"):
            self.assertIn("model_connection.lock_current",json.loads(lang.read_text(encoding="utf-8-sig")))

    def test_pair_route_collapses_api_rows_and_never_auto_selects_agent(self):
        form=(ROOT/"desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8-sig")
        self.assertIn("endpoint.Visibility = endpointLabel.Visibility = model.Visibility = modelLabel.Visibility = httpVisibility",form)
        self.assertIn("var httpVisibility = pair || native || dsh || acp ? Visibility.Collapsed : Visibility.Visible",form)
        self.assertIn("pairTarget.SelectedIndex = -1",form)
        self.assertIn("NeedsPairTarget()",form)
        self.assertIn("original.Provider == selected",form)
        self.assertIn('model.Text = restore && !original.IsAgent && !original.IsNativeCodex && !original.IsDsh && !original.IsAcp ? original.Model : ""',form)
        self.assertNotIn("key.Password =",form)
    def test_detach_and_cleanup_reporting_contract(self):
        form=(ROOT/"desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8-sig")
        remove=form.split("remove.Click += async delegate",1)[1].split("close.Click",1)[0]
        self.assertLess(remove.index("PlannerSettings.ClearLocalExpected(expected)"),remove.index('Call("revoke"'))
        self.assertIn('string outcome = "pair_revoke_failed"',remove)
        self.assertIn('I18n.T("dsh.revoke_failed")',form.split("SaveAcpLocal",1)[1].split("catch",1)[0])
    def test_acp_vendor_picker_matches_core_presets(self):
        import re
        form=(ROOT/"desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8-sig")
        core=(ROOT/"desktop/AcpAgentClient.cs").read_text(encoding="utf-8-sig")
        kinds=re.findall(r'"([a-z]+)"',form.split("string[] acpKinds = {",1)[1].split("};",1)[0])
        presets=re.findall(r'\{\s*"([a-z]+)"\s*,',core.split("Arguments =",1)[1].split("};",1)[0])
        self.assertEqual(set(kinds),set(presets))
        self.assertEqual(kinds,["gemini","antigravity","qoder","opencode","copilot","qwen","kimi","claude","cline","cursor","grok","custom"])
        labels=form.split("acpKind.ItemsSource = new[] {",1)[1].split("};",1)[0]
        self.assertEqual(re.findall(r'"([^"]+)"',labels),["Gemini","Antigravity","Qoder","OpenCode","Copilot","Qwen","Kimi","Claude ACP adapter","Cline","Cursor","Grok","acp_custom"])
        self.assertIn('acpKind.SelectedIndex >= 0',form)
        self.assertIn('T("acp_grok_hint")',form)
    def test_all_nine_locales_have_model_keys(self):
        maps=[json.loads(p.read_text(encoding="utf-8-sig")) for p in (ROOT/"desktop/locales").glob("*.json")]
        self.assertEqual(len(maps),9)
        expected={k for k in maps[0] if k.startswith("model_connection.")}
        self.assertGreaterEqual(len(expected),29)
        for m in maps:
            self.assertEqual(expected,{k for k in m if k.startswith("model_connection.")})
            self.assertIn("{0}",m["model_connection.current"])
            self.assertIn("{1}",m["model_connection.current"])
    @unittest.skipUnless(os.name=="nt" and CSC.exists(),"Windows C# harness")
    def test_real_dpapi_priority_and_loopback_planner(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp); code=path/"Harness.cs"; exe=path/"Harness.exe"; state=path/"state"; state.mkdir()
            code.write_text(HARNESS,encoding="utf-8")
            cmd=[str(CSC),"/nologo","/target:exe","/platform:x64","/langversion:5","/codepage:65001",f"/out:{exe}",*[f"/reference:{CSC.parent / name}" for name in ("System.Net.Http.dll","System.Security.dll","System.Web.Extensions.dll")],str(code),str(ROOT/"desktop/AppPaths.cs"),str(ROOT/"desktop/TextPlanner.cs"),str(ROOT/"desktop/AcpAgentClient.cs"),str(ROOT/"desktop/CandidateUnicode.cs"),str(ROOT/"desktop/DshHostClient.cs"),str(ROOT/"desktop/AgentPlannerCapability.cs")]
            built=subprocess.run(cmd, capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30); self.assertEqual(built.returncode,0,built.stdout+built.stderr)
            node_source=path/"node-fixture.cs"; node_source.write_text("class NodeFixture { static int Main() { return 0; } }",encoding="utf-8")
            node_built=subprocess.run([str(CSC),"/nologo","/target:exe",f"/out:{path/'node.exe'}",str(node_source)],capture_output=True,text=True,timeout=30); self.assertEqual(node_built.returncode,0,node_built.stdout+node_built.stderr)
            env=dict(os.environ,GEMINI_MCP_STATE_DIR=str(state)); run=subprocess.run([str(exe)],env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30); self.assertEqual(run.returncode,0,run.stdout+run.stderr); self.assertIn("planner resolution OK",run.stdout)
            again=subprocess.run([str(exe),"restart"],env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=10); self.assertEqual(again.returncode,0,again.stdout+again.stderr); self.assertIn("restart OK",again.stdout)
