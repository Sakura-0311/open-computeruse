using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

using System.Threading;
namespace OpenComputerUseDesktop
{
    internal sealed class ReplayTaskMeta
    {
        public string TaskId { get; set; }
        public string Goal { get; set; }
        public string StartedAt { get; set; }
        public string FinishedAt { get; set; }
        public string Status { get; set; }
        public int StepCount { get; set; }
        public double StartedEpoch { get; set; }

        public ReplayTaskMeta()
        {
            TaskId = "";
            Goal = "";
            StartedAt = "";
            FinishedAt = "";
            Status = "running";
            StepCount = 0;
            StartedEpoch = 0;
        }
    }

    internal sealed class ReplayStepEntry
    {
        public int Step { get; set; }
        public string Time { get; set; }
        public string Subtitle { get; set; }
        public string Action { get; set; }
        public string Status { get; set; }
        public string Evidence { get; set; }
        public string Screenshot { get; set; }
        public bool Rescued { get; set; }
        public Dictionary<string, double> TimingMs { get; set; }

        public ReplayStepEntry()
        {
            Step = 0;
            Time = "";
            Subtitle = "";
            Action = "";
            Status = "";
            Evidence = "";
            Screenshot = "";
            Rescued = false;
            TimingMs = new Dictionary<string, double>();
        }
        internal ReplayStepEntry Snapshot()
        {
            var copy = (ReplayStepEntry)MemberwiseClone();
            copy.TimingMs = TimingMs == null ? null : new Dictionary<string, double>(TimingMs);
            if (String.IsNullOrEmpty(copy.Time)) copy.Time = DateTime.Now.ToString("HH:mm:ss");
            return copy;
        }
    }

    // A detached numeric timing frame, never included in the model's prompt history.
    internal sealed class SidekickAttemptTiming
    {
        private Dictionary<string, double> backend = new Dictionary<string, double>();
        private readonly Dictionary<string, double> client = new Dictionary<string, double>();

        internal void Backend(Dictionary<string, object> data)
        {
            // A backend reply contains the complete numeric snapshot. Omission is meaningful:
            // if an approval remains open on a later retry, its cumulative net/wait metrics
            // are unknown. Never keep the earlier partial number or accept client-only keys.
            backend = SidekickReplayStore.StepTiming(data, false, -1, -1, -1);
        }

        internal void Add(string key, double elapsed)
        {
            if (!SidekickReplayStore.IsClientTimingKey(key) || !SidekickReplayStore.ValidTiming(elapsed)) return;
            double previous;
            double total = (client.TryGetValue(key, out previous) ? previous : 0) + elapsed;
            if (SidekickReplayStore.ValidTiming(total)) client[key] = total;
        }

        internal Dictionary<string, double> Snapshot()
        {
            var result = new Dictionary<string, double>(backend);
            foreach (var item in client) result[item.Key] = item.Value;
            return result;
        }
    }

    internal static class SidekickReplayStore
    {
        private static readonly Queue<Action> writes = new Queue<Action>();
        private static bool draining, pruning;
        private static DateTime nextPrune;
        internal static int DroppedWrites;

        // One FIFO also serializes a task's finish before the next task's start.
        // Keep slots available for lifecycle events when optional steps back up.
        private static void Enqueue(Action write, bool lifecycle)
        {
            lock (writes)
            {
                // Reserve capacity for Start/Finish. Apply backpressure only if
                // even the reserved slots fill, never discard a terminal write.
                while (lifecycle && writes.Count >= 128) Monitor.Wait(writes);
                if (!lifecycle && writes.Count >= 120)
                {
                    Interlocked.Increment(ref DroppedWrites);
                    return;
                }
                writes.Enqueue(write);
                if (draining) return;
                draining = true;
                ThreadPool.QueueUserWorkItem(Drain);
            }
        }

        private static void Drain(object unused)
        {
            while (true)
            {
                Action write;
                lock (writes)
                {
                    if (writes.Count == 0) { draining = false; Monitor.PulseAll(writes); return; }
                    write = writes.Dequeue();
                    Monitor.PulseAll(writes);
                }
                try { write(); }
                catch (Exception) { Interlocked.Increment(ref DroppedWrites); }
            }
        }

        internal static bool Flush(int timeoutMs = 2000)
        {
            var elapsed = System.Diagnostics.Stopwatch.StartNew();
            lock (writes)
            {
                while (draining)
                {
                    int remaining = timeoutMs - (int)elapsed.ElapsedMilliseconds;
                    if (remaining <= 0) return false;
                    Monitor.Wait(writes, remaining);
                }
                return true;
            }
        }

        internal static void SchedulePrune(int days)
        {
            lock (writes)
            {
                if (pruning || DateTime.UtcNow < nextPrune) return;
                pruning = true;
                nextPrune = DateTime.UtcNow.AddMinutes(10);
            }
            var thread = new Thread(new ThreadStart(delegate {
                try { PruneExpired(days); }
                catch (Exception) { Interlocked.Increment(ref DroppedWrites); }
                finally { lock (writes) pruning = false; }
            }));
            thread.IsBackground = true;
            thread.Priority = ThreadPriority.BelowNormal;
            thread.Start();
        }

        private static readonly Regex TaskIdPattern = new Regex(@"^[0-9]{8}_[0-9]{6}_[a-f0-9]{8}$", RegexOptions.Compiled);
        private static readonly Regex ShotNamePattern = new Regex(@"^[A-Za-z0-9_.-]+\.jpg$", RegexOptions.Compiled);

        internal static string ReplayDir()
        {
            return SidekickSettings.GetReplayDir();
        }

        internal static bool IsValidTaskId(string taskId)
        {
            return !string.IsNullOrEmpty(taskId) && TaskIdPattern.IsMatch(taskId);
        }

        internal static string NewTaskId()
        {
            string stamp = DateTime.UtcNow.ToString("yyyyMMdd_HHmmss");
            string tail = Guid.NewGuid().ToString("N").Substring(0, 8);
            return stamp + "_" + tail;
        }

        internal static string TaskFolder(string taskId)
        {
            if (!IsValidTaskId(taskId)) return null;
            return Path.Combine(ReplayDir(), taskId);
        }

        internal static string ScreenshotPath(string taskId, string fileName)
        {
            if (!IsValidTaskId(taskId) || string.IsNullOrEmpty(fileName) || !ShotNamePattern.IsMatch(fileName))
                return null;
            if (fileName.Contains("..") || fileName.Contains("/") || fileName.Contains("\\"))
                return null;
            string folder = TaskFolder(taskId);
            return folder == null ? null : Path.Combine(folder, fileName);
        }

        private static double EpochNow()
        {
            return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        }

        internal static void StartTask(string taskId, string goal)
        {
            var started = DateTime.Now;
            Enqueue(delegate { StartTaskCore(taskId, goal, started); }, true);
        }

        private static void StartTaskCore(string taskId, string goal, DateTime started)
        {
            string folder = TaskFolder(taskId);
            if (folder == null) return;
            try
            {
                Directory.CreateDirectory(folder);
                var meta = new ReplayTaskMeta
                {
                    TaskId = taskId,
                    Goal = CapsuleText.Safe(goal ?? "", 200),
                    StartedAt = started.ToString("yyyy-MM-dd HH:mm:ss"),
                    Status = "running",
                    StepCount = 0,
                    StartedEpoch = (started.ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds
                };
                WriteMeta(folder, meta);
            }
            catch { }
        }

        internal static void AppendStep(string taskId, ReplayStepEntry entry)
        {
            if (entry == null) return;
            var snapshot = entry.Snapshot();
            Enqueue(delegate { AppendStepCore(taskId, snapshot); }, false);
        }

        private static void AppendStepCore(string taskId, ReplayStepEntry entry)
        {
            string folder = TaskFolder(taskId);
            if (folder == null || entry == null) return;
            try
            {
                Directory.CreateDirectory(folder);
                // Store a sanitized copy; execution state and original model
                // parameters are never replaced with a redacted display value.
                var clean=SanitizeEntry(entry);
                string line = new JavaScriptSerializer().Serialize(clean) + "\n";
                File.AppendAllText(Path.Combine(folder, "steps.jsonl"), line, new UTF8Encoding(false));
                var meta = ReadMeta(folder);
                if (meta != null)
                {
                    meta.StepCount = Math.Max(meta.StepCount + 1, entry.Step);
                    WriteMeta(folder, meta);
                }
            }
            catch { }
        }

        internal static void FinishTask(string taskId, string status)
        {
            var finished = DateTime.Now;
            Enqueue(delegate { FinishTaskCore(taskId, status, finished); }, true);
        }

        private static void FinishTaskCore(string taskId, string status, DateTime finished)
        {
            string folder = TaskFolder(taskId);
            if (folder == null || !Directory.Exists(folder)) return;
            try
            {
                var meta = ReadMeta(folder);
                if (meta == null) return;
                meta.Status = CapsuleText.Safe(status ?? "finished", 40);
                meta.FinishedAt = finished.ToString("yyyy-MM-dd HH:mm:ss");
                WriteMeta(folder, meta);
            }
            catch { }
        }

        internal static string DisplayStepStatus(string code)
        {
            // Preserve old recordings containing the former literal statuses.
            switch(code)
            {
                case "定位失败": case "locate_failed": return I18n.T("bar.locate_failed");
                case "待确认": case "uncertain": return I18n.T("bar.step_needs_review");
                case "已完成": case "completed": return I18n.T("bar.step_completed");
                default: return code ?? "";
            }
        }

        private const string KeyboardHidden = "[keyboard input hidden]";
        private const string ActionHidden = "[action hidden]";
        private const string ElementSelected = "[element selected]";
        private const string SemanticInvoked = "[semantic button requested]";

        // JavaScriptSerializer is deliberately paired with an anchored, strict
        // singleton JSON grammar. It may otherwise accept duplicate keys or
        // loose syntax. This grammar permits only one quoted key and a string,
        // integer, or integer array; decoding then checks the action schema.
        private const string ReplayJsonString = @"""(?:[^""\\\x00-\x1f]|\\(?:[""\\/bfnrt]|u[0-9a-fA-F]{4}))*""";
        private const string ReplayJsonInt = @"-?(?:0|[1-9][0-9]*)";
        private static readonly Regex ReplayActionSyntax = new Regex(
            @"\A[ \t\r\n]*\{[ \t\r\n]*" + ReplayJsonString + @"[ \t\r\n]*:[ \t\r\n]*(?:" +
            ReplayJsonString + "|" + ReplayJsonInt + @"|\[[ \t\r\n]*" + ReplayJsonInt +
            @"(?:[ \t\r\n]*,[ \t\r\n]*" + ReplayJsonInt + @")*[ \t\r\n]*\])[ \t\r\n]*\}[ \t\r\n]*\z",
            RegexOptions.CultureInvariant, TimeSpan.FromMilliseconds(100));

        private static string SafeAction(string action)
        {
            if (String.IsNullOrEmpty(action)) return "";
            if (action == KeyboardHidden || action == ActionHidden || action == ElementSelected || action == SemanticInvoked) return action;
            if (action.Length > 1024) return ActionHidden;
            try
            {
                if (!ReplayActionSyntax.IsMatch(action)) return ActionHidden;
                var serializer = new JavaScriptSerializer { MaxJsonLength = 1024, RecursionLimit = 8 };
                var decoded = serializer.Deserialize<Dictionary<string, object>>(action);
                if (decoded == null || decoded.Count != 1) return ActionHidden;
                foreach (var pair in decoded)
                {
                    // Never include any raw or decoded candidate strings. Opaque
                    // references are not needed to display a local task replay.
                    if ((pair.Key == "type" || pair.Key == "key") && pair.Value is string) return KeyboardHidden;
                    if (pair.Key == "element_ref" && pair.Value is string && ((string)pair.Value).Length > 0) return ElementSelected;
                    if (pair.Key == "invoke_element_ref" && pair.Value is string && ((string)pair.Value).Length > 0) return SemanticInvoked;
                    if (pair.Key == "scroll" && pair.Value is int)
                    {
                        int amount = (int)pair.Value;
                        if (amount >= -20 && amount <= 20 && amount != 0)
                            return serializer.Serialize(new Dictionary<string, int>{{"scroll", amount}});
                    }
                    if ((pair.Key == "click" || pair.Key == "drag") && pair.Value is System.Collections.IList)
                    {
                        var items = (System.Collections.IList)pair.Value;
                        int size = pair.Key == "click" ? 2 : 4;
                        if (items.Count != size) return ActionHidden;
                        var coordinates = new int[size];
                        for (int i = 0; i < size; i++)
                        {
                            if (!(items[i] is int)) return ActionHidden;
                            coordinates[i] = (int)items[i];
                            if (coordinates[i] < 0 || coordinates[i] > 1000) return ActionHidden;
                        }
                        // Reconstruct the action only from a constant key and
                        // previously validated bounded integers, never raw text.
                        return serializer.Serialize(new Dictionary<string, int[]>{{pair.Key, coordinates}});
                    }
                }
            }
            catch { return ActionHidden; }
            return ActionHidden;
        }

        internal static bool IsClientTimingKey(string key)
        {
            switch (key)
            {
                case "planner_request_ms": case "paired_planner_wait_ms": case "planner_first_chunk_ms": case "prompt_send_to_first_action_ms": case "feedback_event_ms": case "checkpoint_ms":
                case "relocation_total_wall_ms": case "relocation_planner_request_ms":
                case "retirement_ack_wall_ms": case "retirement_attempt_wall_ms": return true;
                default: return false;
            }
        }

        internal static bool IsTimingKey(string key)
        {
            switch (key)
            {
                case "observe": case "plan": case "execute": case "feedback": case "zoom_observe":
                case "observe_wall_ms": case "planning_gap_wall_ms": case "execute_wall_ms":
                case "feedback_wall_ms": case "zoom_observe_wall_ms":
                case "observe_without_approval_ms": case "execute_without_approval_ms":
                case "zoom_observe_without_approval_ms": case "feedback_without_approval_ms":
                case "observe_approval_wait_ms": case "zoom_observe_approval_wait_ms":
                case "execute_approval_wait_ms": case "feedback_approval_wait_ms":
                case "guide_wait_ms": case "approval_wait_ms": case "replay_write_ms": case "replay_enqueue_ms":
                case "planner_request_ms": case "paired_planner_wait_ms": case "planner_first_chunk_ms": case "prompt_send_to_first_action_ms": case "feedback_event_ms": case "checkpoint_ms":
                case "relocation_total_ms": case "retirement_wait_ms": // read old recordings
                case "relocation_total_wall_ms": case "relocation_planner_request_ms":
                case "retirement_ack_wall_ms": case "retirement_attempt_wall_ms": return true;
            }
            return Regex.IsMatch(key ?? "", @"^(observe|zoom_observe|execute|feedback)_(policy|uia|capture|ocr|action)_ms$");
        }

        internal static bool ValidTiming(double value)
        {
            return !Double.IsNaN(value) && !Double.IsInfinity(value) && value >= 0 && value <= 3600000;
        }

        private static string BackendTimingKey(string key)
        {
            switch (key)
            {
                case "observe": return "observe_wall_ms";
                case "plan": return "planning_gap_wall_ms";
                case "execute": return "execute_wall_ms";
                case "feedback": return "feedback_wall_ms";
                case "zoom_observe": return "zoom_observe_wall_ms";
                case "observe_without_approval_ms": case "execute_without_approval_ms":
                case "zoom_observe_without_approval_ms": case "feedback_without_approval_ms":
                case "observe_approval_wait_ms": case "zoom_observe_approval_wait_ms":
                case "execute_approval_wait_ms": case "feedback_approval_wait_ms":
                case "guide_wait_ms": case "approval_wait_ms": case "replay_write_ms": case "replay_enqueue_ms": return key;
                default: return Regex.IsMatch(key ?? "", @"^(observe|zoom_observe|execute|feedback)_(policy|uia|capture|ocr|action)_ms$") ? key : null;
            }
        }

        internal static Dictionary<string, double> StepTiming(Dictionary<string, object> backend,
            bool pairedPlanner, double plannerRequest, double relocation, double retirement)
        {
            var result = new Dictionary<string, double>();
            if (backend != null) foreach (var item in backend)
            {
                string key = BackendTimingKey(item.Key);
                if (key == null || !(item.Value is int || item.Value is long || item.Value is double || item.Value is float || item.Value is decimal)) continue;
                var value = Convert.ToDouble(item.Value);
                if (ValidTiming(value)) result[key] = value;
            }
            // The route time includes the local Host identity checks around the actual model request.
            // A paired agent wait is explicitly distinct from a direct model request.
            if (ValidTiming(plannerRequest)) result[pairedPlanner ? "paired_planner_wait_ms" : "planner_request_ms"] = plannerRequest;
            if (ValidTiming(relocation)) result["relocation_total_wall_ms"] = relocation;
            if (ValidTiming(retirement)) result["retirement_ack_wall_ms"] = retirement;
            return result;
        }

        internal static void AppendAttemptTiming(string taskId, string status, Dictionary<string, double> raw, string staleCause = null)
        {
            if (raw == null) return;
            var snapshot = new Dictionary<string, double>(raw);
            Enqueue(delegate { AppendAttemptTimingCore(taskId, status, snapshot, staleCause); }, false);
        }

        private static void AppendAttemptTimingCore(string taskId, string status, Dictionary<string, double> raw, string staleCause = null)
        {
            string folder = TaskFolder(taskId);
            var values = SanitizeTiming(raw);
            if (folder == null || !Directory.Exists(folder) || values.Count == 0) return;
            // Non-actions (deny, timeout, pause, stale, error) must not inflate the step count.
            // Local diagnostics use numeric counters and allowlisted causes.
            string outcome = Regex.IsMatch(status ?? "", @"^(observed|completed|uncertain|locate_failed|stale|paused|stopped|rejected|failed|unknown|answered|clarify|done|busy|expired|offline|disconnected|unavailable|unpaired|invalid|excluded)$") ? status : "unknown";
            try
            {
                var entry = new Dictionary<string,object> { {"Status",outcome}, {"TimingMs",values} };
                if(outcome=="stale") entry["stale_cause"] = Regex.IsMatch(staleCause ?? "", @"\A(foreground_changed|focus_changed|geometry_changed|deadline_expired|guide_target_moved|capsule_focus|grant_revoked|window_changed|control_changed|target_closed|snapshot_mismatch|guard_unavailable|approval_expired|stale_observation)\z") ? staleCause : "stale_observation";
                string line = new JavaScriptSerializer().Serialize(entry) + "\n";
                File.AppendAllText(Path.Combine(folder, "timings.jsonl"), line, new UTF8Encoding(false));
            }
            catch { }
        }

        // A late acknowledged retirement after the action frame was flushed is
        // its own event. No action result or previous cumulative times are copied.
        internal static void AppendDetachedRetirement(string taskId, int recordedSteps, double attemptMs, double ackMs, bool uncertain)
        {
            Enqueue(delegate { AppendDetachedRetirementCore(taskId, recordedSteps, attemptMs, ackMs, uncertain); }, false);
        }

        private static void AppendDetachedRetirementCore(string taskId, int recordedSteps, double attemptMs, double ackMs, bool uncertain)
        {
            string folder = TaskFolder(taskId);
            if (folder == null || !Directory.Exists(folder) || !ValidTiming(attemptMs)) return;
            var values = new Dictionary<string, double> { { "retirement_attempt_wall_ms", attemptMs } };
            bool acknowledged = ValidTiming(ackMs);
            if (acknowledged) values["retirement_ack_wall_ms"] = ackMs;
            try
            {
                string line = new JavaScriptSerializer().Serialize(new {
                    Status = acknowledged && !uncertain ? "retired" : "unknown",
                    Kind = "retirement", AfterRecordedSteps = Math.Max(0, recordedSteps), TimingMs = values
                }) + "\n";
                File.AppendAllText(Path.Combine(folder, "timings.jsonl"), line, new UTF8Encoding(false));
            }
            catch { }
        }

        private static Dictionary<string, double> SanitizeTiming(Dictionary<string, double> raw)
        {
            var result = new Dictionary<string, double>();
            if (raw != null) foreach (var item in raw)
                if (IsTimingKey(item.Key) && ValidTiming(item.Value)) result[item.Key] = item.Value;
            return result;
        }

        private static ReplayStepEntry SanitizeEntry(ReplayStepEntry e)
        {
            return new ReplayStepEntry{Step=e.Step,Time=CapsuleText.Safe(e.Time,40),Subtitle=CapsuleText.Safe(e.Subtitle,240),
                Evidence=CapsuleText.Safe(e.Evidence,240),Action=SafeAction(e.Action),Status=CapsuleText.Safe(e.Status,40),
                Screenshot=e.Screenshot,Rescued=e.Rescued,TimingMs=SanitizeTiming(e.TimingMs)};
        }
        private static ReplayTaskMeta ReadMeta(string folder)
        {
            string path = Path.Combine(folder, "meta.json");
            if (!File.Exists(path)) return null;
            string json = File.ReadAllText(path, Encoding.UTF8);
            var meta=new JavaScriptSerializer().Deserialize<ReplayTaskMeta>(json);
            if(meta!=null){meta.Goal=CapsuleText.Safe(meta.Goal,200);meta.Status=CapsuleText.Safe(meta.Status,40);
                meta.StartedAt=CapsuleText.Safe(meta.StartedAt,40);meta.FinishedAt=CapsuleText.Safe(meta.FinishedAt,40);}
            return meta;
        }

        private static void WriteMeta(string folder, ReplayTaskMeta meta)
        {
            string path = Path.Combine(folder, "meta.json");
            string json = new JavaScriptSerializer().Serialize(meta);
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllText(temp, json, new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
        }

        internal static List<ReplayTaskMeta> ListTasks(int limit = 50)
        {
            Flush();
            var result = new List<ReplayTaskMeta>();
            string root = ReplayDir();
            if (!Directory.Exists(root)) return result;
            try
            {
                string[] dirs = Directory.GetDirectories(root);
                for (int i = 0; i < dirs.Length; i++)
                {
                    string name = Path.GetFileName(dirs[i]);
                    if (!IsValidTaskId(name)) continue;
                    try
                    {
                        var meta = ReadMeta(dirs[i]);
                        if (meta != null) result.Add(meta);
                    }
                    catch { }
                }
                result.Sort(delegate(ReplayTaskMeta a, ReplayTaskMeta b)
                {
                    return string.Compare(b.TaskId, a.TaskId, StringComparison.Ordinal);
                });
                if (result.Count > limit) result.RemoveRange(limit, result.Count - limit);
            }
            catch { }
            return result;
        }

        internal static List<ReplayStepEntry> LoadSteps(string taskId)
        {
            Flush();
            var result = new List<ReplayStepEntry>();
            string folder = TaskFolder(taskId);
            if (folder == null) return result;
            string path = Path.Combine(folder, "steps.jsonl");
            if (!File.Exists(path)) return result;
            try
            {
                var serializer = new JavaScriptSerializer();
                string[] lines = File.ReadAllLines(path, Encoding.UTF8);
                for (int i = 0; i < lines.Length; i++)
                {
                    string line = lines[i].Trim();
                    if (line.Length == 0) continue;
                    try
                    {
                        var entry = serializer.Deserialize<ReplayStepEntry>(line);
                        if (entry != null) result.Add(SanitizeEntry(entry));
                    }
                    catch { }
                }
            }
            catch { }
            return result;
        }

        internal static bool DeleteTask(string taskId)
        {
            if (!Flush()) return false;
            string folder = TaskFolder(taskId);
            if (folder == null || !Directory.Exists(folder)) return false;
            try
            {
                Directory.Delete(folder, true);
                return true;
            }
            catch { return false; }
        }

        internal static int PruneExpired(int retentionDays)
        {
            Flush();
            if (retentionDays < 1) retentionDays = 1;
            string root = ReplayDir();
            if (!Directory.Exists(root)) return 0;
            double cutoff = EpochNow() - retentionDays * 86400.0;
            int removed = 0;
            try
            {
                string[] dirs = Directory.GetDirectories(root);
                for (int i = 0; i < dirs.Length; i++)
                {
                    string name = Path.GetFileName(dirs[i]);
                    if (!IsValidTaskId(name)) continue;
                    double ts = 0;
                    try
                    {
                        var meta = ReadMeta(dirs[i]);
                        if (meta != null && meta.StartedEpoch > 0) ts = meta.StartedEpoch;
                        else ts = (Directory.GetCreationTimeUtc(dirs[i]) - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
                    }
                    catch { continue; }
                    if (ts < cutoff)
                    {
                        try
                        {
                            Directory.Delete(dirs[i], true);
                            removed++;
                        }
                        catch { }
                    }
                }
            }
            catch { }
            return removed;
        }

        internal static BitmapImage LoadImageUnlocked(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return null;
            byte[] bytes = File.ReadAllBytes(path);
            var bmp = new BitmapImage();
            using (var ms = new MemoryStream(bytes))
            {
                bmp.BeginInit();
                bmp.CacheOption = BitmapCacheOption.OnLoad;
                bmp.StreamSource = ms;
                bmp.EndInit();
            }
            bmp.Freeze();
            return bmp;
        }
    }

    internal sealed class ReplaySectionView : Border
    {
        private readonly TextBlock titleText = new TextBlock { FontSize = 16, FontWeight = FontWeights.SemiBold };
        private readonly TextBlock hintText = new TextBlock { FontSize = 12.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 0) };
        private readonly Button refreshBtn = new Button();
        private readonly Button deleteBtn = new Button();
        private readonly ListBox taskList = new ListBox { MaxHeight = 170, Margin = new Thickness(0, 10, 0, 10) };
        private readonly StackPanel timelinePanel = new StackPanel();
        private List<ReplayTaskMeta> currentTasks = new List<ReplayTaskMeta>();
        private string selectedTaskId = "";

        private static string T(string key) { return I18n.T("sidekick." + key); }

        internal ReplaySectionView()
        {
            CornerRadius = UiTokens.CardRadius;
            Padding = UiTokens.CardPadding;
            Margin = new Thickness(0, 0, 0, 16);
            BorderBrush = UiTokens.Get("Line", "#E9E9E3");
            BorderThickness = new Thickness(1);
            Background = UiTokens.Get("Paper", "#FFFFFF");

            titleText.Foreground = UiTokens.Get("Ink", "#181816");
            hintText.Foreground = UiTokens.Get("Muted", "#656560");
            StyleBtn(refreshBtn);
            StyleBtn(deleteBtn);
            deleteBtn.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");

            var root = new StackPanel();
            var top = new DockPanel { LastChildFill = true };
            var btns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Top };
            refreshBtn.Click += delegate { RefreshTasks(); };
            deleteBtn.Click += delegate {
                if (!string.IsNullOrEmpty(selectedTaskId))
                {
                    SidekickReplayStore.DeleteTask(selectedTaskId);
                    selectedTaskId = "";
                    RefreshTasks();
                }
            };
            btns.Children.Add(refreshBtn);
            btns.Children.Add(deleteBtn);
            DockPanel.SetDock(btns, Dock.Right);
            top.Children.Add(btns);
            var head = new StackPanel();
            head.Children.Add(titleText);
            head.Children.Add(hintText);
            top.Children.Add(head);
            root.Children.Add(top);

            taskList.BorderBrush = UiTokens.Get("Line", "#E9E9E3");
            taskList.Background = UiTokens.Get("Inset", "#F7F7F5");
            taskList.SelectionChanged += delegate {
                int idx = taskList.SelectedIndex;
                if (idx >= 0 && idx < currentTasks.Count)
                {
                    selectedTaskId = currentTasks[idx].TaskId;
                    RenderTimeline(selectedTaskId);
                }
                else
                {
                    selectedTaskId = "";
                    timelinePanel.Children.Clear();
                }
            };
            root.Children.Add(taskList);
            root.Children.Add(timelinePanel);
            Child = root;

            ApplyLanguage();
        }

        private void StyleBtn(Button btn)
        {
            btn.Cursor = Cursors.Hand;
            btn.MinHeight = 30;
            btn.Padding = new Thickness(12, 4, 12, 4);
            btn.FontSize = 12;
            btn.FontWeight = FontWeights.SemiBold;
            btn.BorderThickness = new Thickness(1);
            btn.Background = UiTokens.Get("Paper", "#FFFFFF");
            btn.BorderBrush = UiTokens.Get("Line", "#E9E9E3");
            btn.Foreground = UiTokens.Get("Ink", "#181816");
            btn.Margin = new Thickness(6, 0, 0, 0);
        }

        internal void ApplyLanguage()
        {
            titleText.Text = T("replay_title");
            hintText.Text = T("replay_hint");
            refreshBtn.Content = T("replay_refresh");
            deleteBtn.Content = T("replay_delete");
            RefreshTasks();
        }

        internal void RefreshTasks()
        {
            currentTasks = SidekickReplayStore.ListTasks(40);
            taskList.Items.Clear();
            timelinePanel.Children.Clear();
            if (currentTasks.Count == 0)
            {
                deleteBtn.IsEnabled = false;
                timelinePanel.Children.Add(new TextBlock { Text = T("replay_empty"), FontSize = 12, Foreground = UiTokens.Get("Muted", "#656560") });
                return;
            }
            deleteBtn.IsEnabled = true;
            for (int i = 0; i < currentTasks.Count; i++)
            {
                var m = currentTasks[i];
                string line = string.Format("[{0}]  {1}  ({2} · {3})", m.StartedAt, m.Goal, m.StepCount, m.Status);
                taskList.Items.Add(line);
            }
            taskList.SelectedIndex = 0;
        }

        private void RenderTimeline(string taskId)
        {
            timelinePanel.Children.Clear();
            var steps = SidekickReplayStore.LoadSteps(taskId);
            if (steps.Count == 0)
            {
                timelinePanel.Children.Add(new TextBlock { Text = T("replay_select_hint"), FontSize = 12, Foreground = UiTokens.Get("Muted", "#656560") });
                return;
            }
            for (int i = 0; i < steps.Count; i++)
            {
                var s = steps[i];
                var card = new Border
                {
                    CornerRadius = new CornerRadius(10),
                    Background = UiTokens.Get("Inset", "#F7F7F5"),
                    BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(12, 8, 12, 8),
                    Margin = new Thickness(0, 0, 0, 6)
                };
                var row = new DockPanel { LastChildFill = true };
                string imgPath = SidekickReplayStore.ScreenshotPath(taskId, s.Screenshot);
                if (!string.IsNullOrEmpty(imgPath) && File.Exists(imgPath))
                {
                    try
                    {
                        var bmp = SidekickReplayStore.LoadImageUnlocked(imgPath);
                        if (bmp != null)
                        {
                            var img = new Image
                            {
                                Source = bmp,
                                Width = 112,
                                Height = 70,
                                Stretch = Stretch.Uniform,
                                Margin = new Thickness(10, 0, 0, 0),
                                Cursor = Cursors.Hand
                            };
                            string fullPath = imgPath;
                            img.MouseLeftButtonUp += delegate { ShowFullPreview(fullPath); };
                            DockPanel.SetDock(img, Dock.Right);
                            row.Children.Add(img);
                        }
                    }
                    catch { }
                }
                var textStack = new StackPanel();
                string header = "#" + s.Step + "  " + s.Time + "  [" + SidekickReplayStore.DisplayStepStatus(s.Status) + "]"
                    + (s.Rescued ? ("  · " + T("replay_rescued")) : "");
                textStack.Children.Add(new TextBlock { Text = header, FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = UiTokens.Get("SemanticFg_Ok", "#181816") });
                if (!string.IsNullOrWhiteSpace(s.Subtitle))
                    textStack.Children.Add(new TextBlock { Text = s.Subtitle, FontSize = 13, Foreground = UiTokens.Get("Ink", "#181816"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
                if (!string.IsNullOrWhiteSpace(s.Evidence))
                    textStack.Children.Add(new TextBlock { Text = s.Evidence, FontSize = 11.5, Foreground = UiTokens.Get("Muted", "#656560"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
                row.Children.Add(textStack);
                card.Child = row;
                timelinePanel.Children.Add(card);
            }
        }

        private static void ShowFullPreview(string path)
        {
            try
            {
                var bmp = SidekickReplayStore.LoadImageUnlocked(path);
                if (bmp == null) return;
                var win = new Window
                {
                    Title = Path.GetFileName(path),
                    Width = 900,
                    Height = 620,
                    WindowStartupLocation = WindowStartupLocation.CenterScreen,
                    Background = UiTokens.Get("Canvas", "#F7F7F5"),
                    Content = new Image { Source = bmp, Stretch = Stretch.Uniform, Margin = new Thickness(12) }
                };
                win.ShowDialog();
            }
            catch { }
        }
    }
}
