namespace OpenComputerUseDesktop
{
    // Holds only a user-edited draft while the first observe attempts to admit
    // the exact presented request. A returned draft is never an automatic retry.
    internal sealed class SidekickIncomingSubmission
    {
        private readonly string editedDraft;
        private readonly int clearedRevision;
        private string rejection;
        private bool requestExpired;

        internal SidekickIncomingSubmission(string editedDraft, int clearedRevision)
        {
            this.editedDraft = editedDraft;
            this.clearedRevision = clearedRevision;
        }

        internal void RecordPreSendOffline()
        {
            rejection = "offline";
        }

        internal void RecordPreSendSelectionTimeout()
        {
            rejection = "failed";
        }

        internal void RecordFirstObserveReply(string state, bool unknown, bool expired)
        {
            if (unknown) return;
            if (state == "stale" || state == "unpaired" || state == "rejected" || state == "busy" || state == "invalid")
            {
                rejection = state;
                requestExpired = state == "stale" && expired;
            }
        }

        internal bool WasRejectedAsExpired(string finalState)
        {
            return requestExpired && finalState == "stale";
        }

        internal string DraftToRestore(string finalState, int revision, string currentText, bool questionPending)
        {
            if (rejection == null || rejection != finalState || revision != clearedRevision ||
                !string.IsNullOrEmpty(currentText) || questionPending)
                return null;
            return editedDraft;
        }
    }
}
