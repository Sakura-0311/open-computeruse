"""Source-level safety and localization expectations for ACP discovery UI.

No live Window, user settings, filesystem install discovery or vendor execution.
The editor's injectable discovery provider is exercised by integration fixtures.
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AcpDiscoveryUiTests(unittest.TestCase):
    def test_detection_only_and_async_fenced(self):
        source = (ROOT / "desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        scan = source.split("private async void StartAcpDiscovery()", 1)[1].split("private void LoadOriginal()", 1)[0]
        self.assertIn("Task.Run", scan)
        self.assertIn("Task.WhenAny(worker, Task.Delay(5000))", scan)
        self.assertIn("CanPublishAcp(revision)", scan)
        self.assertIn('candidate.Kind == "custom"', scan)
        self.assertIn("findAllAcp(token) : findAcp(requestedKind, token)", scan)
        self.assertIn("CancelScanToken(cancellation)", scan)
        self.assertIn("CancellationTokenSource()", scan)
        self.assertIn("cancellation.Dispose()", scan)
        self.assertIn("TaskScheduler.Default", scan)
        self.assertIn("discoverAcp == null", source)
        self.assertIn("AcpDiscovery.FindAll", source)
        self.assertIn("eligible == 1", scan)
        self.assertIn("candidate.Blocked", scan)
        self.assertIn("IsEnabled = !candidate.Blocked", scan)
        self.assertIn("!((AcpDiscovery.Candidate)row.Tag).Blocked", source)
        self.assertIn("revision == acpDiscoveryRevision", scan)
        for denied in ("SaveAcpLocal", "TestConnection", "Process.Start", "MessageBox.Show"):
            self.assertNotIn(denied, scan)
        apply = source.split("private void ApplyAcpCandidate(", 1)[1].split("private async void StartAcpDiscovery()", 1)[0]
        self.assertIn("AcpHasPath() || acpPathLocked", apply)
        self.assertIn("candidate.Blocked", apply)
        self.assertIn("acpPathLocked = explicitChoice", apply)
        self.assertIn("acpAutoFilled && !acpPathLocked", source)
        self.assertIn("if (previousRoute == 7) RememberAcpDraft()", source)
        self.assertIn("Closed += delegate { modelProbe.Close(); CancelAcpDiscovery();", source)
        self.assertIn("candidate == null", source)
        self.assertIn("AcpAgentClient.Fingerprint", source)
        self.assertIn('MessageBox.Show(this, T("acp_risk")', source)
        self.assertIn("PlannerSettings.SaveAcpLocal", source)

    def test_discovery_text_in_nine_languages(self):
        source = (ROOT / "desktop/LocalModelConnectionWindow.cs").read_text(encoding="utf-8")
        keys = {"model_connection." + key for key in re.findall(r'T\("(acp_discover[^"]*)"\)', source)}
        keys.update({"model_connection.acp_discover_none", "model_connection.acp_discover_multiple", "model_connection.acp_discover_blocked_only", *("model_connection.acp_discover_source_" + name for name in ("path", "known", "node", "unknown"))})
        locales = list((ROOT / "desktop/locales").glob("*.json"))
        self.assertEqual(len(locales), 9)
        for file in locales:
            locale = json.loads(file.read_text(encoding="utf-8-sig"))
            self.assertTrue(all(locale.get(key) for key in keys), file.name)
