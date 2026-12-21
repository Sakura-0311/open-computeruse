"""Tests for local offline Whisper wrapper, WAV decoding, and VoiceSettings validation."""

from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
import unittest
from unittest.mock import MagicMock, patch
import wave

import base64
from open_computeruse.voice_stt import (
    LocalWhisperEngine,
    decode_audio_request,
    wav_bytes_to_float32_16k,
    whisper_language_from_locale,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


def _make_wav(frames: int = 1600, rate: int = 16000, channels: int = 1) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<" + "h" * (frames * channels), *([0] * (frames * channels))))
    return buf.getvalue()


VOICE_CS_HARNESS = r"""
using System;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        public static string GetUserDataDir() { return Environment.CurrentDirectory; }
    }
    internal static class DesktopView {
        public static bool TryReadHubEndpoint(out int port, out string bearer) {
            port = 0; bearer = null; return false;
        }
    }
}

class Harness {
    static void Check(bool cond, string msg) {
        if (!cond) throw new Exception("FAIL: " + msg);
    }
    static int Main() {
        var s = new VoiceSettings();
        Check(!s.Valid(), "Unconfigured voice settings must be invalid");

        s.Configured = true;
        s.Route = 1;
        s.LocalModel = "tiny";
        Check(s.Valid(), "Local Whisper tiny without API key must be valid");

        s.Route = 2;
        s.CloudEndpoint = "http://example.com/v1/audio/transcriptions";
        s.CloudKey = "sk-test";
        Check(!s.Valid(), "Non-loopback HTTP cloud STT must be rejected");

        s.CloudEndpoint = "https://api.openai.com/v1/audio/transcriptions";
        Check(s.Valid(), "HTTPS cloud STT with key must be valid");

        byte[] wav = WaveRecorder.WrapPcmAsWav(new byte[3200], 16000, 1, 16);
        Check(wav.Length == 3244 && wav[0] == (byte)'R' && wav[1] == (byte)'I', "WAV header invalid");

        // UI locale -> Whisper language mapping (never hardcoded to zh)
        Check(VoiceTranscriber.WhisperLanguageFromLocale("zh-CN") == "zh", "zh-CN");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("zh-TW") == "zh", "zh-TW");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("en-US") == "en", "en-US");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ja-JP") == "ja", "ja-JP");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ko-KR") == "ko", "ko-KR");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("fr-FR") == "fr", "fr-FR");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("de-DE") == "de", "de-DE");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("it-IT") == "it", "it-IT");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ru-RU") == "ru", "ru-RU");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("es-ES") == "es", "es-ES");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("") == null, "empty -> auto");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("unknown-XX") == null, "unknown -> auto");

        Console.WriteLine("OK");
        return 0;
    }
}
"""


class VoiceSttTests(unittest.TestCase):
    def test_wav_decoding_mono_stereo_and_resample(self):
        arr = wav_bytes_to_float32_16k(_make_wav(1600, 16000, 1))
        self.assertEqual(arr.shape, (1600,))
        arr_st = wav_bytes_to_float32_16k(_make_wav(1600, 16000, 2))
        self.assertEqual(arr_st.shape, (1600,))
        arr_re = wav_bytes_to_float32_16k(_make_wav(800, 8000, 1))
        self.assertEqual(arr_re.shape, (1600,))
        for bad in (b"", b"not-a-wav" * 10):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wav_bytes_to_float32_16k(bad)

    def test_language_follows_locale_and_never_hardcodes_zh(self):
        expected = {
            "zh-CN": "zh", "zh-TW": "zh", "en-US": "en", "ja-JP": "ja",
            "ko-KR": "ko", "fr-FR": "fr", "de-DE": "de", "it-IT": "it",
            "ru-RU": "ru", "es-ES": "es", "": None, None: None, "xx-YY": None,
        }
        for locale, lang in expected.items():
            with self.subTest(locale=locale):
                self.assertEqual(whisper_language_from_locale(locale), lang)
        b64 = base64.b64encode(_make_wav()).decode("ascii")
        _, _, lang_auto = decode_audio_request({"audio_b64": b64})
        self.assertIsNone(lang_auto)
        _, _, lang_fr = decode_audio_request({"audio_b64": b64, "language": "fr-FR"})
        self.assertEqual(lang_fr, "fr")

    def test_status_and_offline_guard(self):
        with TemporaryDirectory() as temp:
            model_dir = Path(temp) / "models"
            engine = LocalWhisperEngine(model_dir=model_dir)
            st = engine.status("tiny")
            self.assertTrue(st["ok"])
            self.assertFalse(st["model_ready"])
            with patch.object(engine, "_backend_installed", return_value=True):
                # Transcribe refuses to download when missing
                res = engine.transcribe(_make_wav(), model="tiny")
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "model_not_downloaded")

                # Fake downloaded weight file
                fake_bin = model_dir / "tiny" / "model.bin"
                fake_bin.parent.mkdir(parents=True)
                fake_bin.write_bytes(b"0" * 1_100_000)
                self.assertTrue(engine.status("tiny")["model_ready"])

                mock_seg = MagicMock(text="打开记事本")
                mock_info = MagicMock(language="zh")
                mock_model = MagicMock()
                mock_model.transcribe.return_value = ([mock_seg], mock_info)
                ctor = MagicMock(return_value=mock_model)
                fake_fw = types.SimpleNamespace(WhisperModel=ctor)
                had_fw = "faster_whisper" in sys.modules
                prev_fw = sys.modules.get("faster_whisper")
                sys.modules["faster_whisper"] = fake_fw
                try:
                    out = engine.transcribe(_make_wav(), model="tiny", language="zh")
                    self.assertTrue(out["ok"])
                    self.assertEqual(out["text"], "打开记事本")
                    self.assertTrue(out["offline"])
                    self.assertTrue(ctor.call_args.kwargs.get("local_files_only"))
                finally:
                    if had_fw:
                        sys.modules["faster_whisper"] = prev_fw
                    else:
                        sys.modules.pop("faster_whisper", None)

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_voice_settings_and_wav_header(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as temp:
            harness = Path(temp) / "Harness.cs"
            exe = Path(temp) / "Harness.exe"
            harness.write_text(VOICE_CS_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Net.Http.dll'}",
                f"/reference:{framework / 'System.Security.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                str(REPO_ROOT / "desktop" / "VoiceInput.cs"),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("OK", run.stdout)
