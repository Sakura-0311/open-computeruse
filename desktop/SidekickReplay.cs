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
        }
    }

    internal static class SidekickReplayStore
    {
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
            string folder = TaskFolder(taskId);
            if (folder == null) return;
            try
            {
                Directory.CreateDirectory(folder);
                var meta = new ReplayTaskMeta
                {
                    TaskId = taskId,
                    Goal = SubtitleSanitizer.Sanitize(goal ?? "", 200),
                    StartedAt = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"),
                    Status = "running",
                    StepCount = 0,
                    StartedEpoch = EpochNow()
                };
                WriteMeta(folder, meta);
            }
            catch { }
        }

        internal static void AppendStep(string taskId, ReplayStepEntry entry)
        {
            string folder = TaskFolder(taskId);
            if (folder == null || entry == null) return;
            try
            {
                Directory.CreateDirectory(folder);
                entry.Time = string.IsNullOrEmpty(entry.Time) ? DateTime.Now.ToString("HH:mm:ss") : entry.Time;
                entry.Subtitle = SubtitleSanitizer.Sanitize(entry.Subtitle ?? "", 240);
                entry.Evidence = SubtitleSanitizer.Sanitize(entry.Evidence ?? "", 240);
                entry.Action = SubtitleSanitizer.Sanitize(entry.Action ?? "", 240);
                string line = new JavaScriptSerializer().Serialize(entry) + "\n";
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
            string folder = TaskFolder(taskId);
            if (folder == null || !Directory.Exists(folder)) return;
            try
            {
                var meta = ReadMeta(folder);
                if (meta == null) return;
                meta.Status = SubtitleSanitizer.Sanitize(status ?? "finished", 40);
                meta.FinishedAt = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
                WriteMeta(folder, meta);
            }
            catch { }
        }

        private static ReplayTaskMeta ReadMeta(string folder)
        {
            string path = Path.Combine(folder, "meta.json");
            if (!File.Exists(path)) return null;
            string json = File.ReadAllText(path, Encoding.UTF8);
            return new JavaScriptSerializer().Deserialize<ReplayTaskMeta>(json);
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
                        if (entry != null) result.Add(entry);
                    }
                    catch { }
                }
            }
            catch { }
            return result;
        }

        internal static bool DeleteTask(string taskId)
        {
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
        private static Brush BrushOf(string hex) { return (Brush)new BrushConverter().ConvertFromString(hex); }

        internal ReplaySectionView()
        {
            CornerRadius = new CornerRadius(16);
            Padding = new Thickness(20, 16, 20, 16);
            Margin = new Thickness(0, 0, 0, 12);
            BorderBrush = BrushOf("#D8DDD0");
            BorderThickness = new Thickness(1);
            Background = BrushOf("#FCFCF7");

            titleText.Foreground = BrushOf("#182A23");
            hintText.Foreground = BrushOf("#44574E");
            StyleBtn(refreshBtn);
            StyleBtn(deleteBtn);
            deleteBtn.Foreground = BrushOf("#B33232");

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

            taskList.BorderBrush = BrushOf("#D8DDD0");
            taskList.Background = BrushOf("#F7F8F1");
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
            btn.Background = BrushOf("#EAEFE2");
            btn.BorderBrush = BrushOf("#D6DDD0");
            btn.Foreground = BrushOf("#182C22");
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
                timelinePanel.Children.Add(new TextBlock { Text = T("replay_empty"), FontSize = 12, Foreground = BrushOf("#5F7067") });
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
                timelinePanel.Children.Add(new TextBlock { Text = T("replay_select_hint"), FontSize = 12, Foreground = BrushOf("#5F7067") });
                return;
            }
            for (int i = 0; i < steps.Count; i++)
            {
                var s = steps[i];
                var card = new Border
                {
                    CornerRadius = new CornerRadius(10),
                    Background = BrushOf("#F7F8F1"),
                    BorderBrush = BrushOf("#D8DDD0"),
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
                string header = "#" + s.Step + "  " + s.Time + "  [" + s.Status + "]"
                    + (s.Rescued ? ("  · " + T("replay_rescued")) : "");
                textStack.Children.Add(new TextBlock { Text = header, FontSize = 12, FontWeight = FontWeights.SemiBold, Foreground = BrushOf("#1F6E47") });
                if (!string.IsNullOrWhiteSpace(s.Subtitle))
                    textStack.Children.Add(new TextBlock { Text = s.Subtitle, FontSize = 13, Foreground = BrushOf("#182A23"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
                if (!string.IsNullOrWhiteSpace(s.Evidence))
                    textStack.Children.Add(new TextBlock { Text = s.Evidence, FontSize = 11.5, Foreground = BrushOf("#44574E"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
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
                    Background = BrushOf("#101412"),
                    Content = new Image { Source = bmp, Stretch = Stretch.Uniform, Margin = new Thickness(12) }
                };
                win.ShowDialog();
            }
            catch { }
        }
    }
}
