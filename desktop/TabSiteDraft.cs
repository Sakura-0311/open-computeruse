using System;

namespace OpenComputerUseDesktop
{
    // The editor is not policy. Every service read returns the persisted policy,
    // while only an explicit Save is allowed to submit the current edit.
    internal sealed class TabSiteDraft
    {
        private bool? mode;
        private long latest;
        private long revision;
        private string saved = "";
        internal string Text { get; private set; }

        internal TabSiteDraft() { Text = ""; }

        internal sealed class Request
        {
            internal readonly long Serial, Revision;
            internal readonly string Text;
            internal Request(long serial, long revision, string text)
            { Serial = serial; Revision = revision; Text = text; }
        }

        internal Request Begin(bool full)
        {
            if (mode != full)
            {
                mode = full;
                saved = Text = "";
                ++revision;
            }
            return new Request(++latest, revision, Text);
        }

        internal void Edit(string text)
        {
            if (String.Equals(Text, text, StringComparison.Ordinal)) return;
            Text = text ?? "";
            ++revision;
        }

        internal void Apply(Request request, string persisted, bool savedExplicitly, bool revoked)
        {
            if (request.Serial != latest) return;
            bool newerEdit = request.Revision != revision;
            bool hadDraft = !String.Equals(Text, saved, StringComparison.Ordinal);
            saved = persisted ?? "";
            if (revoked || (!newerEdit && (savedExplicitly || !hadDraft)))
            {
                Text = saved;
                ++revision;
            }
        }
    }
}
