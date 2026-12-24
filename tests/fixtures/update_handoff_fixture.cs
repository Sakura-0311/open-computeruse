using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Threading.Tasks;

namespace OpenComputerUseDesktop
{
    internal static class I18n
    {
        internal static string T(string key) { return key; }
        internal static string F(string key, string detail) { return key + ": " + detail; }
    }

    internal static class UpdateHandoffFixture
    {
        private static int cases;
        private static void Check(string label, string expectedOrder, string expectedMessage)
        {
            var calls = new List<string>();
            bool fullActive = false, lookupFailed = false;
            string message = UpdateHandoff.RunAsync(
                async delegate
                {
                    calls.Add("prepare");
                    await Task.Yield();
                    if (label == "prepare") throw new IOException("disk full");
                    if (label == "full_started_during_download") fullActive = true;
                },
                delegate
                {
                    calls.Add("idle");
                    if (label == "idle_error") throw new InvalidOperationException("status failed");
                    if (label == "busy") return "update.busy_activity";
                    return UpdateHandoff.FullAccessStopped(fullActive, false, delegate
                    {
                        if (lookupFailed) throw new IOException("status missing");
                        return label == "external";
                    }) ? null : "update.full_access_stop_required";
                },
                async delegate
                {
                    calls.Add("stop");
                    await Task.Yield();
                    if (label == "stop") throw new IOException("service busy");
                    if (label == "full_started_during_stop") fullActive = true;
                    if (label == "full_unknown_during_stop") lookupFailed = true;
                },
                delegate
                {
                    calls.Add("launch");
                    if (label == "launch") throw new Win32Exception("launch denied");
                    return label != "empty" && label != "cleanup";
                },
                delegate
                {
                    calls.Add("cleanup");
                    if (label == "cleanup") throw new IOException("cleanup denied");
                }).GetAwaiter().GetResult();
            string order = string.Join(",", calls);
            if (order != expectedOrder || message != expectedMessage)
                throw new Exception(label + " had " + order + " and " + message);
            cases++;
        }

        private static void Main()
        {
            Check("prepare", "prepare,cleanup", "update.prepare_failed: disk full");
            Check("idle_error", "prepare,idle,cleanup", "update.prepare_failed: status failed");
            Check("busy", "prepare,idle,cleanup", "update.busy_activity");
            Check("external", "prepare,idle,cleanup", "update.full_access_stop_required");
            Check("full_started_during_download", "prepare,idle,cleanup", "update.full_access_stop_required");
            Check("full_started_during_stop", "prepare,idle,stop,idle,cleanup", "update.full_access_stop_required");
            Check("full_unknown_during_stop", "prepare,idle,stop,idle,cleanup", "update.full_access_stop_required");
            if (!UpdateHandoff.FullAccessStopped(false, true, () => true) ||
                UpdateHandoff.FullAccessStopped(true, true, () => false) ||
                UpdateHandoff.FullAccessStopped(false, false, () => { throw new IOException(); }))
                throw new Exception("shared port attribution or fail-closed check failed");
            Check("stop", "prepare,idle,stop,cleanup", "update.stop_failed: service busy");
            Check("launch", "prepare,idle,stop,idle,launch,cleanup", "update.launch_failed_detail: launch denied");
            Check("empty", "prepare,idle,stop,idle,launch,cleanup", "update.launch_failed");
            Check("cleanup", "prepare,idle,stop,idle,launch,cleanup", "update.launch_failed");
            Check("good", "prepare,idle,stop,idle,launch", null);
            Console.WriteLine("PASS " + cases);
        }
    }
}
