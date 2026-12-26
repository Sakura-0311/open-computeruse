using System;
using System.Diagnostics;
using System.Threading;
using System.Web.Script.Serialization;
using Json = System.Collections.Generic.Dictionary<string,object>;

namespace OpenComputerUseDesktop
{
    internal class AcpTest
    {
        static object Config(string id, string value)
        {
            return new { id, type="select", currentValue=value, options=new[]{new {value="low"}} };
        }

        static string Marker()
        {
            return Process.GetCurrentProcess().MainModule.FileName + ".ready";
        }

        static Process WaitReady()
        {
            int pid = 0;
            if (!SpinWait.SpinUntil(delegate {
                try { return Int32.TryParse(System.IO.File.ReadAllText(Marker()), out pid); }
                catch (System.IO.IOException) { return false; }
            }, 3000)) throw new TimeoutException("Standby did not finish handshake");
            System.IO.File.Delete(Marker());
            return Process.GetProcessById(pid);
        }

        static void Agent()
        {
            var json = new JavaScriptSerializer();
            string line;
            string sid = Process.GetCurrentProcess().Id.ToString();
            int round = 0;
            bool low = false;
            while ((line=Console.ReadLine())!=null)
            {
                var request = json.Deserialize<Json>(line);
                var method = (string)request["method"];
                if (method=="session/cancel") { Thread.Sleep(5000); return; } // require Job termination
                object result;
                if (method=="initialize") result = new {protocolVersion=1};
                else if (method=="session/new" || method=="session/set_config_option")
                {
                    low = method=="session/set_config_option" && line.Contains("thought_level") && line.Contains("low");
                    if (low) System.IO.File.WriteAllText(Marker(),sid);
                    result = new {sessionId=sid, configOptions=new[]{Config("model","test"),Config("mode","safe"),Config("thought_level",low?"low":"high")}};
                }
                else if (method=="session/prompt" && low && (string)((Json)request["params"])["sessionId"]==sid)
                {
                    if (line.Contains("break-hot") && round>0) { Console.WriteLine("invalid"); return; }
                    if (line.Contains("break-hot")) throw new Exception("Cold retry received an incremental prompt");
                    var update=new {sessionUpdate="agent_message_chunk",content=new {type="text",text=sid+"/"+(++round)}};
                    Console.WriteLine(json.Serialize(new {jsonrpc="2.0",method="session/update",@params=new {sessionId=sid, update}}));
                    result=new {stopReason="end_turn"};
                }
                else return;
                Console.WriteLine(json.Serialize(new {jsonrpc="2.0",id=request["id"],result}));
            }
        }

        static int Main(string[] args)
        {
            try { return Run(args); }
            catch(Exception e) { Console.Error.WriteLine(e.GetType().Name+" "+e.Message); return 3; }
        }
        static int Run(string[] args)
        {
            if(args.Length>0){Agent();return 0;}
            var exe=Process.GetCurrentProcess().MainModule.FileName;
            var route=new PlannerSettings{AcpExecutable=exe,AcpSha=AcpAgentClient.Fingerprint(exe)};
            var field=typeof(AcpAgentClient.StandbySlot).GetField("idle",
                System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
            using(var shortSlot=new AcpAgentClient.StandbySlot(1500)){
                shortSlot.Warm(route);
                var prior=(AcpAgentClient.TaskSession)field.GetValue(shortSlot);
                using(var child=WaitReady()){
                    if(prior==null || !child.WaitForExit(4000) || field.GetValue(shortSlot)!=null || prior.Matches(route))return 5;
                }
            }
            var slot=new AcpAgentClient.StandbySlot();
            slot.Warm(route);
            var idle=(AcpAgentClient.TaskSession)field.GetValue(slot);
            slot.Warm(route);
            if(!ReferenceEquals(idle,field.GetValue(slot))) return 6;
            using(var child=WaitReady()){
                slot.Dispose();
                if(!child.WaitForExit(3000) || idle.Matches(route) || field.GetValue(slot)!=null) return 7;
            }
            slot.Warm(route);
            idle=(AcpAgentClient.TaskSession)field.GetValue(slot);
            var equivalent=new PlannerSettings{AcpExecutable=exe,AcpSha=route.AcpSha};
            using(var cts=new CancellationTokenSource(15000))
            using(var session=slot.Take(equivalent,cts.Token))
            {
                if(!ReferenceEquals(idle,session) || field.GetValue(slot)!=null) return 8;
                Console.WriteLine("ACP standby capacity, expiry, disposal and handoff OK");
                var clock=Stopwatch.StartNew();
                int chunks=0;
                var a=session.Submit(equivalent,"test","first",cts.Token,null,()=>Interlocked.Increment(ref chunks)).GetAwaiter().GetResult();
                if(chunks!=1)throw new Exception("Expected one message start");
                Console.WriteLine("first OK"); long first=clock.ElapsedMilliseconds;
                clock.Restart();
                var b=session.Submit(route,"test","second",cts.Token).GetAwaiter().GetResult();
                Console.WriteLine("second OK"); long second=clock.ElapsedMilliseconds;
                if(!a.EndsWith("/1") || b!=a.Split('/')[0]+"/2") return 1;
                bool rebuilt = false;
                var c=session.Submit(route,"test","break-hot",cts.Token,delegate { rebuilt = true; return "full-context"; }).GetAwaiter().GetResult();
                if (!rebuilt) return 4;
                if(!c.EndsWith("/1") || c==a) return 2;
                Console.WriteLine("ACP same session 2 turns, protocol failure cold fallback OK. First {0} ms, warm {1} ms",first,second);
            }
            return 0;
        }
    }
}
