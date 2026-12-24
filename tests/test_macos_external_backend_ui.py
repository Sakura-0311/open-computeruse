"""Offline source contracts for the macOS menu, without starting a daemon."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SWIFT = ROOT / "macos/GeminiMCPApp/Sources"


class MacExternalBackendUiTests(unittest.TestCase):
    def test_external_backend_controls_are_read_only(self):
        menu = (SWIFT / "GeminiMCPApp/MenuBarView.swift").read_text(encoding="utf-8")
        self.assertIn('if launcher.isManagedDaemon {\n                    Button(localization.string("mac.action.stop"))', menu)
        self.assertIn('else if !launcher.isRunning {', menu)
        self.assertIn('if launcher.isRunning && !launcher.isManagedDaemon {', menu)
        self.assertEqual(menu.count('.disabled(!launcher.isManagedDaemon'), 3)
        locales = list((ROOT / "desktop/locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for path in locales:
            self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["mac.status.external_read_only"], path.name)

    def test_owned_backend_identity_gates_all_mutating_paths(self):
        launcher = (SWIFT / "GeminiMCPCore/DaemonLauncher.swift").read_text(encoding="utf-8")
        client = (SWIFT / "GeminiMCPCore/HubAdminClient.swift").read_text(encoding="utf-8")
        self.assertIn("HubProcessOwnership.owns(hubPID: statusResponse?.pid,", launcher)
        self.assertIn("runtime.pid == statusResponse?.pid, runtime.version == expectedVersion", launcher)
        normal_stop = launcher.split("public func stopDaemon(", 1)[1].split("\n    }", 1)[0]
        self.assertLess(normal_stop.index("let runtime = managedRuntime()"), normal_stop.index("await stopManagedDaemon("))
        helper = launcher.split("private func stopManagedDaemon(", 1)[1].split("\n    }", 1)[0]
        self.assertIn("adminClient.stopTunnelExtension(keepConfig: keepTunnelConfig, runtime: runtime)", helper)
        for name in ("toggleTunnelExtension", "releaseAllLocks", "triggerEmergencyStop", "shutdownSynchronouslyOnExit"):
            body = launcher.split(f"public func {name}(", 1)[1].split("\n    }", 1)[0]
            self.assertLess(body.index("let runtime = managedRuntime()"), body.index("adminClient."))
            self.assertIn("runtime: runtime", body)
        self.assertEqual(client.count("pinnedRuntime ?? readRuntimeDescriptor()"), 2)

    def test_startup_cancel_pins_owned_process_and_preserves_uncertainty(self):
        menu = (SWIFT / "GeminiMCPApp/MenuBarView.swift").read_text(encoding="utf-8")
        launcher = (SWIFT / "GeminiMCPCore/DaemonLauncher.swift").read_text(encoding="utf-8")
        cancel = launcher.split("public func cancelStartup()", 1)[1].split("\n    }", 1)[0]
        self.assertIn("else if launcher.canCancelStartup {", menu)
        self.assertIn('localization.string("mac.status.startup_cancel_unknown")', menu)
        self.assertIn("private var isWaitingForFirstBackend: Bool { isAwaitingBackend && !launchWasReady }", launcher)
        self.assertIn("if isManagedDaemon && !launchWasReady { launchWasReady = true }", launcher)
        self.assertIn("await launcher.cancelStartup()", menu)
        self.assertIn('if launcher.startupCancellationUnconfirmed {', menu)
        self.assertIn("guard canCancelStartup, let proc = childProcess", cancel)
        self.assertIn("choose(proc, current: childProcess, running: proc.isRunning", cancel)
        self.assertIn("guard target() == .stopLauncher else { return }", cancel)
        self.assertLess(cancel.index("startupCancellationUnconfirmed = true"), cancel.index("requestPrivateStop(proc)"))
        self.assertLess(cancel.index("requestPrivateStop(proc)"), cancel.index("0..<25"))
        self.assertLess(cancel.index("0..<25"), cancel.index("proc.terminate()"))
        self.assertIn("else if target() == .stopLauncher {\n            proc.terminate()", cancel)
        self.assertNotIn("kill(", cancel)
        self.assertEqual(launcher.count("startupCancellationUnconfirmed = false"), 1)
        self.assertIn("childProcess == nil && !hubVersionMismatch && !startupCancellationUnconfirmed", launcher)
        for path in (ROOT / "desktop/locales").glob("*.json"):
            localized = json.loads(path.read_text(encoding="utf-8"))
            for key in ("mac.action.cancel_startup", "mac.status.startup_cancel_unconfirmed",
                        "mac.status.startup_cancel_unknown"):
                self.assertTrue(localized[key], path.name)
