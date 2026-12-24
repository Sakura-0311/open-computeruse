using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Json=System.Collections.Generic.Dictionary<string,object>;

namespace OpenComputerUseDesktop
{
    // Local-only scoped bridge. No DSH CLI execution, raw auth discovery, arbitrary URL, proxy, redirect or fallback.
    internal static class DshHostClient
    {
        private const int Limit = 65536;
        private static int suspended;
        private static readonly object ConsentSync=new object();
        private static string ConsentFile { get { return Path.Combine(AppPaths.GetUserDataDir(), "dsh-ocu-consent", "consent.dpapi"); } }
        internal static string ConsentRegistryPath
        {
            get
            {
                string state=Path.GetFullPath(AppPaths.GetUserDataDir()).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar).ToUpperInvariant();
                using(var sha=SHA256.Create())return @"Software\OpenComputerUse\DshHostConsent\"+BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(state))).Replace("-","").ToLowerInvariant();
            }
        }
        private static string RegistryConsent()
        {using(var key=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(ConsentRegistryPath,false))return key==null?null:key.GetValue("Consent",null,Microsoft.Win32.RegistryValueOptions.DoNotExpandEnvironmentNames) as string;}
        private static void WriteRegistryConsent(string value)
        {using(var key=Microsoft.Win32.Registry.CurrentUser.CreateSubKey(ConsentRegistryPath)){if(key==null)throw new IOException();key.SetValue("Consent",value,Microsoft.Win32.RegistryValueKind.String);key.Flush();}}
        // Host enable is not OCU consent. The separate durable marker defaults off and is
        // scoped to the exact generation/provider/model explicitly accepted in the desktop.
        internal static bool IsAllowed(PlannerSettings settings)
        {
            lock(ConsentSync)
            {
            if(Volatile.Read(ref suspended)!=0 || settings==null || !settings.IsDsh)return false;
            try
            {
                var f=new FileInfo(ConsentFile);if(!f.Exists||f.Length<=0||f.Length>4096||!NoReparse(f.FullName)||!SecureAcl(Directory.GetAccessControl(f.DirectoryName))||!SecureAcl(File.GetAccessControl(f.FullName)))return false;
                byte[] packed=ReadBoundedBytes(f.FullName);if(packed==null)return false;byte[] plain=ProtectedData.Unprotect(packed,null,DataProtectionScope.CurrentUser);Json data;try{string raw=new UTF8Encoding(false,true).GetString(plain);RejectDuplicateKeys(raw);data=Serializer().Deserialize<Json>(raw);}finally{Array.Clear(plain,0,plain.Length);}
                var discovery=ReadDiscovery();
                return data!=null&&data.Count==8&&data["schema"] is int&&(int)data["schema"]==1&&data["enabled"] is bool&&(bool)data["enabled"]&&
                       (string)data["generation"]==settings.DshGeneration&&(string)data["provider"]==settings.DshProvider&&(string)data["model"]==settings.DshModel&&(string)data["reasoning_effort"]==settings.DshEffort&&(string)data["identity"]==settings.DshIdentity&&(string)data["consent_id"]==settings.DshConsentId&&String.Equals(settings.DshConsentId,RegistryConsent(),StringComparison.Ordinal)&&discovery!=null&&discovery.Generation==settings.DshGeneration&&Fingerprint(discovery)==settings.DshIdentity;
            } catch{return false;}
            }
        }
        private static void WriteConsent(bool enabled,PlannerSettings settings)
        {
            string path=ConsentFile;string dir=Path.GetDirectoryName(path);var parent=Path.GetDirectoryName(dir);
            if(!Directory.Exists(parent))Directory.CreateDirectory(parent);
            if(!NoReparse(parent))throw new IOException();
            using(var identity=WindowsIdentity.GetCurrent())
            {
                var user=identity.User;var system=new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);
                if(!Directory.Exists(dir))
                {
                    var acl=new DirectorySecurity();acl.SetOwner(user);acl.SetAccessRuleProtection(true,false);
                    foreach(var sid in new[]{user,system})acl.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
                    Directory.CreateDirectory(dir,acl);
                }
                if(!NoReparse(dir)||!SecureAcl(Directory.GetAccessControl(dir)))throw new IOException();
                if(File.Exists(path)&&(!NoReparse(path)||!SecureAcl(File.GetAccessControl(path))))throw new IOException();
                string tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
                try
                {
                    var plain=Encoding.UTF8.GetBytes(Serializer().Serialize(new {schema=1,enabled=enabled,generation=enabled?settings.DshGeneration:"",provider=enabled?settings.DshProvider:"",model=enabled?settings.DshModel:"",reasoning_effort=enabled?settings.DshEffort:"",identity=enabled?settings.DshIdentity:"",consent_id=enabled?settings.DshConsentId:""}));
                    try{File.WriteAllBytes(tmp,ProtectedData.Protect(plain,null,DataProtectionScope.CurrentUser));}finally{Array.Clear(plain,0,plain.Length);}
                    var acl=new FileSecurity();acl.SetOwner(user);acl.SetAccessRuleProtection(true,false);
                    foreach(var sid in new[]{user,system})acl.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,AccessControlType.Allow));
                    File.SetAccessControl(tmp,acl);
                    if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path);
                } finally{if(File.Exists(tmp))File.Delete(tmp);}
            }
        }
        internal static bool CanKeepSavedRoute(PlannerSettings original, PlannerSettings current, Status verified)
        {
            return MatchesSavedBinding(original, current, verified) && IsAllowed(current);
        }

        internal static bool MatchesSavedBinding(PlannerSettings original, PlannerSettings current, Status verified)
        {
            return original != null && current != null && current.IsDsh && original.IsDsh &&
                original.Valid() && current.Valid() && !String.IsNullOrEmpty(current.PlannerId) &&
                current.PlannerId == original.PlannerId && current.DshConsentId == original.DshConsentId &&
                current.DshGeneration == original.DshGeneration && current.DshIdentity == original.DshIdentity &&
                current.DshProvider == original.DshProvider && current.DshModel == original.DshModel &&
                current.DshEffort == original.DshEffort &&
                verified != null && verified.Plan && current.DshGeneration == verified.Generation &&
                current.DshIdentity == verified.Identity && current.DshProvider == verified.Provider &&
                current.DshModel == verified.Model && current.DshEffort == verified.Effort;
        }
        internal static void Enable(PlannerSettings settings,Status s)
        {
            if(settings==null)throw Error("unavailable");settings.DshConsentId=Guid.NewGuid().ToString("N");
            if(!settings.Valid()||s==null||!s.Plan||settings.DshGeneration!=s.Generation||settings.DshProvider!=s.Provider||settings.DshModel!=s.Model||settings.DshEffort!=s.Effort||settings.DshIdentity!=s.Identity||!IsIdentityCurrent(s.Generation,s.Identity))throw Error("unavailable");
            lock(ConsentSync){Interlocked.Exchange(ref suspended,1);WriteConsent(true,settings);WriteRegistryConsent(settings.DshConsentId);Interlocked.Exchange(ref suspended,0);}
        }
        internal static void Disable()
        {
            bool markerFailed=false,fileFailed=false;
            lock(ConsentSync)
            {
                Interlocked.Exchange(ref suspended,1);
                // Independent durable tombstone first: a locked consent file cannot resurrect
                // the route after process restart, and missing registry marker fails closed.
                try{WriteRegistryConsent("revoked");}catch{markerFailed=true;}
                try{if(File.Exists(ConsentFile)){if(!NoReparse(ConsentFile))throw new IOException();File.Delete(ConsentFile);}if(File.Exists(ConsentFile))throw new IOException();}catch{fileFailed=true;}
            }
            PlannerSettings.NotifyChanged();if(markerFailed&&fileFailed)throw Error("revoke_failed");
        }
        private static readonly HttpClient Client = new HttpClient(new HttpClientHandler { UseProxy=false, AllowAutoRedirect=false, UseCookies=false }) { Timeout=Timeout.InfiniteTimeSpan };
        private sealed class Discovery
        {
            internal int Port, Pid;
            internal string Token, Generation;
            internal DateTimeOffset Started;
        }
        internal sealed class Status
        {
            internal string Generation, Provider, Model, Effort, Identity;
            internal bool Plan, Asr, AsrReady;
        }
        private static JavaScriptSerializer Serializer(){return new JavaScriptSerializer {MaxJsonLength=6000000, RecursionLimit=8};}
        internal static bool ValidIdentity(string value){return value!=null&&Regex.IsMatch(value,"^[a-f0-9]{64}$");}
        internal static bool ValidGeneration(string value){Guid id;return value!=null&&value.Length==36&&Guid.TryParseExact(value,"D",out id)&&id!=Guid.Empty;}
        internal static bool ValidEffort(string value){return value!=null&&value.Length<=32&&(value.Length==0||ValidLabel(value));}
        internal static bool ValidLabel(string value){return !String.IsNullOrEmpty(value)&&value.Length<=128&&!Regex.IsMatch(value,@"[:@?#\s\x00-\x1f\x7f]")&&!Regex.IsMatch(value,@"(?:^|[/_-])(?:sk|key|token|secret)[-_][A-Za-z0-9_-]{12,}",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);}
        private static bool SecureAcl(FileSystemSecurity acl)
        {
            using(var id=WindowsIdentity.GetCurrent())
            {
                var user=id.User;var system=new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);
                if(user==null||!acl.AreAccessRulesProtected||!user.Equals(acl.GetOwner(typeof(SecurityIdentifier))))return false;
                bool read=false;
                foreach(FileSystemAccessRule rule in acl.GetAccessRules(true,true,typeof(SecurityIdentifier)))
                {
                    if(rule.AccessControlType!=AccessControlType.Allow)continue;
                    var sid=rule.IdentityReference as SecurityIdentifier;
                    if(rule.IsInherited||(!user.Equals(sid)&&!system.Equals(sid)))return false;
                    if(user.Equals(sid)&&(rule.FileSystemRights&FileSystemRights.ReadData)!=0)read=true;
                }
                return read;
            }
        }
        private static bool NoReparse(string path)
        {
            var full=Path.GetFullPath(path);if(full.StartsWith("\\\\",StringComparison.Ordinal))return false;
            if((File.GetAttributes(full)&FileAttributes.ReparsePoint)!=0)return false;
            for(var parent=Directory.GetParent(full);parent!=null;parent=parent.Parent)
                if((parent.Attributes&FileAttributes.ReparsePoint)!=0)return false;
            return true;
        }
        private static byte[] ReadBoundedBytes(string path)
        {
            using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete))
            {
                if(f.Length<=0||f.Length>4096)return null;byte[] b=new byte[(int)f.Length];int at=0;
                while(at<b.Length){int n=f.Read(b,at,b.Length-at);if(n<=0)return null;at+=n;}if(f.ReadByte()!=-1)return null;return b;
            }
        }
        private static void RejectDuplicateKeys(string raw)
        {
            var stack=new Stack<HashSet<string>>();var json=new JavaScriptSerializer();
            for(int i=0;i<raw.Length;i++)
            {
                char c=raw[i];
                if(c=='{'||c=='[')stack.Push(c=='{'?new HashSet<string>(StringComparer.Ordinal):null);
                else if(c=='}'||c==']'){if(stack.Count==0||(stack.Peek()!=null)!=(c=='}'))throw new InvalidDataException();stack.Pop();}
                else if(c=='"')
                {
                    int first=i++;for(;i<raw.Length;i++){if(raw[i]=='\\')i++;else if(raw[i]=='"')break;}
                    if(i>=raw.Length)throw new InvalidDataException();int next=i+1;while(next<raw.Length&&Char.IsWhiteSpace(raw[next]))next++;
                    if(next<raw.Length&&raw[next]==':'&&(stack.Count==0||stack.Peek()==null||!stack.Peek().Add(json.Deserialize<string>(raw.Substring(first,i-first+1)))))throw new InvalidDataException();
                }
            }
            if(stack.Count!=0)throw new InvalidDataException();
        }
        private static Discovery ReadDiscovery()
        {
            try
            {
                string state=AppPaths.GetUserDataDir(); // isolated overrides deliberately respect the application's local state contract
                string dir=Path.Combine(state,"dsh-bridge");string file=Path.Combine(dir,"discovery.json");
                if(!NoReparse(state)||!NoReparse(dir)||!NoReparse(file)||!SecureAcl(Directory.GetAccessControl(dir))||!SecureAcl(File.GetAccessControl(file)))return null;
                byte[] bytes;
                using(var f=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete))
                {
                    if(f.Length<32||f.Length>4096)return null;bytes=new byte[(int)f.Length];int p=0;
                    while(p<bytes.Length){int n=f.Read(bytes,p,bytes.Length-p);if(n<=0)return null;p+=n;}
                    if(f.ReadByte()!=-1)return null;
                }
                if(!NoReparse(file)||!SecureAcl(File.GetAccessControl(file)))return null;
                string raw=new UTF8Encoding(false,true).GetString(bytes);Array.Clear(bytes,0,bytes.Length);
                RejectDuplicateKeys(raw);var d=Serializer().Deserialize<Json>(raw);if(d==null||d.Count<6||d.Count>7)return null;
                foreach(string k in d.Keys)if(k!="version"&&k!="port"&&k!="token"&&k!="generation"&&k!="pid"&&k!="started_at"&&k!="process_started_at")return null;
                // Reject duplicate member names (serializer otherwise silently replaces them).
                foreach(string k in d.Keys)if(Regex.Matches(raw,"\""+Regex.Escape(k)+"\"\\s*:").Count!=1)return null;
                if(!(d["version"] is int)||(int)d["version"]!=1||!(d["port"] is int)||!(d["pid"] is int))return null;
                int port=(int)d["port"], pid=(int)d["pid"];string token=d["token"] as string, gen=d["generation"] as string;
                DateTimeOffset started;
                if(port<1024||port>65535||pid<=0||token==null||!Regex.IsMatch(token,"^[a-f0-9]{64}$")||!ValidGeneration(gen)||!DateTimeOffset.TryParse(d["started_at"] as string,CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out started)||started>DateTimeOffset.UtcNow.AddSeconds(5))return null;
                using(var proc=Process.GetProcessById(pid))
                {
                    if(proc.HasExited||new DateTimeOffset(proc.StartTime)>started.AddSeconds(2))return null;
                    object optional;
                    if(d.TryGetValue("process_started_at",out optional))
                    {DateTimeOffset ps;if(!DateTimeOffset.TryParse(optional as string,CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out ps)||Math.Abs((ps-new DateTimeOffset(proc.StartTime)).TotalSeconds)>10)return null;}
                }
                return new Discovery{Port=port,Pid=pid,Token=token,Generation=gen,Started=started};
            }
            catch{return null;}
        }
        private static bool Same(Discovery a,Discovery b){return a!=null&&b!=null&&a.Port==b.Port&&a.Pid==b.Pid&&a.Generation==b.Generation&&a.Token==b.Token&&a.Started==b.Started;}
        private static string Fingerprint(Discovery d)
        {
            using(var sha=SHA256.Create())
            {
                byte[] bytes=Encoding.UTF8.GetBytes(Serializer().Serialize(new[]{d.Generation,d.Port.ToString(CultureInfo.InvariantCulture),d.Pid.ToString(CultureInfo.InvariantCulture),d.Started.ToString("o",CultureInfo.InvariantCulture),d.Token}));
                try{return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","").ToLowerInvariant();}finally{Array.Clear(bytes,0,bytes.Length);}
            }
        }
        private static bool IsIdentityCurrent(string generation,string identity){var d=ReadDiscovery();return d!=null&&d.Generation==generation&&Fingerprint(d)==identity;}
        internal static bool IsGenerationCurrent(string generation){var s=ReadDiscovery();return s!=null&&s.Generation==generation;}
        internal static string CurrentGeneration(){var s=ReadDiscovery();return s==null?null:s.Generation;}
        private static PlannerConnectionException Error(string key){return new PlannerConnectionException("dsh."+key);}
        private static void CheckCurrent(Discovery d){if(!Same(d,ReadDiscovery()))throw Error("changed");}
        // A 409 is not necessarily an identity change. Accept only the documented
        // Host codes; never show the Host-provided diagnostic string or retry silently.
        internal static string ConflictErrorKey(Json result)
        {
            object value, code;
            var error=result!=null&&result.TryGetValue("error",out value)?value as Json:null;
            if(error==null||!error.TryGetValue("code",out code)||!(code is string))return "invalid_response";
            switch((string)code)
            {
                case "generation_exhausted": return "generation_exhausted";
                case "route_changed": return "changed";
                case "busy": return "busy";
                case "not_ready": return "not_ready";
                case "cancelled": return "cancelled";
                case "replay": return "replay";
                default: return "invalid_response";
            }
        }
        private static async Task<Json> Post(Discovery d,string path,Json body,CancellationToken cancel,int seconds)
        {
            using(var ttl=CancellationTokenSource.CreateLinkedTokenSource(cancel))
            {
                ttl.CancelAfter(TimeSpan.FromSeconds(seconds));
                string payload=Serializer().Serialize(body);
                using(var req=new HttpRequestMessage(HttpMethod.Post,"http://127.0.0.1:"+d.Port.ToString(CultureInfo.InvariantCulture)+path))
                {
                    req.Headers.Authorization=new AuthenticationHeaderValue("Bearer",d.Token);
                    req.Headers.Add("X-OCU-Generation",d.Generation);
                    req.Content=new StringContent(payload,Encoding.UTF8,"application/json");
                    using(var res=await Client.SendAsync(req,HttpCompletionOption.ResponseHeadersRead,ttl.Token).ConfigureAwait(false))
                    {
                        if(!res.IsSuccessStatusCode && (int)res.StatusCode!=409)throw Error("failed");
                        if(res.Content.Headers.ContentLength.HasValue&&res.Content.Headers.ContentLength.Value>524288)throw Error("invalid_response");
                        using(var stream=await res.Content.ReadAsStreamAsync().ConfigureAwait(false))using(var output=new MemoryStream())
                        {
                            var buf=new byte[8192];int n;
                            while((n=await stream.ReadAsync(buf,0,buf.Length,ttl.Token).ConfigureAwait(false))>0){if(output.Length+n>524288)throw Error("invalid_response");output.Write(buf,0,n);}
                            ttl.Token.ThrowIfCancellationRequested();
                            string raw=new UTF8Encoding(false,true).GetString(output.ToArray());RejectDuplicateKeys(raw);var result=Serializer().Deserialize<Json>(raw);
                            if((int)res.StatusCode==409)
                            {
                                throw Error(ConflictErrorKey(result));
                            }
                            if(result==null||result.ContainsKey("error"))throw Error("failed");
                            return result;
                        }
                    }
                }
            }
        }
        private static bool Flag(Json d,string key){object o;return d!=null&&d.TryGetValue(key,out o)&&o is bool&&(bool)o;}
        private static async Task<Status> StatusFor(Discovery d,CancellationToken cancel)
        {
            CheckCurrent(d);var r=await Post(d,"/v1/status",new Json{{"request_id",Guid.NewGuid().ToString("D")}},cancel,4).ConfigureAwait(false);CheckCurrent(d);
            object provider,model,cap,effort;
            if(!r.TryGetValue("provider",out provider)||!r.TryGetValue("model",out model)||!r.TryGetValue("capabilities",out cap)||!r.TryGetValue("reasoning_effort",out effort)||!ValidEffort(effort as string)||!ValidLabel(provider as string)||!ValidLabel(model as string)||!(cap is Json))throw Error("invalid_response");
            var c=(Json)cap;var status=new Status{Generation=d.Generation,Identity=Fingerprint(d),Provider=(string)provider,Model=(string)model,Effort=(string)effort,Plan=Flag(c,"plan"),Asr=Flag(c,"asr"),AsrReady=Flag(c,"asr_ready")};return status;
        }
        internal static async Task<Status> ProbeStatus(CancellationToken cancel)
        {
            var d=ReadDiscovery();if(d==null)throw Error("unavailable");
            try{return await StatusFor(d,cancel).ConfigureAwait(false);}catch(PlannerConnectionException){throw;}catch(OperationCanceledException){cancel.ThrowIfCancellationRequested();throw Error("failed");}catch{throw Error("failed");}
        }
        internal static async Task<PlannerTestResult> Probe(PlannerSettings settings,CancellationToken cancel)
        {
            try{if(!IsAllowed(settings))throw Error("unavailable");var s=await ProbeStatus(cancel).ConfigureAwait(false);if(!IsAllowed(settings))throw Error("unavailable");CheckRoute(settings,s,false);return new PlannerTestResult{Ok=true,StatusCode=200,MessageKey="dsh.ready"};}
            catch(PlannerConnectionException e){return new PlannerTestResult{Ok=false,MessageKey=e.ErrorKey};}
        }
        private static void CheckRoute(PlannerSettings settings,Status s,bool asr)
        {
            if(settings==null||!settings.IsDsh||settings.DshGeneration!=s.Generation||settings.DshProvider!=s.Provider||settings.DshModel!=s.Model||settings.DshEffort!=s.Effort||settings.DshIdentity!=s.Identity)throw Error("changed");
            if(!s.Plan)throw Error("unavailable");
            if(asr&&(!s.Asr||!s.AsrReady))throw Error("asr_unavailable");
        }
        // The persisted authorization/identity is independent of capability liveness.
        // A fresh authenticated status is required before opening the microphone.
        internal static async Task ProbeAsr(PlannerSettings settings,CancellationToken cancel)
        {
            if(!IsAllowed(settings)||!CurrentRoute(settings))throw Error("changed");
            var status=await ProbeStatus(cancel).ConfigureAwait(false);
            cancel.ThrowIfCancellationRequested();
            CheckRoute(settings,status,true);
            if(!IsAllowed(settings)||!CurrentRoute(settings))throw Error("changed");
        }
        private static bool CurrentRoute(PlannerSettings settings)
        {string error;return PlannerSettings.SameRoute(settings,PlannerSettings.ResolveEffective(out error));}
        private static async Task CancelBestEffort(Discovery d,string id)
        {try{if(Same(d,ReadDiscovery()))await Post(d,"/v1/cancel",new Json{{"request_id",id}},CancellationToken.None,1).ConfigureAwait(false);}catch{}}
        private static async Task<string> Active(Discovery d,string path,Json body,string id,Func<bool> stillAllowed,CancellationToken cancel)
        {
            using(var linked=CancellationTokenSource.CreateLinkedTokenSource(cancel))
            {
                Task<Json> pending;
                lock (PlannerSettings.RouteCommitSync)
                {
                    cancel.ThrowIfCancellationRequested();CheckCurrent(d);if(!stillAllowed())throw Error("changed");
                    // Post begins sending synchronously up to the first await. Once
                    // admitted, the existing cancellation/identity checks still apply.
                    pending=Post(d,path,body,linked.Token,90);
                }
                Exception failure=null;
                try
                {
                    while(!pending.IsCompleted)
                    {
                        await Task.WhenAny(pending,Task.Delay(350,cancel)).ConfigureAwait(false);
                        cancel.ThrowIfCancellationRequested();CheckCurrent(d);
                        if(!stillAllowed())throw Error("changed");
                    }
                    Json reply=await pending.ConfigureAwait(false);cancel.ThrowIfCancellationRequested();CheckCurrent(d);if(!stillAllowed())throw Error("changed");
                    object text;if(!reply.TryGetValue("text",out text)||!(text is string)||Encoding.UTF8.GetByteCount((string)text)>Limit||String.IsNullOrWhiteSpace((string)text))throw Error("invalid_response");
                    return (string)text;
                }
                catch(Exception error) { failure=error; }
                linked.Cancel();await CancelBestEffort(d,id).ConfigureAwait(false);
                if(pending.IsCompleted){try{await pending.ConfigureAwait(false);}catch{}}
                else { var ignored=pending.ContinueWith(t=>{var observed=t.Exception;},TaskContinuationOptions.OnlyOnFaulted); }
                System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();throw new InvalidOperationException();
            }
        }
        internal static async Task<string> Plan(PlannerSettings settings,string instructions,string prompt,CancellationToken cancel)
        {
            string text=instructions+"\n\n"+prompt;if(Encoding.UTF8.GetByteCount(text)>Limit)throw Error("too_large");
            var d=ReadDiscovery();if(d==null)throw Error("unavailable");
            try
            {
                if(!CurrentRoute(settings))throw Error("changed");var status=await StatusFor(d,cancel).ConfigureAwait(false);CheckRoute(settings,status,false);
                if(!CurrentRoute(settings))throw Error("changed");string id=Guid.NewGuid().ToString("D");
                var result=await Active(d,"/v1/plan",new Json{{"request_id",id},{"prompt",text},{"expected_provider",status.Provider},{"expected_model",status.Model},{"expected_reasoning_effort",status.Effort}},id,()=>CurrentRoute(settings),cancel).ConfigureAwait(false);
                CheckRoute(settings,await StatusFor(d,cancel).ConfigureAwait(false),false);if(!CurrentRoute(settings))throw Error("changed");return result;
            }catch(PlannerConnectionException){throw;}catch(OperationCanceledException){cancel.ThrowIfCancellationRequested();throw Error("failed");}catch{throw Error("failed");}
        }
        internal static async Task<string> Transcribe(PlannerSettings settings,byte[] wav,Func<bool> stillAllowed,CancellationToken cancel)
        {
            if(wav==null||wav.Length<=44||wav.Length>44+16000*2*120||wav.Length>4194304)throw Error("too_large");
            var d=ReadDiscovery();if(d==null)throw Error("unavailable");
            try
            {
                if(!stillAllowed()||!CurrentRoute(settings))throw Error("changed");CheckRoute(settings,await StatusFor(d,cancel).ConfigureAwait(false),true);
                if(!stillAllowed()||!CurrentRoute(settings))throw Error("changed");string id=Guid.NewGuid().ToString("D");
                var text=await Active(d,"/v1/asr",new Json{{"request_id",id},{"wav_base64",Convert.ToBase64String(wav)},{"provider_id","sensevoice-local"}},id,()=>stillAllowed()&&CurrentRoute(settings),cancel).ConfigureAwait(false);
                CheckRoute(settings,await StatusFor(d,cancel).ConfigureAwait(false),true);if(!stillAllowed()||!CurrentRoute(settings))throw Error("changed");return text;
            }catch(PlannerConnectionException){throw;}catch(OperationCanceledException){cancel.ThrowIfCancellationRequested();throw Error("failed");}catch{throw Error("failed");}
        }
    }
}
