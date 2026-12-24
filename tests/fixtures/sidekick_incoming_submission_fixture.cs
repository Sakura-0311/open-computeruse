using System;
using OpenComputerUseDesktop;

internal static class SidekickIncomingSubmissionFixture
{
    private static int count;

    private static void Check(bool result, string name)
    {
        if (!result) throw new Exception(name);
        count++;
    }

    private static void Main()
    {
        const string edited = "  user-edited text  ";
        var expired = new SidekickIncomingSubmission(edited, 9);
        expired.RecordFirstObserveReply("stale", false, true);
        Check(expired.WasRejectedAsExpired("stale"), "expired request message");
        Check(expired.DraftToRestore("stale", 9, "", false) == edited, "preserve exact text");
        Check(expired.DraftToRestore("stale", 10, "next draft", false) == null, "do not overwrite new input");
        Check(expired.DraftToRestore("stale", 11, "", false) == null, "do not overwrite next draft cleared by user");
        Check(expired.DraftToRestore("stale", 9, "", true) == null, "do not overwrite question draft");
        Check(expired.DraftToRestore("unknown", 9, "", false) == null, "retirement unknown");
        Check(expired.DraftToRestore("stopped", 9, "", false) == null, "explicit stop");
        var unedited = new SidekickIncomingSubmission(null, 9);
        unedited.RecordFirstObserveReply("stale", false, true);
        Check(unedited.DraftToRestore("stale", 9, "", false) == null, "no replay of original agent text");
        var windowChanged = new SidekickIncomingSubmission(edited, 9);
        windowChanged.RecordFirstObserveReply("stale", false, false);
        Check(!windowChanged.WasRejectedAsExpired("stale") && windowChanged.DraftToRestore("stale", 9, "", false) == edited,
            "window changed after admission but before any dispatch");
        foreach (string state in new[]{"rejected", "unpaired", "busy", "invalid"})
        {
            var refused = new SidekickIncomingSubmission(edited, 9);
            refused.RecordFirstObserveReply(state, false, false);
            Check(refused.DraftToRestore(state, 9, "", false) == edited, "explicit no-action observe: " + state);
        }
        var offline = new SidekickIncomingSubmission(edited, 9);
        offline.RecordPreSendOffline();
        Check(offline.DraftToRestore("offline", 9, "", false) == edited, "no observe sent");
        var transport = new SidekickIncomingSubmission(edited, 9);
        Check(transport.DraftToRestore("failed", 9, "", false) == null, "no authenticated response");
        transport.RecordFirstObserveReply("stale", true, true);
        Check(!transport.WasRejectedAsExpired("stale") && transport.DraftToRestore("stale", 9, "", false) == null,
            "unknown response");
        var admitted = new SidekickIncomingSubmission(edited, 9);
        admitted.RecordFirstObserveReply("planning", false, false);
        Check(admitted.DraftToRestore("rejected", 9, "", false) == null, "later failure is not first-observe rejection");
        Console.WriteLine(count + " draft assertions passed");
    }
}
