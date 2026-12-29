using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        private string selectedMainFp = "";
        private string selectedPeerFp = "";
        private string selectedMatrixTypeFilter = "";
        private bool miPresetFilterWired;
        private bool miRestoringPresetSelection;

        private void EnsureMultiInterfacePresetFilterWired()
        {
            if (miPresetFilterWired) return;
            var typeCombo = Find<ComboBox>("MatrixTypeFilterCombo");
            var onlyToggle = Find<CheckBox>("MatrixOnlyFilteredToggle");
            var clearBtn = Find<Button>("MatrixClearSubsetButton");
            var label = Find<TextBlock>("MatrixTypeFilterLabel");
            if (typeCombo == null || onlyToggle == null || clearBtn == null)
                return;
            if (label != null) label.Text = I18n.T("mi.type_filter_label");
            onlyToggle.Content = I18n.T("mi.only_filtered");
            clearBtn.Content = I18n.T("mi.clear_subset_button");
            AutomationProperties.SetName(typeCombo, I18n.T("mi.type_filter_label"));
            AutomationProperties.SetName(clearBtn, I18n.T("mi.clear_subset_button"));
            if (miPresetFilterWired) return;
            miPresetFilterWired = true;

            typeCombo.DropDownClosed += delegate { FlushDeferredCollabMatrix(); };
            typeCombo.SelectionChanged += delegate
            {
                if (miRestoringPresetSelection) return;
                string tag = SelectedComboTag(typeCombo);
                if (selectedMatrixTypeFilter == tag) return;
                selectedMatrixTypeFilter = tag;
                lastCollabMatrixSig = null;
                RenderCollabMatrix(lastInteropSnapshot);
            };
            onlyToggle.Checked += delegate
            {
                if (miRestoringPresetSelection) return;
                lastCollabMatrixSig = null;
                RenderCollabMatrix(lastInteropSnapshot);
            };
            onlyToggle.Unchecked += delegate
            {
                if (miRestoringPresetSelection) return;
                lastCollabMatrixSig = null;
                RenderCollabMatrix(lastInteropSnapshot);
            };
            clearBtn.Click += delegate { HandleMatrixClearSubset(); };
            RefreshClearSubsetButton();
        }

        private static string SelectedComboTag(ComboBox combo)
        {
            if (combo == null) return "";
            var item = combo.SelectedItem as ComboBoxItem;
            return item != null && item.Tag != null ? Convert.ToString(item.Tag) : "";
        }

        private static void RestoreComboByTag(ComboBox combo, string fp)
        {
            if (combo == null || string.IsNullOrEmpty(fp)) return;
            for (int i = 0; i < combo.Items.Count; i++)
            {
                var item = combo.Items[i] as ComboBoxItem;
                if (item != null && Convert.ToString(item.Tag) == fp)
                {
                    combo.SelectedIndex = i;
                    return;
                }
            }
        }

        private static void RegisterPresetComboForFreeze(List<ComboBox> combos, ComboBox combo)
        {
            if (combos == null || combo == null) return;
            if (!combos.Contains(combo)) combos.Add(combo);
        }

        private void PopulatePresetNodes(Dictionary<string, object> snapshot, List<string> allNodes,
            Dictionary<string, string> names, List<string> visibleFps, ComboBox first, ComboBox second)
        {
            lastInteropSnapshot = snapshot;
            EnsureMultiInterfacePresetFilterWired();
            var typeCombo = Find<ComboBox>("MatrixTypeFilterCombo");
            var typeCounts = new SortedSet<string>(StringComparer.Ordinal);
            var rawNodes = JsonArray(snapshot, "nodes") ?? new object[0];

            foreach (var obj in rawNodes)
            {
                var n = obj as Dictionary<string, object>;
                if (n == null) continue;
                string ct = JsonString(n, "client_type");
                if (!string.IsNullOrEmpty(ct)) typeCounts.Add(ct);
            }

            miRestoringPresetSelection = true;
            try
            {
                if (typeCombo != null)
                {
                    typeCombo.Items.Clear();
                    typeCombo.Items.Add(new ComboBoxItem { Content = I18n.T("mi.all_types"), Tag = "" });
                    foreach (string ct in typeCounts)
                        typeCombo.Items.Add(new ComboBoxItem { Content = TypeBadgeForClientType(ct), Tag = ct });
                    int typeIdx = 0;
                    for (int i = 0; i < typeCombo.Items.Count; i++)
                    {
                        var item = typeCombo.Items[i] as ComboBoxItem;
                        if (item != null && Convert.ToString(item.Tag) == selectedMatrixTypeFilter)
                        {
                            typeIdx = i;
                            break;
                        }
                    }
                    typeCombo.SelectedIndex = typeIdx;
                    RegisterPresetComboForFreeze(collabMatrixCombos, typeCombo);
                }

                foreach (var obj in rawNodes)
                {
                    var n = obj as Dictionary<string, object>;
                    if (n == null) continue;
                    string fp = JsonString(n, "fingerprint");
                    if (string.IsNullOrEmpty(fp)) continue;
                    allNodes.Add(fp);
                    names[fp] = FormatCollabNodeLabel(n);
                    string ct = JsonString(n, "client_type");
                    if (string.IsNullOrEmpty(selectedMatrixTypeFilter) || ct == selectedMatrixTypeFilter)
                        visibleFps.Add(fp);
                }

                foreach (string fp in visibleFps)
                {
                    var n = FindNodeInSnapshot(snapshot, fp);
                    var ci1 = new ComboBoxItem { Content = names[fp], Tag = fp };
                    var ci2 = new ComboBoxItem { Content = names[fp], Tag = fp };
                    if (n != null && JsonBool(n, "is_stale"))
                    {
                        ci1.Foreground = Muted;
                        ci2.Foreground = Muted;
                        ci1.ToolTip = I18n.T("mi.stale_badge");
                        ci2.ToolTip = I18n.T("mi.stale_badge");
                    }
                    first.Items.Add(ci1);
                    second.Items.Add(ci2);
                }

                RestoreComboByTag(first, selectedMainFp);
                RestoreComboByTag(second, selectedPeerFp);
                if (first.SelectedIndex < 0 && first.Items.Count > 0) first.SelectedIndex = 0;
                if (second.SelectedIndex < 0 && second.Items.Count > 1) second.SelectedIndex = 1;
                string curMain = SelectedComboTag(first);
                string curPeer = SelectedComboTag(second);
                if (curMain.Length > 0) selectedMainFp = curMain;
                if (curPeer.Length > 0) selectedPeerFp = curPeer;
            }
            finally
            {
                miRestoringPresetSelection = false;
            }

            first.SelectionChanged += delegate
            {
                if (miRestoringPresetSelection) return;
                string fp = SelectedComboTag(first);
                if (fp.Length > 0) selectedMainFp = fp;
                RefreshClearSubsetButton();
            };
            second.SelectionChanged += delegate
            {
                if (miRestoringPresetSelection) return;
                string fp = SelectedComboTag(second);
                if (fp.Length > 0) selectedPeerFp = fp;
                RefreshClearSubsetButton();
            };
            first.DropDownClosed += delegate { FlushDeferredCollabMatrix(); };
            second.DropDownClosed += delegate { FlushDeferredCollabMatrix(); };
            RefreshClearSubsetButton();

            // Bug #15: protect first/second preset dropdowns from background polling rebuilds.
            RegisterPresetComboForFreeze(collabMatrixCombos, first);
            RegisterPresetComboForFreeze(collabMatrixCombos, second);
        }

        private static Dictionary<string, object> FindNodeInSnapshot(Dictionary<string, object> snapshot, string fp)
        {
            if (snapshot == null) return null;
            foreach (var obj in JsonArray(snapshot, "nodes") ?? new object[0])
            {
                var n = obj as Dictionary<string, object>;
                if (n != null && JsonString(n, "fingerprint") == fp) return n;
            }
            return null;
        }

        private List<string> GetEffectivePresetScope(List<string> allNodes, out bool onlyFiltered)
        {
            var cb = Find<CheckBox>("MatrixOnlyFilteredToggle");
            onlyFiltered = cb != null && cb.IsChecked == true;
            if (!onlyFiltered) return new List<string>(allNodes);

            var visible = new List<string>();
            foreach (var obj in (lastInteropSnapshot != null ? JsonArray(lastInteropSnapshot, "nodes") : null) ?? new object[0])
            {
                var n = obj as Dictionary<string, object>;
                if (n == null) continue;
                string fp = JsonString(n, "fingerprint");
                if (string.IsNullOrEmpty(fp)) continue;
                string ct = JsonString(n, "client_type");
                if (string.IsNullOrEmpty(selectedMatrixTypeFilter) || ct == selectedMatrixTypeFilter)
                    visible.Add(fp);
            }
            return visible;
        }

        private bool ValidatePresetScopeForAction(string action, List<string> scopeFps, string a, string b, bool onlyFiltered)
        {
            if (action == "lock" || action == "unlock") return true;
            if (!onlyFiltered) return true;
            if (scopeFps == null || scopeFps.Count < 2)
            {
                ShowCollabFeedback(I18n.T("mi.subset_too_small"), SemanticTone.Warn);
                return false;
            }
            var set = new HashSet<string>(scopeFps, StringComparer.Ordinal);
            if ((action == "star" || action == "out" || action == "pair") && !set.Contains(a)) return ScopeSelectWarn();
            if (action == "pair" && !set.Contains(b)) return ScopeSelectWarn();
            return true;
        }

        private bool ScopeSelectWarn()
        {
            ShowCollabFeedback(I18n.T("mi.select_in_scope"), SemanticTone.Warn);
            return false;
        }

        private static string[] SortedStringArray(List<string> source)
        {
            var arr = source.ToArray();
            Array.Sort(arr, StringComparer.Ordinal);
            return arr;
        }

        private static string BuildPresetScopeSummary(string action, int totalNodes, int scopeCount, bool onlyFiltered, int affectedCount)
        {
            if (action == "lock" || action == "unlock")
                return "\n" + I18n.T("mi.preset_global_toggle_note");
            if (onlyFiltered)
                return "\n" + I18n.F("mi.preset_scope_filtered_fmt", scopeCount, affectedCount);
            return "\n" + I18n.F("mi.preset_scope_global_fmt", totalNodes, affectedCount);
        }

        private static string TypeBadgeForClientType(string clientType)
        {
            string key = (clientType ?? "").Trim().ToLowerInvariant();
            switch (key)
            {
                case "codex": return "Codex";
                case "cursor": return "Cursor";
                case "claude":
                case "claude-code": return "Claude Code";
                case "antigravity": return "Antigravity";
                case "windsurf": return "Windsurf";
                case "gemini":
                case "gemini-cli": return "Gemini CLI";
                case "vscode": return "VS Code";
                case "opencode": return "OpenCode";
                case "qoder": return "Qoder";
                case "qoder-cn":
                case "qoder_cn": return "Qoder CN";
                case "trae": return "Trae";
                case "trae-cn":
                case "trae_cn": return "Trae CN";
                case "kimi":
                case "kimi-code":
                case "kimi_code": return "Kimi Code";
                case "continue": return "Continue";
                case "codebuddy": return "CodeBuddy";
                case "workbuddy": return "WorkBuddy";
                case "cline": return "Cline";
                case "zed": return "Zed";
                case "roo-code":
                case "roo_code": return "Roo Code";
                case "gemini_web": return "Gemini Web";
                case "oauth": return "OAuth";
                default: return string.IsNullOrEmpty(clientType) ? "Agent" : clientType;
            }
        }

        private static string TransportBadge(Dictionary<string, object> n)
        {
            string tk = JsonString(n, "transport_kind");
            switch (tk)
            {
                case "stdio": return "Stdio";
                case "local_http": return "HTTP";
                case "oauth": return "OAuth";
                case "remote": return "Remote";
                default: return string.IsNullOrEmpty(tk) ? "HTTP" : tk;
            }
        }

        private static string TypeAndTransportText(Dictionary<string, object> n)
        {
            return TypeBadgeForClientType(JsonString(n, "client_type")) + " · " + TransportBadge(n);
        }

        private static string FormatCollabNodeLabel(Dictionary<string, object> n)
        {
            if (n == null) return "";
            return JsonString(n, "display_name") + " · " + TypeAndTransportText(n) + " · " + ShortFp(JsonString(n, "fingerprint"));
        }

        private Brush NodeHeaderBrush(Dictionary<string, object> n, Brush normal)
        {
            return n != null && JsonBool(n, "is_stale") ? Muted : normal;
        }

        private bool HasInflightMessagesForNode(Dictionary<string, object> interop, string fp)
        {
            if (interop == null || string.IsNullOrEmpty(fp)) return false;
            foreach (var obj in JsonArray(interop, "messages") ?? new object[0])
            {
                var m = obj as Dictionary<string, object>;
                if (m == null) continue;
                string st = JsonString(m, "delivery_status");
                if (st != "queued" && st != "delivered" && st != "in_progress") continue;
                if (JsonString(m, "from_fp") == fp || JsonString(m, "to_fp") == fp) return true;
            }
            return false;
        }

        private Button CreateStalePruneButton(Dictionary<string, object> interop, Dictionary<string, object> n, string fp)
        {
            bool inflight = HasInflightMessagesForNode(interop, fp);
            var btn = new Button
            {
                Content = I18n.T("mi.prune_stale_node"),
                FontSize = 10,
                Padding = new Thickness(6, 2, 6, 2),
                Margin = new Thickness(0, 4, 8, 0),
                HorizontalAlignment = HorizontalAlignment.Left,
                IsEnabled = !inflight,
                ToolTip = I18n.T(inflight ? "mi.prune_stale_has_inflight" : "mi.prune_stale_node")
            };
            Style smallStyle = window.TryFindResource("SmallActionButton") as Style;
            if (smallStyle != null) btn.Style = smallStyle;
            AutomationProperties.SetName(btn, I18n.T("mi.prune_stale_node") + " " + JsonString(n, "display_name"));
            string nameCopy = JsonString(n, "display_name");
            btn.Click += delegate { ConfirmAndPruneStaleNode(fp, nameCopy); };
            return btn;
        }

        private void ConfirmAndPruneStaleNode(string fp, string displayName)
        {
            if (string.IsNullOrEmpty(fp)) return;
            var ans = MessageBox.Show(
                window,
                I18n.F("mi.prune_stale_confirm", displayName, ShortFp(fp)),
                I18n.T("mi.prune_stale_title"),
                MessageBoxButton.OKCancel,
                MessageBoxImage.Warning,
                MessageBoxResult.Cancel);
            if (ans != MessageBoxResult.OK) return;
            SendInteropAdminPost("/_hub/admin/interop/node/prune",
                new Dictionary<string, object> { { "fingerprint", fp } },
                I18n.F("mi.prune_stale_ok", displayName));
        }

        private void HandleMatrixClearSubset()
        {
            if (lastInteropSnapshot == null) return;
            var allFps = new List<string>();
            var labels = new Dictionary<string, string>();
            foreach (var obj in JsonArray(lastInteropSnapshot, "nodes") ?? new object[0])
            {
                var n = obj as Dictionary<string, object>;
                if (n == null) continue;
                string fp = JsonString(n, "fingerprint");
                if (string.IsNullOrEmpty(fp)) continue;
                allFps.Add(fp);
                labels[fp] = JsonString(n, "display_name") + " (" + ShortFp(fp) + ")";
            }

            bool onlyFiltered;
            List<string> scope = GetEffectivePresetScope(allFps, out onlyFiltered);
            if (!onlyFiltered && !string.IsNullOrEmpty(selectedMainFp) && !string.IsNullOrEmpty(selectedPeerFp) &&
                selectedMainFp != selectedPeerFp && allFps.Contains(selectedMainFp) && allFps.Contains(selectedPeerFp))
            {
                scope = new List<string> { selectedMainFp, selectedPeerFp };
            }
            if (scope.Count < 2)
            {
                ShowCollabFeedback(I18n.T("mi.subset_too_small"), SemanticTone.Warn);
                return;
            }

            var scopeSet = new HashSet<string>(scope, StringComparer.Ordinal);
            var edgeLines = new List<string>();
            foreach (var obj in JsonArray(lastInteropSnapshot, "matrix") ?? new object[0])
            {
                var m = obj as Dictionary<string, object>;
                if (m == null || JsonString(m, "level") == "off") continue;
                string src = JsonString(m, "commander_fp");
                string dst = JsonString(m, "target_fp");
                if (!scopeSet.Contains(src) && !scopeSet.Contains(dst)) continue;
                string ls = labels.ContainsKey(src) ? labels[src] : ShortFp(src);
                string ld = labels.ContainsKey(dst) ? labels[dst] : ShortFp(dst);
                edgeLines.Add(ls + " → " + ld);
            }

            int showCount = Math.Min(12, edgeLines.Count);
            string detailsText = showCount > 0 ? string.Join("\n", edgeLines.GetRange(0, showCount).ToArray()) : "—";
            if (edgeLines.Count > showCount) detailsText += "\n…";
            var ans = MessageBox.Show(
                window,
                I18n.F("mi.clear_subset_confirm", edgeLines.Count, scope.Count, detailsText),
                I18n.T("mi.clear_subset_title"),
                MessageBoxButton.OKCancel,
                MessageBoxImage.Warning,
                MessageBoxResult.Cancel);
            if (ans != MessageBoxResult.OK) return;

            SendInteropAdminPost("/_hub/admin/interop/matrix/preset", new Dictionary<string, object>
            {
                { "preset", "clear_subset" },
                { "revision", JsonLong(lastInteropSnapshot, "matrix_revision") },
                { "nodes", SortedStringArray(allFps) },
                { "selected_nodes", SortedStringArray(scope) }
            }, I18n.T("collab.saved_ok"));
        }

        // Optimization-6: keep "clear subset" disabled until a real local scope is selected,
        // so an empty selection can never silently fall back to a global clear.
        private void RefreshClearSubsetButton()
        {
            var clearBtn = Find<Button>("MatrixClearSubsetButton");
            if (clearBtn == null) return;
            bool enabled = false;
            if (lastInteropSnapshot != null)
            {
                var allFps = new List<string>();
                foreach (var obj in JsonArray(lastInteropSnapshot, "nodes") ?? new object[0])
                {
                    var n = obj as Dictionary<string, object>;
                    if (n == null) continue;
                    string fp = JsonString(n, "fingerprint");
                    if (!string.IsNullOrEmpty(fp)) allFps.Add(fp);
                }
                bool onlyFiltered;
                List<string> scope = GetEffectivePresetScope(allFps, out onlyFiltered);
                bool hasPair = !string.IsNullOrEmpty(selectedMainFp) && !string.IsNullOrEmpty(selectedPeerFp)
                    && selectedMainFp != selectedPeerFp && allFps.Contains(selectedMainFp) && allFps.Contains(selectedPeerFp);
                enabled = onlyFiltered ? scope.Count >= 2 : hasPair;
            }
            clearBtn.IsEnabled = enabled;
            clearBtn.ToolTip = I18n.T(enabled ? "mi.clear_subset_button" : "mi.clear_subset_need_selection");
        }
    }
}
