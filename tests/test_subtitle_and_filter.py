"""Tests for subtitle filtering, redaction, stop phrases, and mixed-DPI placement."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from open_computeruse.subtitle_filter import (
    format_high_risk_subtitle,
    is_stop_phrase,
    sanitize_subtitle,
    split_conclusion_and_detail,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

SUBTITLE_GEOM_HARNESS = r"""
using System;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        public static string GetUserDataDir() { return Environment.CurrentDirectory; }
    }
}

class Harness {
    static void Check(bool cond, string msg) {
        if (!cond) throw new Exception("FAIL: " + msg);
    }

    static int Main() {
        // 100% DPI primary monitor 1920x1080
        var r100 = MonitorPlacement.ComputeSubtitleRect(0, 0, 1920, 1080, 96, 400, 64);
        Check(r100.X == 760, "100% X expected 760 got " + r100.X);
        Check(r100.Y == 18, "100% Y expected 18 got " + r100.Y);
        Check(r100.Width == 400 && r100.Height == 64, "100% size");

        // 125% DPI primary monitor 1920x1080
        var r125 = MonitorPlacement.ComputeSubtitleRect(0, 0, 1920, 1080, 120, 400, 64);
        Check(r125.Width == 500 && r125.Height == 80, "125% size got " + r125.Width + "x" + r125.Height);
        Check(r125.X == 710, "125% X expected 710 got " + r125.X);
        Check(r125.Y == 22 || r125.Y == 23, "125% Y got " + r125.Y);

        // 150% DPI negative-coordinate secondary monitor (-1920, -340, 0, 740)
        var rNeg = MonitorPlacement.ComputeSubtitleRect(-1920, -340, 0, 740, 144, 400, 64);
        Check(rNeg.Width == 600 && rNeg.Height == 96, "150% neg size got " + rNeg.Width + "x" + rNeg.Height);
        Check(rNeg.X == -1260, "150% neg X expected -1260 got " + rNeg.X);
        Check(rNeg.Y == -313, "150% neg Y expected -313 got " + rNeg.Y);
        Check(rNeg.Right <= 0 && rNeg.Left >= -1920, "150% neg bounds stay inside secondary screen");

        // Sanitizer parity
        string clean = SubtitleSanitizer.Sanitize("key=sk-1234567890abcdef path=C:\\Users\\alice\\secret.txt", 120);
        Check(!clean.Contains("sk-1234567890abcdef"), "C# must redact sk- token: " + clean);
        Check(!clean.Contains("alice"), "C# must redact Windows path: " + clean);

        string detail;
        string shortLine = SubtitleSanitizer.SplitConclusionAndDetail(
            "第一句结论已经完成。第二句说明了关键原因。第三句补充了更多细节和背景信息，用来验证长回答会自动拆分到悬浮栏详情区域。", out detail, 60);
        Check(shortLine.EndsWith(SubtitleSanitizer.DetailHint), "C# long answer must hint detail pane: " + shortLine);
        Check(detail != null && detail.Contains("第三句"), "C# detail must preserve full text");

        Check(SubtitleSanitizer.IsStopPhrase("停！"), "C# stop phrase zh");
        Check(SubtitleSanitizer.IsStopPhrase("停止操作"), "C# stop phrase zh variant");
        Check(SubtitleSanitizer.IsStopPhrase("停止任务"), "C# stop phrase zh task");
        Check(SubtitleSanitizer.IsStopPhrase("STOP"), "C# stop phrase en");
        Check(!SubtitleSanitizer.IsStopPhrase("帮我停在首页看看"), "C# non-stop phrase");

        Console.WriteLine("OK");
        return 0;
    }
}
"""


class SubtitleFilterTests(unittest.TestCase):
    def test_redacts_secrets_tokens_and_full_paths(self):
        cases = [
            ("调用 sk-1234567890abcdef 失败", "sk-1234567890abcdef"),
            ("令牌 gcu-fal.SECRET_TOKEN_XYZ 失效", "SECRET_TOKEN_XYZ"),
            ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.aaa.bbb", "eyJhbGciOiJIUzI1NiJ9"),
            ("密码：mySuperSecret99", "mySuperSecret99"),
            ("token=abcdef0123456789abcdef01234567", "abcdef0123456789abcdef01234567"),
            (r"读取 C:\Users\alice\Documents\private.docx", r"C:\Users\alice"),
            ("打开 /Users/alice/secrets/key.pem", "/Users/alice"),
        ]
        for raw, secret in cases:
            with self.subTest(raw=raw):
                cleaned = sanitize_subtitle(raw)
                self.assertNotIn(secret, cleaned)
                self.assertIn("[已隐藏", cleaned)

    def test_strips_control_chars_and_truncates(self):
        raw = "你好\u202e世界\n\t" + "测" * 200
        cleaned = sanitize_subtitle(raw, max_chars=40)
        self.assertLessEqual(len(cleaned), 40)
        self.assertTrue(cleaned.endswith("…"))
        self.assertNotIn("\u202e", cleaned)
        self.assertNotIn("\n", cleaned)

    def test_split_conclusion_and_detail(self):
        short_text, detail = split_conclusion_and_detail("已经保存好了。")
        self.assertEqual(short_text, "已经保存好了。")
        self.assertIsNone(detail)

        long_text = "第一步已经完成，结果符合预期。第二步发现一个警告但没有影响保存。第三步补充完整的字段变化和检查依据，方便你在悬浮栏里核对所有细节。"
        conclusion, full = split_conclusion_and_detail(long_text, max_subtitle_chars=52)
        self.assertTrue(conclusion.endswith("（详情在悬浮栏）"))
        self.assertLessEqual(len(conclusion), 52)
        self.assertEqual(full, long_text)

    def test_high_risk_subtitle_is_factual_and_non_inducing(self):
        text = format_high_risk_subtitle("删除文件", r"C:\Users\alice\notes.txt", 2, 5)
        self.assertIn("第 2/5 步", text)
        self.assertIn("删除文件", text)
        self.assertIn("等你确认", text)
        self.assertNotIn("alice", text)
        for bad in ("请批准", "放心", "建议同意", "直接点击同意"):
            self.assertNotIn(bad, text)

    def test_stop_phrases(self):
        for phrase in ("停", "停下！", "停止", "停止操作", "停止任务", "停止执行", "别动。", "stop", "Cancel!", "  ABORT "):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_stop_phrase(phrase))
        for phrase in ("帮我点击保存", "不要停在登录页", "Stop recording and save file"):
            with self.subTest(phrase=phrase):
                self.assertFalse(is_stop_phrase(phrase))

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_monitor_placement_and_sanitizer(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as temp:
            harness = Path(temp) / "Harness.cs"
            exe = Path(temp) / "Harness.exe"
            harness.write_text(SUBTITLE_GEOM_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Drawing.dll'}",
                f"/reference:{framework / 'System.Windows.Forms.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                str(REPO_ROOT / "desktop" / "SubtitleOverlay.cs"),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("OK", run.stdout)
