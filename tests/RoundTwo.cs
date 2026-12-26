using System;
using System.Collections.Generic;
using System.Reflection;
using System.Threading;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string, object>;

internal static class RoundTwo
{
    private static void Check(bool ok)
    {
        if (!ok) throw new Exception("Round two assertion failed");
    }

    private static TargetWindowChoice App(int id,string process,string title)
    {
        return new TargetWindowChoice {Hwnd=(IntPtr)id,Pid=2,Started=1,ClassName="Test",ProcessName=process,Title=title};
    }

    private static void Fluent()
    {
        var a=App(1,"msedge","五脏生成 - Edge");
        var b=App(2,"msedge","经脉 - Edge");
        var q=App(3,"QQNT","聊天");
        var o=App(5,"OrchidPad","OrchidPad 7316");
        var w=new[]{a,b,q,o};
        Check(TargetAutoSelection.Choose("打开 QQ",w,a,b)==null);
        Check(TargetAutoSelection.Choose("打开 OrchidPad",w,a,b)==o);
        Check(TargetAutoSelection.Choose("输入7316然后点查看详情",w,o,null)==o);
        Check(TargetAutoSelection.Choose("输入7316然后点查看详情",w,null,null)==null);
        Check(TargetAutoSelection.Choose("打开 msedge",w,null,null)==null);
        Check(TargetAutoSelection.Choose("在不存在的应用中点击按钮",w,o,null)==null);
    }

    private static void Picker()
    {
        Check(TargetWindowPicker.AutomaticPreviewMilliseconds == 400);
        var proposed = new TargetWindowChoice { Hwnd = (IntPtr)2, Pid = 3, Started = 1, Title = "A" };
        var fresh = new TargetWindowChoice { Hwnd = (IntPtr)2, Pid = 3, Started = 1, Title = "A" };
        Check(proposed.Same(fresh, true));
        fresh.Title = "B";
        Check(!proposed.Same(fresh, true));
        fresh.Title = "A";
        fresh.Started++;
        Check(!proposed.Same(fresh, true) && !proposed.Same(null, true));
    }

    private static void Context()
    {
        var c = new ConversationContext();
        c.Add("assistant", "Delete?");
        c.Add("user", "\u4e0d\u8981\u5220\u9664\uff0c\u6539\u4e3a\u67e5\u770b");
        for (int i = 0; i < 8; i++) c.Add("assistant", "reply" + i);
        c.Add("user", "goal");
        var turns = c.Snapshot("goal");
        Check(turns.Count == 6 && turns[0].text == "Delete?" && turns[1].text.Contains("\u4e0d\u8981"));
        Check(turns[5].text == "reply7" && c.Snapshot()[5].text == "goal");
        var history = new List<Json>();
        for (int i = 1; i <= 5; i++)
            history.Add(new Json { {"step", i}, {"candidate", "{\"type\":\"private\"}"},
                {"uncertain", i == 2}, {"status", i == 2 ? "uncertain" : "completed"},
                {"speech", "pending"}, {"evidence", "proof"} });
        var output = TextPlanner.CompactHistory(history);
        string summary = (string)output[0]["summary"];
        Check(output.Count == 4 && summary.Contains("type:completed") && !summary.Contains("private"));
        Check(summary.Contains("uncertain=true") && summary.Contains("pending"));
        for (int i = 1; i < 4; i++) Check(ReferenceEquals(output[i], history[i + 1]));
    }

    private static void QueueTest()
    {
        var enqueue = typeof(SidekickReplayStore).GetMethod("Enqueue", BindingFlags.NonPublic | BindingFlags.Static);
        Action<Action, bool> put = (job, critical) => enqueue.Invoke(null, new object[] {job, critical});
        var gate = new ManualResetEvent(false);
        var started = new ManualResetEvent(false);
        var done = new ManualResetEvent(false);
        var order = new List<int>();
        put(delegate { started.Set(); gate.WaitOne(); }, false);
        Check(started.WaitOne(2000));
        for (int i = 0; i < 130; i++)
        {
            int index = i;
            put(delegate { order.Add(index); }, false);
        }
        Check(order.Count == 0 && SidekickReplayStore.DroppedWrites == 10);
        put(delegate { done.Set(); }, true);
        gate.Set();
        Check(done.WaitOne(2000) && order.Count == 120);
        for (int i = 0; i < order.Count; i++) Check(order[i] == i);
    }

    private static void Batch()
    {
        var single = CodexExperimental.ValidateTurn("{\"mode\":\"step\",\"candidate\":{\"key\":\"left\"}}");
        Check(single.ActionsJson.Count == 1 && single.ActionsJson[0] == single.CandidateJson);
        string raw = "{\"mode\":\"step\",\"actions\":[{\"type\":\"7316\"},{\"element_ref\":\"e_x\"}],\"expect_done\":true}";
        var turn = CodexExperimental.ValidateTurn(raw);
        Check(turn.ActionsJson.Count == 2 && turn.CandidateJson == turn.ActionsJson[0]);
        var result = new Json {{"state","observed"},{"executed_count",2},{"truncated_reason",null},{"changed",true},{"uncertain",false}};
        Check(turn.BatchVerified(result));
        foreach (var bad in new Json {{"state","stale"},{"executed_count",1},{"truncated_reason","risk"},{"changed",false},{"uncertain",true}})
        {
            var copy = new Json(result);
            copy[bad.Key] = bad.Value;
            Check(!turn.BatchVerified(copy));
            copy.Remove(bad.Key);
            Check(!turn.BatchVerified(copy));
        }
        Check(!CodexExperimental.ValidateTurn(raw.Replace("true","false")).BatchVerified(result));
        var capped = CodexExperimental.ValidateTurn(raw.Replace("]", ",{\"key\":\"left\"},{\"scroll\":1}]"));
        Check(capped.ActionsJson.Count == 3 && !capped.ExpectDone);
    }

    public static void Main(string[] args)
    {
        switch (args[0])
        {
            case "batch": Batch(); break;
            case "fluent": Fluent(); break;
            case "picker": Picker(); break;
            case "context": Context(); break;
            case "queue": QueueTest(); break;
            default: throw new ArgumentException();
        }
    }
}
