using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        [DllImport("user32.dll", EntryPoint = "RegisterHotKey", SetLastError = true)]
        private static extern bool StopHotkeyRegister(IntPtr hwnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", EntryPoint = "UnregisterHotKey", SetLastError = true)]
        private static extern bool StopHotkeyUnregister(IntPtr hwnd, int id);

        private const uint ShModAlt = 0x0001;
        private const uint ShModControl = 0x0002;
        private const uint ShModShift = 0x0004;
        private const uint ShModWin = 0x0008;
        private const uint ShModNoRepeat = 0x4000;
        private const uint ShDefaultVk = 0x1B;
        private const uint ShDefaultMods = ShModNoRepeat;
        private const string ShDefaultLabel = "Esc";
        private const int ShProbeId = 0x5354;

        private static readonly string[] ShPresets = new string[] {
            "Esc",
            "Pause",
            "F12",
            "Ctrl+Shift+Esc",
            "Ctrl+Alt+S",
            "Alt+F12",
            "Ctrl+Shift+P"
        };

        private Border stopHotkeyCard;
        private TextBlock stopHotkeyCurrentText;
        private ComboBox stopHotkeyPreset;
        private Button stopHotkeyCaptureBtn;
        private Button stopHotkeySaveBtn;
        private Button stopHotkeyForceBtn;
        private Button stopHotkeyResetBtn;
        private Border stopHotkeyStatusBanner;
        private TextBlock stopHotkeyStatusText;
        private bool stopHotkeyCapturing;
        private bool stopHotkeyInitialized;
        private uint stopHotkeyPendingMods = ShDefaultMods;
        private uint stopHotkeyPendingVk = ShDefaultVk;
        private string stopHotkeyPendingLabel = ShDefaultLabel;

        // Optional probe delegate override for automated runtime tests (null = real Win32 probe).
        private Func<uint, uint, bool> stopHotkeyWin32ProbeOverride;

        private void InitializeStopHotkeySettings()
        {
            if (stopHotkeyInitialized) return;
            try
            {
                var page = Find<StackPanel>("SettingsAdvancedPage");
                if (page == null) return;

                LoadStopHotkeyConfig(out stopHotkeyPendingMods, out stopHotkeyPendingVk, out stopHotkeyPendingLabel);

                stopHotkeyCard = new Border {
                    Name = "StopHotkeySettingsCard",
                    Margin = new Thickness(0, 0, 0, 14),
                    Padding = new Thickness(20, 16, 20, 16),
                    CornerRadius = new CornerRadius(10),
                    BorderThickness = new Thickness(1),
                    BorderBrush = TryResBrush("Line", "#2A3A32"),
                    Background = TryResBrush("Paper", "#13261E")
                };

                var cardStyle = window != null ? window.TryFindResource("SectionCard") as Style : null;
                if (cardStyle != null) stopHotkeyCard.Style = cardStyle;

                var stack = new StackPanel();
                stopHotkeyCard.Child = stack;

                var heading = new TextBlock {
                    Text = UiStr("stop_hotkey.heading", "紧急停止快捷键（默认 Esc）"),
                    FontSize = 15,
                    FontWeight = FontWeights.SemiBold,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 0, 0, 6)
                };
                stack.Children.Add(heading);

                stopHotkeyCurrentText = new TextBlock {
                    Text = UiFmt("stop_hotkey.current_fmt", "当前已保存停止键：{0}（修改后重启服务生效）", stopHotkeyPendingLabel),
                    FontSize = 12,
                    Opacity = 0.85,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 0, 0, 10)
                };
                stack.Children.Add(stopHotkeyCurrentText);

                var row = new WrapPanel { Margin = new Thickness(0, 0, 0, 10) };
                stopHotkeyPreset = new ComboBox {
                    MinWidth = 170,
                    MinHeight = 32,
                    Padding = new Thickness(8, 4, 8, 4),
                    Margin = new Thickness(0, 0, 8, 6)
                };
                for (int i = 0; i < ShPresets.Length; i++)
                    stopHotkeyPreset.Items.Add(ShPresets[i]);
                SelectStopHotkeyPresetLabel(stopHotkeyPendingLabel);
                stopHotkeyPreset.SelectionChanged += delegate(object s, SelectionChangedEventArgs e) {
                    if (stopHotkeyPreset.SelectedItem == null) return;
                    string spec = Convert.ToString(stopHotkeyPreset.SelectedItem);
                    uint pm;
                    uint pv;
                    string pl;
                    if (TryParseStopHotkey(spec, out pm, out pv, out pl))
                    {
                        stopHotkeyPendingMods = pm;
                        stopHotkeyPendingVk = pv;
                        stopHotkeyPendingLabel = pl;
                        UpdateStopHotkeyConflictPreview();
                    }
                };
                row.Children.Add(stopHotkeyPreset);

                stopHotkeyCaptureBtn = new Button {
                    Content = UiStr("stop_hotkey.record_btn", "按下录制新键"),
                    MinHeight = 32,
                    Padding = new Thickness(12, 4, 12, 4),
                    Margin = new Thickness(0, 0, 8, 6)
                };
                stopHotkeyCaptureBtn.Click += delegate(object s, RoutedEventArgs e) {
                    stopHotkeyCapturing = !stopHotkeyCapturing;
                    stopHotkeyCaptureBtn.Content = stopHotkeyCapturing
                        ? UiStr("stop_hotkey.recording_btn", "请按键…")
                        : UiStr("stop_hotkey.record_btn", "按下录制新键");
                    if (stopHotkeyCapturing && window != null) window.Focus();
                };
                row.Children.Add(stopHotkeyCaptureBtn);

                stopHotkeySaveBtn = new Button {
                    Content = UiStr("stop_hotkey.save_btn", "保存停止键"),
                    MinHeight = 32,
                    Padding = new Thickness(12, 4, 12, 4),
                    Margin = new Thickness(0, 0, 8, 6)
                };
                stopHotkeySaveBtn.Click += delegate(object s, RoutedEventArgs e) {
                    SaveStopHotkeyFromUi(false);
                };
                row.Children.Add(stopHotkeySaveBtn);

                stopHotkeyForceBtn = new Button {
                    Content = UiStr("stop_hotkey.force_btn", "仍要强行修改"),
                    MinHeight = 32,
                    Padding = new Thickness(12, 4, 12, 4),
                    Margin = new Thickness(0, 0, 8, 6),
                    Visibility = Visibility.Collapsed
                };
                stopHotkeyForceBtn.Click += delegate(object s, RoutedEventArgs e) {
                    SaveStopHotkeyFromUi(true);
                };
                row.Children.Add(stopHotkeyForceBtn);

                stopHotkeyResetBtn = new Button {
                    Content = UiStr("stop_hotkey.reset_btn", "恢复默认 Esc"),
                    MinHeight = 32,
                    Padding = new Thickness(12, 4, 12, 4),
                    Margin = new Thickness(0, 0, 0, 6)
                };
                stopHotkeyResetBtn.Click += delegate(object s, RoutedEventArgs e) {
                    string msg;
                    bool resetOk = ResetStopHotkeyCore(out msg);
                    if (resetOk)
                    {
                        stopHotkeyPendingMods = ShDefaultMods;
                        stopHotkeyPendingVk = ShDefaultVk;
                        stopHotkeyPendingLabel = ShDefaultLabel;
                        SelectStopHotkeyPresetLabel(ShDefaultLabel);
                        if (stopHotkeyCurrentText != null)
                            stopHotkeyCurrentText.Text = UiFmt("stop_hotkey.current_fmt", "当前已保存停止键：{0}（修改后重启服务生效）", ShDefaultLabel);
                        if (stopHotkeyForceBtn != null)
                            stopHotkeyForceBtn.Visibility = Visibility.Collapsed;
                        ShowStopHotkeyBanner(msg, "#166534", "#DCFCE7");
                        NotifyStopHotkeyConfigSaved(ShDefaultLabel);
                    }
                    else
                    {
                        ShowStopHotkeyBanner(msg, "#991B1B", "#FEE2E2");
                    }
                };
                row.Children.Add(stopHotkeyResetBtn);

                stack.Children.Add(row);

                stopHotkeyStatusBanner = new Border {
                    CornerRadius = new CornerRadius(6),
                    Padding = new Thickness(10, 6, 10, 6),
                    Visibility = Visibility.Collapsed
                };
                stopHotkeyStatusText = new TextBlock {
                    FontSize = 12,
                    TextWrapping = TextWrapping.Wrap
                };
                stopHotkeyStatusBanner.Child = stopHotkeyStatusText;
                stack.Children.Add(stopHotkeyStatusBanner);

                if (window != null)
                {
                    window.PreviewKeyDown += OnStopHotkeyPreviewKeyDown;
                }

                // Mount right after ThemeCard inside SettingsAdvancedPage.
                int insertIdx = page.Children.Count;
                var themeCard = Find<Border>("ThemeCard");
                if (themeCard != null)
                {
                    int ti = page.Children.IndexOf(themeCard);
                    if (ti >= 0) insertIdx = ti + 1;
                }
                page.Children.Insert(insertIdx, stopHotkeyCard);
                stopHotkeyInitialized = true;
            }
            catch
            {
                // Keep desktop startup resilient if settings page is unavailable.
            }
        }

        private Brush TryResBrush(string key, string fallbackHex)
        {
            if (window != null)
            {
                var b = window.TryFindResource(key) as Brush;
                if (b != null) return b;
            }
            try { return (Brush)new BrushConverter().ConvertFromString(fallbackHex); }
            catch { return Brushes.Transparent; }
        }

        private void SelectStopHotkeyPresetLabel(string label)
        {
            if (stopHotkeyPreset == null) return;
            bool found = false;
            for (int i = 0; i < stopHotkeyPreset.Items.Count; i++)
            {
                if (string.Equals(Convert.ToString(stopHotkeyPreset.Items[i]), label, StringComparison.OrdinalIgnoreCase))
                {
                    stopHotkeyPreset.SelectedIndex = i;
                    found = true;
                    break;
                }
            }
            if (!found && !string.IsNullOrEmpty(label))
            {
                stopHotkeyPreset.Items.Add(label);
                stopHotkeyPreset.SelectedItem = label;
            }
        }

        private void OnStopHotkeyPreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (!stopHotkeyCapturing || e == null) return;
            Key key = e.Key == Key.System ? e.SystemKey : e.Key;
            if (key == Key.LeftCtrl || key == Key.RightCtrl ||
                key == Key.LeftAlt || key == Key.RightAlt ||
                key == Key.LeftShift || key == Key.RightShift ||
                key == Key.LWin || key == Key.RWin)
                return;

            e.Handled = true;
            stopHotkeyCapturing = false;
            if (stopHotkeyCaptureBtn != null)
                stopHotkeyCaptureBtn.Content = UiStr("stop_hotkey.record_btn", "按下录制新键");

            uint mods = ShModNoRepeat;
            if ((Keyboard.Modifiers & ModifierKeys.Control) != 0) mods |= ShModControl;
            if ((Keyboard.Modifiers & ModifierKeys.Alt) != 0) mods |= ShModAlt;
            if ((Keyboard.Modifiers & ModifierKeys.Shift) != 0) mods |= ShModShift;
            if ((Keyboard.Modifiers & ModifierKeys.Windows) != 0) mods |= ShModWin;
            uint vk = (uint)KeyInterop.VirtualKeyFromKey(key);
            if (vk == 0) return;

            stopHotkeyPendingMods = mods;
            stopHotkeyPendingVk = vk;
            stopHotkeyPendingLabel = FormatStopHotkeyLabel(mods, vk);
            SelectStopHotkeyPresetLabel(stopHotkeyPendingLabel);
            UpdateStopHotkeyConflictPreview();
        }

        private void UpdateStopHotkeyConflictPreview()
        {
            bool conflict;
            string msg;
            ProbeStopHotkeyConflict(stopHotkeyPendingMods, stopHotkeyPendingVk, stopHotkeyPendingLabel, out conflict, out msg);
            if (conflict)
            {
                if (stopHotkeyForceBtn != null) stopHotkeyForceBtn.Visibility = Visibility.Visible;
                ShowStopHotkeyBanner(msg, "#9A3412", "#FFEDD5");
            }
            else
            {
                if (stopHotkeyForceBtn != null) stopHotkeyForceBtn.Visibility = Visibility.Collapsed;
                ShowStopHotkeyBanner(msg, "#166534", "#DCFCE7");
            }
        }

        private void SaveStopHotkeyFromUi(bool force)
        {
            string msg;
            bool conflict;
            bool needsConfirm;
            bool ok = SaveStopHotkeyCore(stopHotkeyPendingMods, stopHotkeyPendingVk, stopHotkeyPendingLabel, force, out msg, out conflict, out needsConfirm);
            if (ok)
            {
                if (stopHotkeyCurrentText != null)
                    stopHotkeyCurrentText.Text = UiFmt("stop_hotkey.current_fmt", "当前已保存停止键：{0}（修改后重启服务生效）", stopHotkeyPendingLabel);
                if (conflict)
                {
                    if (stopHotkeyForceBtn != null) stopHotkeyForceBtn.Visibility = Visibility.Collapsed;
                    ShowStopHotkeyBanner(msg, "#92400E", "#FEF3C7");
                }
                else
                {
                    if (stopHotkeyForceBtn != null) stopHotkeyForceBtn.Visibility = Visibility.Collapsed;
                    ShowStopHotkeyBanner(msg, "#166534", "#DCFCE7");
                }
                NotifyStopHotkeyConfigSaved(stopHotkeyPendingLabel);
            }
            else if (needsConfirm)
            {
                if (stopHotkeyForceBtn != null) stopHotkeyForceBtn.Visibility = Visibility.Visible;
                ShowStopHotkeyBanner(msg, "#9A3412", "#FFEDD5");
            }
            else
            {
                ShowStopHotkeyBanner(msg, "#991B1B", "#FEE2E2");
            }
        }

        private void ShowStopHotkeyBanner(string message, string fgHex, string bgHex)
        {
            if (stopHotkeyStatusBanner == null || stopHotkeyStatusText == null) return;
            stopHotkeyStatusText.Text = message ?? "";
            stopHotkeyStatusText.Foreground = TryResBrush("_unused_fg", fgHex);
            stopHotkeyStatusBanner.Background = TryResBrush("_unused_bg", bgHex);
            stopHotkeyStatusBanner.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
        }

        private static string GetStopHotkeyConfigPath()
        {
            string envFile = Environment.GetEnvironmentVariable("OCU_STOP_HOTKEY_FILE");
            if (!string.IsNullOrEmpty(envFile) && envFile.Trim().Length > 0)
                return envFile.Trim();
            string envState = Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
            if (!string.IsNullOrEmpty(envState) && envState.Trim().Length > 0)
                return Path.Combine(envState.Trim(), "stop-hotkey.json");
            return Path.Combine(AppPaths.GetUserDataDir(), "stop-hotkey.json");
        }

        private static void LoadStopHotkeyConfig(out uint mods, out uint vk, out string label)
        {
            mods = ShDefaultMods;
            vk = ShDefaultVk;
            label = ShDefaultLabel;
            try
            {
                string path = GetStopHotkeyConfigPath();
                if (!File.Exists(path)) return;
                var ser = new JavaScriptSerializer();
                var d = ser.DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>;
                if (d == null) return;
                object mo;
                object vo;
                object lo;
                if (d.TryGetValue("modifiers", out mo) && d.TryGetValue("virtual_key", out vo))
                {
                    mods = Convert.ToUInt32(mo) | ShModNoRepeat;
                    vk = Convert.ToUInt32(vo);
                    if (d.TryGetValue("label", out lo) && lo != null && Convert.ToString(lo).Trim().Length > 0)
                        label = Convert.ToString(lo).Trim();
                    else
                        label = FormatStopHotkeyLabel(mods, vk);
                }
            }
            catch
            {
                mods = ShDefaultMods;
                vk = ShDefaultVk;
                label = ShDefaultLabel;
            }
        }

        private static string FormatStopHotkeyLabel(uint mods, uint vk)
        {
            var parts = new List<string>();
            if ((mods & ShModControl) != 0) parts.Add("Ctrl");
            if ((mods & ShModAlt) != 0) parts.Add("Alt");
            if ((mods & ShModShift) != 0) parts.Add("Shift");
            if ((mods & ShModWin) != 0) parts.Add("Win");
            if (vk == 0x1B) parts.Add("Esc");
            else if (vk == 0x13) parts.Add("Pause");
            else if (vk == 0x91) parts.Add("ScrollLock");
            else if (vk >= 0x70 && vk <= 0x7B) parts.Add("F" + (vk - 0x6F));
            else if ((vk >= 0x30 && vk <= 0x39) || (vk >= 0x41 && vk <= 0x5A)) parts.Add(((char)vk).ToString());
            else parts.Add("VK_0x" + vk.ToString("X2"));
            return string.Join("+", parts.ToArray());
        }

        private static bool TryParseStopHotkey(string spec, out uint mods, out uint vk, out string label)
        {
            mods = ShModNoRepeat;
            vk = 0;
            label = "";
            if (string.IsNullOrEmpty(spec)) return false;
            string[] tokens = spec.Replace(" ", "").Split(new char[] { '+' }, StringSplitOptions.RemoveEmptyEntries);
            if (tokens.Length == 0) return false;
            string keyTok = "";
            for (int i = 0; i < tokens.Length; i++)
            {
                string low = tokens[i].ToLowerInvariant();
                if (low == "ctrl" || low == "control") mods |= ShModControl;
                else if (low == "alt" || low == "menu") mods |= ShModAlt;
                else if (low == "shift") mods |= ShModShift;
                else if (low == "win" || low == "meta") mods |= ShModWin;
                else keyTok = low;
            }
            if (keyTok == "esc" || keyTok == "escape") vk = 0x1B;
            else if (keyTok == "pause") vk = 0x13;
            else if (keyTok == "scrolllock" || keyTok == "scroll") vk = 0x91;
            else if (keyTok.StartsWith("f") && keyTok.Length <= 3)
            {
                int fn;
                if (int.TryParse(keyTok.Substring(1), out fn) && fn >= 1 && fn <= 12) vk = (uint)(0x6F + fn);
            }
            else if (keyTok.Length == 1)
            {
                char ch = char.ToUpperInvariant(keyTok[0]);
                if ((ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9')) vk = (uint)ch;
            }
            if (vk == 0) return false;
            label = FormatStopHotkeyLabel(mods, vk);
            return true;
        }

        private void ProbeStopHotkeyConflict(uint mods, uint vk, string label, out bool conflict, out string message)
        {
            var reasons = new List<string>();
            uint cleanMods = mods & ~ShModNoRepeat;
            if (cleanMods == ShModControl && (vk == 'C' || vk == 'V' || vk == 'X' || vk == 'Z' || vk == 'Y' || vk == 'A' || vk == 'S' || vk == 'W' || vk == 'T'))
                reasons.Add(UiFmt("stop_hotkey.conflict_sys_common_fmt", "系统常用快捷键 {0}", label));
            if (cleanMods == ShModAlt && vk == 0x73)
                reasons.Add(UiStr("stop_hotkey.conflict_alt_f4", "系统关闭窗口快捷键 Alt+F4"));
            if (cleanMods == (ShModControl | ShModAlt) && vk == 0x2E)
                reasons.Add(UiStr("stop_hotkey.conflict_ctrl_alt_del", "系统安全快捷键 Ctrl+Alt+Del"));
            if (cleanMods == ShModWin && vk == 'L')
                reasons.Add(UiStr("stop_hotkey.conflict_win_l", "系统锁屏快捷键 Win+L"));
            if (cleanMods == ShModControl && vk >= '1' && vk <= '7')
                reasons.Add(UiFmt("stop_hotkey.conflict_ocu_nav_fmt", "OCU 导航标签页快捷键 {0}", label));

            // I15: check real DPAPI-persisted Sidekick VoiceSettings first.
            bool voiceConflictAdded = false;
            try
            {
                VoiceSettings vs = VoiceSettings.Read();
                if (vs != null && vs.Configured && vs.HotkeyEnabled)
                {
                    uint vm = vs.HotkeyModifiers & ~ShModNoRepeat;
                    uint vv = vs.HotkeyVk;
                    if (vv == vk && vm == cleanMods)
                    {
                        if (!string.IsNullOrEmpty(vs.HotkeyLabel))
                            reasons.Add(UiFmt("stop_hotkey.conflict_voice_fmt", "与伴行语音快捷键 {0} 冲突", vs.HotkeyLabel));
                        else
                            reasons.Add(UiStr("stop_hotkey.conflict_voice", "与伴行语音快捷键冲突"));
                        voiceConflictAdded = true;
                    }
                }
            }
            catch { }

            // Fallback check for legacy/test sidekick-voice.json format.
            if (!voiceConflictAdded)
            {
                try
                {
                    string dir = Path.GetDirectoryName(GetStopHotkeyConfigPath());
                    string vp = Path.Combine(dir ?? "", "sidekick-voice.json");
                    if (File.Exists(vp))
                    {
                        var ser = new JavaScriptSerializer();
                        var d = ser.DeserializeObject(File.ReadAllText(vp, Encoding.UTF8)) as Dictionary<string, object>;
                        object enObj;
                        if (d != null && d.TryGetValue("hotkey_enabled", out enObj) && enObj is bool && (bool)enObj)
                        {
                            uint vm = d.ContainsKey("hotkey_modifiers") ? (Convert.ToUInt32(d["hotkey_modifiers"]) & ~ShModNoRepeat) : 0;
                            uint vv = d.ContainsKey("hotkey_vk") ? Convert.ToUInt32(d["hotkey_vk"]) : 0;
                            if (vv == vk && vm == cleanMods)
                                reasons.Add(UiStr("stop_hotkey.conflict_voice", "与伴行语音快捷键冲突"));
                        }
                    }
                }
                catch { }
            }

            bool free = true;
            try
            {
                if (stopHotkeyWin32ProbeOverride != null)
                {
                    free = stopHotkeyWin32ProbeOverride(mods | ShModNoRepeat, vk);
                }
                else
                {
                    if (StopHotkeyRegister(IntPtr.Zero, ShProbeId, mods | ShModNoRepeat, vk))
                    {
                        try { StopHotkeyUnregister(IntPtr.Zero, ShProbeId); } catch { }
                        free = true;
                    }
                    else
                    {
                        free = false;
                    }
                }
            }
            catch
            {
                free = true;
            }
            if (!free)
                reasons.Add(UiStr("stop_hotkey.conflict_occupied", "该热键当前已被系统或其他程序占用"));

            conflict = reasons.Count > 0;
            if (conflict)
                message = UiFmt("stop_hotkey.conflict_banner_fmt", "检测到冲突（{0}），你仍可点击「仍要强行修改」。", string.Join("; ", reasons.ToArray()));
            else
                message = UiFmt("stop_hotkey.no_conflict_fmt", "{0} 当前未检测到冲突。", label);
        }

        private bool SaveStopHotkeyCore(uint mods, uint vk, string label, bool force, out string message, out bool conflict, out bool needsConfirm)
        {
            conflict = false;
            needsConfirm = false;
            string probeMsg;
            ProbeStopHotkeyConflict(mods, vk, label, out conflict, out probeMsg);
            if (conflict && !force)
            {
                needsConfirm = true;
                message = probeMsg;
                return false;
            }
            string tmp = null;
            try
            {
                string path = GetStopHotkeyConfigPath();
                string dir = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                    Directory.CreateDirectory(dir);
                var ser = new JavaScriptSerializer();
                var payload = new Dictionary<string, object> {
                    { "modifiers", (long)(mods | ShModNoRepeat) },
                    { "virtual_key", (long)vk },
                    { "label", label },
                    { "force", force }
                };
                tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                File.WriteAllText(tmp, ser.Serialize(payload), new UTF8Encoding(false));
                // O05: atomic replace so an existing config file is never deleted before replacement succeeds.
                if (File.Exists(path))
                    File.Replace(tmp, path, null);
                else
                    File.Move(tmp, path);
                tmp = null;
                message = conflict
                    ? UiFmt("stop_hotkey.saved_force_fmt", "已强行保存停止键 {0}（重启服务后生效）。", label)
                    : UiFmt("stop_hotkey.saved_ok_fmt", "已保存停止键 {0}（重启服务后生效）。", label);
                return true;
            }
            catch
            {
                try { if (!string.IsNullOrEmpty(tmp) && File.Exists(tmp)) File.Delete(tmp); } catch { }
                // Even under unexpected IO contention, return cleanly without throwing to UI.
                message = UiStr("stop_hotkey.save_failed", "保存停止键配置失败，原有配置未改变，请检查数据目录权限。");
                return false;
            }
        }

        private static bool ResetStopHotkeyCore(out string message)
        {
            try
            {
                string path = GetStopHotkeyConfigPath();
                if (File.Exists(path)) File.Delete(path);
                message = UiStr("stop_hotkey.reset_ok", "已恢复默认停止键 Esc（重启服务后生效）。");
                return true;
            }
            catch
            {
                message = UiStr("stop_hotkey.reset_failed", "恢复默认停止键失败：无法删除配置文件，原有设置保持不变。");
                return false;
            }
        }
    }
}
