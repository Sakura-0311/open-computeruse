using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
using Json=System.Collections.Generic.Dictionary<string,object>;
internal static class AcpFixture
{
    private static JavaScriptSerializer J=new JavaScriptSerializer();
    private static Json O(params object[] x){var d=new Json();for(int i=0;i<x.Length;i+=2)d.Add((string)x[i],x[i+1]);return d;}
    private static void W(Json d){Console.WriteLine(J.Serialize(d));Console.Out.Flush();}
    private static Json R(){return J.Deserialize<Json>(Console.ReadLine());}
    private static void Result(int id,Json r){W(O("jsonrpc","2.0","id",id,"result",r));}
    private static void Update(string sid,string kind,string text){W(O("jsonrpc","2.0","method","session/update","params",O("sessionId",sid,"update",O("sessionUpdate",kind,"content",O("type","text","text",text)))));}
    private static void Metadata(string sid,string kind){
        Json update=O("sessionUpdate",kind);
        if(kind=="available_commands_update")update.Add("availableCommands",new object[]{O("name","discard","description","never execute")});
        else if(kind=="current_mode_update")update.Add("currentModeId","default");
        else if(kind=="config_option_update")update.Add("configOptions",new object[]{O("id","model","name","Model","type","select")});
        else if(kind=="session_info_update")update.Add("title","Synthetic advisory only");
        else if(kind=="plan")update.Add("entries",new object[]{O("content","never used as answer","priority","low","status","pending")});
        W(O("jsonrpc","2.0","method","session/update","params",O("sessionId",sid,"update",update)));
    }
    private static void Check(bool b,string what){if(!b)throw new Exception(what);}
    private static int Agent(string mode,string[] args){
        Console.InputEncoding=new UTF8Encoding(false);Console.OutputEncoding=new UTF8Encoding(false);
        Check(Environment.GetEnvironmentVariable("OCU_QA_FAKE_SECRET")==null,"environment credentials forwarded");
        var init=R();Check((string)init["method"]=="initialize"&&(int)init["id"]==1,"init");
        if(mode=="grok"){
            Check(String.Join(" ",args)=="--no-auto-update agent stdio","grok fixed args");
            string caseName=Path.GetFileName(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location));
            object[] methods=caseName=="grok-missing"?new object[]{O("id","interactive_login")}:caseName=="grok-duplicate"?new object[]{O("id","cached_token"),O("id","cached_token")}:new object[]{O("id","cached_token"),O("id","interactive_login")};
            Result(1,O("protocolVersion",1,"authMethods",methods));var auth=R();if(auth==null)return 0;
            Check((string)auth["method"]=="authenticate"&&(int)auth["id"]==4,"not cached auth");
            var ap=(Json)auth["params"];Check(ap.Count==1&&(string)ap["methodId"]=="cached_token","auth included credential or wrong method");Result(4,O());
        }else{
            if(mode=="cline")Check(String.Join(" ",args)=="--acp","cline fixed args");
            if(mode=="cursor-agent")Check(String.Join(" ",args)=="acp","cursor fixed args");
            Result(1,O("protocolVersion",1));
        }
        var session=R();Check((string)session["method"]=="session/new","session");
        var p=(Json)session["params"];Check(((System.Collections.IList)p["mcpServers"]).Count==0,"MCP unexpectedly advertised");
        Check((string)p["cwd"]==Environment.CurrentDirectory&&Directory.GetFileSystemEntries(Environment.CurrentDirectory).Length==0,"not isolated");
        if(mode=="probe-before"||mode=="probe-both"||mode=="plan-before")Metadata("fixture-session","available_commands_update");
        if(mode=="probe-wrongbefore")Metadata("different-session","plan");
        if(mode=="probe-toolbefore")Update("fixture-session","tool_call","denied");
        if(mode=="probe-malformed")Update("fixture-session","available_commands_update","missing array");
        Result(2,O("sessionId","fixture-session"));
        if(mode=="probe-after"||mode=="probe-both"){Thread.Sleep(40);Metadata("fixture-session","current_mode_update");Metadata("fixture-session","session_info_update");}
        if(mode=="probe-wrongafter"){Thread.Sleep(40);Metadata("different-session","plan");}
        if(mode=="probe-toolafter"){Thread.Sleep(40);Update("fixture-session","tool_call","denied");}
        if(mode=="probe-textafter"){Thread.Sleep(40);Update("fixture-session","agent_message_chunk","forbidden text");}
        string line=Console.ReadLine();if(line==null)return 0;
        var prompt=J.Deserialize<Json>(line);if((string)prompt["method"]=="session/cancel")return 0;
        if(mode.StartsWith("probe-",StringComparison.Ordinal)){Update("fixture-session","tool_call","probe unexpectedly prompted");return 0;}
        Check((string)prompt["method"]=="session/prompt","prompt");var prm=(Json)prompt["params"];Check((string)prm["sessionId"]=="fixture-session","session mismatch");
        var parts=(System.Collections.IList)prm["prompt"];Check(parts.Count==1&&(string)((Json)parts[0])["type"]=="text","not plain text");
        Check((string)((Json)parts[0])["text"]=="instruction\n\nfixture request","wrong text");
        if(mode=="tool") {W(O("jsonrpc","2.0","id",10,"method","session/request_permission","params",O("sessionId","fixture-session")));var deny=R();Check((string)((Json)((Json)deny["result"])["outcome"])["outcome"]=="cancelled","permission not cancelled");return 0;}
        if(mode=="fs"){W(O("jsonrpc","2.0","id",10,"method","fs/read_text_file","params",O("path","secret")));var deny=R();Check((int)((Json)deny["error"])["code"]==-32601,"file read not denied");return 0;}
        if(mode=="activity"){Metadata("fixture-session","available_commands_update");Update("fixture-session","tool_call","invalid");return 0;}
        if(mode=="wrongmetadata"){Metadata("wrong-session","plan");return 0;}
        if(mode=="wrong"){Update("wrong-session","agent_message_chunk","invalid");return 0;}
        if(mode=="duplicate"){Console.WriteLine("{\"jsonrpc\":\"2.0\",\"id\":3,\"id\":3,\"result\":{\"stopReason\":\"end_turn\"}}");return 0;}
        if(mode=="late"){
            string end=J.Serialize(O("jsonrpc","2.0","id",3,"result",O("stopReason","end_turn")));
            string extra=J.Serialize(O("jsonrpc","2.0","id",20,"method","terminal/create","params",O("command","forbidden")));
            string chunk=J.Serialize(O("jsonrpc","2.0","method","session/update","params",O("sessionId","fixture-session","update",O("sessionUpdate","agent_message_chunk","content",O("type","text","text","answer")))));
            Console.Write(chunk+"\n"+end+"\n"+extra+"\n");Console.Out.Flush();Thread.Sleep(20000);return 0;
        }
        if(mode=="invalidjson"){Console.WriteLine("{'jsonrpc':'2.0','id':3,'result':{'stopReason':'end_turn'}}");return 0;}
        if(mode=="large"){Console.WriteLine(new string('x',270000));return 0;}
        if(mode=="stderr"){Console.Error.Write(new string('x',70000));Console.Error.Flush();Thread.Sleep(20000);return 0;}
        if(mode=="stall"){Thread.Sleep(20000);return 0;}
        if(mode=="tree"){
            var own=Assembly.GetExecutingAssembly().Location;var child=Process.Start(new ProcessStartInfo(own,"--descendant"){UseShellExecute=false,CreateNoWindow=true});
            Update("fixture-session","agent_message_chunk",child.Id.ToString());Result(3,O("stopReason","end_turn"));Thread.Sleep(20000);return 0;
        }
        foreach(string advisory in new[]{"available_commands_update","current_mode_update","config_option_update","session_info_update","plan"})
            Metadata("fixture-session",advisory);
        Update("fixture-session","agent_thought_chunk","not returned");Update("fixture-session","agent_message_chunk","hello ");Update("fixture-session","agent_message_chunk","world");Result(3,O("stopReason","end_turn"));Console.ReadLine();return 0;
    }
    private static string Plan(string path,CancellationToken ct,Func<bool> allowed){return AcpAgentClient.PlanAsync("custom",path,AcpAgentClient.Fingerprint(path),"instruction","fixture request",ct,allowed).GetAwaiter().GetResult();}
    private static void Deny(string path){bool denied=false;try{Plan(path,CancellationToken.None,()=>true);}catch{denied=true;}Check(denied,"accepted bad transport: "+Path.GetFileName(path));}
    public static int Main(string[] args){
        if(args.Length==1&&args[0]=="--descendant"){Thread.Sleep(30000);return 0;}
        string name=Path.GetFileNameWithoutExtension(Assembly.GetExecutingAssembly().Location);
        try{
            if(name!="AcpFixture")return Agent(name,args);
            if(args.Length==3&&args[0]=="--node-test"){
                string node=args[1],script=args[2],nodeSha=AcpAgentClient.FingerprintNode(node),scriptSha=AcpAgentClient.FingerprintEntrypoint(script);
                if(nodeSha==null){Console.WriteLine("SKIP native Node unavailable");return 0;}
                Check(scriptSha!=null&&AcpAgentClient.ValidRoute("gemini",script,scriptSha,node,nodeSha),"dual-pin route");
                Check(!AcpAgentClient.ValidRoute("gemini",script,new string('0',64),node,nodeSha),"bad script pin");
                Check(!AcpAgentClient.ValidRoute("gemini",script,scriptSha,node,new string('0',64)),"bad runtime pin");
                Check(!AcpAgentClient.ValidRoute("custom",node,nodeSha),"Node generic native shell accepted");
                Check(AcpAgentClient.FingerprintEntrypoint(Path.ChangeExtension(script,".cmd"))==null,"shell shim accepted");
                Environment.SetEnvironmentVariable("OCU_QA_FAKE_SECRET","must-not-forward");
                Check(AcpAgentClient.ProbeAsync("gemini",script,scriptSha,node,nodeSha,CancellationToken.None).GetAwaiter().GetResult()=="ACP protocol 1","node probe");
                Check(AcpAgentClient.PlanAsync("gemini",script,scriptSha,node,nodeSha,"instruction","fixture request",CancellationToken.None,()=>true).GetAwaiter().GetResult()=="node fixture","node plan");
                File.AppendAllText(script,"\n// altered");Check(!AcpAgentClient.ValidRoute("gemini",script,scriptSha,node,nodeSha),"changed entry accepted");
                Console.WriteLine("PASS dual-pinned Node fixture and fixed args");return 0;
            }
            string dir=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);Func<string,string> at=x=>Path.Combine(dir,x+".exe");
            Environment.SetEnvironmentVariable("OCU_QA_FAKE_SECRET","must-not-forward");
            string good=at("good"),sha=AcpAgentClient.Fingerprint(good);Check(sha!=null&&AcpAgentClient.ValidRoute("custom",good,sha),"native route");
            Check(!AcpAgentClient.ValidRoute("custom",good,new string('0',64)),"wrong hash accepted");
            Check(!AcpAgentClient.ValidRoute("gemini",good,sha),"wrong provider filename accepted");
            Check(AcpAgentClient.Fingerprint(Path.Combine(Environment.SystemDirectory,"cmd.exe"))==null,"shell accepted");
            Check(AcpAgentClient.ProbeAsync("custom",good,sha,CancellationToken.None).GetAwaiter().GetResult()=="ACP protocol 1","probe");
            bool deniedProbe=false;try{AcpAgentClient.ProbeAsync("custom",good,sha,null,null,CancellationToken.None,()=>false).GetAwaiter().GetResult();}catch{deniedProbe=true;}Check(deniedProbe,"revoked probe started");
            int probeGate=1;using(var timer=new Timer(_=>Interlocked.Exchange(ref probeGate,0),null,100,Timeout.Infinite)){
                bool denied=false;try{AcpAgentClient.ProbeAsync("custom",good,sha,null,null,CancellationToken.None,()=>Volatile.Read(ref probeGate)==1).GetAwaiter().GetResult();}catch{denied=true;}Check(denied,"in-flight probe returned after revoke");
            }
            Check(Plan(good,CancellationToken.None,()=>true)=="hello world","stream output");Console.WriteLine("PASS native protocol, profile environment and text only");
            foreach(string scenario in new[]{"probe-before","probe-after","probe-both","probe-wrongbefore","probe-wrongafter","probe-toolbefore","probe-toolafter","probe-malformed","probe-textafter"}){
                string f=at(scenario);bool passed=false;try{passed=AcpAgentClient.ProbeAsync("custom",f,AcpAgentClient.Fingerprint(f),CancellationToken.None).GetAwaiter().GetResult()=="ACP protocol 1";}catch{}
                bool expected=scenario=="probe-before"||scenario=="probe-after"||scenario=="probe-both";
                Check(passed==expected,"probe advisory scenario "+scenario);
            }
            Check(Plan(at("plan-before"),CancellationToken.None,()=>true)=="hello world","plan creation advisory");
            Console.WriteLine("PASS exact-session creation and probe advisory only, wrong session and activity rejected");
            foreach(var preset in new[]{new[]{"cline","cline"},new[]{"cursor","cursor-agent"}}){string f=at(preset[1]);Check(AcpAgentClient.PlanAsync(preset[0],f,AcpAgentClient.Fingerprint(f),"instruction","fixture request",CancellationToken.None,()=>true).GetAwaiter().GetResult()=="hello world","preset "+preset[0]);}
            foreach(string scenario in new[]{"grok-valid","grok-missing","grok-duplicate"}){
                string f=Path.Combine(dir,scenario,"grok.exe");bool passed=false;
                try{passed=AcpAgentClient.PlanAsync("grok",f,AcpAgentClient.Fingerprint(f),"instruction","fixture request",CancellationToken.None,()=>true).GetAwaiter().GetResult()=="hello world";}catch{}
                Check(passed==(scenario=="grok-valid"),"grok auth scenario "+scenario);
            }
            Console.WriteLine("PASS fixed Cline Cursor and advertised Grok cached auth, no credentials");
            foreach(string mode in new[]{"tool","fs","activity","wrong","wrongmetadata","duplicate","invalidjson","late","large","stderr"}){Deny(at(mode));Console.WriteLine("PASS rejected "+mode);}
            using(var ct=new CancellationTokenSource(500)){bool cancelled=false;var sw=Stopwatch.StartNew();try{Plan(at("stall"),ct.Token,()=>true);}catch(OperationCanceledException){cancelled=true;}Check(cancelled&&sw.ElapsedMilliseconds<5000,"cancellation did not retire process");}
            var gate=1;using(var timer=new Timer(_=>Interlocked.Exchange(ref gate,0),null,500,Timeout.Infinite)){bool cancelled=false;try{Plan(at("stall"),CancellationToken.None,()=>Volatile.Read(ref gate)==1);}catch(OperationCanceledException){cancelled=true;}Check(cancelled,"revocation not detected");}
            Console.WriteLine("PASS cancellation and revocation");
            int pid=int.Parse(Plan(at("tree"),CancellationToken.None,()=>true));bool dead=false;try{using(var process=Process.GetProcessById(pid))dead=process.WaitForExit(3000);}catch(ArgumentException){dead=true;}Check(dead,"descendant survived");Console.WriteLine("PASS descendant retired");return 0;
        }catch(Exception ex){Console.Error.WriteLine(ex.Message);return 1;}
    }
}
