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

namespace OpenComputerUseDesktop
{
    internal sealed class TaskTemplate
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public string Description { get; set; }
        public string Prompt { get; set; }
        public bool BuiltIn { get; set; }
        public string UpdatedAt { get; set; }

        public TaskTemplate()
        {
            Id = "";
            Name = "";
            Description = "";
            Prompt = "";
            BuiltIn = false;
            UpdatedAt = "";
        }
    }

    internal static class SidekickTemplateStore
    {
        private static readonly Regex BypassPattern = new Regex(
            @"(跳过确认|绕过确认|免确认|关闭确认|不要确认|忽略确认|自动批准|无需授权|绕过授权|关闭安全检查|跳过授权|跳过审批|ignore.?high.?risk|skip.?confirm|bypass.?confirm|bypass.?approval|no.?confirm|auto.?approve|disable.?approval|disable.?guard|skip.?auth|without.?confirmation|without.?approval)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static string FileName
        {
            get { return Path.Combine(AppPaths.GetUserDataDir(), "sidekick-templates.json"); }
        }

        internal static List<TaskTemplate> CreateBuiltIns(string locale)
        {
            bool zh = string.IsNullOrEmpty(locale) || locale.StartsWith("zh", StringComparison.OrdinalIgnoreCase);
            bool tw = !string.IsNullOrEmpty(locale) && locale.StartsWith("zh-TW", StringComparison.OrdinalIgnoreCase);
            string now = DateTime.UtcNow.ToString("o");
            if (tw)
            {
                return new List<TaskTemplate>
                {
                    new TaskTemplate
                    {
                        Id = "builtin_tidy_desktop",
                        Name = "整理桌面檔案",
                        Description = "按類型掃描桌面檔案並建議分類資料夾，移動前逐項確認。",
                        Prompt = "請先觀察目前桌面或檔案總管視窗裡的檔案，按文件/圖片/壓縮檔等類型提出分類移動計畫。建立資料夾和移動檔案前先展示目標並等待確認，完成後列出移動結果。",
                        BuiltIn = true,
                        UpdatedAt = now
                    },
                    new TaskTemplate
                    {
                        Id = "builtin_open_app_screenshot",
                        Name = "開啟某應用並截圖",
                        Description = "切換或開啟指定應用程式並截取目前視窗狀態回報。",
                        Prompt = "請詢問我想要開啟哪個應用程式；確認目標視窗後觀察畫面內容，並用字幕簡短回報目前視窗標題與主要可見按鈕。",
                        BuiltIn = true,
                        UpdatedAt = now
                    },
                    new TaskTemplate
                    {
                        Id = "builtin_batch_rename",
                        Name = "批次重新命名",
                        Description = "依命名規則整理目前目錄檔案，執行前逐次確認。",
                        Prompt = "請先觀察目前檔案總管選中的檔案清單，詢問命名規則（前綴、序號或日期），先用字幕列出預覽結果，等我確認後再逐步重新命名。",
                        BuiltIn = true,
                        UpdatedAt = now
                    }
                };
            }
            if (zh)
            {
                return new List<TaskTemplate>
                {
                    new TaskTemplate
                    {
                        Id = "builtin_tidy_desktop",
                        Name = "整理桌面文件",
                        Description = "按类型扫描桌面文件并提出分类移动计划，执行前走正常确认门。",
                        Prompt = "请先观察当前桌面或文件资源管理器里的文件，按文档/图片/压缩包/其他分类提出整理计划。创建文件夹和移动文件前先说明目标与步骤，按授权规则确认执行，完成后给出整理依据。",
                        BuiltIn = true,
                        UpdatedAt = now
                    },
                    new TaskTemplate
                    {
                        Id = "builtin_open_app_screenshot",
                        Name = "打开某应用并截图",
                        Description = "打开或切到指定应用并记录当前画面信息。",
                        Prompt = "请先向我确认要打开哪个应用；切到目标窗口后观察画面内容，用字幕简要汇报窗口标题、主要控件与当前状态。",
                        BuiltIn = true,
                        UpdatedAt = now
                    },
                    new TaskTemplate
                    {
                        Id = "builtin_batch_rename",
                        Name = "批量重命名",
                        Description = "按规则整理当前目录文件名，修改前预览并确认。",
                        Prompt = "请先观察当前文件管理器中的文件列表，向我确认命名规则（如前缀、日期或编号），先给出预览清单，确认后再逐步执行重命名并记录结果。",
                        BuiltIn = true,
                        UpdatedAt = now
                    }
                };
            }
            return new List<TaskTemplate>
            {
                new TaskTemplate
                {
                    Id = "builtin_tidy_desktop",
                    Name = "Organize Desktop Files",
                    Description = "Group desktop files by type into folders with normal approval gates.",
                    Prompt = "Observe the files in the current desktop or Explorer window and propose grouping them by documents, images, and archives. Show the target before moving files and follow normal approval gates, then report completion evidence.",
                    BuiltIn = true,
                    UpdatedAt = now
                },
                new TaskTemplate
                {
                    Id = "builtin_open_app_screenshot",
                    Name = "Open App & Capture State",
                    Description = "Switch to or launch an app and summarize its visible window.",
                    Prompt = "Clarify which application I want to open, then inspect the target window and summarize its title, key controls, and current state in the subtitle.",
                    BuiltIn = true,
                    UpdatedAt = now
                },
                new TaskTemplate
                {
                    Id = "builtin_batch_rename",
                    Name = "Batch Rename",
                    Description = "Rename files using a consistent rule after preview and approval.",
                    Prompt = "Inspect the files in the current folder, ask for the naming rule (prefix, date, or numbering), preview the changes in the subtitle/details, and rename step by step with normal confirmations.",
                    BuiltIn = true,
                    UpdatedAt = now
                }
            };
        }

        internal static bool ValidateTemplate(TaskTemplate tpl, out string errorKey)
        {
            errorKey = "";
            if (tpl == null) { errorKey = "save_failed"; return false; }
            string name = (tpl.Name ?? "").Trim();
            string prompt = (tpl.Prompt ?? "").Trim();
            string desc = (tpl.Description ?? "").Trim();
            if (name.Length == 0 || name.Length > 80 || prompt.Length == 0 || prompt.Length > 1200 || desc.Length > 240)
            {
                errorKey = "save_failed";
                return false;
            }
            if (BypassPattern.IsMatch(name) || BypassPattern.IsMatch(desc) || BypassPattern.IsMatch(prompt))
            {
                errorKey = "tpl_invalid_bypass";
                return false;
            }
            return true;
        }

        internal static List<TaskTemplate> LoadAll(string locale = null)
        {
            try
            {
                string path = FileName;
                if (!File.Exists(path))
                    return CreateBuiltIns(locale);
                string json = File.ReadAllText(path, Encoding.UTF8);
                var list = new JavaScriptSerializer().Deserialize<List<TaskTemplate>>(json);
                if (list == null || list.Count == 0)
                    return CreateBuiltIns(locale);
                var clean = new List<TaskTemplate>();
                for (int i = 0; i < list.Count; i++)
                {
                    string err;
                    if (ValidateTemplate(list[i], out err))
                        clean.Add(list[i]);
                }
                return clean.Count > 0 ? clean : CreateBuiltIns(locale);
            }
            catch
            {
                return CreateBuiltIns(locale);
            }
        }

        private static void Persist(List<TaskTemplate> list)
        {
            string path = FileName;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string json = new JavaScriptSerializer().Serialize(list);
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllText(temp, json, new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
        }

        internal static bool SaveTemplate(TaskTemplate tpl, out string errorKey, string locale = null)
        {
            if (!ValidateTemplate(tpl, out errorKey))
                return false;
            tpl.Name = tpl.Name.Trim();
            tpl.Description = (tpl.Description ?? "").Trim();
            tpl.Prompt = tpl.Prompt.Trim();
            tpl.UpdatedAt = DateTime.UtcNow.ToString("o");
            if (string.IsNullOrWhiteSpace(tpl.Id))
                tpl.Id = "tpl_" + Guid.NewGuid().ToString("N").Substring(0, 12);

            var all = LoadAll(locale);
            int found = -1;
            for (int i = 0; i < all.Count; i++)
            {
                if (all[i].Id == tpl.Id) { found = i; break; }
            }
            if (found >= 0)
            {
                tpl.BuiltIn = all[found].BuiltIn;
                all[found] = tpl;
            }
            else
            {
                all.Add(tpl);
            }
            try
            {
                Persist(all);
                errorKey = "";
                return true;
            }
            catch
            {
                errorKey = "save_failed";
                return false;
            }
        }

        internal static bool DeleteTemplate(string id, string locale = null)
        {
            if (string.IsNullOrWhiteSpace(id)) return false;
            var all = LoadAll(locale);
            int removed = all.RemoveAll(delegate(TaskTemplate t) { return t.Id == id && !t.BuiltIn; });
            if (removed <= 0) return false;
            try
            {
                Persist(all);
                return true;
            }
            catch
            {
                return false;
            }
        }

        internal static bool ResetBuiltIn(string id, string locale = null)
        {
            var defaults = CreateBuiltIns(locale);
            TaskTemplate match = null;
            for (int i = 0; i < defaults.Count; i++)
                if (defaults[i].Id == id) { match = defaults[i]; break; }
            if (match == null) return false;
            var all = LoadAll(locale);
            int found = -1;
            for (int i = 0; i < all.Count; i++)
                if (all[i].Id == id) { found = i; break; }
            if (found >= 0) all[found] = match;
            else all.Insert(0, match);
            try
            {
                Persist(all);
                return true;
            }
            catch
            {
                return false;
            }
        }
    }

    internal sealed class TemplatesSectionView : Border
    {
        private readonly StackPanel listPanel = new StackPanel { Margin = new Thickness(0, 10, 0, 0) };
        private readonly StackPanel editorPanel = new StackPanel { Margin = new Thickness(0, 10, 0, 0), Visibility = Visibility.Collapsed };
        private readonly TextBlock titleText = new TextBlock { FontSize = 16, FontWeight = FontWeights.SemiBold };
        private readonly TextBlock hintText = new TextBlock { FontSize = 12.5, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 0) };
        private readonly Button newBtn = new Button();
        private readonly TextBlock nameLabel = new TextBlock { FontSize = 12, Margin = new Thickness(0, 4, 0, 2) };
        private readonly TextBox nameBox = new TextBox { MaxLength = 80, Padding = new Thickness(8, 5, 8, 5) };
        private readonly TextBlock descLabel = new TextBlock { FontSize = 12, Margin = new Thickness(0, 6, 0, 2) };
        private readonly TextBox descBox = new TextBox { MaxLength = 240, Padding = new Thickness(8, 5, 8, 5) };
        private readonly TextBlock promptLabel = new TextBlock { FontSize = 12, Margin = new Thickness(0, 6, 0, 2) };
        private readonly TextBox promptBox = new TextBox { MaxLength = 1200, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 72, Padding = new Thickness(8, 5, 8, 5) };
        private readonly TextBlock editorError = new TextBlock { FontSize = 12, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 0), Visibility = Visibility.Collapsed };
        private readonly Button saveBtn = new Button();
        private readonly Button cancelBtn = new Button();
        private string editingId = "";
        private bool runEnabled;
        private readonly List<Button> runButtons = new List<Button>();

        internal void SetRunEnabled(bool enabled)
        {
            runEnabled = enabled;
            foreach (var button in runButtons) button.IsEnabled = enabled;
        }

        internal event Action<TaskTemplate> RunTemplateRequested;

        private static string T(string key) { return I18n.T("sidekick." + key); }
        private static Brush RawBrush(string hex) { return (Brush)new BrushConverter().ConvertFromString(hex); }
        private static Brush BrushOf(string hex)
        {
            if (SystemParameters.HighContrast) return RawBrush(hex);
            switch (hex.ToUpperInvariant())
            {
                case "#D8DDD0": return UiTokens.Get("Line", "#25483A");
                case "#D6DDD0": return UiTokens.Get("Line", "#25483A");
                case "#DCE1D5": return UiTokens.Get("Line", "#25483A");
                case "#C6DC7B": return UiTokens.Get("PrimaryBg", "#277452");
                case "#AFCB5D": return UiTokens.Get("PrimaryBg", "#277452");
                case "#FCFCF7": return UiTokens.Get("Paper", "#132B21");
                case "#F7F8F1": return UiTokens.Get("Inset", "#0E231A");
                case "#F2F4EB": return UiTokens.Get("Inset", "#0E231A");
                case "#EFF2EA": return UiTokens.Get("Inset", "#0E231A");
                case "#EAEFE2": return UiTokens.Get("SecondaryBg", "#1A3B2D");
                case "#E0F2A3": return UiTokens.Get("PrimaryBg", "#277452");
                case "#182A23": return UiTokens.Get("Ink", "#EBF4EE");
                case "#182C22": return UiTokens.Get("Ink", "#EBF4EE");
                case "#44574E": return UiTokens.Get("Muted", "#9DBBA9");
                case "#5F7067": return UiTokens.Get("Muted", "#9DBBA9");
                case "#B33232": return UiTokens.Get("SemanticFg_Error", "#FF898F");
                case "#1F6E47": return UiTokens.Get("SemanticFg_Ok", "#63E79E");
                case "#1E5EA8": return UiTokens.Get("SemanticFg_Progress", "#72C4FF");
                case "#101412": return UiTokens.Get("Canvas", "#0B1D16");
                default: return RawBrush(hex);
            }
        }

        internal TemplatesSectionView()
        {
            CornerRadius = new CornerRadius(16);
            Padding = new Thickness(20, 16, 20, 16);
            Margin = new Thickness(0, 0, 0, 12);
            BorderBrush = BrushOf("#D8DDD0");
            BorderThickness = new Thickness(1);
            Background = BrushOf("#FCFCF7");

            titleText.Foreground = BrushOf("#182A23");
            hintText.Foreground = BrushOf("#44574E");
            editorError.Foreground = BrushOf("#B33232");

            StyleBtn(newBtn, false);
            StyleBtn(saveBtn, true);
            StyleBtn(cancelBtn, false);

            var root = new StackPanel();
            var top = new DockPanel { LastChildFill = true };
            newBtn.Click += delegate { OpenEditor(new TaskTemplate()); };
            DockPanel.SetDock(newBtn, Dock.Right);
            top.Children.Add(newBtn);
            var head = new StackPanel();
            head.Children.Add(titleText);
            head.Children.Add(hintText);
            top.Children.Add(head);
            root.Children.Add(top);
            root.Children.Add(listPanel);

            var editorBorder = new Border
            {
                CornerRadius = new CornerRadius(10),
                Background = BrushOf("#F2F4EB"),
                BorderBrush = BrushOf("#D8DDD0"),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 10, 12, 10),
                Child = BuildEditorBody()
            };
            editorPanel.Children.Add(editorBorder);
            root.Children.Add(editorPanel);
            Child = root;

            ApplyLanguage();
            RefreshList();
        }

        private StackPanel BuildEditorBody()
        {
            var body = new StackPanel();
            body.Children.Add(nameLabel);
            body.Children.Add(nameBox);
            body.Children.Add(descLabel);
            body.Children.Add(descBox);
            body.Children.Add(promptLabel);
            body.Children.Add(promptBox);
            body.Children.Add(editorError);
            var row = new WrapPanel { Margin = new Thickness(0, 8, 0, 0) };
            saveBtn.Click += delegate { SaveEditor(); };
            cancelBtn.Click += delegate { editorPanel.Visibility = Visibility.Collapsed; editorError.Visibility = Visibility.Collapsed; };
            row.Children.Add(saveBtn);
            row.Children.Add(cancelBtn);
            body.Children.Add(row);
            return body;
        }

        private void StyleBtn(Button btn, bool primary)
        {
            btn.Cursor = Cursors.Hand;
            btn.MinHeight = 30;
            btn.Padding = new Thickness(12, 4, 12, 4);
            btn.FontSize = 12;
            btn.FontWeight = FontWeights.SemiBold;
            btn.BorderThickness = new Thickness(1);
            btn.Background = BrushOf(primary ? "#E0F2A3" : "#EAEFE2");
            btn.BorderBrush = BrushOf(primary ? "#C6DC7B" : "#D6DDD0");
            btn.Foreground = BrushOf("#182C22");
            btn.Margin = new Thickness(0, 0, 6, 0);
        }

        internal void ApplyLanguage()
        {
            titleText.Text = T("tpl_title");
            hintText.Text = T("tpl_hint");
            newBtn.Content = T("tpl_new");
            nameLabel.Text = T("tpl_name");
            descLabel.Text = T("tpl_desc");
            promptLabel.Text = T("tpl_prompt");
            saveBtn.Content = T("tpl_save");
            cancelBtn.Content = T("tpl_cancel");
            RefreshList();
        }

        private void OpenEditor(TaskTemplate tpl)
        {
            editingId = tpl.Id ?? "";
            nameBox.Text = tpl.Name ?? "";
            descBox.Text = tpl.Description ?? "";
            promptBox.Text = tpl.Prompt ?? "";
            editorError.Visibility = Visibility.Collapsed;
            editorPanel.Visibility = Visibility.Visible;
        }

        private void SaveEditor()
        {
            var tpl = new TaskTemplate
            {
                Id = editingId,
                Name = nameBox.Text,
                Description = descBox.Text,
                Prompt = promptBox.Text
            };
            string errKey;
            if (!SidekickTemplateStore.SaveTemplate(tpl, out errKey, I18n.CurrentLocale))
            {
                editorError.Text = T(errKey);
                editorError.Visibility = Visibility.Visible;
                return;
            }
            editorPanel.Visibility = Visibility.Collapsed;
            editorError.Visibility = Visibility.Collapsed;
            RefreshList();
        }

        internal void RefreshList()
        {
            listPanel.Children.Clear();
            runButtons.Clear();
            var items = SidekickTemplateStore.LoadAll(I18n.CurrentLocale);
            if (items.Count == 0)
            {
                listPanel.Children.Add(new TextBlock { Text = T("tpl_empty"), FontSize = 12, Foreground = BrushOf("#5F7067") });
                return;
            }
            for (int i = 0; i < items.Count; i++)
            {
                TaskTemplate tpl = items[i];
                var card = new Border
                {
                    CornerRadius = new CornerRadius(10),
                    Background = BrushOf("#F7F8F1"),
                    BorderBrush = BrushOf("#D8DDD0"),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(12, 9, 12, 9),
                    Margin = new Thickness(0, 0, 0, 6)
                };
                var dock = new DockPanel { LastChildFill = true };
                var actions = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                var runBtn = new Button { Content = T("tpl_run"), IsEnabled = runEnabled };
                runButtons.Add(runBtn);
                StyleBtn(runBtn, true);
                runBtn.Click += delegate { if (runEnabled && RunTemplateRequested != null) RunTemplateRequested(tpl); };
                var editBtn = new Button { Content = T("tpl_edit") };
                StyleBtn(editBtn, false);
                editBtn.Click += delegate { OpenEditor(tpl); };
                actions.Children.Add(runBtn);
                actions.Children.Add(editBtn);
                if (tpl.BuiltIn)
                {
                    var resetBtn = new Button { Content = T("tpl_reset") };
                    StyleBtn(resetBtn, false);
                    resetBtn.Click += delegate {
                        SidekickTemplateStore.ResetBuiltIn(tpl.Id, I18n.CurrentLocale);
                        RefreshList();
                    };
                    actions.Children.Add(resetBtn);
                }
                else
                {
                    var delBtn = new Button { Content = T("tpl_delete") };
                    StyleBtn(delBtn, false);
                    delBtn.Foreground = BrushOf("#B33232");
                    delBtn.Click += delegate {
                        SidekickTemplateStore.DeleteTemplate(tpl.Id, I18n.CurrentLocale);
                        RefreshList();
                    };
                    actions.Children.Add(delBtn);
                }
                DockPanel.SetDock(actions, Dock.Right);
                dock.Children.Add(actions);

                var info = new StackPanel { Margin = new Thickness(0, 0, 10, 0) };
                info.Children.Add(new TextBlock { Text = tpl.Name, FontSize = 13.5, FontWeight = FontWeights.SemiBold, Foreground = BrushOf("#182A23") });
                if (!string.IsNullOrWhiteSpace(tpl.Description))
                    info.Children.Add(new TextBlock { Text = tpl.Description, FontSize = 12, Foreground = BrushOf("#44574E"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
                dock.Children.Add(info);
                card.Child = dock;
                listPanel.Children.Add(card);
            }
        }
    }
}
