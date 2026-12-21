"""Tests for local-only Sidekick task replay storage, redaction, privacy, and retention pruning."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest

from PIL import Image

from open_computeruse.sidekick_replay import TaskReplayStore, new_task_id

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

CS_HARNESS = r"""
using System;
using System.IO;
using System.Text;
using OpenComputerUseDesktop;

namespace ReplayTests
{
    internal static class Program
    {
        static int Main()
        {
            string tmp = Path.Combine(Path.GetTempPath(), "ocu-rp-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmp);
            Environment.SetEnvironmentVariable("GEMINI_MCP_STATE_DIR", tmp);
            try
            {
                if (SidekickReplayStore.IsValidTaskId("../evil")) throw new Exception("Traversal accepted!");
                string tid = SidekickReplayStore.NewTaskId();
                if (!SidekickReplayStore.IsValidTaskId(tid)) throw new Exception("Generated taskId invalid: " + tid);
                SidekickReplayStore.StartTask(tid, "整理桌面 sk-1234567890abcdef");
                SidekickReplayStore.AppendStep(tid, new ReplayStepEntry
                {
                    Step = 1,
                    Subtitle = "准备点击 C:\\Users\\Alice\\secret.txt token=abcd123456",
                    Action = "{\"element_ref\":\"e1\"}",
                    Status = "已完成",
                    Evidence = "画面已变化",
                    Rescued = true
                });
                SidekickReplayStore.FinishTask(tid, "done");

                var tasks = SidekickReplayStore.ListTasks(10);
                if (tasks.Count != 1) throw new Exception("Expected 1 task, got " + tasks.Count);
                if (tasks[0].Goal.Contains("sk-1234567890abcdef")) throw new Exception("Secret leaked into goal");
                var steps = SidekickReplayStore.LoadSteps(tid);
                if (steps.Count != 1 || !steps[0].Rescued) throw new Exception("Step missing or rescued flag lost");
                if (steps[0].Subtitle.Contains("Alice") || steps[0].Subtitle.Contains("abcd123456"))
                    throw new Exception("Secret/path leaked into replay subtitle: " + steps[0].Subtitle);

                // Create an old expired folder (40 days ago) and verify PruneExpired removes only it
                string oldId = "20200101_000000_deadbeef";
                string oldDir = SidekickReplayStore.TaskFolder(oldId);
                Directory.CreateDirectory(oldDir);
                File.WriteAllText(Path.Combine(oldDir, "meta.json"),
                    "{\"TaskId\":\"" + oldId + "\",\"Goal\":\"old\",\"StartedEpoch\":1000}",
                    new UTF8Encoding(false));
                int removed = SidekickReplayStore.PruneExpired(14);
                if (removed != 1) throw new Exception("Expected 1 pruned task, got " + removed);
                if (Directory.Exists(oldDir)) throw new Exception("Old dir should have been removed");
                if (SidekickReplayStore.ListTasks(10).Count != 1) throw new Exception("Fresh task should remain");

                Console.WriteLine("OK");
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                return 2;
            }
            finally
            {
                try { Directory.Delete(tmp, true); } catch { }
            }
        }
    }
}
"""


def _jpeg_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (320, 200), (24, 96, 68)).save(buf, format="JPEG")
    return buf.getvalue()


class SidekickReplayTests(unittest.TestCase):
    def test_python_store_lifecycle_redaction_and_traversal(self):
        with TemporaryDirectory() as tmp:
            store = TaskReplayStore(root_dir=Path(tmp))
            with self.assertRaises(ValueError):
                store.start_task("../escape", "bad")
            tid = new_task_id()
            store.start_task(tid, "测试任务 sk-secret123456789")
            shot = store.save_screenshot_file(tid, 1, _jpeg_bytes())
            self.assertEqual(shot, "step_001.jpg")
            self.assertTrue((Path(tmp) / tid / shot).is_file())
            store.record_step(
                tid,
                1,
                r"准备打开 C:\Users\Bob\notes.txt key=abc12345",
                '{"element_ref":"e1"}',
                "已完成",
                "画面已变化",
                screenshot=shot,
                rescued=True,
            )
            store.finish_task(tid, "done")
            data = store.get_task(tid)
            self.assertIsNotNone(data)
            self.assertNotIn("sk-secret123456789", data["meta"]["Goal"])
            self.assertNotIn("Bob", data["steps"][0]["Subtitle"])
            self.assertTrue(data["steps"][0]["Rescued"])

            # Retention prune removes only expired directories
            old_id = "20200101_000000_01234567"
            old_dir = Path(tmp) / old_id
            old_dir.mkdir()
            (old_dir / "meta.json").write_text(
                json.dumps({"TaskId": old_id, "Goal": "old", "StartedEpoch": time.time() - 30 * 86400}),
                encoding="utf-8",
            )
            removed = store.prune_expired(7)
            self.assertEqual(removed, 1)
            self.assertFalse(old_dir.exists())
            self.assertEqual(len(store.list_tasks()), 1)

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_replay_store_crud_and_prune(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as tmp:
            harness = Path(tmp) / "Harness.cs"
            exe = Path(tmp) / "Harness.exe"
            harness.write_text(CS_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                f"/reference:{framework / 'System.Windows.Forms.dll'}",
                f"/reference:{framework / 'System.Drawing.dll'}",
                str(harness),
                str(REPO_ROOT / "desktop" / "AppPaths.cs"),
                str(REPO_ROOT / "desktop" / "SidekickSettings.cs"),
                str(REPO_ROOT / "desktop" / "SubtitleOverlay.cs"),
                str(REPO_ROOT / "desktop" / "I18n.cs"),
                str(REPO_ROOT / "desktop" / "SidekickReplay.cs"),
            ]
            comp = subprocess.run(cmd, text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(comp.returncode, 0, msg=f"csc failed: {comp.stdout}\n{comp.stderr}")
            run = subprocess.run([str(exe)], text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, msg=f"stdout={run.stdout}\nstderr={run.stderr}")
            self.assertIn("OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
