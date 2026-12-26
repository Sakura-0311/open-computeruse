"""Offline shutdown checks using synthetic wait handles, without launching a backend."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHIM = (ROOT / "desktop" / "FullAccessShim.cs").read_text(encoding="utf-8-sig")
CONTROLLER = (ROOT / "desktop" / "FullAccessController.cs").read_text(encoding="utf-8-sig")
BACKEND = (ROOT / "src" / "open_computeruse" / "__main__.py").read_text(encoding="utf-8-sig")
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

HARNESS = r"""
using System;
using System.Threading;
namespace OpenComputerUseDesktop
{
    static class I18n
    {
        internal static string F(string key, int code) { throw new InvalidOperationException(); }
    }

    static class ShimFixture
    {
        static int Main()
        {
            foreach (var code in new uint[] { 0, 25, 26, 28, 0xC000013A })
                if (FullAccessShim.NeedsAcknowledgment(true, code, false)) return 10;
            foreach (var code in new uint[] { 2, 23, 27, 29, 30, 31 })
            {
                if (!FullAccessShim.NeedsAcknowledgment(true, code, false)) return 11;
                if (FullAccessShim.NeedsAcknowledgment(false, code, false)) return 12;
                if (FullAccessShim.NeedsAcknowledgment(true, code, true)) return 13;
            }

            // The backend exit is an event, never a real PID. No console or signal is sent.
            var name = FullAccessShim.StopEventPrefix + Guid.NewGuid().ToString("N");
            using (var exited = new ManualResetEvent(false))
            using (var stop = new EventWaitHandle(false, EventResetMode.ManualReset, name))
            using (var other = new EventWaitHandle(false, EventResetMode.ManualReset,
                FullAccessShim.StopEventPrefix + Guid.NewGuid().ToString("N")))
            {
                var process = exited.SafeWaitHandle.DangerousGetHandle();
                other.Set();
                if (stop.WaitOne(0)) return 14;
                stop.Set();
                using (var shim = EventWaitHandle.OpenExisting(name))
                {
                    if (!FullAccessShim.WaitForStopRequest(process, shim)) return 15;
                    exited.Set();
                    if (FullAccessShim.WaitForStopRequest(process, shim)) return 16;
                    stop.Reset();
                    if (FullAccessShim.WaitForStopRequest(process, shim)) return 17;
                }
                GC.KeepAlive(exited);
            }
            return 0;
        }
    }
}
"""


class FullAccessShimExitStatusTests(unittest.TestCase):
    def test_wait_failure_cannot_be_treated_as_known(self):
        self.assertIn("private const uint WaitObject0 = 0;", SHIM)
        self.assertIn("var waitResult = WaitForSingleObject(created.process, Infinite);", SHIM)
        self.assertIn(
            "var known = waitResult == WaitObject0 && GetExitCodeProcess(created.process, out code);",
            SHIM,
        )

    def test_unknown_exit_is_existing_unconfirmed_status(self):
        self.assertIn("private const int ShutdownUnconfirmedExit = 26;", SHIM)
        self.assertIn("EMERGENCY_STOP_SHUTDOWN_UNCONFIRMED_EXIT = 26", BACKEND)
        self.assertIn("return known ? unchecked((int)code) : ShutdownUnconfirmedExit;", SHIM)

    def test_local_cancellation_unknown_and_safety_stop_statuses_do_not_wait_for_input(self):
        self.assertIn("FULL_ACCESS_CANCELLED_EXIT = 28", BACKEND)
        self.assertIn("private const uint CancelledExit = 28;", SHIM)
        self.assertIn(
            "return known && code != 0 && code != ControlCExit && code != 25 && code != 26 &&",
            SHIM,
        )
        self.assertIn("code != CancelledExit && !interrupted;", SHIM)
        self.assertLess(SHIM.index("if (NeedsAcknowledgment(known, code, interrupted))"),
                        SHIM.index("Console.ReadLine();"))

    def test_ctrl_c_is_isolated_in_the_owned_console(self):
        self.assertNotIn("AttachConsole(", CONTROLLER)
        self.assertNotIn("GenerateConsoleCtrlEvent(", CONTROLLER)
        self.assertIn('var stopId = Guid.NewGuid().ToString("N");', CONTROLLER)
        self.assertIn("FullAccessShim.StopEventPrefix + stopId, out created", CONTROLLER)
        self.assertIn("if (!created) throw new InvalidOperationException();", CONTROLLER)
        self.assertIn("if (current == null) ReleaseStopSignal();", CONTROLLER)
        self.assertIn("stopSignal.Set()", CONTROLLER)
        self.assertLess(SHIM.index("if (stopSignal != null && !FreeConsole())"),
                        SHIM.index("if (GetConsoleWindow() == IntPtr.Zero && !AllocConsole())"))
        self.assertLess(SHIM.index("WaitForStopRequest(created.process, stopSignal)"),
                        SHIM.index("GenerateConsoleCtrlEvent(CtrlCEvent, 0);"))
        self.assertLess(SHIM.index("GenerateConsoleCtrlEvent(CtrlCEvent, 0);"),
                        SHIM.index("WaitForSingleObject(created.process, Infinite)"))

    @unittest.skipUnless(os.name == "nt" and CSC.is_file(), "Windows event handles and .NET Framework")
    def test_compiled_exit_policy_and_isolated_stop_events(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "fixture.cs"
            exe = Path(folder) / "fixture.exe"
            fixture.write_text(HARNESS, encoding="utf-8")
            compiled = subprocess.run(
                [str(CSC), "/nologo", "/target:exe", "/platform:x64", "/langversion:5", "/codepage:65001",
                 f"/out:{exe}", str(ROOT / "desktop/FullAccessShim.cs"), str(fixture)],
                cwd=folder, capture_output=True, text=True, errors="replace", timeout=30,
            )
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            result = subprocess.run([str(exe)], cwd=folder, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_controller_latches_unconfirmed_status_instead_of_idle(self):
        self.assertIn(
            "if (code == 25 || code == 26 || stopUnconfirmed || (stopRequested && code != 0))",
            CONTROLLER,
        )
        self.assertIn("requested && !restartBlocked ? FullAccessMode.Idle : FullAccessMode.Faulted", CONTROLLER)


if __name__ == "__main__":
    unittest.main()
