using System;
using System.Threading.Tasks;

namespace OpenComputerUseDesktop
{
    // Prepare everything possible before stopping services. Once the launcher
    // creates a worker, staging belongs to the worker, not the console.
    internal static class UpdateHandoff
    {
        internal static bool FullAccessStopped(bool ownedFullBackend, bool ownedIdleSafeBackend, Func<bool> hasSharedListener)
        {
            if (ownedFullBackend) return false;
            if (ownedIdleSafeBackend) return true;
            try { return !hasSharedListener(); }
            catch (Exception) { return false; }
        }

        internal static async Task<string> RunAsync(Func<Task> prepare, Func<string> getBlockReason,
            Func<Task> stopServices, Func<bool> launchWorker, Action cleanup)
        {
            bool launched = false;
            try
            {
                try
                {
                    await prepare();
                    string blockReason = getBlockReason();
                    if (blockReason != null) return blockReason;
                }
                catch (Exception ex) { return I18n.F("update.prepare_failed", ex.Message); }

                try { await stopServices(); }
                catch (Exception ex) { return I18n.F("update.stop_failed", ex.Message); }

                // Service shutdown can yield to the UI or an external launch.
                // Recheck before the synchronous worker handoff.
                try
                {
                    string blockReason = getBlockReason();
                    if (blockReason != null) return blockReason;
                    launched = launchWorker();
                }
                catch (Exception ex) { return I18n.F("update.launch_failed_detail", ex.Message); }
                return launched ? null : I18n.T("update.launch_failed");
            }
            finally
            {
                if (!launched)
                {
                    try { cleanup(); } catch (Exception) { }
                }
            }
        }
    }
}
