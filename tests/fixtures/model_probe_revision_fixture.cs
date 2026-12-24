using System;
using System.Threading;

namespace OpenComputerUseDesktop
{
    internal static class ModelProbeRevisionFixture
    {
        private static void Check(bool value, string scenario)
        {
            if (!value) throw new Exception(scenario);
        }

        private static int Main()
        {
            var revision = new ModelProbeRevision();
            var first = revision.Begin();
            var firstToken = first.Token;
            Check(revision.CanPublish(first), "current probe can publish");
            // Every edit invalidates the old request, including a blank input or a retyped identical value.
            revision.Invalidate();
            revision.Invalidate();
            Check(firstToken.IsCancellationRequested && !revision.CanPublish(first), "edited then restored draft");
            var second = revision.Begin();
            Check(!revision.CanPublish(first) && revision.CanPublish(second), "out-of-order completion");
            revision.Complete(first);
            Check(revision.CanPublish(second), "old cleanup leaves current probe intact");
            revision.Invalidate();
            Check(second.IsCancellationRequested && !revision.CanPublish(second), "switch away to DSH");
            revision.Complete(second);
            var final = revision.Begin();
            var finalToken = final.Token;
            revision.Close();
            Check(finalToken.IsCancellationRequested && !revision.CanPublish(final), "closed dialog");
            Check(revision.Begin() == null, "cannot begin after closing");
            revision.Complete(final);
            Console.WriteLine("PASS: stale results cannot publish");
            return 0;
        }
    }
}
