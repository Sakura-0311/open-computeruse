using System;
using OpenComputerUseDesktop;
using Json = System.Collections.Generic.Dictionary<string, object>;

internal static class SidekickRetryStatusFixture
{
    private static int count;
    private static void Check(string expected, Json ack, bool prior)
    {
        string actual = SidekickStopReceipt.ConfirmedRetryStatus(ack, prior);
        if (expected != actual) throw new Exception("Expected " + expected + " but received " + actual);
        count++;
    }

    private static int Main()
    {
        Check("stopped", new Json { {"state", "stopped"}, {"unknown", false} }, false);
        Check("unknown", new Json { {"state", "stopped"}, {"unknown", false} }, true);
        Check("unknown", new Json { {"state", "stopped"}, {"unknown", true} }, false);
        Check("unknown", new Json { {"state", "stopped"} }, false);
        Check(null, new Json { {"state", "stopped"}, {"unknown", "false"} }, false);
        Check(null, new Json { {"state", "paused"}, {"unknown", false} }, false);
        Check(null, null, false);
        Console.WriteLine("PASS " + count);
        return 0;
    }
}
