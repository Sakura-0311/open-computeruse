using System;
using System.Diagnostics;
using System.Threading.Tasks;

namespace OpenComputerUseDesktop
{
    // Owner-thread only state; load runs on a worker, completion is posted to owner.
    // One active read and at most one replacement after generation invalidation.
    internal sealed class LatestReadRefresh<T> : IDisposable
    {
        private readonly Action<Action> post;
        private readonly long maxAgeTicks;
        private long generation;
        private bool running, disposed;
        private Request pending;
        private sealed class Request
        {
            internal long Generation, Started;
            internal Func<T> Load;
            internal Action<T> Apply;
            internal Action Failed;
        }
        internal LatestReadRefresh(Action<Action> post, TimeSpan maxAge)
        {
            this.post = post;
            maxAgeTicks = (long)(maxAge.TotalSeconds * Stopwatch.Frequency);
        }
        internal bool IsRunning { get { return running; } }
        internal long Generation { get { return generation; } }
        internal long LastObservation { get; private set; }
        internal void Invalidate() { generation++; pending = null; }
        internal void Refresh(Func<T> load, Action<T> apply, Action failed)
        {
            if (disposed) return;
            var request = new Request { Generation = generation, Load = load, Apply = apply, Failed = failed };
            if (running)
            {
                // Same generation refreshes share the active read. A newer
                // generation replaces only the pending request, never queues bursts.
                if (activeGeneration != generation) pending = request;
                return;
            }
            Start(request);
        }
        private long activeGeneration;
        private void Start(Request request)
        {
            running = true; activeGeneration = request.Generation;
            request.Started = Stopwatch.GetTimestamp();
            Task.Run(delegate
            {
                T value = default(T); bool ok = false;
                try { value = request.Load(); ok = true; }
                catch (Exception) { /* UI receives unknown; no sensitive error details. */ }
                var captured = value; var success = ok;
                try { post(delegate { Complete(request, captured, success); }); }
                catch (InvalidOperationException) { /* Dispatcher retired; do not touch UI. */ }
            });
        }
        private void Complete(Request request, T value, bool ok)
        {
            running = false;
            if (disposed) return;
            var replacement = pending; pending = null;
            if (request.Generation == generation)
            {
                if (ok && Stopwatch.GetTimestamp() - request.Started <= maxAgeTicks)
                {
                    LastObservation = request.Started;
                    try { request.Apply(value); }
                    catch (Exception) { request.Failed(); }
                }
                else request.Failed();
            }
            if (replacement != null && replacement.Generation == generation && !running && !disposed) Start(replacement);
        }
        internal void Dispose() { disposed = true; Invalidate(); }
        void IDisposable.Dispose() { Dispose(); }
    }
}
