using System;

namespace OpenComputerUseDesktop
{
    public static class TabSiteDraftFixture
    {
        private static void Check(TabSiteDraft draft, string expected, string label)
        {
            if (draft.Text != expected) throw new InvalidOperationException(label + ": " + draft.Text);
        }

        public static string Run()
        {
            var draft = new TabSiteDraft();
            draft.Apply(draft.Begin(false), "https://saved.example", false, false);
            Check(draft, "https://saved.example", "initial persisted state");
            draft.Edit("https://new.example");
            foreach (string action in new[] { "register", "guide", "read", "verify", "set_switches" })
            {
                draft.Apply(draft.Begin(false), "https://saved.example", false, false);
                Check(draft, "https://new.example", action + " retains edit");
            }
            var failedSave = draft.Begin(false);
            if (failedSave.Text != "https://new.example") throw new InvalidOperationException("save capture");
            draft.Apply(draft.Begin(false), "https://saved.example", false, false);
            Check(draft, "https://new.example", "failed save followed by verification");
            var inFlightSave = draft.Begin(false);
            draft.Edit("https://later.example");
            draft.Apply(inFlightSave, "https://new.example", true, false);
            Check(draft, "https://later.example", "saved prior revision; preserve later edit");
            draft.Edit("https://later.example  ");
            draft.Apply(draft.Begin(false), "https://later.example", true, false);
            Check(draft, "https://later.example", "unchanged explicit save syncs normalized scope");
            var stale = draft.Begin(false);
            draft.Edit("https://ordinary-draft.example");
            var full = draft.Begin(true);
            Check(draft, "", "mode switch clears previous mode draft");
            draft.Apply(full, "https://full.example", false, false);
            draft.Apply(stale, "https://stale.example", true, true);
            Check(draft, "https://full.example", "old mode result cannot replace scope");
            draft.Edit("https://not-granted.example");
            draft.Apply(draft.Begin(true), "https://full.example", false, true);
            Check(draft, "https://full.example", "switch-off reloads truthful saved scope");
            draft.Edit("https://not-granted.example");
            draft.Apply(draft.Begin(true), "", false, true);
            Check(draft, "", "disable clears scope");
            draft.Apply(draft.Begin(false), "https://later.example", false, false);
            Check(draft, "https://later.example", "back to ordinary reads persisted scope, not old draft");
            return "PASS: 15 synthetic plugin-scope draft assertions";
        }
    }
}
