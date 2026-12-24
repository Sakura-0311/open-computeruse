using System;
using System.Collections.Generic;
using System.IO;
using System.Diagnostics;
using System.Text;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    // Pure path discovery. A candidate is not a verified publisher or a grant.
    // The existing ACP route validation, explicit consent, and launch pins remain authoritative.
    internal static class AcpDiscovery
    {
        internal sealed class Candidate
        {
            public string Kind, Executable, NodeExecutable, Source;
            public bool Blocked;
            // Discovery deliberately has no full hash; selection/test/save pins separately.
            public readonly string Sha=null, NodeSha=null;
        }
        private sealed class Package
        {
            internal readonly string Name, Bin;
            internal Package(string name, string bin) { Name=name; Bin=bin; }
        }
        private static readonly Dictionary<string,string> Names = new Dictionary<string,string>(StringComparer.Ordinal) {
            {"gemini","gemini.exe"},{"antigravity","agy.exe"},{"qoder","qoder.exe"},{"opencode","opencode.exe"},
            {"copilot","copilot.exe"},{"qwen","qwen.exe"},{"kimi","kimi.exe"},{"claude","claude-agent-acp.exe"},
            {"cline","cline.exe"},{"cursor","cursor-agent.exe"},{"grok","grok.exe"}
        };
        // Explicit upstream package names; not arbitrary npm shims, cache directories,
        // config files, user-supplied commands, or inferred package names.
        private static readonly Dictionary<string,Package[]> Packages = new Dictionary<string,Package[]>(StringComparer.Ordinal) {
            {"gemini",new[]{new Package("@google/gemini-cli","gemini")}},
            {"claude",new[]{new Package("@agentclientprotocol/claude-agent-acp","claude-agent-acp"),new Package("@zed-industries/claude-agent-acp","claude-agent-acp")}},
            {"qwen",new[]{new Package("@qwen-code/qwen-code","qwen")}}
        };
        internal const int MaxCandidatesPerKind=16;
        private const int MaxPathEntries=128, MaxNodeCandidates=16, MaxManifest=256*1024;
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,EntryPoint="GetFileAttributesW",ExactSpelling=true)]
        private static extern uint Attributes(string path);
        private static bool Fixed(string path,bool directory)
        {
            try {
                if(String.IsNullOrEmpty(path)||path.Length>=260||!Regex.IsMatch(path,@"^[A-Za-z]:\\")||
                    path.IndexOfAny(new[]{'\0','"','/','*','?'})>=0||path.IndexOf(':',2)>=0||
                    !String.Equals(Path.GetFullPath(path),path,StringComparison.OrdinalIgnoreCase)||
                    new DriveInfo(Path.GetPathRoot(path)).DriveType!=DriveType.Fixed)return false;
                // Same top-down fixed/reparse checks, without throwing on the
                // common nonexistent candidate. Never touch an unchecked child.
                string current=Path.GetPathRoot(path);
                uint attr=Attributes(current);
                if(attr==UInt32.MaxValue||(attr&(uint)FileAttributes.ReparsePoint)!=0)return false;
                foreach(string piece in path.Substring(current.Length).Split(new[]{'\\'},StringSplitOptions.RemoveEmptyEntries)){
                    if((attr&(uint)FileAttributes.Directory)==0)return false;
                    current=Path.Combine(current,piece);attr=Attributes(current);
                    if(attr==UInt32.MaxValue||(attr&(uint)FileAttributes.ReparsePoint)!=0)return false;
                }
                return ((attr&(uint)FileAttributes.Directory)!=0)==directory;
            } catch { return false; }
        }
        private static void AddDirectory(List<string> dirs,HashSet<string> seen,string path)
        {
            if(Fixed(path,true)&&seen.Add(path))dirs.Add(path);
        }
        private static string Join(string root,string relative)
        {
            try { return Fixed(root,true)?Path.Combine(root,relative):null; } catch { return null; }
        }
        private static void AddNative(List<Candidate> result, HashSet<string> keys, string kind, string path, string source)
        {
            if(!Fixed(path,false)||!String.Equals(Path.GetFileName(path),Names[kind],StringComparison.OrdinalIgnoreCase)||keys.Contains(path))return;
            if(result.Count>=MaxCandidatesPerKind||!QuickNative(path,false))return;
            keys.Add(path);result.Add(new Candidate{Kind=kind,Executable=path,NodeExecutable=null,Source=source});
        }
        private static string Entrypoint(string root,Package package)
        {
            try {
                var manifest=Path.Combine(root,"package.json");
                if(!Fixed(root,true)||!Fixed(manifest,false))return null;
                string text;
                using(var f=new FileStream(manifest,FileMode.Open,FileAccess.Read,FileShare.Read)){
                    if(f.Length<=0||f.Length>MaxManifest)return null;
                    using(var reader=new StreamReader(f,new UTF8Encoding(false,true),false))
                        text=reader.ReadToEnd();
                }
                new AcpAgentClient.StrictJson(text).Validate();
                var data=new JavaScriptSerializer{MaxJsonLength=MaxManifest,RecursionLimit=16}.DeserializeObject(text) as Dictionary<string,object>;
                object name,bin;
                if(data==null||!data.TryGetValue("name",out name)||!Object.Equals(name,package.Name)||!data.TryGetValue("bin",out bin))return null;
                var bins=bin as Dictionary<string,object>;
                if(bins!=null){if(!bins.TryGetValue(package.Bin,out bin))return null;}
                else if(!package.Name.EndsWith("/"+package.Bin,StringComparison.Ordinal)&&package.Name!=package.Bin)return null;
                string value=bin as string;
                if(String.IsNullOrEmpty(value)||value.Length>200||Path.IsPathRooted(value)||value.IndexOfAny(new[]{':','\0','"','*','?'})>=0)return null;
                value=value.Replace('/','\\');
                if(value.StartsWith(".\\",StringComparison.Ordinal))value=value.Substring(2);
                var parts=value.Split('\\');
                foreach(string piece in parts)if(String.IsNullOrEmpty(piece)||piece=="."||piece==".."||piece.EndsWith(".")||piece.EndsWith(" "))return null;
                string path=Path.Combine(root,value),prefix=root.TrimEnd('\\')+"\\";
                var full=Path.GetFullPath(path);
                if(!full.StartsWith(prefix,StringComparison.OrdinalIgnoreCase)||!Fixed(full,false))return null;
                return full;
            }catch{return null;}
        }
        // Only bounded structural checks during background discovery. The exact
        // AcpAgentClient full fingerprints and pinned launch validation are
        // still mandatory when the owner chooses/test/saves a route.
        private static bool QuickNative(string path,bool node)
        {
            try {
                if(!Fixed(path,false))return false;
                using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read))
                    return f.Length>=64&&f.Length<=1073741824L&&f.ReadByte()==0x4d&&f.ReadByte()==0x5a&&AcpAgentClient.NativePath(path,node);
            }catch{return false;}
        }
        private static bool BlockedBun(string path)
        {
            try{
                if(!Fixed(path,false))return false;
                using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read)){
                    return f.Length>=64&&f.Length<=1073741824L&&f.ReadByte()==0x4d&&f.ReadByte()==0x5a&&
                        String.Equals(Path.GetFileName(FileVersionInfo.GetVersionInfo(path).OriginalFilename),"bun.exe",StringComparison.OrdinalIgnoreCase);
                }
            }catch{return false;}
        }
        private static bool QuickEntry(string path)
        {
            try {
                if(!Fixed(path,false)||!AcpAgentClient.EntrypointPath(path))return false;
                long length=new FileInfo(path).Length;return length>0&&length<=33554432L;
            }catch{return false;}
        }
        private static void AddNode(List<Candidate> result,HashSet<string> keys,string kind,string entry,string node,string source,bool nodeChecked=false)
        {
            if(result.Count>=MaxCandidatesPerKind||!QuickEntry(entry)||(!nodeChecked&&!QuickNative(node,true)))return;
            if(keys.Add(entry+"\0"+node))
                result.Add(new Candidate{Kind=kind,Executable=entry,NodeExecutable=node,Source=source});
        }
        // Snapshot and validate PATH once per scan. Only consult bounded fixed
        // roots; no recursive search and no process creation.
        private sealed class Scan
        {
            internal readonly List<string> PathDirs=new List<string>(), NpmDirs=new List<string>(), Nodes=new List<string>();
            internal readonly Func<string,string> Environment;
            internal readonly CancellationToken Cancel;
            private bool npmPrepared, prepared;
            internal Scan(Func<string,string> environment,CancellationToken cancel)
            {
                Environment=environment;Cancel=cancel;
                var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                string path=environment("PATH")??"";
                if(path.Length<=65536){
                    var entries=path.Split(';');
                    // Do not fail legitimate repeated PATH entries; budget only
                    // distinct lexical entries and bound parsing by 64 KiB.
                    var rawSeen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach(string entry in entries){
                        Cancel.ThrowIfCancellationRequested();
                        string dir=entry.Trim();if(dir.Length>=2&&dir[0]=='"'&&dir[dir.Length-1]=='"')dir=dir.Substring(1,dir.Length-2);
                        if(dir.Length>3)dir=dir.TrimEnd('\\');
                        if(!rawSeen.Add(dir))continue;
                        if(rawSeen.Count>MaxPathEntries)break;
                        AddDirectory(PathDirs,seen,dir);
                    }
                }
                Cancel.ThrowIfCancellationRequested();
            }
            internal void PrepareNpm()
            {
                if(npmPrepared)return;
                npmPrepared=true;
                var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                AddDirectory(NpmDirs,seen,Join(Join(Environment("APPDATA"),"npm"),"node_modules"));
                foreach(var dir in PathDirs){Cancel.ThrowIfCancellationRequested();AddDirectory(NpmDirs,seen,Path.Combine(dir,"node_modules"));}
            }
            internal void PrepareNode()
            {
                if(prepared)return;
                prepared=true;
                var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var nodeDirs=new List<string>(PathDirs);nodeDirs.Add(Join(Environment("ProgramFiles"),"nodejs"));
                foreach(string dir in nodeDirs){
                    Cancel.ThrowIfCancellationRequested();
                    if(Nodes.Count>=MaxNodeCandidates)break;
                    if(!Fixed(dir,true))continue;
                    string node=Path.Combine(dir,"node.exe");
                    if(seen.Add(node)&&QuickNative(node,true))Nodes.Add(node);
                }
            }
        }
        private static readonly string[] Kinds={"gemini","antigravity","qoder","opencode","copilot","qwen","kimi","claude","cline","cursor","grok"};
        internal static List<Candidate> Find(string kind)
        {return Find(kind,Environment.GetEnvironmentVariable,CancellationToken.None);}
        internal static List<Candidate> Find(string kind,CancellationToken cancellation)
        {return Find(kind,Environment.GetEnvironmentVariable,cancellation);}
        internal static List<Candidate> Find(string kind,Func<string,string> getEnvironment)
        {return Find(kind,getEnvironment,CancellationToken.None);}
        internal static List<Candidate> Find(string kind,Func<string,string> getEnvironment,CancellationToken cancellation)
        {
            cancellation.ThrowIfCancellationRequested();
            if(kind==null||getEnvironment==null||!Names.ContainsKey(kind))return new List<Candidate>();
            var result=Find(kind,new Scan(getEnvironment,cancellation)); cancellation.ThrowIfCancellationRequested();return result;
        }
        internal static List<Candidate> FindAll(CancellationToken cancellation)
        {return FindAll(Environment.GetEnvironmentVariable,cancellation);}
        internal static List<Candidate> FindAll(Func<string,string> getEnvironment,CancellationToken cancellation)
        {
            if(getEnvironment==null)throw new ArgumentNullException("getEnvironment");
            cancellation.ThrowIfCancellationRequested();
            var scan=new Scan(getEnvironment,cancellation);
            var results=new List<Candidate>();
            // At most 16 candidates per kind and 176 overall; each category
            // gets its own budget rather than starving later kinds.
            foreach(string kind in Kinds){cancellation.ThrowIfCancellationRequested();results.AddRange(Find(kind,scan));}
            cancellation.ThrowIfCancellationRequested();return results;
        }
        private static List<Candidate> Find(string kind,Scan scan)
        {
            var result=new List<Candidate>();
            var keys=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(var dir in scan.PathDirs){
                scan.Cancel.ThrowIfCancellationRequested();if(result.Count>=MaxCandidatesPerKind)return result;
                AddNative(result,keys,kind,Path.Combine(dir,Names[kind]),"path");
            }
            if(kind=="qwen"){
                string runtime=Join(scan.Environment("LOCALAPPDATA"),@"qwen-code\qwen-code");
                AddNode(result,keys,kind,Join(runtime,@"lib\cli-entry.js"),Join(runtime,@"node\node.exe"),"known-install");
            }
            if(kind=="opencode"){
                scan.PrepareNpm();
                foreach(var modules in scan.NpmDirs){
                    scan.Cancel.ThrowIfCancellationRequested();if(result.Count>=MaxCandidatesPerKind)return result;
                    string native=Path.Combine(modules,@"opencode-ai\bin\opencode.exe");
                    // No npm shim, inferred package name, or alternate launcher.
                    string root=Path.Combine(modules,"opencode-ai");
                    string entry=Entrypoint(root,new Package("opencode-ai","opencode"));
                    if(!String.Equals(native,entry,StringComparison.OrdinalIgnoreCase)||keys.Contains(native))continue;
                    AddNative(result,keys,kind,native,"known-install");
                    // A Bun-compiled OpenCode binary may report bun.exe as
                    // OriginalFilename. That metadata cannot distinguish it
                    // from an interpreter, so retain the existing route ban.
                    // Report discovery, never an eligible draft.
                    if(!keys.Contains(native)&&BlockedBun(native)&&keys.Add(native))
                        result.Add(new Candidate{Kind=kind,Executable=native,Source="known-install",Blocked=true});
                }
            }
            Package[] packages;if(!Packages.TryGetValue(kind,out packages))return result;
            scan.PrepareNpm();
            foreach(var prefix in scan.NpmDirs)foreach(var package in packages){
                scan.Cancel.ThrowIfCancellationRequested();if(result.Count>=MaxCandidatesPerKind)return result;
                string root=Path.Combine(prefix,package.Name.Replace('/','\\'));
                string entry=Entrypoint(root,package);
                if(entry==null||!QuickEntry(entry))continue;
                scan.PrepareNode();if(scan.Nodes.Count==0)return result;
                foreach(var node in scan.Nodes){
                    scan.Cancel.ThrowIfCancellationRequested();if(result.Count>=MaxCandidatesPerKind)return result;
                    if(keys.Add(entry+"\0"+node))
                        result.Add(new Candidate{Kind=kind,Executable=entry,NodeExecutable=node,Source="node-package"});
                }
            }
            return result;
        }
    }
}
