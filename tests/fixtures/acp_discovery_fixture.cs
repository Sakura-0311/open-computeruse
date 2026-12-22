using System;
using System.Collections.Generic;
using System.IO;
using OpenComputerUseDesktop;

internal static class DiscoveryFixture
{
    internal static int Main(string[] args)
    {
        var env=new Dictionary<string,string>(StringComparer.Ordinal);
        for(int i=1;i<args.Length;i+=2)env.Add(args[i],args[i+1]);
        foreach(var c in AcpDiscovery.Find(args[0], key=>env.ContainsKey(key)?env[key]:null))
            Console.WriteLine(String.Join("|",new[]{c.Kind,c.Executable,c.NodeExecutable,c.Source,c.Sha,c.NodeSha}));
        return 0;
    }
}
