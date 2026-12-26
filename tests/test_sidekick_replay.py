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
from unittest.mock import patch

from PIL import Image

from open_computeruse.sidekick_replay import TaskReplayStore, new_task_id, sanitize_replay_action

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"

CS_HARNESS = r"""
using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using OpenComputerUseDesktop;

namespace ReplayTests
{
    internal static class Program
    {
        static int Main(string[] args)
        {
            if (args.Length != 1) return 3;
            string tmp = Path.GetFullPath(args[0]);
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
                var backend = new Dictionary<string,object>{{"observe",100},{"observe_uia_ms",42.5},{"guide_wait_ms",250},{"approval_wait_ms",300},
                    {"unknown-secret-label",1},{"feedback", "bad string"},{"execute", -1},{"zoom_observe", Double.NaN}};
                var timing=SidekickReplayStore.StepTiming(backend,false,2632,120,11);
                if(timing.Count!=7||timing["planner_request_ms"]!=2632||timing["observe_wall_ms"]!=100||timing["observe_uia_ms"]!=42.5||
                   timing.ContainsKey("paired_planner_wait_ms")||timing.ContainsKey("unknown-secret-label"))throw new Exception("Invalid timing allowlist");
                var paired=SidekickReplayStore.StepTiming(null,true,7,-1,9);
                if(paired.Count!=2||paired["paired_planner_wait_ms"]!=7||paired.ContainsKey("planner_request_ms"))throw new Exception("Paired agent wait mislabeled");
                timing["another-user-content"]=1;timing["feedback"]=Double.PositiveInfinity;
                var attempt=new SidekickAttemptTiming();
                attempt.Backend(new Dictionary<string,object>{{"plan",900},{"execute",700},{"approval_wait_ms",600},{"execute_approval_wait_ms",600},{"execute_without_approval_ms",100},{"planner_request_ms",666},{"feedback",6}});
                attempt.Add("planner_request_ms",300);attempt.Add("relocation_planner_request_ms",42);
                attempt.Add("relocation_planner_request_ms",28);attempt.Add("retirement_attempt_wall_ms",8);
                var measured=attempt.Snapshot();
                if(measured["planning_gap_wall_ms"]!=900||measured["execute_wall_ms"]!=700||measured["execute_without_approval_ms"]!=100||
                   measured["planner_request_ms"]!=300||measured["relocation_planner_request_ms"]!=70||measured.ContainsKey("retirement_ack_wall_ms"))
                    throw new Exception("Wall/approval/relocation timing mislabeled or unknown retirement fabricated");
                // A later backend response is a complete snapshot, not a delta. It may omit
                // stage net/wait keys because a second approval was still open when stopped.
                attempt.Backend(new Dictionary<string,object>{{"execute",1200},{"approval_wait_ms",600},{"planner_request_ms",999}});
                var incomplete = attempt.Snapshot();
                if(incomplete["execute_wall_ms"]!=1200 || incomplete.ContainsKey("execute_without_approval_ms") ||
                   incomplete.ContainsKey("execute_approval_wait_ms") || incomplete.ContainsKey("planning_gap_wall_ms") ||
                   incomplete["planner_request_ms"]!=300 || incomplete["relocation_planner_request_ms"]!=70)
                    throw new Exception("Missing backend timing keys left stale or replaced local measurements");
                attempt.Add("execute_without_approval_ms",5); // not a client-owned timing
                attempt.Add("retirement_attempt_wall_ms",12);
                attempt.Backend(null);
                var absent = attempt.Snapshot();
                if(absent.ContainsKey("execute_wall_ms")||absent.ContainsKey("execute_without_approval_ms")||
                   absent["planner_request_ms"]!=300||absent["retirement_attempt_wall_ms"]!=20)
                    throw new Exception("Unknown snapshot retained old fields or lost local timings");
                if(measured["execute_wall_ms"]!=700||measured["execute_without_approval_ms"]!=100)
                    throw new Exception("Previously returned snapshot mutated");
                SidekickReplayStore.AppendAttemptTiming(tid,"stale",incomplete);
                SidekickReplayStore.AppendAttemptTiming(tid," private text ",new Dictionary<string,double>{{"another-user-content",1},{"retirement_attempt_wall_ms",8}});
                if(!SidekickReplayStore.Flush()) throw new Exception("Replay flush timeout");
                string attemptLog=File.ReadAllText(Path.Combine(SidekickReplayStore.TaskFolder(tid),"timings.jsonl"));
                if(!attemptLog.Contains("stale")||!attemptLog.Contains("unknown")||!attemptLog.Contains("relocation_planner_request_ms")||
                   attemptLog.Contains("private text")||attemptLog.Contains("another-user-content"))throw new Exception("Attempt telemetry invalid");

                // When the last action frame was already flushed, a real late
                // retirement is separate telemetry, not another executed step.
                SidekickReplayStore.AppendDetachedRetirement(tid,1,25,20,false);
                SidekickReplayStore.AppendDetachedRetirement(tid,1,40,-1,true);
                if(!SidekickReplayStore.Flush()) throw new Exception("Replay flush timeout");
                var retiredLines=File.ReadAllLines(Path.Combine(SidekickReplayStore.TaskFolder(tid),"timings.jsonl"));
                var knownLine=retiredLines[retiredLines.Length-2];
                var unknownLine=retiredLines[retiredLines.Length-1];
                if(!knownLine.Contains("retired")||!knownLine.Contains("retirement_ack_wall_ms")||!knownLine.Contains("AfterRecordedSteps")||
                   !unknownLine.Contains("unknown")||unknownLine.Contains("retirement_ack_wall_ms")||!unknownLine.Contains("retirement_attempt_wall_ms"))
                    throw new Exception("Detached retirement telemetry not honest or not associated");
                if(SidekickReplayStore.ListTasks(10)[0].StepCount!=1)throw new Exception("Detached retirement counted as executed step");

                var rawEntry=new ReplayStepEntry{Step=2,Subtitle="Click Allow to grant permission",Evidence="alice@example.invalid",Action="sk-short",TimingMs=timing};
                SidekickReplayStore.AppendStep(tid,rawEntry);
                if(rawEntry.Subtitle!="Click Allow to grant permission"||rawEntry.Action!="sk-short")throw new Exception("Replay mutated original values");
                if(!SidekickReplayStore.Flush()) throw new Exception("Replay flush timeout");
                string persisted=File.ReadAllText(Path.Combine(SidekickReplayStore.TaskFolder(tid),"steps.jsonl"));
                if(persisted.Contains("Click Allow")||persisted.Contains("alice@example.invalid")||persisted.Contains("sk-short")||persisted.Contains("another-user-content")||persisted.Contains("Infinity"))throw new Exception("New sensitive replay value escaped");
                SidekickReplayStore.FinishTask(tid, "done");

                var tasks = SidekickReplayStore.ListTasks(10);
                if (tasks.Count != 1) throw new Exception("Expected 1 task, got " + tasks.Count);
                if (tasks[0].StepCount != 2) throw new Exception("Attempt timing inflated action step count");
                if (tasks[0].Goal.Contains("sk-1234567890abcdef")) throw new Exception("Secret leaked into goal");
                var steps = SidekickReplayStore.LoadSteps(tid);
                if (steps.Count != 2 || !steps[0].Rescued) throw new Exception("Step missing or rescued flag lost");
                if(steps[1].TimingMs.Count!=7||steps[1].TimingMs["guide_wait_ms"]!=250||steps[1].TimingMs["approval_wait_ms"]!=300||steps[1].TimingMs["planner_request_ms"]!=2632)throw new Exception("Timing persistence mismatch");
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

                string actionTid = SidekickReplayStore.NewTaskId();
                SidekickReplayStore.StartTask(actionTid, "Action privacy fixture");
                string[] unsafeActions = new[] {
                    @"{""\u0074ype"":""opaque fixture value one""}",
                    @"{""k\u0065y"":""opaque fixture value two""}",
                    @"{""type"":""opaque fixture value three"",""\u0074ype"":""duplicate""}",
                    @"{""other"":""opaque fixture value four""}",
                    @"{""element_ref"":""opaque fixture value five""}",
                    @"{""click"":[1,2],""unknown"":""opaque fixture value six""}",
                    @"{""click"":[""opaque fixture value seven"",2]}",
                    "{\"type\":\"opaque fixture value eight\"",
                    @"{'type':'opaque fixture value nine'}",
                    new string('x', 1025)+"opaque fixture value ten"
                };
                for (int i=0; i<unsafeActions.Length; i++)
                    SidekickReplayStore.AppendStep(actionTid,new ReplayStepEntry{Step=i+1,Action=unsafeActions[i]});
                SidekickReplayStore.AppendStep(actionTid,new ReplayStepEntry{Step=11,Action=@"{""click"":[1,2]}"});
                SidekickReplayStore.AppendStep(actionTid,new ReplayStepEntry{Step=12,Action=@"{""drag"":[0,1,1000,999]}"});
                SidekickReplayStore.AppendStep(actionTid,new ReplayStepEntry{Step=13,Action=@"{""scroll"":-3}"});
                SidekickReplayStore.AppendStep(actionTid,new ReplayStepEntry{Step=14,Action=@"{""element_ref"":""e1""}"});
                string actionPath = Path.Combine(SidekickReplayStore.TaskFolder(actionTid),"steps.jsonl");
                if(!SidekickReplayStore.Flush()) throw new Exception("Replay flush timeout");
                if(File.ReadAllText(actionPath).Contains("opaque fixture value"))throw new Exception("Unsafe decoded candidate reached replay on write");
                // Legacy raw rows are sanitized at read time as well.
                var legacySerializer=new System.Web.Script.Serialization.JavaScriptSerializer();
                for(int i=0;i<unsafeActions.Length;i++) File.AppendAllText(actionPath,legacySerializer.Serialize(new ReplayStepEntry{Step=15+i,Action=unsafeActions[i]})+"\n");
                var privacySteps=SidekickReplayStore.LoadSteps(actionTid);
                if(privacySteps.Count!=24)throw new Exception("Replay legacy fixture rows missing");
                foreach(var row in privacySteps)
                    if(row.Action.Contains("opaque fixture value")||row.Action.Contains("duplicate")||row.Action.Contains("unknown"))throw new Exception("Unsafe decoded candidate survived replay read");
                if(privacySteps[0].Action!="[keyboard input hidden]"||privacySteps[1].Action!="[keyboard input hidden]"||
                   privacySteps[2].Action!="[action hidden]"||privacySteps[3].Action!="[action hidden]"||
                   privacySteps[10].Action!=@"{""click"":[1,2]}"||privacySteps[11].Action!=@"{""drag"":[0,1,1000,999]}"||
                   privacySteps[12].Action!=@"{""scroll"":-3}"||privacySteps[13].Action!="[element selected]")
                    throw new Exception("Replay action structures were not reduced to safe canonical representations");
                SidekickReplayStore.DeleteTask(actionTid);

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
    def test_finish_uses_detached_retirement_only_when_action_frame_is_missing(self):
        source = (REPO_ROOT / "desktop" / "TextBar.cs").read_text(encoding="utf-8")
        finish = source.split("private async Task Finish(SidekickIncomingSubmission", 1)[1]
        block = finish.split("cancel.Dispose();", 1)[0]
        self.assertIn("bool detachedRetirement = attemptTiming == null;", block)
        self.assertIn("if (!detachedRetirement) CaptureAttemptTiming(ack);", block)
        self.assertLess(block.index("SidekickStopReceipt.Valid(ack,"), block.index("acknowledgedMs = retirementClock.Elapsed.TotalMilliseconds;"))
        self.assertIn("if (detachedRetirement)", block)
        self.assertIn("AppendDetachedRetirement(activeReplayTaskId, replayStepSeq,", block)

    def test_python_store_lifecycle_redaction_and_traversal(self):
        with TemporaryDirectory() as tmp:
            store = TaskReplayStore(root_dir=Path(tmp))
            with self.assertRaises(ValueError):
                store.start_task("../escape", "bad")
            tid = new_task_id()
            store.start_task(tid, "测试任务 sk-secret123456789")
            shot = store.save_screenshot_file(tid, 1, _jpeg_bytes())
            self.assertRegex(shot, r"^step_001_[a-f0-9]{12}\.jpg$")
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

    def test_screenshot_attempt_files_are_immutable_and_indexed_even_without_step_receipt(self):
        with TemporaryDirectory() as tmp:
            store = TaskReplayStore(Path(tmp))
            tid = new_task_id()
            folder = Path(tmp) / tid
            store.start_task(tid, "Synthetic retry")
            old = folder / "step_001_zoom.jpg"
            old.write_bytes(b"legacy untouched")
            first = store.save_screenshot_file(tid, 1, _jpeg_bytes(), "zoom", attempt_id="a" * 16)
            first_bytes = (folder / first).read_bytes()
            other = BytesIO()
            Image.new("RGB", (10, 10), (255, 0, 0)).save(other, format="JPEG")
            second = store.save_screenshot_file(tid, 1, other.getvalue(), "zoom", attempt_id="b" * 16)
            after = store.save_screenshot_file(tid, 1, other.getvalue(), attempt_id="b" * 16)
            third = store.save_screenshot_file(tid, 1, _jpeg_bytes(), "zoom", attempt_id="b" * 16)
            self.assertEqual(len({first, second, after, third}), 4)
            self.assertEqual((folder / first).read_bytes(), first_bytes)
            self.assertEqual(old.read_bytes(), b"legacy untouched")
            expected = {first: ("a" * 16, "zoom"), second: ("b" * 16, "zoom"),
                        after: ("b" * 16, "feedback"), third: ("b" * 16, "zoom")}
            for name, (attempt, role) in expected.items():
                index = json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(index, {"Attempt": attempt, "Step": 1, "Role": role, "Screenshot": name})
            self.assertEqual(store.get_task(tid)["meta"]["StepCount"], 0)
            self.assertEqual(store.get_task(tid)["steps"], [])
            self.assertFalse(list(folder.glob("*.tmp")))

    def test_failed_screenshot_publication_removes_only_its_own_new_outputs(self):
        with TemporaryDirectory() as tmp:
            store = TaskReplayStore(Path(tmp))
            tid = new_task_id()
            folder = Path(tmp) / tid
            store.start_task(tid, "Synthetic collision")
            old = folder / "step_001_zoom.jpg"
            old.write_bytes(b"legacy untouched")
            published = store.save_screenshot_file(tid, 1, _jpeg_bytes(), "zoom", attempt_id="a" * 16)
            original = {p.name: p.read_bytes() for p in folder.iterdir()}
            method = "rename" if os.name == "nt" else "link"
            with patch("open_computeruse.sidekick_replay.os." + method, side_effect=OSError("publish failed")):
                with self.assertRaises(OSError):
                    store.save_screenshot_file(tid, 1, _jpeg_bytes(), "zoom", attempt_id="b" * 16)
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, original)
            with patch("open_computeruse.sidekick_replay.secrets.token_hex", side_effect=[published.split("_")[2], "c" * 12]):
                retry = store.save_screenshot_file(tid, 1, _jpeg_bytes(), "zoom", attempt_id="b" * 16)
            self.assertNotEqual(retry, published)
            self.assertEqual((folder / published).read_bytes(), original[published])
            self.assertEqual(old.read_bytes(), b"legacy untouched")


    def test_replay_filters_new_and_legacy_text_without_mutating_input(self):
        with TemporaryDirectory() as tmp:
            store=TaskReplayStore(Path(tmp))
            tid=new_task_id()
            raw="Click Allow to grant permission"
            store.start_task(tid,"alice@example.invalid")
            store.record_step(tid,1,raw,"sk-short","done","alice@example.invalid")
            path=Path(tmp)/tid/"steps.jsonl"
            for item in (raw,"alice@example.invalid","sk-short"):
                self.assertNotIn(item,path.read_text(encoding="utf-8"))
            with path.open("a",encoding="utf-8") as stream:
                stream.write(json.dumps({"Step":2,"Subtitle":raw,"Action":"sk-short","Evidence":"alice@example.invalid"})+"\n")
            result=store.get_task(tid)
            self.assertEqual(len(result["steps"]),2)
            for item in (raw,"alice@example.invalid","sk-short"):
                self.assertNotIn(item,json.dumps(result,ensure_ascii=False))
            self.assertEqual(raw,"Click Allow to grant permission")

    def test_replay_action_decodes_singleton_and_never_copies_arbitrary_strings(self):
        cases = [
            (r'{"\u0074ype":"opaque fixture value one"}', "[keyboard input hidden]"),
            (r'{"k\u0065y":"opaque fixture value two"}', "[keyboard input hidden]"),
            (r'{"type":"opaque fixture value three","\u0074ype":"duplicate"}', "[action hidden]"),
            (r'{"other":"opaque fixture value four"}', "[action hidden]"),
            (r'{"element_ref":"opaque fixture value five"}', "[element selected]"),
            (r'{"click":[1,2],"unknown":"opaque fixture value six"}', "[action hidden]"),
            (r'{"click":["opaque fixture value seven",2]}', "[action hidden]"),
            (r'{"type":"opaque fixture value eight"', "[action hidden]"),
            ("{'type':'opaque fixture value nine'}", "[action hidden]"),
            ("x" * 1025 + "opaque fixture value ten", "[action hidden]"),
            (r'{"click":[true,2]}', "[action hidden]"),
            (r'{"scroll":-21}', "[action hidden]"),
            (r'{"scroll":-0}', "[action hidden]"),
            (r'{"scroll":1.0}', "[action hidden]"),
            (r'{"drag":[0,1,1000,999]}', '{"drag":[0,1,1000,999]}'),
            (r'{"click":[1,2]}', '{"click":[1,2]}'),
            (r'{"scroll":-3}', '{"scroll":-3}'),
            (r'{"element_ref":"e1"}', "[element selected]"),
            ("[keyboard input hidden]", "[keyboard input hidden]"),
            ("[action hidden]", "[action hidden]"),
            ("", ""),
        ]
        with TemporaryDirectory() as tmp:
            store=TaskReplayStore(Path(tmp))
            tid=new_task_id()
            store.start_task(tid,"Action privacy fixture")
            path=Path(tmp)/tid/"steps.jsonl"
            for index,(raw,expected) in enumerate(cases,1):
                with self.subTest(raw=raw):
                    entry=store.record_step(tid,index,"",raw,"done","")
                    self.assertEqual(entry["Action"],expected)
                    self.assertEqual(sanitize_replay_action(expected),expected)
            self.assertNotIn("opaque fixture value",path.read_text(encoding="utf-8"))
            with path.open("a",encoding="utf-8") as stream:
                for index,(raw,expected) in enumerate(cases,1):
                    stream.write(json.dumps({"Action":raw,"Step":len(cases)+index})+"\n")
            rows=store.get_task(tid)["steps"]
            self.assertEqual([row["Action"] for row in rows],[expected for _,expected in cases]*2)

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
                str(REPO_ROOT / "desktop" / "UiTokens.cs"),
                str(REPO_ROOT / "desktop" / "SidekickSettings.cs"),
                str(REPO_ROOT / "desktop" / "SubtitleOverlay.cs"),
                str(REPO_ROOT / "desktop" / "CapsuleText.cs"),
                str(REPO_ROOT / "desktop" / "I18n.cs"),
                str(REPO_ROOT / "desktop" / "SidekickReplay.cs"),
            ]
            comp = subprocess.run(cmd, text=True, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(comp.returncode, 0, msg=f"csc failed: {comp.stdout}\n{comp.stderr}")
            # The Python-owned temporary directory is already unique. Do not nest a second GUID
            # directory inside it: on Windows .NET Framework, the atomic meta temp filename plus
            # a long isolated TEMP base can exceed MAX_PATH before any replay assertion can run.
            run = subprocess.run([str(exe), str(Path(tmp) / "r")], text=True, capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(run.returncode, 0, msg=f"stdout={run.stdout}\nstderr={run.stderr}")
            self.assertIn("OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
