using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string, object>;

internal static class ObserveAdmissionFixture
{
    private static void Check(bool condition, string message)
    {
        if (!condition) throw new Exception(message);
    }

    private static Json Reply(string state, bool unknown)
    {
        return new Json { { "state", state }, { "unknown", unknown } };
    }

    private static void PreSendCancellation()
    {
        using (var cts = new CancellationTokenSource())
        {
            cts.Cancel();
            int calls = 0;
            try
            {
                SidekickObserveAdmission.Start(cts.Token,
                    token => { calls++; return Task.FromResult(Reply("planning", false)); },
                    (op, token) => { calls++; return Task.FromResult(Reply("stopped", false)); });
                throw new Exception("cancelled start accepted");
            }
            catch (OperationCanceledException) { }
            Check(calls == 0, "pre-send cancellation must not start a transport");
        }
    }

    private static void CancelAndUpgrade()
    {
        var first = new TaskCompletionSource<Json>();
        var pause = new TaskCompletionSource<Json>();
        var stop = new TaskCompletionSource<Json>();
        int sends = 0;
        using (var user = new CancellationTokenSource())
        {
            var admission = SidekickObserveAdmission.Start(user.Token,
                token => { Check(!token.CanBeCanceled, "initial observe must use its own timeout"); return first.Task; },
                (op, token) => {
                    Check(!token.CanBeCanceled, "retirement must survive task cancellation");
                    Interlocked.Increment(ref sends);
                    return op == "pause" ? pause.Task : stop.Task;
                });
            var retiring = new SidekickRetirement();
            retiring.Request("pause", admission.Retire);
            var waited = retiring.Wait(() => false, admission.Retire);
            user.Cancel();
            retiring.Request("stop", admission.Retire);
            Check(user.IsCancellationRequested && sends == 0 && !waited.IsCompleted,
                "local cancellation must be immediate, retirement must wait for observe");
            first.SetResult(Reply("planning", false));
            pause.SetResult(Reply("paused", true));
            stop.SetResult(Reply("stopped", true));
            var ack = waited.GetAwaiter().GetResult();
            Check(SidekickStopReceipt.Valid(ack, false) && (bool)ack["unknown"] && sends >= 1,
                "only the stop receipt can end retirement; unknown action remains unknown");
        }
    }

    private static void RejectionStillRetires()
    {
        var first = new TaskCompletionSource<Json>();
        var authority = new TaskCompletionSource<Json>();
        var admission = SidekickObserveAdmission.Start(CancellationToken.None, token => first.Task,
            (op, token) => authority.Task);
        var retirement = admission.Retire("stop");
        first.SetResult(Reply("invalid", false));
        Check(!retirement.IsCompleted, "an observe rejection is not a retirement receipt");
        authority.SetResult(Reply("stopped", false));
        Check(SidekickStopReceipt.Valid(retirement.GetAwaiter().GetResult(), false),
            "authenticated stop after rejection confirms retirement");
    }

    private static void TransportFailure()
    {
        var first = new TaskCompletionSource<Json>();
        int attempts = 0;
        var admission = SidekickObserveAdmission.Start(CancellationToken.None, token => first.Task,
            (op, token) => { attempts++; return Task.FromResult(Reply("unknown", true)); });
        var stop = admission.Retire("stop");
        Check(attempts == 0, "no stop before ambiguous observe finishes");
        first.SetException(new TimeoutException());
        Check(!SidekickStopReceipt.Valid(stop.GetAwaiter().GetResult(), false), "unknown ID is not retired");
        Check(!SidekickStopReceipt.Valid(admission.Retire("stop").GetAwaiter().GetResult(), false)
            && attempts == 2, "retry after timeout must remain pinned and fail closed");
    }

    private static void NextFrameIsIndependent()
    {
        var first = new TaskCompletionSource<Json>();
        var second = new TaskCompletionSource<Json>();
        var oneReceipt = Reply("stopped", false);
        var twoReceipt = Reply("stopped", true);
        var one = SidekickObserveAdmission.Start(CancellationToken.None, token => first.Task,
            (op, token) => Task.FromResult(oneReceipt));
        var two = SidekickObserveAdmission.Start(CancellationToken.None, token => second.Task,
            (op, token) => Task.FromResult(twoReceipt));
        var stopOne = one.Retire("stop");
        var stopTwo = two.Retire("stop");
        second.SetResult(Reply("planning", false));
        Check(object.ReferenceEquals(stopTwo.GetAwaiter().GetResult(), twoReceipt) && !stopOne.IsCompleted,
            "new frame cannot unlock or redirect older retirement");
        first.SetResult(Reply("planning", false));
        Check(object.ReferenceEquals(stopOne.GetAwaiter().GetResult(), oneReceipt), "old sender stays pinned");
    }

    private static int Main()
    {
        PreSendCancellation();
        CancelAndUpgrade();
        RejectionStillRetires();
        TransportFailure();
        NextFrameIsIndependent();
        Console.WriteLine("PASS 5 admission cases");
        return 0;
    }
}
