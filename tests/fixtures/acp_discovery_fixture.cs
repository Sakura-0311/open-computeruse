using System;
using System.Collections.Generic;
using System.IO;
using System.Diagnostics;
using System.Threading;
using OpenComputerUseDesktop;

internal static class DiscoveryFixture
{
    internal static int Main(string[] args)
    {
        if(args[0]=="pin-synthetic"){
            Console.WriteLine(AcpAgentClient.Fingerprint(args[1])==null?"rejected":"pinned");
            return 0;
        }
        if(args[0]=="summary"){
            var timer=Stopwatch.StartNew();
            var rows=AcpDiscovery.FindAll(CancellationToken.None);timer.Stop();
            foreach(var c in rows)Console.WriteLine(String.Join("|",new[]{c.Kind,c.Source,c.Blocked?"blocked":"eligible"}));
            Console.WriteLine("elapsed_ms="+timer.ElapsedMilliseconds);
            return 0;
        }
        var env=new Dictionary<string,string>(StringComparer.Ordinal);
        for(int i=1;i<args.Length;i+=2)env.Add(args[i],args[i+1]);
        Func<string,string> read=key=>env.ContainsKey(key)?env[key]:null;
        var cancel=new CancellationTokenSource();
        if(args[0]=="cancel"){
            cancel.Cancel();
            try{AcpDiscovery.FindAll(read,cancel.Token);return 9;}
            catch(OperationCanceledException){Console.WriteLine("cancelled");return 0;}
        }
        if(args[0]=="cancel-during"){
            try{AcpDiscovery.FindAll(key=>{cancel.Cancel();return read(key);},cancel.Token);return 9;}
            catch(OperationCanceledException){Console.WriteLine("cancelled");return 0;}
        }
        foreach(var c in args[0]=="all"?AcpDiscovery.FindAll(read,cancel.Token):AcpDiscovery.Find(args[0],read,cancel.Token))
            Console.WriteLine(String.Join("|",new[]{c.Kind,c.Executable,c.NodeExecutable,c.Source,c.Sha,c.NodeSha,c.Blocked?"blocked":"eligible"}));
        return 0;
    }
}
