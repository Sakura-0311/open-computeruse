"""Exercise the production async-reply guard without starting WPF or downloading."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class VoiceModelStatusTests(unittest.TestCase):
    def test_view_generation_and_local_route_binding(self):
        csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if os.name != "nt" or not csc.is_file():
            self.skipTest("Windows C# compiler unavailable")
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "voice-model-view.exe"
            result = subprocess.run([
                str(csc), "/nologo", "/target:exe", "/langversion:5", f"/out:{exe}",
                str(ROOT / "desktop/VoiceModelStatusView.cs"),
                str(ROOT / "tests/fixtures/voice_model_status_fixture.cs"),
            ], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_wpf_paths_share_reply_generation(self):
        page = (ROOT / "desktop/SidekickPage.cs").read_text(encoding="utf-8")
        refresh = page.split("private async void RefreshVoiceLocalStatus()", 1)[1].split("private async void PollDownloadProgress()", 1)[0]
        poll = page.split("private async void PollDownloadProgress()", 1)[1].split("private async void StartVoiceDownload()", 1)[0]
        download = page.split("private async void StartVoiceDownload()", 1)[1].split("private void SaveVoiceFromUi", 1)[0]
        self.assertLess(refresh.index("await VoiceTranscriber.LocalStatus"), refresh.index("voiceModelView.IsCurrent(view, model)"))
        after_poll = poll.split("await VoiceTranscriber.LocalStatus", 1)[1]
        self.assertLess(after_poll.index("voiceModelView.IsCurrent(view, model)"), after_poll.index("voiceDownloadBar.Value"))
        self.assertIn("voiceLocalModel.IsEnabled = false;", download)
        self.assertIn("voiceLocalModel.IsEnabled = true;", download)
        self.assertNotIn('I18n.T("bar.voice_model_ready")', download)
        self.assertIn("else if (IsLoaded)\n                RefreshVoiceLocalStatus();", download)
