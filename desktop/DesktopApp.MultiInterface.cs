using System;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using WinForms = System.Windows.Forms;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private bool miAgentUiWired;

        private void EnsureMultiInterfaceAgentUiWired()
        {
            if (miAgentUiWired) return;
            var addButton = Find<Button>("LocalAgentAddInstanceButton");
            if (addButton == null) return;
            miAgentUiWired = true;
            addButton.Click += delegate { ShowAddInstanceDirectoryDialog(); };
        }

        private void ApplyMultiInterfaceAgentLabels()
        {
            EnsureMultiInterfaceAgentUiWired();
            var label = Find<TextBlock>("LocalAgentAddInstanceLabel");
            if (label != null) label.Text = I18n.T("mi.add_instance_dir");
            var addButton = Find<Button>("LocalAgentAddInstanceButton");
            if (addButton != null)
                AutomationProperties.SetName(addButton, I18n.T("mi.add_instance_dir"));
        }

        private static string AgentKindLabel(LocalAgentKind kind)
        {
            var spec = AgentRegistry.Find(kind);
            if (spec != null && !string.IsNullOrEmpty(spec.DefaultDisplayName)) return spec.DefaultDisplayName;
            if (kind == LocalAgentKind.Antigravity) return "Antigravity";
            return kind.ToString();
        }

        private void AddMultiInterfaceGroupHeader(StackPanel rows, List<LocalAgentDescriptor> all,
            LocalAgentKind kind, HashSet<LocalAgentKind> seenKinds)
        {
            if (rows == null || all == null || seenKinds == null || !seenKinds.Add(kind)) return;
            int count = 0;
            foreach (var item in all)
                if (item != null && item.Kind == kind) count++;
            if (count < 2) return;

            string text = I18n.F("mi.group_header_fmt", AgentKindLabel(kind), count);
            var headerBlock = new TextBlock
            {
                Text = text,
                FontSize = 12,
                FontWeight = FontWeights.SemiBold,
                Foreground = Muted,
                Margin = new Thickness(2, 10, 2, 2)
            };
            headerBlock.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            AutomationProperties.SetName(headerBlock, text);
            rows.Children.Add(headerBlock);
        }

        private void AddMultiInterfaceInstanceDetails(StackPanel details, LocalAgentDescriptor agent, bool isInstanceAware)
        {
            if (details == null || agent == null) return;

            string isoRoot = agent.ProfileHome;
            if (!string.IsNullOrEmpty(isoRoot))
            {
                var isoText = new TextBlock
                {
                    Text = I18n.F("mi.isolation_root_fmt", isoRoot),
                    FontSize = 11,
                    Foreground = Muted,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 3, 0, 0)
                };
                isoText.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
                details.Children.Add(isoText);
            }

            var actions = new WrapPanel { Margin = new Thickness(0, 6, 0, 0) };
            if (!agent.IsProfileBound)
            {
                var bindBtn = new Button
                {
                    Content = I18n.T("mi.bind_dir"),
                    FontSize = 12,
                    Padding = new Thickness(10, 4, 10, 4),
                    Margin = new Thickness(0, 4, 8, 0),
                    HorizontalAlignment = HorizontalAlignment.Left
                };
                Style smallStyle = window.TryFindResource("SmallActionButton") as Style;
                if (smallStyle != null) bindBtn.Style = smallStyle;
                AutomationProperties.SetName(bindBtn, I18n.T("mi.bind_dir") + " " + agent.DisplayLabel);
                bindBtn.Click += delegate { HandleBindInstanceDirectory(agent); };
                actions.Children.Add(bindBtn);
                details.Children.Add(actions);
                return;
            }

            if (agent.Kind != LocalAgentKind.Dsh)
            {
                var resetBtn = new Button
                {
                    Content = I18n.T("mi.reset_cred"),
                    FontSize = 12,
                    Padding = new Thickness(10, 4, 10, 4),
                    Margin = new Thickness(0, 4, 8, 0),
                    HorizontalAlignment = HorizontalAlignment.Left
                };
                Style smallStyle = window.TryFindResource("SmallActionButton") as Style;
                if (smallStyle != null) resetBtn.Style = smallStyle;
                AutomationProperties.SetName(resetBtn, I18n.T("mi.reset_cred") + " " + agent.DisplayLabel);
                resetBtn.Click += delegate { HandleResetInstanceCredential(agent); };
                actions.Children.Add(resetBtn);
            }
            if (agent.Kind != LocalAgentKind.Dsh && !agent.IsDefaultInstance && !agent.IsRunning)
            {
                var removeBtn = new Button
                {
                    Content = I18n.T("mi.remove_record"),
                    FontSize = 12,
                    Padding = new Thickness(10, 4, 10, 4),
                    Margin = new Thickness(0, 4, 8, 0),
                    HorizontalAlignment = HorizontalAlignment.Left
                };
                Style removeStyle = window.TryFindResource("SmallActionButton") as Style;
                if (removeStyle != null) removeBtn.Style = removeStyle;
                AutomationProperties.SetName(removeBtn, I18n.T("mi.remove_record") + " " + agent.DisplayLabel);
                removeBtn.Click += delegate { HandleRemoveInstanceRecord(agent); };
                actions.Children.Add(removeBtn);
            }
            if (actions.Children.Count > 0) details.Children.Add(actions);
        }

        private void HandleBindInstanceDirectory(LocalAgentDescriptor agent)
        {
            if (agent == null || closing) return;
            using (var dlg = new WinForms.FolderBrowserDialog())
            {
                dlg.Description = I18n.T("mi.bind_dir");
                dlg.ShowNewFolderButton = false;
                string start = !string.IsNullOrEmpty(agent.ProfileHome) && Directory.Exists(agent.ProfileHome)
                    ? agent.ProfileHome
                    : Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                if (Directory.Exists(start)) dlg.SelectedPath = start;
                if (dlg.ShowDialog() != WinForms.DialogResult.OK) return;

                try
                {
                    bool ok;
                    if (agent.Kind == LocalAgentKind.Antigravity)
                    {
                        ok = LocalAgentConnector.BindAntigravityInstanceDirectory(
                            dlg.SelectedPath, agent.UserDataDir, agent.DisplayName);
                    }
                    else
                    {
                        var bound = LocalAgentConnector.RegisterManualInstance(
                            agent.Kind, dlg.SelectedPath, agent.DisplayName);
                        ok = bound != null;
                    }
                    if (!ok)
                    {
                        ShowLocalAgentFeedback(I18n.T("mi.add_instance_invalid_path"), SemanticTone.Error);
                        return;
                    }
                    RefreshLocalAgents(true);
                    ShowLocalAgentFeedback(I18n.F("mi.bind_dir_ok", agent.DisplayLabel), SemanticTone.Ok);
                }
                catch (Exception ex)
                {
                    ShowLocalAgentFeedback(I18n.F("agent.write_failed", agent.DisplayLabel, ex.Message), SemanticTone.Error);
                }
            }
        }

        private void HandleResetInstanceCredential(LocalAgentDescriptor agent)
        {
            if (agent == null || closing) return;
            var confirm = MessageBox.Show(
                window,
                I18n.F("mi.reset_cred_confirm", agent.DisplayLabel),
                I18n.T("mi.reset_cred"),
                MessageBoxButton.OKCancel,
                MessageBoxImage.Warning,
                MessageBoxResult.Cancel);
            if (confirm != MessageBoxResult.OK) return;

            bool configured = agent.State == LocalAgentConfigState.Connected ||
                agent.State == LocalAgentConfigState.ConfiguredUnverified;
            if (configured && agent.DetectedTransport == LocalAgentTransport.LocalHttp)
            {
                MessageBox.Show(window, I18n.T("mi.reset_cred_http_hint"), I18n.T("mi.reset_cred"),
                    MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            var spec = AgentRegistry.Find(agent.Kind);
            string kindSlug = agent.Kind == LocalAgentKind.Antigravity
                ? "antigravity"
                : (spec != null ? spec.KindSlug : "");
            string fp = agent.ProfileFingerprint;

            if (configured && agent.DetectedTransport == LocalAgentTransport.Stdio)
            {
                string backupDir = LocalAgentConnector.DefaultBackupDir();
                var dis = LocalAgentConnector.DisableAgent(agent, backupDir);
                if (!dis.Ok)
                {
                    ShowLocalAgentFeedback(I18n.F("agent.write_failed", agent.DisplayLabel, dis.Message), SemanticTone.Error);
                    RenderLocalAgentRows();
                    return;
                }
                if (!string.IsNullOrEmpty(kindSlug) && !string.IsNullOrEmpty(fp))
                    LocalAgentConnector.DeleteInstanceSecretFile(kindSlug, fp);
                LocalAgentConnector.ClearPersistedVerification(agent.Id);

                string uvx = LocalAgentConnector.ResolveUvxAbsolutePath();
                var en = LocalAgentConnector.EnableAgent(agent, LocalAgentTransport.Stdio, uvx, null, null, backupDir);
                LocalAgentConnector.ClearPersistedVerification(agent.Id);
                LocalAgentConnector.RefreshAgentConfigState(agent);
                RefreshLocalAgents(true);
                RenderLocalAgentRows();
                if (!en.Ok)
                {
                    ShowLocalAgentFeedback(I18n.F("agent.write_failed", agent.DisplayLabel, en.Message), SemanticTone.Error);
                    return;
                }
                ShowLocalAgentFeedback(I18n.F("mi.reset_cred_ok", agent.DisplayLabel), SemanticTone.Ok);
                return;
            }

            if (!string.IsNullOrEmpty(kindSlug) && !string.IsNullOrEmpty(fp))
                LocalAgentConnector.DeleteInstanceSecretFile(kindSlug, fp);
            LocalAgentConnector.ClearPersistedVerification(agent.Id);
            ShowLocalAgentFeedback(I18n.F("mi.reset_cred_idle", agent.DisplayLabel), SemanticTone.Ok);
        }

        private void HandleRemoveInstanceRecord(LocalAgentDescriptor agent)
        {
            if (agent == null || closing || !agent.IsProfileBound || agent.IsDefaultInstance ||
                agent.Kind == LocalAgentKind.Dsh || agent.IsRunning)
                return;
            LocalAgentConnector.RefreshAgentConfigState(agent);
            bool configured = agent.State == LocalAgentConfigState.Connected ||
                agent.State == LocalAgentConfigState.ConfiguredUnverified;
            if (configured)
            {
                MessageBox.Show(window, I18n.F("mi.remove_record_configured_hint", agent.DisplayLabel),
                    I18n.T("mi.remove_record"), MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            var confirm = MessageBox.Show(
                window,
                I18n.F("mi.remove_record_confirm", agent.DisplayLabel),
                I18n.T("mi.remove_record"),
                MessageBoxButton.OKCancel,
                MessageBoxImage.Warning,
                MessageBoxResult.Cancel);
            if (confirm != MessageBoxResult.OK) return;

            bool removed = LocalAgentConnector.RemoveInstanceRecord(agent);
            RefreshLocalAgents(true);
            RenderLocalAgentRows();
            if (removed)
            {
                ShowLocalAgentFeedback(I18n.F("mi.remove_record_ok", agent.DisplayLabel), SemanticTone.Ok);
            }
            else
            {
                ShowLocalAgentFeedback(I18n.T("mi.remove_record_failed"), SemanticTone.Error);
            }
        }

        private void ShowAddInstanceDirectoryDialog()
        {
            if (closing) return;
            var candidates = new List<LocalAgentKind>();
            foreach (var spec in AgentRegistry.All)
            {
                if (spec == null || !spec.SupportsManualAdd || spec.Kind == LocalAgentKind.Dsh ||
                    spec.Kind == LocalAgentKind.Antigravity || !AgentRegistry.IsSupportedInstanceSlug(spec.KindSlug))
                    continue;
                candidates.Add(spec.Kind);
            }
            if (candidates.Count == 0) return;

            var dlg = new Window
            {
                Owner = window,
                Title = I18n.T("mi.add_instance_title"),
                Width = 540,
                SizeToContent = SizeToContent.Height,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                ResizeMode = ResizeMode.NoResize
            };
            dlg.SetResourceReference(Window.BackgroundProperty, "Paper");

            var root = new StackPanel { Margin = new Thickness(18) };
            root.Children.Add(MakeMiDialogLabel(I18n.T("mi.add_instance_kind")));
            var kindCombo = new ComboBox { MinHeight = 32, Margin = new Thickness(0, 4, 0, 10) };
            foreach (var kind in candidates)
                kindCombo.Items.Add(new ComboBoxItem { Content = AgentKindLabel(kind), Tag = kind });
            kindCombo.SelectedIndex = 0;
            root.Children.Add(kindCombo);

            root.Children.Add(MakeMiDialogLabel(I18n.T("mi.add_instance_alias")));
            var aliasBox = new TextBox
            {
                MaxLength = 64,
                MinHeight = 32,
                Padding = new Thickness(8, 5, 8, 5),
                Margin = new Thickness(0, 4, 0, 10)
            };
            root.Children.Add(aliasBox);

            root.Children.Add(MakeMiDialogLabel(I18n.T("mi.add_instance_path")));
            var pathGrid = new Grid { Margin = new Thickness(0, 4, 0, 8) };
            pathGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            pathGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var pathBox = new TextBox { MinHeight = 32, Padding = new Thickness(8, 5, 8, 5) };
            Grid.SetColumn(pathBox, 0);
            pathGrid.Children.Add(pathBox);
            var browseBtn = new Button
            {
                Content = I18n.T("mi.add_instance_browse"),
                Padding = new Thickness(10, 4, 10, 4),
                Margin = new Thickness(8, 0, 0, 0)
            };
            Style smallStyle = window.TryFindResource("SmallActionButton") as Style;
            if (smallStyle != null) browseBtn.Style = smallStyle;
            Grid.SetColumn(browseBtn, 1);
            pathGrid.Children.Add(browseBtn);
            browseBtn.Click += delegate
            {
                using (var folderDlg = new WinForms.FolderBrowserDialog())
                {
                    folderDlg.Description = I18n.T("mi.add_instance_path");
                    if (Directory.Exists(pathBox.Text)) folderDlg.SelectedPath = pathBox.Text;
                    if (folderDlg.ShowDialog() == WinForms.DialogResult.OK)
                        pathBox.Text = folderDlg.SelectedPath;
                }
            };
            root.Children.Add(pathGrid);

            var hint = new TextBlock
            {
                Text = I18n.T("mi.add_instance_hint"),
                FontSize = 12,
                Foreground = Muted,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 0, 0, 12)
            };
            hint.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            root.Children.Add(hint);

            LocalAgentDescriptor created = null;
            string errorText = null;
            var btnRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            var okBtn = new Button
            {
                Content = I18n.T("mi.add_instance_confirm_ok"),
                MinWidth = 88,
                Padding = new Thickness(12, 6, 12, 6),
                Margin = new Thickness(0, 0, 8, 0),
                IsDefault = true
            };
            var cancelBtn = new Button
            {
                Content = I18n.T("mi.dialog_cancel"),
                MinWidth = 80,
                Padding = new Thickness(12, 6, 12, 6),
                IsCancel = true
            };
            if (smallStyle != null)
            {
                okBtn.Style = smallStyle;
                cancelBtn.Style = smallStyle;
            }
            okBtn.Click += delegate
            {
                string path = (pathBox.Text ?? "").Trim();
                string alias = (aliasBox.Text ?? "").Trim();
                if (path.Length == 0 || !Directory.Exists(path))
                {
                    MessageBox.Show(dlg, I18n.T("mi.add_instance_invalid_path"), dlg.Title,
                        MessageBoxButton.OK, MessageBoxImage.Warning);
                    return;
                }
                var selectedItem = kindCombo.SelectedItem as ComboBoxItem;
                if (selectedItem == null) return;
                var kind = (LocalAgentKind)selectedItem.Tag;
                try
                {
                    created = LocalAgentConnector.RegisterManualInstance(kind, path, alias);
                    errorText = null;
                    dlg.DialogResult = true;
                    dlg.Close();
                }
                catch (Exception ex)
                {
                    errorText = ex.Message;
                    MessageBox.Show(dlg, ex.Message, dlg.Title, MessageBoxButton.OK, MessageBoxImage.Warning);
                }
            };
            btnRow.Children.Add(okBtn);
            btnRow.Children.Add(cancelBtn);
            root.Children.Add(btnRow);
            dlg.Content = root;
            if (dlg.ShowDialog() == true && created != null)
            {
                RefreshLocalAgents(true);
                expandedAgentRows.Add(created.Id);
                RenderLocalAgentRows();
                ShowLocalAgentFeedback(I18n.F("mi.add_instance_ok", created.DisplayLabel), SemanticTone.Ok);
            }
            else if (errorText != null)
            {
                ShowLocalAgentFeedback(I18n.F("agent.write_failed", I18n.T("mi.add_instance_title"), errorText), SemanticTone.Error);
            }
        }

        private TextBlock MakeMiDialogLabel(string text)
        {
            return new TextBlock { Text = text, FontSize = 12, FontWeight = FontWeights.SemiBold };
        }
    }
}
