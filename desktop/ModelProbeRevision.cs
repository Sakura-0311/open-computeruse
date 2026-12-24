using System;
using System.Threading;

namespace OpenComputerUseDesktop
{
    // UI-thread only. An operation is a revision token, never a copy of the draft or its secrets.
    internal sealed class ModelProbeRevision
    {
        private CancellationTokenSource current;
        internal bool IsClosed { get; private set; }

        internal CancellationTokenSource Begin()
        {
            if (IsClosed) return null;
            Invalidate();
            current = new CancellationTokenSource();
            return current;
        }

        internal bool CanPublish(CancellationTokenSource operation)
        {
            return !IsClosed && operation != null && ReferenceEquals(current, operation);
        }

        internal void Invalidate()
        {
            var operation = current;
            current = null;
            if (operation != null) operation.Cancel();
        }

        internal void Close()
        {
            IsClosed = true;
            Invalidate();
        }

        internal void Complete(CancellationTokenSource operation)
        {
            if (ReferenceEquals(current, operation)) current = null;
            operation.Dispose();
        }
    }
}
