using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using OpenComputerUseDesktop;

internal static class SidekickStopReceiptFixture
{
    private static int total;
    private static void Check(bool value, string name)
    {
        if(!value) throw new Exception(name);
        total++;
    }
    private static Dictionary<string,object> Ack(string state)
    {
        return new Dictionary<string,object>{{"state", state}};
    }
    public static void Main()
    {
        Check(!SidekickStopReceipt.Valid(null,false),"missing");
        Check(!SidekickStopReceipt.Valid(new Dictionary<string,object>(),false),"empty");
        Check(!SidekickStopReceipt.Valid(Ack("ready"),false),"ready");
        Check(!SidekickStopReceipt.Valid(Ack("STOPPED"),false),"case mismatch");
        Check(!SidekickStopReceipt.Valid(Ack("paused"),false),"pause is not stop");
        Check(SidekickStopReceipt.Valid(Ack("paused"),true),"explicit pause");
        Check(SidekickStopReceipt.Valid(Ack("stopped"),false),"stop");
        Check(SidekickStopReceipt.Valid(Ack("stopped"),true),"stop from pause");
        var ack=Ack("stopped");
        ack["unknown"]=true;
        Check(SidekickStopReceipt.Valid(ack,false),"stop with action uncertainty");
        ack["unknown"]="true";
        Check(!SidekickStopReceipt.Valid(ack,false),"malformed unknown");
        ack["unknown"]=null;
        Check(!SidekickStopReceipt.Valid(ack,false),"null unknown");
        ack["unknown"]=false;
        Check(SidekickStopReceipt.Valid(ack,false),"stop with explicit known outcome");
        var request = new SidekickRetirement();
        var calls = new List<string>();
        var pause = new TaskCompletionSource<Dictionary<string, object>>();
        var stop = new TaskCompletionSource<Dictionary<string, object>>();
        Func<string,Task<Dictionary<string,object>>> send = op =>
        {
            calls.Add(op);
            return op == "pause" ? pause.Task : stop.Task;
        };
        bool requireStop = false;
        request.Request("pause", send);
        var waiting = request.Wait(() => requireStop, send);
        Check(calls.Count == 1 && request.Operation == "pause" && request.CanUpgrade, "one pending pause, Stop available");
        requireStop = true;
        request.Request("stop", send);
        request.Request("stop", send);
        request.Request("pause", send);
        Check(calls.Count == 2 && calls[1] == "stop" && request.Operation == "stop" && !request.CanUpgrade, "stop upgrades exactly once");
        var first = Ack("paused"); first["unknown"] = true;
        pause.SetResult(first);
        Check(!waiting.IsCompleted, "old pause cannot complete upgraded stop");
        var second = Ack("stopped"); second["unknown"] = false;
        stop.SetResult(second);
        var confirmed = waiting.GetAwaiter().GetResult();
        Check(SidekickStopReceipt.Valid(confirmed,false) && (bool)confirmed["unknown"],
            "latest stop receipt keeps prior action uncertainty");
        request.Reset();
        Check(request.Current == null && request.Operation == null, "reset only after receipt");
        pause = new TaskCompletionSource<Dictionary<string,object>>();
        stop = new TaskCompletionSource<Dictionary<string,object>>();
        calls.Clear(); requireStop = false;
        request.Request("pause", send);
        waiting = request.Wait(() => requireStop, send);
        requireStop = true;
        request.Request("stop", send);
        var stopFirst = Ack("stopped"); stopFirst["unknown"] = true;
        stop.SetResult(stopFirst);
        Check(waiting.Wait(2000) && !pause.Task.IsCompleted, "verified Stop completes despite hung prior Pause transport");
        confirmed = waiting.GetAwaiter().GetResult();
        Check(SidekickStopReceipt.Valid(confirmed,false) && (bool)confirmed["unknown"], "stop-first unknown outcome preserved");
        pause.SetResult(Ack("paused"));
        Check(calls.Count == 2, "late pause cannot dispatch or supersede Stop");
        request.Reset();
        pause = new TaskCompletionSource<Dictionary<string,object>>();
        stop = new TaskCompletionSource<Dictionary<string,object>>();
        calls.Clear(); requireStop = false;
        request.Request("pause", send);
        waiting = request.Wait(() => requireStop, send);
        requireStop = true;
        pause.SetResult(Ack("paused"));
        // Closing can require Stop even if the caller has not yet sent the upgrade.
        Check(System.Threading.SpinWait.SpinUntil(() => calls.Count == 2, 2000) && calls[1] == "stop" && !waiting.IsCompleted, "close requires real stop");
        stop.SetResult(Ack("paused"));
        Check(!SidekickStopReceipt.Valid(waiting.GetAwaiter().GetResult(),false), "malformed stop response rejected");
        request.Reset();
        request.Request("pause", op => Task.FromResult(Ack("paused")));
        Check(SidekickStopReceipt.Valid(request.Wait(() => false, op => Task.FromResult(Ack("stopped"))).GetAwaiter().GetResult(),true),
            "ordinary pause accepts matching receipt");
        Console.WriteLine("PASS "+total);
    }
}
