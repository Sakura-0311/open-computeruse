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
            string now = DateTime.UtcNow.ToString("o");
            string[] ids = new[] { "builtin_tidy_desktop", "builtin_open_app_screenshot", "builtin_batch_rename" };
            var list = new List<TaskTemplate>();
            for (int i = 0; i < ids.Length; i++)
            {
                string id = ids[i];
                list.Add(new TaskTemplate
                {
                    Id = id,
                    Name = I18n.T("sidekick.tpl." + id + ".name"),
                    Description = I18n.T("sidekick.tpl." + id + ".desc"),
                    Prompt = I18n.T("sidekick.tpl." + id + ".prompt"),
                    BuiltIn = true,
                    UpdatedAt = now
                });
            }
            return list;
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
                    var item = list[i];
                    if (item != null && item.BuiltIn &&
                        (item.Id == "builtin_tidy_desktop" || item.Id == "builtin_open_app_screenshot" || item.Id == "builtin_batch_rename"))
                    {
                        string n = I18n.T("sidekick.tpl." + item.Id + ".name");
                        string d = I18n.T("sidekick.tpl." + item.Id + ".desc");
                        string p = I18n.T("sidekick.tpl." + item.Id + ".prompt");
                        if (!n.StartsWith("sidekick.tpl.", StringComparison.Ordinal)) item.Name = n;
                        if (!d.StartsWith("sidekick.tpl.", StringComparison.Ordinal)) item.Description = d;
                        if (!p.StartsWith("sidekick.tpl.", StringComparison.Ordinal)) item.Prompt = p;
                    }
                    string err;
                    if (ValidateTemplate(item, out err))
                        clean.Add(item);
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

        internal TemplatesSectionView()
        {
            CornerRadius = UiTokens.CardRadius;
            Padding = UiTokens.CardPadding;
            Margin = new Thickness(0, 0, 0, 16);
            BorderBrush = UiTokens.Get("Line", "#E9E9E3");
            BorderThickness = new Thickness(1);
            Background = UiTokens.Get("Paper", "#FFFFFF");

            titleText.Foreground = UiTokens.Get("Ink", "#181816");
            hintText.Foreground = UiTokens.Get("Muted", "#656560");
            editorError.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");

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
                Background = UiTokens.Get("Inset", "#F7F7F5"),
                BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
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
            btn.Background = primary ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Paper", "#FFFFFF");
            btn.BorderBrush = primary ? UiTokens.Get("Accent", "#181816") : UiTokens.Get("Line", "#E9E9E3");
            btn.Foreground = primary ? UiTokens.Get("AccentInk", "#FFFFFF") : UiTokens.Get("Ink", "#181816");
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
                listPanel.Children.Add(new TextBlock { Text = T("tpl_empty"), FontSize = 12, Foreground = UiTokens.Get("Muted", "#656560") });
                return;
            }
            for (int i = 0; i < items.Count; i++)
            {
                TaskTemplate tpl = items[i];
                var card = new Border
                {
                    CornerRadius = new CornerRadius(10),
                    Background = UiTokens.Get("Inset", "#F7F7F5"),
                    BorderBrush = UiTokens.Get("Line", "#E9E9E3"),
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
                    delBtn.Foreground = UiTokens.Get("SemanticFg_Error", "#181816");
                    delBtn.Click += delegate {
                        SidekickTemplateStore.DeleteTemplate(tpl.Id, I18n.CurrentLocale);
                        RefreshList();
                    };
                    actions.Children.Add(delBtn);
                }
                DockPanel.SetDock(actions, Dock.Right);
                dock.Children.Add(actions);

                var info = new StackPanel { Margin = new Thickness(0, 0, 10, 0) };
                info.Children.Add(new TextBlock { Text = tpl.Name, FontSize = 13.5, FontWeight = FontWeights.SemiBold, Foreground = UiTokens.Get("Ink", "#181816") });
                if (!string.IsNullOrWhiteSpace(tpl.Description))
                    info.Children.Add(new TextBlock { Text = tpl.Description, FontSize = 12, Foreground = UiTokens.Get("Muted", "#656560"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) });
                dock.Children.Add(info);
                card.Child = dock;
                listPanel.Children.Add(card);
            }
        }
    }
}
