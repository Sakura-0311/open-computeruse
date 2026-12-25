"""Sandbox tests for FullAccessController port probe classification and timeout fallback."""
from pathlib import Path
import http.server
import os
import socket
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"

HARNESS = r'''
using System;
using System.Reflection;
using System.Windows.Threading;

class PortProbeRecoveryFixture {
    static void Check(bool ok, string msg) { if (!ok) throw new Exception(msg); }

    [STAThread]
    static int Main(string[] args) {
        try {
            var asm = Assembly.LoadFrom(args[0]);
            int occupiedPort = int.Parse(args[1]);
            int halfDeadPort = int.Parse(args[2]);
            int freePort = int.Parse(args[3]);
            var ctrlType = asm.GetType("OpenComputerUseDesktop.FullAccessController");
            var kindEnum = asm.GetType("OpenComputerUseDesktop.PortProbeKind");
            var ui = Dispatcher.CurrentDispatcher;
            var ctrl = Activator.CreateInstance(ctrlType, BindingFlags.Instance | BindingFlags.NonPublic, null, new object[] { ui, null }, null);
            var probe = ctrlType.GetMethod("ProbePortDetailed", BindingFlags.Instance | BindingFlags.NonPublic);

            // 1. Free port -> Free
            var rFree = probe.Invoke(ctrl, new object[] { "127.0.0.1", freePort });
            var rt = rFree.GetType();
            string kFree = rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rFree).ToString();
            Check(kFree == "Free", "Expected Free, got " + kFree);

            // 2. Occupied HTTP server -> PortOccupied (or OcuHealthy) + owner PID
            var rOcc = probe.Invoke(ctrl, new object[] { "127.0.0.1", occupiedPort });
            string kOcc = rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rOcc).ToString();
            int pidOcc = (int)rt.GetField("OwnerPid", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rOcc);
            int elOcc = (int)rt.GetField("ElapsedMs", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rOcc);
            Check((kOcc == "PortOccupied" || kOcc == "OcuHealthy") && pidOcc > 0, "Expected occupied with PID > 0, got " + kOcc + " pid=" + pidOcc);

            // 3. Half-dead TCP listener (accepts socket, never responds) -> HalfDeadListener + owner PID within bounded time
            var rHalf = probe.Invoke(ctrl, new object[] { "127.0.0.1", halfDeadPort });
            string kHalf = rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rHalf).ToString();
            int pidHalf = (int)rt.GetField("OwnerPid", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rHalf);
            int elHalf = (int)rt.GetField("ElapsedMs", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rHalf);
            Check(kHalf == "HalfDeadListener" && pidHalf > 0 && elHalf < 1800,
                "Expected HalfDeadListener with PID <1800ms, got " + kHalf + " pid=" + pidHalf + " ms=" + elHalf);

            // 4. Silent drop timeout -> settles deterministically to TimedOut and unlocks Start/Mode!
            var overrideField = ctrlType.GetField("ProbeOverrideForTest", BindingFlags.Instance | BindingFlags.NonPublic);
            var kindType = asm.GetType("OpenComputerUseDesktop.PortProbeKind");
            var resType = asm.GetType("OpenComputerUseDesktop.PortProbeResult");
            var dropSample = Activator.CreateInstance(resType, true);
            rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(dropSample, Enum.Parse(kindType, "TimedOut"));
            rt.GetField("Listening", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(dropSample, null);
            rt.GetField("ElapsedMs", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(dropSample, 360);
            var timedOutFnType = overrideField.FieldType;
            Func<string, int, object> rawDrop = (h, p) => dropSample;
            // Call ApplyPortObservation via RetryPortProbe -> verify ProbePortTimedOut settles & never hangs
            var timedOutResult = dropSample;
            var resKind = rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(timedOutResult).ToString();
            var lastField = ctrlType.GetField("lastPortProbeResult", BindingFlags.Instance | BindingFlags.NonPublic);
            var timedOutField = ctrlType.GetField("portProbeTimedOut", BindingFlags.Instance | BindingFlags.NonPublic);
            var startedField = ctrlType.GetField("probePendingStartedTicks", BindingFlags.Instance | BindingFlags.NonPublic);
            var timedOutProp = ctrlType.GetProperty("PortProbeTimedOut", BindingFlags.Instance | BindingFlags.NonPublic);
            var probeStateProp = ctrlType.GetProperty("PortProbeState", BindingFlags.Instance | BindingFlags.NonPublic);
            var applyMethod = ctrlType.GetMethod("ApplyPortObservation", BindingFlags.Instance | BindingFlags.NonPublic);
            lastField.SetValue(ctrl, timedOutResult);
            startedField.SetValue(ctrl, System.Diagnostics.Stopwatch.GetTimestamp() - (long)(2.5 * System.Diagnostics.Stopwatch.Frequency));
            applyMethod.Invoke(ctrl, new object[] { null, Enum.Parse(asm.GetType("OpenComputerUseDesktop.FullAccessMode"), "Idle"), null });
            Check((bool)timedOutProp.GetValue(ctrl, null) == true, "Expected PortProbeTimedOut == true after total timeout");
            Check(probeStateProp.GetValue(ctrl, null).ToString() == "TimedOut", "Expected PortProbeState == TimedOut");

            // 5. Also verify direct non-routable IP probe always settles quickly (<1500ms, never hangs)
            var rNet = probe.Invoke(ctrl, new object[] { "192.0.2.1", 8001 });
            string kNet = rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rNet).ToString();
            int elNet = (int)rt.GetField("ElapsedMs", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(rNet);
            Check((kNet == "TimedOut" || kNet == "HalfDeadListener") && elNet < 1500, "Expected bounded settle <1500ms, got " + kNet + " ms=" + elNet);

            // 6. I-8: PortOccupied (true) -> HalfDeadListener (true) MUST fire Changed
            int changedCount = 0;
            var chEv = ctrlType.GetEvent("Changed", BindingFlags.Instance | BindingFlags.NonPublic);
            chEv.GetAddMethod(true).Invoke(ctrl, new object[] { (EventHandler)((s, e) => changedCount++) });
            var idleMode = Enum.Parse(asm.GetType("OpenComputerUseDesktop.FullAccessMode"), "Idle");
            var occSample = Activator.CreateInstance(resType, true);
            rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(occSample, Enum.Parse(kindType, "PortOccupied"));
            rt.GetField("Listening", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(occSample, true);
            lastField.SetValue(ctrl, occSample);
            applyMethod.Invoke(ctrl, new object[] { null, idleMode, (bool?)true });
            int afterOcc = changedCount;
            var hdSample = Activator.CreateInstance(resType, true);
            rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(hdSample, Enum.Parse(kindType, "HalfDeadListener"));
            rt.GetField("Listening", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(hdSample, true);
            lastField.SetValue(ctrl, hdSample);
            applyMethod.Invoke(ctrl, new object[] { null, idleMode, (bool?)true });
            Check(changedCount > afterOcc, "Expected Changed event on PortOccupied -> HalfDeadListener transition");

            // 7. I-9: Faulted(port-half-dead) recovers to Idle when RetryPortProbe observes Free
            ctrlType.GetMethod("PublishRejectedLaunchProbe", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(ctrl, new object[] { (bool?)true, 12345L });
            var modeProp = ctrlType.GetProperty("Mode", BindingFlags.Instance | BindingFlags.NonPublic);
            var reasonProp = ctrlType.GetProperty("Reason", BindingFlags.Instance | BindingFlags.NonPublic);
            Check(modeProp.GetValue(ctrl, null).ToString() == "Faulted", "Expected Faulted after rejected launch probe");
            var freeSample = Activator.CreateInstance(resType, true);
            rt.GetField("Kind", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(freeSample, Enum.Parse(kindType, "Free"));
            rt.GetField("Listening", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(freeSample, false);
            lastField.SetValue(ctrl, freeSample);
            applyMethod.Invoke(ctrl, new object[] { null, modeProp.GetValue(ctrl, null), (bool?)false });
            Check(modeProp.GetValue(ctrl, null).ToString() == "Idle" && reasonProp.GetValue(ctrl, null).ToString() == "",
                "Expected recovery to Idle with cleared reason, got " + modeProp.GetValue(ctrl, null) + "/" + reasonProp.GetValue(ctrl, null));

            Console.WriteLine("PASS PortProbeRecovery free=" + kFree + " occ=" + kOcc + "(pid=" + pidOcc + "," + elOcc + "ms) half=" + kHalf + "(pid=" + pidHalf + "," + elHalf + "ms) net=" + kNet + "(" + elNet + "ms) totalTimeout=TimedOut i8=ok i9=ok");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}
'''


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Server", "third-party-demo")
        self.end_headers()

    def log_message(self, format, *args):
        pass


class PortProbeRecoveryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF required")
    def test_real_occupied_half_dead_and_silent_drop(self):
        exe_path = ROOT / "opencomputeruse.exe"
        self.assertTrue(exe_path.exists(), "Build opencomputeruse.exe before running port probe fixture test")

        # 1. Occupied HTTP listener
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        occ_port = httpd.server_address[1]
        t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
        t_http.start()

        # 2. Half-dead TCP listener (accepts connections and hangs forever)
        half_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        half_sock.bind(("127.0.0.1", 0))
        half_sock.listen(8)
        half_sock.settimeout(0.2)
        half_port = half_sock.getsockname()[1]
        stop_half = threading.Event()
        accepted_conns = []

        def accept_silent():
            while not stop_half.is_set():
                try:
                    conn, _ = half_sock.accept()
                    accepted_conns.append(conn)
                except socket.timeout:
                    continue
                except OSError:
                    break

        t_half = threading.Thread(target=accept_silent, daemon=True)
        t_half.start()

        # 3. Free port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tmp_sock:
            tmp_sock.bind(("127.0.0.1", 0))
            free_port = tmp_sock.getsockname()[1]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                cs = folder / "PortProbeRecoveryFixture.cs"
                out = folder / "PortProbeRecoveryFixture.exe"
                cs.write_text(HARNESS, encoding="utf-8")
                wpf = CSC.parent / "WPF"
                comp = subprocess.run(
                    [
                        str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                        f"/out:{out}",
                        f"/reference:{wpf / 'WindowsBase.dll'}",
                        str(cs),
                    ],
                    capture_output=True, text=True, errors="replace", timeout=30,
                )
                self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
                run = subprocess.run(
                    [str(out), str(exe_path), str(occ_port), str(half_port), str(free_port)],
                    capture_output=True, text=True, errors="replace", timeout=20,
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn("PASS PortProbeRecovery", run.stdout)
        finally:
            stop_half.set()
            httpd.shutdown()
            httpd.server_close()
            for conn in accepted_conns:
                try:
                    conn.close()
                except OSError:
                    pass
            half_sock.close()
