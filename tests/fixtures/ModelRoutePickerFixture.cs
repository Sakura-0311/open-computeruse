using System;
using System.Collections.Generic;
using System.IO;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    // Measures and selects detached controls; never creates a Window or loads application settings.
    internal static class ModelRoutePickerFixture
    {
        private static int count;
        private static void Assert(bool value, string reason)
        { if (!value) throw new InvalidOperationException(reason); count++; }
        private static Border Layout(ModelRoutePicker picker, double width)
        {
            var root = new Border { Child = picker, Padding = new Thickness(12),
                Width = width, Background = Brush("#F3F1E8"), UseLayoutRounding = true,
                SnapsToDevicePixels = true };
            foreach (var p in new Dictionary<string, string> {
                { "DsInk", "#182A23" }, { "DsMuted", "#52645A" }, { "DsSurface", "#FCFCF7" },
                { "DsLine", "#CBD3C5" }, { "DsHover", "#E7EDDE" }, { "DsAccent", "#E0F2A3" },
                { "DsFocus", "#35684F" } }) root.Resources.Add(p.Key, Brush(p.Value));
            return root;
        }
        private static Brush Brush(string value) { return (Brush)new BrushConverter().ConvertFromString(value); }
        [STAThread] private static void Main(string[] args)
        {
            var boundary = new AdaptiveRouteGrid();
            boundary.Children.Add(new Border { MinHeight = 44 });
            boundary.Children.Add(new Border { MinHeight = 44 });
            boundary.Measure(new Size(429, double.PositiveInfinity));
            Assert(boundary.Columns == 1, "429 DIP is single column");
            boundary.Measure(new Size(430, double.PositiveInfinity));
            Assert(boundary.Columns == 2, "430 DIP is two columns");
            var files = Directory.GetFiles(args[0], "*.json");
            Assert(files.Length == 9, "locale count");
            foreach (var file in files)
            {
                var locale = new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(File.ReadAllText(file));
                var prefix = locale["model_connection.api_fallback"] + " · ";
                var names = new [] { locale["model_connection.paired_agent"], prefix + "OpenAI",
                    prefix + "DeepSeek", prefix + "Alibaba Cloud", prefix + locale["model_connection.custom"],
                    locale["model_connection.codex_route"], locale["dsh.route"], locale["model_connection.acp_route"] };
                foreach (var width in new[] { 560.0, 360.0 })
                {
                    var picker = new ModelRoutePicker { ItemsSource = names, SelectedIndex = 0 };
                    var root = Layout(picker, width);
                    root.Measure(new Size(width,double.PositiveInfinity));
                    root.Arrange(new Rect(0,0,width,root.DesiredSize.Height)); root.UpdateLayout();
                    Assert(KeyboardNavigation.GetTabNavigation(picker) == KeyboardNavigationMode.Once, "one tab group");
                    Assert(KeyboardNavigation.GetDirectionalNavigation(picker) == KeyboardNavigationMode.Contained, "directional focus stays in group");
                    var peer = new ListBoxAutomationPeer(picker);
                    var selection = (ISelectionProvider)peer.GetPattern(PatternInterface.Selection);
                    Assert(selection != null && !selection.CanSelectMultiple, "single selection accessible");
                    var entries = peer.GetChildren();
                    Assert(entries.Count == 8, "eight accessible cards");
                    var first = (ListBoxItem)picker.ItemContainerGenerator.ContainerFromIndex(0);
                    var second = (ListBoxItem)picker.ItemContainerGenerator.ContainerFromIndex(1);
                    var xy1 = first.TranslatePoint(new Point(),picker);
                    var xy2 = second.TranslatePoint(new Point(),picker);
                    Assert(width < 430 ? Math.Abs(xy1.X - xy2.X) < 0.1 && xy2.Y > xy1.Y
                        : xy2.X > xy1.X && Math.Abs(xy1.Y - xy2.Y) < 0.1, "correct responsive column count");
                    var changedWidth = width < 430 ? 560.0 : 360.0;
                    root.Width = changedWidth;
                    root.Measure(new Size(changedWidth,double.PositiveInfinity));
                    root.Arrange(new Rect(0,0,changedWidth,root.DesiredSize.Height));
                    root.UpdateLayout();
                    Assert(Object.ReferenceEquals(first,picker.ItemContainerGenerator.ContainerFromIndex(0)),
                        "reflow does not recreate focusable cards");
                    Assert(picker.SelectedIndex == 0, "reflow retains draft selection");
                    xy1 = first.TranslatePoint(new Point(),picker);
                    xy2 = second.TranslatePoint(new Point(),picker);
                    Assert(changedWidth < 430 ? Math.Abs(xy1.X - xy2.X) < 0.1 && xy2.Y > xy1.Y
                        : xy2.X > xy1.X && Math.Abs(xy1.Y - xy2.Y) < 0.1, "reflow honors new width");
                    root.Width = width;
                    root.Measure(new Size(width,double.PositiveInfinity));
                    root.Arrange(new Rect(0,0,width,root.DesiredSize.Height));
                    root.UpdateLayout();
                    int callbacks = 0;
                    picker.SelectionChanged += delegate { callbacks++; };
                    for (int n = 0; n < names.Length; n++)
                    {
                        var item = (ListBoxItem)picker.ItemContainerGenerator.ContainerFromIndex(n);
                        Assert(item != null && item.ActualWidth >= 100 && item.ActualHeight >= 44, "laid-out route card");
                        var card = (Border)item.Template.FindName("Frame", item);
                        Assert(card != null && card.IsMeasureValid && card.ActualWidth <= item.ActualWidth, "card fits slot");
                        var visual = (Grid)card.Child;
                        var label = (TextBlock)visual.Children[1];
                        double height = label.ActualHeight;
                        double wrapWidth = label.ActualWidth;
                        Assert(label.Text == names[n] && wrapWidth > 40 && height > 10, "visible label matches route");
                        label.Measure(new Size(wrapWidth, double.PositiveInfinity));
                        Assert(label.DesiredSize.Height <= height + 1.0, "all localized lines fit the assigned height");
                        Assert(entries[n].GetName() == names[n], "accessible label");
                        var select = (ISelectionItemProvider)entries[n].GetPattern(PatternInterface.SelectionItem);
                        Assert(select != null, "supports accessible selection");
                        select.Select();
                        Assert(picker.SelectedIndex == n && select.IsSelected, "same route index via selection peer");
                        Assert(((UIElement)item.Template.FindName("Dot", item)).Visibility == Visibility.Visible, "selected indicator is not color-only");
                    }
                    Assert(callbacks == 7, "one callback per changed draft route");
                    Assert(selection.GetSelection().Length == 1, "single selection after ACP");
                }
            }
            Console.WriteLine("PASS: " + count + " assertions across nine locales and two widths");
        }
    }
}
