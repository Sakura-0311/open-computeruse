using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    // Authenticated stop requests use the pinned TextPlanner task/session.
    // A stopped receipt confirms lease retirement, not the outcome of any
    // already dispatched input. A pause is valid only for a pause request.
    internal static class SidekickStopReceipt
    {
        internal static bool Valid(IDictionary<string, object> ack, bool allowPaused)
        {
            if (ack == null || !ack.ContainsKey("state")) return false;
            string state = ack["state"] as string;
            return (state == "stopped" || (allowPaused && state == "paused"))
                && (!ack.ContainsKey("unknown") || ack["unknown"] is bool);
        }
        internal static string ConfirmedRetryStatus(IDictionary<string, object> ack, bool priorActionUnknown)
        {
            if (!Valid(ack, false)) return null;
            object value;
            return !priorActionUnknown && ack.TryGetValue("unknown", out value) && value is bool && !(bool)value
                ? "stopped" : "unknown";
        }
    }
    // Pins the initial read-only observe and retirement sender to one frame.
    internal sealed class SidekickObserveAdmission
    {
        internal readonly Task<Json> Observation;
        private readonly Func<string, CancellationToken, Task<Json>> retire;

        private SidekickObserveAdmission(Task<Json> observation,
            Func<string, CancellationToken, Task<Json>> retire)
        {
            Observation = observation;
            this.retire = retire;
        }

        internal static SidekickObserveAdmission Start(CancellationToken userCancellation,
            Func<CancellationToken, Task<Json>> observe,
            Func<string, CancellationToken, Task<Json>> retire)
        {
            if (observe == null || retire == null) throw new ArgumentNullException();
            userCancellation.ThrowIfCancellationRequested();
            Task<Json> operation;
            try { operation = observe(CancellationToken.None); }
            catch (Exception exc)
            {
                // A transport invocation does not prove the request was never sent.
                var failed = new TaskCompletionSource<Json>();
                failed.SetException(exc);
                operation = failed.Task;
            }
            return new SidekickObserveAdmission(operation, retire);
        }

        internal async Task<Json> Retire(string op)
        {
            try { await Observation.ConfigureAwait(false); }
            catch (Exception) { /* A transport fault cannot prove non-admission. */ }
            // Only the authenticated retirement response can confirm cleanup.
            return await retire(op, CancellationToken.None).ConfigureAwait(false);
        }
    }

    // Owned by the UI dispatcher and bound to one pinned session until Reset.
    // Upgrade a pending pause to a real stop without treating the old pause
    // response as proof that the later stop completed.
    internal sealed class SidekickRetirement
    {
        internal Task<Json> Current { get; private set; }
        internal string Operation { get; private set; }
        private Task<Json> priorPause;
        private TaskCompletionSource<bool> changed;
        internal bool CanUpgrade { get { return Current != null && Operation == "pause"; } }

        internal void Request(string op, Func<string, Task<Json>> send)
        {
            if (op != "pause" && op != "stop") throw new ArgumentException("retirement operation");
            if (Current != null && !(Operation == "pause" && op == "stop")) return;
            Task<Json> next = send(op);
            if (next == null) throw new InvalidOperationException("missing retirement task");
            if (Current != null)
            {
                priorPause = Current;
                // A superseded transport error is observed, not a valid receipt.
                priorPause.ContinueWith(t => { var ignored = t.Exception; }, TaskContinuationOptions.OnlyOnFaulted);
            }
            var previousSignal = changed;
            changed = new TaskCompletionSource<bool>();
            Current = next;
            Operation = op;
            // Wake any waiter blocked on a superseded Pause transport.
            if (previousSignal != null) previousSignal.TrySetResult(true);
        }

        private static bool Unknown(Json ack, bool pause)
        {
            object value;
            return SidekickStopReceipt.Valid(ack, pause) && ack.TryGetValue("unknown", out value) && value is bool && (bool)value;
        }

        internal async Task<Json> Wait(Func<bool> requireStop, Func<string, Task<Json>> send)
        {
            bool uncertain = false;
            while (true)
            {
                if (Current == null || (requireStop() && Operation == "pause")) Request("stop", send);
                var pending = Current;
                string op = Operation;
                var changeSignal = changed.Task;
                await Task.WhenAny(pending, changeSignal);
                if (!Object.ReferenceEquals(pending, Current)) continue;
                Json ack;
                try { ack = await pending; }
                catch
                {
                    if (!Object.ReferenceEquals(pending, Current)) continue;
                    throw;
                }
                uncertain |= Unknown(ack, op == "pause");
                // Another dispatcher action can upgrade the request while we wait.
                if (!Object.ReferenceEquals(pending, Current) || (requireStop() && op == "pause")) continue;
                if (priorPause != null && priorPause.Status == TaskStatus.RanToCompletion)
                    uncertain |= Unknown(priorPause.Result, true);
                if (uncertain && SidekickStopReceipt.Valid(ack, op == "pause"))
                {
                    ack = new Json(ack);
                    ack["unknown"] = true;
                }
                return ack;
            }
        }

        internal void Reset()
        {
            Current = null;
            Operation = null;
            priorPause = null;
            changed = null;
        }
    }
}
