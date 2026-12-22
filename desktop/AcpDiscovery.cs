using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    // Pure path discovery. A candidate is not a verified publisher or a grant.
    // The existing ACP route validation, explicit consent, and launch pins remain authoritative.
    internal static class AcpDiscovery
    {
        internal sealed class Candidate
        {
            public string Kind, Executable, NodeExecutable, Source, Sha, NodeSha;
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
        private const int MaxPathEntries=512, MaxManifest=256*1024;
        private static bool Fixed(string path,bool directory)
        {
            try {
                if(String.IsNullOrEmpty(path)||path.Length>=260||!Regex.IsMatch(path,@"^[A-Za-z]:\\")||
                    path.IndexOfAny(new[]{'\0','"','/','*','?'})>=0||path.IndexOf(':',2)>=0||
                    !String.Equals(Path.GetFullPath(path),path,StringComparison.OrdinalIgnoreCase)||
                    new DriveInfo(Path.GetPathRoot(path)).DriveType!=DriveType.Fixed)return false;
                var parents=new Stack<DirectoryInfo>();
                for(var d=Directory.GetParent(path);d!=null;d=d.Parent)parents.Push(d);
                while(parents.Count>0)
                    if((parents.Pop().Attributes&FileAttributes.ReparsePoint)!=0)return false;
                var attr=File.GetAttributes(path);
                return (attr&FileAttributes.ReparsePoint)==0&&((attr&FileAttributes.Directory)!=0)==directory;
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
            string sha=AcpAgentClient.Fingerprint(path);
            if(sha==null)return;
            keys.Add(path);result.Add(new Candidate{Kind=kind,Executable=path,NodeExecutable=null,Source=source,Sha=sha});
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
        private static void AddNode(List<Candidate> result,HashSet<string> keys,string kind,string entry,string node,string source)
        {
            if(!Fixed(entry,false)||!Fixed(node,false))return;
            string sha=AcpAgentClient.FingerprintEntrypoint(entry),nodeSha=AcpAgentClient.FingerprintNode(node);
            if(sha!=null&&nodeSha!=null&&keys.Add(entry+"\0"+node))
                result.Add(new Candidate{Kind=kind,Executable=entry,NodeExecutable=node,Source=source,Sha=sha,NodeSha=nodeSha});
        }
        internal static List<Candidate> Find(string kind)
        {return Find(kind,Environment.GetEnvironmentVariable);}
        internal static List<Candidate> Find(string kind,Func<string,string> getEnvironment)
        {
            var result=new List<Candidate>();
            if(kind==null||getEnvironment==null||!Names.ContainsKey(kind))return result;
            var pathDirs=new List<string>();var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string path=getEnvironment("PATH")??"";
            if(path.Length<=65536){
                var entries=path.Split(';');
                if(entries.Length<=MaxPathEntries)foreach(string entry in entries){
                    string dir=entry.Trim();if(dir.Length>=2&&dir[0]=='"'&&dir[dir.Length-1]=='"')dir=dir.Substring(1,dir.Length-2);
                    // Windows PATH commonly ends in a separator, but never accept relative entries.
                    if(dir.Length>3)dir=dir.TrimEnd('\\');
                    AddDirectory(pathDirs,seen,dir);
                }
            }
            var keys=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(var dir in pathDirs)AddNative(result,keys,kind,Path.Combine(dir,Names[kind]),"path");
            // The documented Qwen standalone layout (never inspect or invoke its cmd shim).
            if(kind=="qwen"){
                string runtime=Join(getEnvironment("LOCALAPPDATA"),@"qwen-code\qwen-code");
                string entry=Join(runtime,@"lib\cli-entry.js"),node=Join(runtime,@"node\node.exe");
                AddNode(result,keys,kind,entry,node,"known-install");
            }
            Package[] packages;if(!Packages.TryGetValue(kind,out packages))return result;
            var npmDirs=new List<string>();seen.Clear();
            AddDirectory(npmDirs,seen,Join(getEnvironment("APPDATA"),"npm"));
            // A custom Windows npm global prefix on PATH has node_modules directly below it.
            foreach(var dir in pathDirs)AddDirectory(npmDirs,seen,dir);
            var nodes=new List<KeyValuePair<string,string>>();seen.Clear();
            var nodeDirs=new List<string>(pathDirs);nodeDirs.Add(Join(getEnvironment("ProgramFiles"),"nodejs"));
            foreach(string dir in nodeDirs){
                if(!Fixed(dir,true))continue;
                string node=Path.Combine(dir,"node.exe");
                if(!seen.Add(node)||!Fixed(node,false))continue;
                string sha=AcpAgentClient.FingerprintNode(node);
                if(sha!=null)nodes.Add(new KeyValuePair<string,string>(node,sha));
            }
            foreach(var prefix in npmDirs)foreach(var package in packages){
                string root=Path.Combine(prefix,"node_modules",package.Name.Replace('/','\\'));
                string entry=Entrypoint(root,package);
                if(entry==null)continue;
                string sha=AcpAgentClient.FingerprintEntrypoint(entry);if(sha==null)continue;
                foreach(var node in nodes){
                    if(!keys.Add(entry+"\0"+node.Key))continue;
                    result.Add(new Candidate{Kind=kind,Executable=entry,NodeExecutable=node.Key,Source="node-package",Sha=sha,NodeSha=node.Value});
                }
            }
            return result;
        }
    }
}
