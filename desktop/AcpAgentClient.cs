using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    // ACP is an experimental agent-to-agent route, NOT an inference sandbox.
    // An installed agent can still use its own local configuration and tools.
    // This client offers no executable tools, credentials, screenshot or MCP endpoints.
    internal static class AcpAgentClient
    {
        private const int MaxFrame = 262144, MaxTotal = 2097152, MaxText = 65536, MaxStderr = 65536;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private static readonly Dictionary<string,string> Arguments = new Dictionary<string,string>(StringComparer.Ordinal) {
            {"gemini", "--acp"}, {"antigravity", "acp"}, {"qoder", "--acp"}, {"opencode", "acp"},
            {"copilot", "--acp"}, {"qwen", "--acp"}, {"kimi", "acp"}, {"claude", ""}, {"cline", "--acp"}, {"cursor", "acp"}, {"grok", "--no-auto-update agent stdio"}, {"custom", ""}
        };
        private static readonly Dictionary<string,string> Names = new Dictionary<string,string>(StringComparer.Ordinal) {
            {"gemini", "gemini.exe"}, {"antigravity", "agy.exe"}, {"qoder", "qoder.exe"},
            {"opencode", "opencode.exe"}, {"copilot", "copilot.exe"}, {"qwen", "qwen.exe"}, {"kimi", "kimi.exe"}, {"claude", "claude-agent-acp.exe"}, {"cline", "cline.exe"}, {"cursor", "cursor-agent.exe"}, {"grok", "grok.exe"}
        };
        private static readonly HashSet<string> ShellNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
            "cmd.exe","powershell.exe","pwsh.exe","wscript.exe","cscript.exe","mshta.exe","rundll32.exe",
            "regsvr32.exe","bash.exe","sh.exe","wsl.exe","python.exe","pythonw.exe","node.exe","deno.exe",
            "bun.exe","java.exe","javaw.exe","dotnet.exe","msiexec.exe","explorer.exe","conhost.exe","wt.exe"
        };
        private static bool FixedPath(string path)
        {
            if (String.IsNullOrEmpty(path) || path.Length >= 260 || !Regex.IsMatch(path,@"^[A-Za-z]:\\") ||
                path.IndexOf('"')>=0 || path.IndexOf(':',2)>=0 || path.IndexOf('/')>=0 || path.IndexOf('\0')>=0 ||
                !String.Equals(Path.GetFullPath(path),path,StringComparison.OrdinalIgnoreCase))return false;
            var drive=new DriveInfo(Path.GetPathRoot(path));if(drive.DriveType!=DriveType.Fixed)return false;
            if((File.GetAttributes(path)&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)return false;
            for(var d=Directory.GetParent(path);d!=null;d=d.Parent)if((d.Attributes&FileAttributes.ReparsePoint)!=0)return false;
            return true;
        }
        internal static bool NativePath(string exe,bool node=false)
        {
            if(!FixedPath(exe)||!String.Equals(Path.GetExtension(exe),".exe",StringComparison.OrdinalIgnoreCase))return false;
            string name=Path.GetFileName(exe);var original=FileVersionInfo.GetVersionInfo(exe).OriginalFilename;
            if(node)return String.Equals(name,"node.exe",StringComparison.OrdinalIgnoreCase)&&
                (String.IsNullOrEmpty(original)||String.Equals(Path.GetFileName(original),"node.exe",StringComparison.OrdinalIgnoreCase));
            return !ShellNames.Contains(name)&&(String.IsNullOrEmpty(original)||!ShellNames.Contains(Path.GetFileName(original)));
        }
        internal static bool EntrypointPath(string path)
        {return FixedPath(path)&&new HashSet<string>(StringComparer.OrdinalIgnoreCase){".js",".mjs",".cjs"}.Contains(Path.GetExtension(path));}
        private static string Hash(FileStream f,bool native=true)
        {
            if(native){if(f.Length<64 || f.Length>1073741824L || f.ReadByte()!=0x4d || f.ReadByte()!=0x5a)throw Bad("native image required");}
            else if(f.Length<=0||f.Length>33554432L)throw Bad("invalid script size");
            f.Position=0;using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(f)).Replace("-", "").ToLowerInvariant();
        }
        private static string FileFingerprint(string path,bool entry=false,bool node=false)
        {try{if(!(entry?EntrypointPath(path):NativePath(path,node)))return null;using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read))return Hash(f,!entry);}catch{return null;}}
        public static string Fingerprint(string exe){return FileFingerprint(exe);}
        public static string FingerprintEntrypoint(string path){return FileFingerprint(path,true);}
        public static string FingerprintNode(string exe){return FileFingerprint(exe,false,true);}
        private static bool IsSha(string sha){return sha!=null&&Regex.IsMatch(sha,"^[a-f0-9]{64}$");}
        public static bool ValidRoute(string kind,string exe,string sha){return ValidRoute(kind,exe,sha,null,null);}
        public static bool ValidRoute(string kind,string exe,string sha,string nodeExe,string nodeSha)
        {
            if(kind==null||!Arguments.ContainsKey(kind)||!IsSha(sha))return false;
            try{
                if(!String.IsNullOrEmpty(nodeExe)||!String.IsNullOrEmpty(nodeSha))return IsSha(nodeSha)&&FingerprintNode(nodeExe)==nodeSha&&FingerprintEntrypoint(exe)==sha;
                string name;return (!Names.TryGetValue(kind,out name)||String.Equals(Path.GetFileName(exe),name,StringComparison.OrdinalIgnoreCase))&&Fingerprint(exe)==sha;
            }catch{return false;}
        }
        public static Task<string> ProbeAsync(string kind,string exe,string sha,CancellationToken cancellation)
        {return ProbeAsync(kind,exe,sha,null,null,cancellation);}
        public static Task<string> ProbeAsync(string kind,string exe,string sha,string nodeExe,string nodeSha,CancellationToken cancellation)
        {return ProbeAsync(kind,exe,sha,nodeExe,nodeSha,cancellation,()=>true);}
        public static Task<string> ProbeAsync(string kind,string exe,string sha,string nodeExe,string nodeSha,CancellationToken cancellation,Func<bool> allowed)
        {if(allowed==null)throw Bad("invalid route guard");return RunAsync(kind,exe,sha,nodeExe,nodeSha,null,null,cancellation,allowed);}
        public static Task<string> PlanAsync(string kind,string exe,string sha,string instructions,string prompt,CancellationToken cancellation,Func<bool> allowed)
        {return PlanAsync(kind,exe,sha,null,null,instructions,prompt,cancellation,allowed);}
        public static Task<string> PlanAsync(string kind,string exe,string sha,string nodeExe,string nodeSha,string instructions,string prompt,CancellationToken cancellation,Func<bool> allowed)
        {
            if(allowed==null)throw Bad("invalid route guard");
            ValidateInput(instructions,prompt);
            return RunAsync(kind,exe,sha,nodeExe,nodeSha,instructions,prompt,cancellation,allowed);
        }
        private static void ValidateInput(string instructions,string prompt)
        {
            if(String.IsNullOrWhiteSpace(instructions)||String.IsNullOrWhiteSpace(prompt)||
               instructions.Length>MaxText||prompt.Length>MaxText||Utf8.GetByteCount(instructions)+Utf8.GetByteCount(prompt)>MaxFrame/2)
                throw Bad("invalid planning input");
        }

        // Single producer (RunMultiStep), single protocol reader. Never shared across tasks.
        private sealed class Turn
        {
            internal string Instructions, Prompt;
            internal Action FirstChunk;
            internal Action<string> Partial;
            internal Action Sent;
            internal readonly TaskCompletionSource<string> Reply = new TaskCompletionSource<string>();
        }

        // The slot owns only an empty session. Take transfers ownership exactly once.
        internal sealed class StandbySlot : IDisposable
        {
            private readonly object sync = new object();
            private readonly int idleMs;
            private TaskSession idle;
            private Timer expiry;
            private long touched;

            internal StandbySlot(int idleMs = 180000) { this.idleMs = idleMs; }

            internal void Warm(PlannerSettings route)
            {
                lock (sync)
                {
                    if (route == null || !route.IsAcp || route.AcpKind != "antigravity" || route.Pixels
                        || !PlannerSettings.AcpEffectiveAllowed(route)) { Dispose(); return; }
                    if (idle != null && !idle.Matches(route)) Dispose();
                    if (idle == null)
                    {
                        idle = new TaskSession(route, CancellationToken.None);
                        expiry = new Timer(Expire, idle, Timeout.Infinite, Timeout.Infinite);
                    }
                    touched = System.Diagnostics.Stopwatch.GetTimestamp();
                    expiry.Change(idleMs, Timeout.Infinite);
                }
            }

            private int Remaining()
            {
                return idleMs - (int)((System.Diagnostics.Stopwatch.GetTimestamp() - touched)
                    * 1000 / System.Diagnostics.Stopwatch.Frequency);
            }

            private void Expire(object owner)
            {
                lock (sync)
                {
                    if (!ReferenceEquals(idle, owner)) return;
                    int left = Remaining();
                    if (left <= 0) Dispose();
                    else expiry.Change(left, Timeout.Infinite);
                }
            }

            private TaskSession Detach()
            {
                var session = idle;
                idle = null;
                if (expiry != null) expiry.Dispose();
                expiry = null;
                return session;
            }

            internal TaskSession Take(PlannerSettings route, CancellationToken token)
            {
                lock (sync)
                {
                    token.ThrowIfCancellationRequested();
                    if (idle != null && Remaining() > 0 && idle.Matches(route))
                    {
                        var session = Detach();
                        session.Attach(token);
                        return session;
                    }
                    Dispose();
                    return new TaskSession(route, token);
                }
            }

            public void Dispose()
            {
                lock (sync) { if (idle != null) Detach().Dispose(); }
            }
        }

        internal sealed class TaskSession : IDisposable
        {
            private readonly PlannerSettings route;
            private readonly CancellationTokenSource lifetime;
            private readonly System.Collections.Concurrent.BlockingCollection<Turn> queue =
                new System.Collections.Concurrent.BlockingCollection<Turn>(1);
            private readonly Task<string> worker;
            private CancellationTokenRegistration taskCancellation;
            internal void Attach(CancellationToken token) { taskCancellation = token.Register(lifetime.Cancel); }
            internal bool Matches(PlannerSettings settings)
            {
                return disposed == 0 && !worker.IsCompleted && PlannerSettings.SameRoute(settings, route);
            }
            private int disposed, rounds, bytes;
            internal bool Reusing { get { return rounds > 0 && !worker.IsCompleted && disposed == 0; } }

            internal TaskSession(PlannerSettings settings,CancellationToken token)
            {
                if(!settings.IsAcp || settings.AcpKind!="antigravity" || settings.Pixels)throw Bad("unexpected preparation route");
                token.ThrowIfCancellationRequested();
                route=settings;
                lifetime=CancellationTokenSource.CreateLinkedTokenSource(token);
                worker=RunAsync(route.AcpKind,route.AcpExecutable,route.AcpSha,route.AcpNodeExecutable,route.AcpNodeSha,
                    null,null,lifetime.Token,()=>PlannerSettings.AcpEffectiveAllowed(route),queue);
            }

            internal async Task<string> Submit(PlannerSettings settings,string instructions,string prompt,CancellationToken token,Func<string> coldPrompt=null,Action firstChunk=null,Action<string> partial=null,Action sent=null)
            {
                token.ThrowIfCancellationRequested();
                ValidateInput(instructions,prompt);
                if(!PlannerSettings.SameRoute(settings,route) || !PlannerSettings.AcpEffectiveAllowed(route))
                    throw new OperationCanceledException("ACP route changed");
                bytes+=Utf8.GetByteCount(instructions)+Utf8.GetByteCount(prompt);
                if(disposed==0 && rounds<12 && bytes<=524288){
                    var turn=new Turn{Instructions=instructions,Prompt=prompt,FirstChunk=firstChunk,Partial=partial,Sent=sent};
                    using(token.Register(lifetime.Cancel)){
                        if(!queue.TryAdd(turn))throw Bad("concurrent prompt");
                        var completed=await Task.WhenAny(turn.Reply.Task,worker).ConfigureAwait(false);
                        token.ThrowIfCancellationRequested();
                        if(completed==turn.Reply.Task){
                            string answer=await turn.Reply.Task.ConfigureAwait(false);
                            rounds++;
                            bytes+=Utf8.GetByteCount(answer);
                            return answer;
                        }
                    }
                }
                // The worker has unwound its Job before retrying a planning request.
                Dispose();
                token.ThrowIfCancellationRequested();
                if(!PlannerSettings.AcpEffectiveAllowed(route))throw new OperationCanceledException();
                await worker.ContinueWith(t=>GC.KeepAlive(t.Exception),TaskScheduler.Default).ConfigureAwait(false);
                var fullPrompt=coldPrompt==null?prompt:coldPrompt();
                ValidateInput(instructions,fullPrompt);
                return await RunAsync(route.AcpKind,route.AcpExecutable,route.AcpSha,route.AcpNodeExecutable,
                    route.AcpNodeSha,instructions,fullPrompt,token,()=>PlannerSettings.AcpEffectiveAllowed(route),null,true).ConfigureAwait(false);
            }

            public void Dispose()
            {
                if(Interlocked.Exchange(ref disposed,1)!=0)return;
                taskCancellation.Dispose();
                lifetime.Cancel();
                worker.ContinueWith(t=>{GC.KeepAlive(t.Exception);queue.Dispose();lifetime.Dispose();},
                    CancellationToken.None,TaskContinuationOptions.None,TaskScheduler.Default);
            }
        }
        private sealed class ProtocolFailure : Exception {internal ProtocolFailure(string detail):base("ACP: "+detail){}}
        private static Exception Bad(string detail){return new ProtocolFailure(detail);}
        private static Json Obj(params object[] entries)
        {var d=new Json(); for(int i=0;i<entries.Length;i+=2)d.Add((string)entries[i],entries[i+1]);return d;}
        private static object Get(Json d,string key){object value;return d!=null&&d.TryGetValue(key,out value)?value:null;}
        private static Json Map(object o){var d=o as Json;if(d==null)throw Bad("invalid object");return d;}
        private static string Str(Json d,string k){var s=Get(d,k) as string;if(s==null)throw Bad("invalid string");return s;}
        private static string SessionKey(Json d){string sid=Str(d,"sessionId");if(sid.Length==0||sid.Length>256||Regex.IsMatch(sid,@"[\x00-\x1f\x7f]"))throw Bad("invalid session id");return sid;}
        private static Json ConfigOption(Json reply,string id)
        {
            var entries=Get(reply,"configOptions") as System.Collections.IList;
            if(entries==null || entries.Count>256)throw Bad("missing session options");
            Json found=null;
            foreach(var raw in entries){
                var option=Map(raw);
                if(Str(option,"id")!=id)continue;
                if(found!=null || Str(option,"type")!="select")throw Bad("ambiguous session option");
                found=option;
            }
            if(found==null || String.IsNullOrEmpty(Str(found,"currentValue")))throw Bad("missing session option");
            return found;
        }
        private static bool NeedLowThought(Json created)
        {
            var level=ConfigOption(created,"thought_level");
            if(Str(level,"currentValue")=="low")return false;
            var choices=Get(level,"options") as System.Collections.IList;
            if(choices!=null && choices.Count<=128)
                foreach(var item in choices)
                    if(Str(Map(item),"value")=="low")return true;
            throw Bad("low reasoning is unavailable");
        }
        private static void CheckLowThought(Json created,Json reply)
        {
            if(Str(ConfigOption(reply,"thought_level"),"currentValue")!="low")
                throw Bad("low reasoning was not applied");
            foreach(var id in new[]{"model","mode"})
                if(Str(ConfigOption(created,id),"currentValue")!=Str(ConfigOption(reply,id),"currentValue"))
                    throw Bad("agent model or permission mode changed");
        }
        private static bool Advisory(Json update){
            string type=Str(update,"sessionUpdate");
            // Data-only fields are never passed to the planner or invoked. Validate
            // the basic ACP shape to avoid accepting malformed notifications.
            if(type=="usage_update"){
                // ACP v1 counters are metadata, never instructions or candidate text.
                foreach(string field in new[]{"used","size"}){
                    var n=Get(update,field);
                    if(!((n is int && (int)n>=0) || (n is long && (long)n>=0) ||
                         (n is decimal && (decimal)n>=0 && (decimal)n<=UInt64.MaxValue &&
                          Decimal.Truncate((decimal)n)==(decimal)n)))
                        throw Bad("invalid usage counter");
                }
                return true;
            }
            if(type=="current_mode_update"){if(String.IsNullOrEmpty(Str(update,"currentModeId")))throw Bad("invalid advisory metadata");return true;}
            if(type=="session_info_update"){
                foreach(string key in new[]{"title","updatedAt"})if(update.ContainsKey(key)&&Get(update,key)!=null&&!(Get(update,key) is string))throw Bad("invalid advisory metadata");
                return true;
            }
            string listKey=type=="available_commands_update"?"availableCommands":type=="config_option_update"?"configOptions":type=="plan"?"entries":null;
            if(listKey==null)return false;
            var entries=Get(update,listKey) as System.Collections.IList;if(entries==null||entries.Count>256)throw Bad("invalid advisory metadata");
            foreach(var item in entries){var entry=Map(item);
                if(type=="available_commands_update"){Str(entry,"name");Str(entry,"description");}
                else if(type=="config_option_update"){Str(entry,"id");Str(entry,"name");Str(entry,"type");}
                else{Str(entry,"content");Str(entry,"priority");Str(entry,"status");}
            }
            return true;
        }
        private static bool ValidId(object o){return o is int||(o is string&&((string)o).Length>0&&((string)o).Length<=128);}
        private static JavaScriptSerializer Serializer(){return new JavaScriptSerializer{MaxJsonLength=MaxFrame,RecursionLimit=16};}
        // JavaScriptSerializer is permissive. Validate strict RFC JSON grammar
        // and decoded duplicate member names before letting it deserialize.
        internal sealed class StrictJson
        {
            private readonly string raw;private int offset;
            public StrictJson(string value){raw=value;}
            private void White(){while(offset<raw.Length&&(raw[offset]==' '||raw[offset]=='\t'||raw[offset]=='\r'||raw[offset]=='\n'))offset++;}
            private bool Eat(char v){White();if(offset<raw.Length&&raw[offset]==v){offset++;return true;}return false;}
            private void Need(char v){if(!Eat(v))throw Bad("invalid JSON grammar");}
            private static bool Hex(char c){return c>='0'&&c<='9'||c>='a'&&c<='f'||c>='A'&&c<='F';}
            private bool Digit(){return offset<raw.Length&&raw[offset]>='0'&&raw[offset]<='9';}
            private string StringValue(){
                White();int first=offset;if(offset>=raw.Length||raw[offset++]!='"')throw Bad("invalid JSON string");
                while(offset<raw.Length){char c=raw[offset++];
                    if(c=='"'){string decoded=Serializer().Deserialize<string>(raw.Substring(first,offset-first));Utf8.GetByteCount(decoded);return decoded;}
                    if(c<' ')throw Bad("invalid JSON string");
                    if(c=='\\'){if(offset>=raw.Length)throw Bad("invalid JSON escape");char e=raw[offset++];
                        if(e=='u'){for(int i=0;i<4;i++)if(offset>=raw.Length||!Hex(raw[offset++]))throw Bad("invalid JSON escape");}
                        else if("\"\\/bfnrt".IndexOf(e)<0)throw Bad("invalid JSON escape");}
                }throw Bad("unterminated JSON string");
            }
            private void Literal(string text){if(offset+text.Length>raw.Length||String.CompareOrdinal(raw,offset,text,0,text.Length)!=0)throw Bad("invalid JSON literal");offset+=text.Length;}
            private void Number(){if(offset<raw.Length&&raw[offset]=='-')offset++;if(!Digit())throw Bad("invalid number");
                if(raw[offset]=='0')offset++;else while(Digit())offset++;
                if(offset<raw.Length&&raw[offset]=='.'){offset++;if(!Digit())throw Bad("invalid number");while(Digit())offset++;}
                if(offset<raw.Length&&(raw[offset]=='e'||raw[offset]=='E')){offset++;if(offset<raw.Length&&(raw[offset]=='+'||raw[offset]=='-'))offset++;if(!Digit())throw Bad("invalid number");while(Digit())offset++;}}
            private void Value(int depth){
                if(depth>16)throw Bad("JSON nesting limit");White();if(offset>=raw.Length)throw Bad("incomplete JSON");
                char c=raw[offset];if(c=='{'){offset++;var keys=new HashSet<string>(StringComparer.Ordinal);if(Eat('}'))return;
                    do{string key=StringValue();if(!keys.Add(key))throw Bad("duplicate key");Need(':');Value(depth+1);}while(Eat(','));Need('}');return;}
                if(c=='['){offset++;if(Eat(']'))return;do{Value(depth+1);}while(Eat(','));Need(']');return;}
                if(c=='"'){StringValue();return;}if(c=='t'){Literal("true");return;}if(c=='f'){Literal("false");return;}if(c=='n'){Literal("null");return;}Number();
            }
            public void Validate(){Value(0);White();if(offset!=raw.Length)throw Bad("trailing JSON data");}
        }
        private static Task<string> RunAsync(string kind,string exe,string sha,string nodeExe,string nodeSha,string instructions,string prompt,CancellationToken ct,Func<bool> allowed,System.Collections.Concurrent.BlockingCollection<Turn> pending=null,bool sidekick=false)
        {
            return Task.Run(()=>{
                bool probe=instructions==null && pending==null;
                string work=null;
                using(var deadline=CancellationTokenSource.CreateLinkedTokenSource(ct)){
                    deadline.CancelAfter(probe?20000:90000);
                    var token=deadline.Token;
                    try{
                        token.ThrowIfCancellationRequested();if(!allowed()||!ValidRoute(kind,exe,sha,nodeExe,nodeSha))throw Bad("route unavailable or changed");
                        string temporaryRoot=Path.GetFullPath(Path.GetTempPath());
                        if(new DriveInfo(Path.GetPathRoot(temporaryRoot)).DriveType!=DriveType.Fixed)throw Bad("workspace unavailable");
                        for(var d=new DirectoryInfo(temporaryRoot);d!=null;d=d.Parent)if((d.Attributes&FileAttributes.ReparsePoint)!=0)throw Bad("workspace unavailable");
                        work=Path.Combine(temporaryRoot,"ocu-acp-"+Guid.NewGuid().ToString("N"));
                        if(Directory.Exists(work)||File.Exists(work))throw Bad("workspace collision");
                        Directory.CreateDirectory(work);
                        if(Directory.GetFileSystemEntries(work).Length!=0||(File.GetAttributes(work)&FileAttributes.ReparsePoint)!=0)throw Bad("workspace unavailable");
                        bool node=!String.IsNullOrEmpty(nodeExe);
                        using(var child=new NativeChild(node?nodeExe:exe,Arguments[kind],node?nodeSha:sha,work,token,allowed,node?exe:null,node?sha:null)){
                            using(var session=new Session(child,token,allowed)){
                                var initialized=session.Call(1,"initialize",Obj("protocolVersion",1,"clientCapabilities",Obj(),"clientInfo",Obj("name","open-computeruse","version","4.6.3")),null,null);
                                if(!(Get(initialized,"protocolVersion") is int)||(int)initialized["protocolVersion"]!=1)throw Bad("unsupported protocol version");
                                // Grok's official cached_token ACP authentication uses an
                                // already logged-in native profile. No key, token, account
                                // credential, terminal auth or interactive login is passed.
                                if(kind=="grok"){
                                    var methods=Get(initialized,"authMethods") as System.Collections.IList;
                                    if(methods==null||methods.Count<1||methods.Count>32)throw Bad("cached login not advertised");
                                    var ids=new HashSet<string>(StringComparer.Ordinal);
                                    foreach(var method in methods){string authId=Str(Map(method),"id");if(authId.Length==0||authId.Length>128||!ids.Add(authId))throw Bad("invalid authentication methods");}
                                    if(!ids.Contains("cached_token"))throw Bad("cached login not advertised");
                                    session.Call(4,"authenticate",Obj("methodId","cached_token"),null,null);
                                }
                                var created=session.Call(2,"session/new",Obj("cwd",work,"mcpServers",new object[0]),null,null);
                                string sid=SessionKey(created);
                                session.SessionId=sid;
                                if(probe){session.Check();session.Retire(true);return "ACP protocol 1";}
                                // Session-local only. Do not change the user's model, permissions or profile.
                                if((pending!=null || sidekick) && kind=="antigravity" && NeedLowThought(created)){
                                    var options=session.Call(4,"session/set_config_option",
                                        Obj("sessionId",sid,"configId","thought_level","value","low"),sid,null);
                                    CheckLowThought(created,options);
                                }
                                if((pending!=null || sidekick) && kind=="antigravity"){
                                    ConfigOption(created,"model");
                                    ConfigOption(created,"mode");
                                    session.PinnedOptions=created;
                                }
                                int requestId=5;
                                while(true){
                                    Turn turn=null;
                                    if(pending!=null){
                                        deadline.CancelAfter(Timeout.Infinite);
                                        turn=pending.Take(token);
                                        deadline.CancelAfter(60000);
                                        session.Check();
                                        instructions=turn.Instructions;
                                        prompt=turn.Prompt;
                                    }
                                    var text=new StringBuilder();
                                    if(turn!=null && turn.Sent!=null)turn.Sent();
                                    var ended=session.Call(pending==null?3:requestId++,"session/prompt",Obj("sessionId",sid,"prompt",new object[]{Obj("type","text","text",instructions+"\n\n"+prompt)}),sid,text,turn==null?null:turn.FirstChunk,turn==null?null:turn.Partial);
                                    if(Str(ended,"stopReason")!="end_turn"||text.Length==0)throw Bad("incomplete planner response");
                                    session.Check();
                                    if(turn==null){session.Retire();return text.ToString();}
                                    turn.Reply.TrySetResult(text.ToString());
                                }
                            }
                        }
                    }catch(OperationCanceledException){throw;}
                    catch(ProtocolFailure){token.ThrowIfCancellationRequested();if(!allowed())throw new OperationCanceledException("ACP route revoked");throw;}
                    catch(Exception){token.ThrowIfCancellationRequested();if(!allowed())throw new OperationCanceledException("ACP route revoked");throw Bad("transport or invalid response");}
                    finally{if(work!=null)CleanWorkspace(work);}
                }
            },ct);
        }
        private static void CleanWorkspace(string path)
        {
            // Never recursively follow a reparse point left by a native agent.
            // A nonempty/modified workspace is deliberately retained instead of
            // deleting unknown content which may resolve outside our directory.
            try{if((File.GetAttributes(path)&FileAttributes.ReparsePoint)==0&&Directory.GetFileSystemEntries(path).Length==0)Directory.Delete(path,false);}catch{}
        }
        private sealed class Session : IDisposable
        {
            private readonly NativeChild child;private readonly CancellationToken token;private readonly Func<bool> allowed;
            private readonly CancellationTokenRegistration registration;private readonly Timer poll;private readonly Task stderr;
            private readonly byte[] inputBuffer=new byte[4096];private int inputAt,inputEnd;private int total,frames,aborted,stderrExceeded;private readonly object sendLock=new object();
            public volatile string SessionId;
            public Json PinnedOptions;
            public Session(NativeChild c,CancellationToken t,Func<bool> a){child=c;token=t;allowed=a;
                registration=t.Register(Abort);poll=new Timer(_=>{try{if(!allowed())Abort();}catch{Abort();}},null,100,100);
                stderr=Task.Run(()=>{try{byte[] b=new byte[4096];int n,k=0;while((n=c.Err.Read(b,0,b.Length))>0){k+=n;if(k>MaxStderr){Interlocked.Exchange(ref stderrExceeded,1);Abort();return;}}}catch{}});
            }
            public void Check(){token.ThrowIfCancellationRequested();if(Volatile.Read(ref aborted)!=0||!allowed())throw new OperationCanceledException("ACP route revoked or transport aborted");}
            private void Abort(){if(Interlocked.Exchange(ref aborted,1)!=0)return;
                string sid=SessionId;if(sid!=null){var cancel=Task.Run(()=>{try{Write(Obj("jsonrpc","2.0","method","session/cancel","params",Obj("sessionId",sid)));}catch{}});try{cancel.Wait(100);}catch{}}
                child.Kill();}
            private void Send(Json d){Check();Write(d);}
            private void Write(Json d){byte[] b=Utf8.GetBytes(Serializer().Serialize(d)+"\n");if(b.Length>MaxFrame)throw Bad("oversized request");lock(sendLock){child.In.Write(b,0,b.Length);child.In.Flush();}}
            private int ReadByte(){if(inputAt==inputEnd){inputEnd=child.Out.Read(inputBuffer,0,inputBuffer.Length);inputAt=0;if(inputEnd==0)return -1;}return inputBuffer[inputAt++];}
            private Json Read(){Check();using(var m=new MemoryStream()){
                int v;while((v=ReadByte())>=0&&v!=10){if(m.Length>=MaxFrame||++total>MaxTotal)throw Bad("oversized response");m.WriteByte((byte)v);}
                if(v<0)throw Bad("agent closed transport");return Decode(m);
            }}
            private Json Decode(MemoryStream m){if(++frames>512)throw Bad("too many frames");
                string raw=Utf8.GetString(m.ToArray());if(raw.EndsWith("\r",StringComparison.Ordinal))raw=raw.Substring(0,raw.Length-1);
                new StrictJson(raw).Validate();var d=Map(Serializer().DeserializeObject(raw));if(Str(d,"jsonrpc")!="2.0")throw Bad("invalid protocol frame");return d;
            }
            public Json Call(int id,string method,Json args,string sid,StringBuilder text,Action firstChunk=null,Action<string> partial=null){
                Send(Obj("jsonrpc","2.0","id",id,"method",method,"params",args));
                string provisional=null;
                while(true){var d=Read();object requestId=Get(d,"id");
                    if(d.ContainsKey("method")){
                        string m=Str(d,"method");
                        if(d.ContainsKey("result")||d.ContainsKey("error")||!d.ContainsKey("params")||d.Count!=(d.ContainsKey("id")?4:3))throw Bad("invalid request frame");
                        if(d.ContainsKey("id")){
                            if(!ValidId(requestId))throw Bad("invalid agent request id");
                            // No editor filesystem, terminal, permission or other tool service.
                            if(m=="session/request_permission")Send(Obj("jsonrpc","2.0","id",requestId,"result",Obj("outcome",Obj("outcome","cancelled"))));
                            else Send(Obj("jsonrpc","2.0","id",requestId,"error",Obj("code",-32601,"message","Client method unavailable")));
                            throw Bad("agent requested client activity");
                        }
                        if(m!="session/update")throw Bad("unexpected agent activity");
                        var p=Map(Get(d,"params"));string observed=SessionKey(p);var update=Map(Get(p,"update"));string type=Str(update,"sessionUpdate");
                        if(method=="session/new"&&sid==null){
                            if(!Advisory(update))throw Bad("unexpected session creation activity");
                            if(provisional!=null&&provisional!=observed)throw Bad("session mismatch");
                            provisional=observed;continue;
                        }
                        if(sid==null||observed!=sid)throw Bad("session mismatch");
                        if(PinnedOptions!=null){
                        if(type=="config_option_update")CheckLowThought(PinnedOptions,update);
                        if(type=="current_mode_update" && Str(update,"currentModeId")!=Str(ConfigOption(PinnedOptions,"mode"),"currentValue"))
                            throw Bad("agent permission mode changed");
                    }
                    if(Advisory(update))continue;
                        if(text==null)throw Bad("unexpected content before prompt");
                        if(type!="agent_message_chunk"&&type!="agent_thought_chunk")throw Bad("agent attempted tool or unsupported activity");
                        var content=Map(Get(update,"content"));if(Str(content,"type")!="text")throw Bad("non-text agent content");
                        string chunk=Str(content,"text");
                        if(type=="agent_message_chunk"){
                            if(text.Length+chunk.Length>MaxText)throw Bad("planner output too large");
                            // Progress only. Never expose a fragment as an executable decision.
                            if(text.Length==0 && chunk.Length>0 && firstChunk!=null)firstChunk();
                            text.Append(chunk);
                            if(partial!=null)partial(text.ToString());
                        }
                        continue;
                    }
                    if(d.Count!=3||!(requestId is int)||(int)requestId!=id||!d.ContainsKey("result")||d.ContainsKey("error"))throw Bad("unexpected or failed response");
                    var result=Map(d["result"]);
                    if(method=="session/new"&&provisional!=null&&SessionKey(result)!=provisional)throw Bad("session mismatch");
                    return result;
                }
            }
            private void DrainProbeAdvisories(int graceMs,bool retired){
                // Peek the pipe before reading: a partial/late frame must never
                // block probe retirement or bypass the normal frame/output caps.
                var clock=Stopwatch.StartNew();using(var frame=new MemoryStream()){
                    while(true){
                        if(!retired)Check();
                        if(inputAt==inputEnd){int available=child.AvailableOutput();
                            if(available==0){if(clock.ElapsedMilliseconds>=graceMs)break;Thread.Sleep(10);continue;}
                            inputEnd=child.Out.Read(inputBuffer,0,Math.Min(available,inputBuffer.Length));inputAt=0;
                            if(inputEnd==0)throw Bad("unexpected agent output retirement");
                        }
                        int v=inputBuffer[inputAt++];
                        if(v==10){var d=Decode(frame);frame.SetLength(0);frame.Position=0;
                            if(d.Count!=3||d.ContainsKey("id")||Str(d,"method")!="session/update")throw Bad("late agent activity after probe");
                            var p=Map(Get(d,"params"));if(SessionKey(p)!=SessionId||!Advisory(Map(Get(p,"update"))))throw Bad("late agent activity after probe");
                        }else{if(frame.Length>=MaxFrame||++total>MaxTotal)throw Bad("oversized response");frame.WriteByte((byte)v);}
                    }
                    if(frame.Length!=0)throw Bad("incomplete advisory frame");
                }
            }
            public void Retire(bool probe=false){
                if(probe)DrainProbeAdvisories(250,false);
                Abort();if(!child.Retired)throw Bad("agent retirement unconfirmed");
                if(!stderr.Wait(1000)||Volatile.Read(ref stderrExceeded)!=0)throw Bad("agent stderr limit or retirement unconfirmed");
                if(probe)DrainProbeAdvisories(0,true);
                else if(inputAt!=inputEnd||child.AvailableOutput()!=0)throw Bad("late agent activity after response");
                token.ThrowIfCancellationRequested();if(!allowed())throw new OperationCanceledException("ACP route revoked");}
            public void Dispose(){
                Abort();poll.Dispose();registration.Dispose();try{stderr.Wait(1000);}catch{}
            }
        }

        // Launch suspended and place the process into a kill-on-close Job before
        // any provider code runs. Only the intended three pipe handles inherit.
        // The image stays locked through CreateProcess; every parent is opened
        // without delete sharing to prevent directory substitution while launching.
        private sealed class NativeChild : IDisposable
        {
            public FileStream In,Out,Err;private IntPtr job,process;private readonly object sync=new object();private volatile bool retired;private FileStream entryImage;private readonly List<IntPtr> entryParents=new List<IntPtr>();public bool Retired{get{return retired;}}
            private const uint Inherit=1, FileRead=0x80000000, ShareRead=1, ShareWrite=2, OpenExisting=3,
                BackupSemantics=0x02000000, OpenReparse=0x00200000, Suspended=4, Extended=0x80000, UnicodeEnv=0x400,
                NoWindow=0x08000000, StartStd=0x100, KillOnClose=0x2000;
            private static readonly IntPtr Invalid=new IntPtr(-1);
            [StructLayout(LayoutKind.Sequential)] private struct Security {public int length;public IntPtr descriptor;public int inherit;}
            [StructLayout(LayoutKind.Sequential)] private struct Startup {public int cb;public IntPtr reserved,desktop,title;public int x,y,xSize,ySize,xChars,yChars,fill,flags;public short show,reserved2;public IntPtr reservedBytes,hIn,hOut,hErr;}
            [StructLayout(LayoutKind.Sequential)] private struct StartupEx {public Startup start;public IntPtr attributes;}
            [StructLayout(LayoutKind.Sequential)] private struct ProcessInfo {public IntPtr process,thread;public uint pid,tid;}
            [StructLayout(LayoutKind.Sequential)] private struct BasicLimit {public long processTime,jobTime;public uint flags;public UIntPtr min,max;public uint active;public UIntPtr affinity;public uint priority,scheduling;}
            [StructLayout(LayoutKind.Sequential)] private struct Accounting {public long totalUser,totalKernel,periodUser,periodKernel;public uint pageFaults,totalProcesses,activeProcesses,terminatedProcesses;}
            [StructLayout(LayoutKind.Sequential)] private struct IoCounters {public ulong readOp,writeOp,otherOp,readBytes,writeBytes,otherBytes;}
            [StructLayout(LayoutKind.Sequential)] private struct ExtendedLimit {public BasicLimit basic;public IoCounters io;public UIntPtr processMem,jobMem,peakProcess,peakJob;}
            [DllImport("kernel32",SetLastError=true)]private static extern bool PeekNamedPipe(SafeFileHandle pipe,IntPtr buffer,uint size,IntPtr read,out uint available,IntPtr left);
            [DllImport("kernel32",SetLastError=true)]private static extern bool CreatePipe(out IntPtr read,out IntPtr write,ref Security attrs,uint size);
            [DllImport("kernel32",SetLastError=true)]private static extern bool SetHandleInformation(IntPtr handle,uint mask,uint flags);
            [DllImport("kernel32",SetLastError=true)]private static extern bool CloseHandle(IntPtr handle);
            [DllImport("kernel32",SetLastError=true)]private static extern IntPtr CreateJobObject(IntPtr attrs,IntPtr name);
            [DllImport("kernel32",SetLastError=true)]private static extern bool SetInformationJobObject(IntPtr j,int cls,ref ExtendedLimit info,uint length);
            [DllImport("kernel32",SetLastError=true)]private static extern bool AssignProcessToJobObject(IntPtr j,IntPtr p);
            [DllImport("kernel32",SetLastError=true)]private static extern bool QueryInformationJobObject(IntPtr j,int cls,out Accounting info,uint size,IntPtr returned);
            [DllImport("kernel32",SetLastError=true)]private static extern bool TerminateJobObject(IntPtr j,uint exit);
            [DllImport("kernel32",SetLastError=true)]private static extern bool TerminateProcess(IntPtr p,uint exit);
            [DllImport("kernel32",SetLastError=true)]private static extern uint ResumeThread(IntPtr thread);
            [DllImport("kernel32",SetLastError=true)]private static extern uint WaitForSingleObject(IntPtr h,uint millis);
            [DllImport("kernel32",SetLastError=true)]private static extern bool InitializeProcThreadAttributeList(IntPtr p,int count,uint flags,ref IntPtr size);
            [DllImport("kernel32",SetLastError=true)]private static extern bool UpdateProcThreadAttribute(IntPtr p,uint flags,IntPtr attr,IntPtr value,IntPtr size,IntPtr prev,IntPtr returned);
            [DllImport("kernel32")]private static extern void DeleteProcThreadAttributeList(IntPtr p);
            [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]private static extern bool CreateProcess(string app,StringBuilder cmd,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref StartupEx startup,out ProcessInfo pi);
            [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]private static extern IntPtr CreateFile(string path,uint access,uint share,IntPtr attrs,uint creation,uint flags,IntPtr template);
            private static void Close(ref IntPtr h){if(h!=IntPtr.Zero&&h!=Invalid)CloseHandle(h);h=IntPtr.Zero;}
            private static void Need(bool value){if(!value)throw Bad("isolated process launch failed");}
            private static IntPtr EnvironmentBlock(string cwd){
                // Deliberately no model credentials, OCU secrets or arbitrary environment variables.
                // Native profile lookup remains possible by design and is disclosed separately.
                string[] keys={"SystemRoot","WINDIR","PATH","PATHEXT","USERPROFILE","APPDATA","LOCALAPPDATA","HOMEDRIVE","HOMEPATH","USERNAME","PROGRAMDATA","ProgramFiles","ProgramFiles(x86)","ProgramW6432","SystemDrive","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS","LANG"};
                var env=new SortedDictionary<string,string>(StringComparer.OrdinalIgnoreCase);
                foreach(string key in keys){string value=Environment.GetEnvironmentVariable(key);if(!String.IsNullOrEmpty(value))env[key]=value;}
                env["TEMP"]=cwd;env["TMP"]=cwd;
                var b=new StringBuilder();foreach(var kv in env)b.Append(kv.Key).Append('=').Append(kv.Value).Append('\0');b.Append('\0');
                return Marshal.StringToHGlobalUni(b.ToString());
            }
            public NativeChild(string exe,string args,string sha,string cwd,CancellationToken token,Func<bool> allowed,string entry,string entrySha){
                IntPtr childIn=IntPtr.Zero,childOut=IntPtr.Zero,childErr=IntPtr.Zero,parentIn=IntPtr.Zero,parentOut=IntPtr.Zero,parentErr=IntPtr.Zero;
                IntPtr attr=IntPtr.Zero,list=IntPtr.Zero,env=IntPtr.Zero,thread=IntPtr.Zero;bool initialized=false;
                var dirs=new List<IntPtr>();
                try{
                    for(var d=Directory.GetParent(exe);d!=null;d=d.Parent){IntPtr h=CreateFile(d.FullName,0,ShareRead|ShareWrite,IntPtr.Zero,OpenExisting,BackupSemantics|OpenReparse,IntPtr.Zero);Need(h!=Invalid);dirs.Add(h);}
                    bool node=entry!=null;
                    if(node){
                        for(var d=Directory.GetParent(entry);d!=null;d=d.Parent){IntPtr h=CreateFile(d.FullName,0,ShareRead|ShareWrite,IntPtr.Zero,OpenExisting,BackupSemantics|OpenReparse,IntPtr.Zero);Need(h!=Invalid);entryParents.Add(h);}
                        Need(EntrypointPath(entry));entryImage=new FileStream(entry,FileMode.Open,FileAccess.Read,FileShare.Read);
                        Need(Hash(entryImage,false)==entrySha&&EntrypointPath(entry));
                    }
                    Need(NativePath(exe,node));
                    using(var image=new FileStream(exe,FileMode.Open,FileAccess.Read,FileShare.Read)){
                        Need(Hash(image)==sha);Need(NativePath(exe,node));
                        var sa=new Security{length=Marshal.SizeOf(typeof(Security)),inherit=1};
                        Need(CreatePipe(out childIn,out parentIn,ref sa,0));Need(CreatePipe(out parentOut,out childOut,ref sa,0));Need(CreatePipe(out parentErr,out childErr,ref sa,0));
                        Need(SetHandleInformation(parentIn,Inherit,0));Need(SetHandleInformation(parentOut,Inherit,0));Need(SetHandleInformation(parentErr,Inherit,0));
                        job=CreateJobObject(IntPtr.Zero,IntPtr.Zero);Need(job!=IntPtr.Zero);var limit=new ExtendedLimit();limit.basic.flags=KillOnClose;
                        Need(SetInformationJobObject(job,9,ref limit,(uint)Marshal.SizeOf(typeof(ExtendedLimit))));
                        IntPtr size=IntPtr.Zero;InitializeProcThreadAttributeList(IntPtr.Zero,1,0,ref size);Need(size!=IntPtr.Zero);attr=Marshal.AllocHGlobal(size);
                        Need(InitializeProcThreadAttributeList(attr,1,0,ref size));initialized=true;
                        list=Marshal.AllocHGlobal(IntPtr.Size*3);Marshal.WriteIntPtr(list,0,childIn);Marshal.WriteIntPtr(list,IntPtr.Size,childOut);Marshal.WriteIntPtr(list,IntPtr.Size*2,childErr);
                        Need(UpdateProcThreadAttribute(attr,0,new IntPtr(0x20002),list,new IntPtr(IntPtr.Size*3),IntPtr.Zero,IntPtr.Zero));
                        env=EnvironmentBlock(cwd);var sx=new StartupEx{attributes=attr,start=new Startup{cb=Marshal.SizeOf(typeof(StartupEx)),flags=(int)StartStd,hIn=childIn,hOut=childOut,hErr=childErr}};
                        ProcessInfo pi;Need(CreateProcess(exe,new StringBuilder("\""+exe+"\""+(node?" \""+entry+"\"":"")+(args.Length==0?"":" "+args)),IntPtr.Zero,IntPtr.Zero,true,Suspended|Extended|UnicodeEnv|NoWindow,env,cwd,ref sx,out pi));
                        process=pi.process;thread=pi.thread;Need(AssignProcessToJobObject(job,process));
                        Close(ref childIn);Close(ref childOut);Close(ref childErr);
                        In=new FileStream(new SafeFileHandle(parentIn,true),FileAccess.Write);parentIn=IntPtr.Zero;
                        Out=new FileStream(new SafeFileHandle(parentOut,true),FileAccess.Read,1);parentOut=IntPtr.Zero;
                        Err=new FileStream(new SafeFileHandle(parentErr,true),FileAccess.Read);parentErr=IntPtr.Zero;
                        token.ThrowIfCancellationRequested();if(!allowed())throw new OperationCanceledException("ACP route revoked");
                        Need(ResumeThread(thread)!=0xffffffff);
                    }
                }catch{if(process!=IntPtr.Zero)TerminateProcess(process,1);Dispose();throw;}
                finally{Close(ref thread);Close(ref childIn);Close(ref childOut);Close(ref childErr);Close(ref parentIn);Close(ref parentOut);Close(ref parentErr);
                    if(initialized)DeleteProcThreadAttributeList(attr);if(attr!=IntPtr.Zero)Marshal.FreeHGlobal(attr);if(list!=IntPtr.Zero)Marshal.FreeHGlobal(list);if(env!=IntPtr.Zero)Marshal.FreeHGlobal(env);
                    foreach(var d in dirs)CloseHandle(d);
                }
            }
            public int AvailableOutput(){uint available;if(PeekNamedPipe(Out.SafeFileHandle,IntPtr.Zero,0,IntPtr.Zero,out available,IntPtr.Zero))return (int)Math.Min(available,(uint)Int32.MaxValue);
                int error=Marshal.GetLastWin32Error();if(error==109||error==232)return 0;throw Bad("output retirement unconfirmed");}
            public void Kill(){lock(sync){if(job!=IntPtr.Zero){try{bool requested=TerminateJobObject(job,1);var watch=Stopwatch.StartNew();do{Accounting info;if(!QueryInformationJobObject(job,1,out info,(uint)Marshal.SizeOf(typeof(Accounting)),IntPtr.Zero))break;if(info.activeProcesses==0&&process!=IntPtr.Zero&&WaitForSingleObject(process,0)==0){retired=true;break;}if(!requested)break;Thread.Sleep(20);}while(watch.ElapsedMilliseconds<2000);}finally{Close(ref job);}}}}
            public void Dispose(){Kill();lock(sync){Close(ref process);}try{if(In!=null)In.Dispose();}catch{}try{if(Out!=null)Out.Dispose();}catch{}try{if(Err!=null)Err.Dispose();}catch{}try{if(entryImage!=null)entryImage.Dispose();}catch{}foreach(var h in entryParents)CloseHandle(h);entryParents.Clear();}
        }
    }
}
