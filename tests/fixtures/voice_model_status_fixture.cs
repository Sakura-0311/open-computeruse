using System;
using OpenComputerUseDesktop;

internal static class VoiceModelStatusFixture
{
    private static void Check(bool ok, string name)
    {
        if (!ok) throw new InvalidOperationException(name);
    }

    private static void Main()
    {
        var view = new VoiceModelStatusView();
        long tiny = view.Select("tiny");
        long small = view.Select("small");
        Check(view.IsCurrent(small, "small"), "accept new model");
        Check(!view.IsCurrent(tiny, "tiny"), "ignore old model status after new model status");
        Check(!view.IsCurrent(small, "tiny"), "reject mismatched model even with newest generation");
        long hidden = view.Select(null);
        Check(!view.IsCurrent(small, "small") && !view.IsCurrent(hidden, null), "route disabled or page unloaded");
        long reopened = view.Select("small");
        Check(!view.IsCurrent(small, "small") && view.IsCurrent(reopened, "small"), "do not revive poll on route return");
        long final = view.Select("small");
        Check(!view.IsCurrent(reopened, "small") && view.IsCurrent(final, "small"), "final readiness supersedes in-flight progress");
    }
}
