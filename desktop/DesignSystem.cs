using System;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    // Shared visual tokens for WPF controls in the console, settings pages and secondary windows.
    // No application state, service calls or credential access belongs here.
    internal static class DesignSystem
    {
        private const string Xaml = @"<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'>
<SolidColorBrush x:Key='DsInk' Color='#182A23'/><SolidColorBrush x:Key='DsMuted' Color='#52645A'/>
<SolidColorBrush x:Key='DsSurface' Color='#FCFCF7'/><SolidColorBrush x:Key='DsField' Color='#F8FAF3'/>
<SolidColorBrush x:Key='DsLine' Color='#C9D2C4'/><SolidColorBrush x:Key='DsHover' Color='#E9F0E2'/>
<SolidColorBrush x:Key='DsAccent' Color='#E0F2A3'/><SolidColorBrush x:Key='DsFocus' Color='#35684F'/>
<SolidColorBrush x:Key='DsPressed' Color='#D3E3BD'/><SolidColorBrush x:Key='DsError' Color='#9B2C2C'/>
<Style x:Key='DsFieldBase' TargetType='Control'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='{DynamicResource DsField}'/><Setter Property='BorderBrush' Value='{DynamicResource DsLine}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='FontSize' Value='13'/><Setter Property='MinHeight' Value='40'/><Setter Property='Padding' Value='12,8'/><Setter Property='VerticalContentAlignment' Value='Center'/><Setter Property='SnapsToDevicePixels' Value='True'/>
</Style>
<Style TargetType='TextBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='TextBox'><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='9'><ScrollViewer x:Name='PART_ContentHost' Focusable='False' Margin='0' VerticalAlignment='Stretch' HorizontalScrollBarVisibility='{TemplateBinding ScrollViewer.HorizontalScrollBarVisibility}' VerticalScrollBarVisibility='{TemplateBinding ScrollViewer.VerticalScrollBarVisibility}'/></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Frame' Property='BorderThickness' Value='2'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.62'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='PasswordBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='PasswordBox'><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='9'><ScrollViewer x:Name='PART_ContentHost' Focusable='False' Margin='0' VerticalAlignment='Stretch'/></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Frame' Property='BorderThickness' Value='2'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.62'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='Button' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Background' Value='{DynamicResource DsHover}'/><Setter Property='Cursor' Value='Hand'/><Setter Property='FontWeight' Value='SemiBold'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='9'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' CornerRadius='9' BorderThickness='2' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsPressed}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.62'/><Setter TargetName='Face' Property='Opacity' Value='0.62'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='ComboBoxItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Padding' Value='12,8'/><Setter Property='MinHeight' Value='36'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ComboBoxItem'><Border x:Name='Item' CornerRadius='6' Padding='{TemplateBinding Padding}' Margin='2' Background='Transparent'><ContentPresenter VerticalAlignment='Center'/></Border><ControlTemplate.Triggers><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsSelected' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsAccent}'/><Setter Property='FontWeight' Value='SemiBold'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='ComboBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Cursor' Value='Hand'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='MaxDropDownHeight' Value='320'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ComboBox'><Grid><ToggleButton x:Name='DropToggle' Focusable='False' ClickMode='Press' IsChecked='{Binding IsDropDownOpen, RelativeSource={RelativeSource TemplatedParent}, Mode=TwoWay}'><ToggleButton.Template><ControlTemplate TargetType='ToggleButton'><Border x:Name='Frame' CornerRadius='9' Background='{Binding Background, RelativeSource={RelativeSource AncestorType=ComboBox}}' BorderBrush='{Binding BorderBrush, RelativeSource={RelativeSource AncestorType=ComboBox}}' BorderThickness='{Binding BorderThickness, RelativeSource={RelativeSource AncestorType=ComboBox}}'><Grid><Path Data='M 1,1 L 5,5 L 9,1' Stroke='{DynamicResource DsInk}' StrokeThickness='1.6' StrokeStartLineCap='Round' StrokeEndLineCap='Round' HorizontalAlignment='Right' Margin='0,0,12,0' VerticalAlignment='Center'/></Grid></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></ToggleButton.Template></ToggleButton>
 <ContentPresenter x:Name='ContentSite' Content='{TemplateBinding SelectionBoxItem}' ContentTemplate='{TemplateBinding SelectionBoxItemTemplate}' ContentTemplateSelector='{TemplateBinding ItemTemplateSelector}' ContentStringFormat='{TemplateBinding SelectionBoxItemStringFormat}' IsHitTestVisible='False' Margin='12,0,32,0' VerticalAlignment='Center'/><TextBox x:Name='PART_EditableTextBox' Visibility='Collapsed' BorderThickness='0' Background='Transparent' Margin='8,0,30,0' Padding='2,0' IsReadOnly='{TemplateBinding IsReadOnly}'/>
 <Border x:Name='Ring' CornerRadius='9' BorderThickness='2' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/><Popup x:Name='PART_Popup' Placement='Bottom' AllowsTransparency='True' Focusable='False' IsOpen='{TemplateBinding IsDropDownOpen}'><Border MinWidth='{TemplateBinding ActualWidth}' MaxHeight='{TemplateBinding MaxDropDownHeight}' Background='{DynamicResource DsSurface}' BorderBrush='{DynamicResource DsLine}' BorderThickness='1' CornerRadius='9' Padding='4' Margin='0,4,0,0'><ScrollViewer CanContentScroll='True' VerticalScrollBarVisibility='Auto'><ItemsPresenter KeyboardNavigation.DirectionalNavigation='Contained'/></ScrollViewer></Border></Popup></Grid>
 <ControlTemplate.Triggers><Trigger Property='IsEditable' Value='True'><Setter TargetName='PART_EditableTextBox' Property='Visibility' Value='Visible'/><Setter TargetName='ContentSite' Property='Visibility' Value='Collapsed'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsDropDownOpen' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.62'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='CheckBox'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='FontSize' Value='13'/><Setter Property='MinHeight' Value='32'/><Setter Property='Cursor' Value='Hand'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='CheckBox'><Grid Background='Transparent'><Grid.ColumnDefinitions><ColumnDefinition Width='26'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Border x:Name='Box' Width='19' Height='19' CornerRadius='5' Background='{DynamicResource DsSurface}' BorderBrush='{DynamicResource DsLine}' BorderThickness='1' VerticalAlignment='Center'/><Path x:Name='Tick' Data='M 4,9 L 8,13 L 14,5' Stroke='{DynamicResource DsInk}' StrokeThickness='2' Visibility='Collapsed' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' Width='25' Height='25' CornerRadius='7' BorderThickness='2' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' VerticalAlignment='Center'/><ContentPresenter Grid.Column='1' Margin='8,0,0,0' VerticalAlignment='Center' RecognizesAccessKey='True'/></Grid><ControlTemplate.Triggers><Trigger Property='IsChecked' Value='True'><Setter TargetName='Box' Property='Background' Value='{DynamicResource DsAccent}'/><Setter TargetName='Tick' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Box' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.62'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsMenuTopTemplate' TargetType='MenuItem'>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='MenuItem'><Grid><Border x:Name='Top' CornerRadius='8' Background='Transparent' Padding='12,8'><ContentPresenter ContentSource='Header' RecognizesAccessKey='True'/></Border><Popup x:Name='PART_Popup' Placement='Bottom' IsOpen='{TemplateBinding IsSubmenuOpen}' AllowsTransparency='True' Focusable='False'><Border Background='{DynamicResource DsSurface}' BorderBrush='{DynamicResource DsLine}' BorderThickness='1' Padding='4' CornerRadius='9' MinWidth='192' Margin='0,4,0,0'><ScrollViewer VerticalScrollBarVisibility='Auto' MaxHeight='420'><ItemsPresenter KeyboardNavigation.DirectionalNavigation='Contained'/></ScrollViewer></Border></Popup></Grid><ControlTemplate.Triggers><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Top' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsSubmenuOpen' Value='True'><Setter TargetName='Top' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Top' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Top' Property='BorderThickness' Value='2'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='MenuItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='FontSize' Value='13'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='MenuItem'><Border x:Name='Item' Background='Transparent' CornerRadius='6' Padding='12,8' Margin='2' MinHeight='36'><Grid><Grid.ColumnDefinitions><ColumnDefinition Width='20'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Path x:Name='Tick' Data='M 1,5 L 4,8 L 10,1' Stroke='{DynamicResource DsInk}' StrokeThickness='1.8' Visibility='Collapsed' VerticalAlignment='Center'/><ContentPresenter Grid.Column='1' ContentSource='Header' RecognizesAccessKey='True' VerticalAlignment='Center'/></Grid></Border><ControlTemplate.Triggers><Trigger Property='IsChecked' Value='True'><Setter TargetName='Tick' Property='Visibility' Value='Visible'/><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsAccent}'/></Trigger><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Item' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Item' Property='BorderThickness' Value='2'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsScrollTrack' TargetType='RepeatButton'><Setter Property='Focusable' Value='False'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='RepeatButton'><Border Background='Transparent'/></ControlTemplate></Setter.Value></Setter></Style>
<Style TargetType='ScrollBar'>
 <Setter Property='Width' Value='12'/><Setter Property='Margin' Value='2'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ScrollBar'><Grid Background='Transparent'><Track x:Name='PART_Track' Orientation='{TemplateBinding Orientation}' IsDirectionReversed='True'><Track.DecreaseRepeatButton><RepeatButton x:Name='Lower' Style='{StaticResource DsScrollTrack}' Command='{x:Static ScrollBar.PageUpCommand}'/></Track.DecreaseRepeatButton><Track.Thumb><Thumb><Thumb.Template><ControlTemplate TargetType='Thumb'><Border x:Name='Face' Background='{DynamicResource DsLine}' CornerRadius='5' Margin='2'/><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Face' Property='Background' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsDragging' Value='True'><Setter TargetName='Face' Property='Background' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Thumb.Template></Thumb></Track.Thumb><Track.IncreaseRepeatButton><RepeatButton x:Name='Upper' Style='{StaticResource DsScrollTrack}' Command='{x:Static ScrollBar.PageDownCommand}'/></Track.IncreaseRepeatButton></Track></Grid><ControlTemplate.Triggers><Trigger Property='Orientation' Value='Horizontal'><Setter TargetName='PART_Track' Property='IsDirectionReversed' Value='False'/><Setter TargetName='Lower' Property='Command' Value='{x:Static ScrollBar.PageLeftCommand}'/><Setter TargetName='Upper' Property='Command' Value='{x:Static ScrollBar.PageRightCommand}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter><Style.Triggers><Trigger Property='Orientation' Value='Horizontal'><Setter Property='Width' Value='Auto'/><Setter Property='Height' Value='12'/></Trigger></Style.Triggers>
</Style>
</ResourceDictionary>";
        internal static void Apply(Window window)
        {
            var theme = (ResourceDictionary)XamlReader.Parse(Xaml);
            if (SystemParameters.HighContrast)
            {
                theme["DsInk"] = SystemColors.WindowTextBrush;
                theme["DsMuted"] = SystemColors.WindowTextBrush;
                theme["DsSurface"] = SystemColors.WindowBrush;
                theme["DsField"] = SystemColors.WindowBrush;
                theme["DsLine"] = SystemColors.WindowTextBrush;
                theme["DsHover"] = SystemColors.ControlBrush;
                theme["DsAccent"] = SystemColors.ControlBrush;
                theme["DsPressed"] = SystemColors.ControlBrush;
                theme["DsFocus"] = SystemColors.HighlightBrush;
                theme["DsError"] = SystemColors.WindowTextBrush;
            }
            window.Resources.MergedDictionaries.Add(theme);
            window.FontFamily = new FontFamily("Segoe UI Variable Text, Microsoft YaHei UI, Segoe UI");
            window.FontSize = 13;
            window.UseLayoutRounding = true;
            window.SnapsToDevicePixels = true;
            var menu = window.FindName("SettingsMenuRoot") as MenuItem;
            if (menu != null) menu.Style = (Style)theme["DsMenuTopTemplate"];
        }

        // Normalizes layout of procedural form controls without changing values, bindings or handlers.
        // Compact chrome, icon buttons and explicitly fixed-size controls keep their dimensions.
        internal static void NormalizeForm(DependencyObject root)
        {
            if (root == null) return;
            var c = root as Control;
            if (c != null && Double.IsNaN(c.Height))
            {
                if (c is TextBox || c is PasswordBox || c is ComboBox)
                {
                    if (c.MaxHeight >= 40) c.MinHeight = Math.Max(40, c.MinHeight);
                    c.Padding = new Thickness(12, 8, 12, 8);
                    var text = c as TextBox;
                    // Single-line fields use one exact form height; multiline inputs keep their
                    // natural height and scroll/caret semantics (including long site allowlists).
                    if (c.MaxHeight >= 40 && (text == null || (!text.AcceptsReturn && text.TextWrapping == TextWrapping.NoWrap)))
                        c.Height = 40;
                }
                else if (c is Button && Double.IsNaN(c.Width))
                {
                    if (c.MaxHeight >= 40) c.MinHeight = Math.Max(40, c.MinHeight);
                    c.Padding = new Thickness(12, 8, 12, 8);
                }
            }
            foreach (var child in LogicalTreeHelper.GetChildren(root))
            {
                var dep = child as DependencyObject;
                if (dep != null) NormalizeForm(dep);
            }
        }

        internal static void StyleAction(Button button, bool primary = false, bool destructive = false)
        {
            button.MinHeight = 40;
            button.Padding = new Thickness(12, 8, 12, 8);
            button.Margin = new Thickness(0, 0, 8, 8);
            button.FontWeight = FontWeights.SemiBold;
            if (primary) button.SetResourceReference(Control.BackgroundProperty, "DsAccent");
            if (destructive)
            {
                button.SetResourceReference(Control.ForegroundProperty, "DsError");
                button.SetResourceReference(Control.BorderBrushProperty, "DsError");
                button.SetResourceReference(Control.BackgroundProperty, "DsSurface");
            }
        }
        internal static void StyleTertiary(Button button)
        {
            StyleAction(button);
            button.Background = Brushes.Transparent;
            button.BorderBrush = Brushes.Transparent;
        }
        internal static Button ActionButton(string label, bool primary = false, bool destructive = false)
        {
            var button = new Button { Content = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap } };
            AutomationProperties.SetName(button, label);
            StyleAction(button, primary, destructive);
            return button;
        }
        internal static void FormField(StackPanel panel, string label, Control input)
        {
            var caption = new TextBlock { Text = label, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 8) };
            panel.Children.Add(caption);
            input.MinHeight = 40;
            var text = input as TextBox;
            if (text == null || (!text.AcceptsReturn && text.TextWrapping == TextWrapping.NoWrap)) input.Height = 40;
            input.Padding = new Thickness(12, 8, 12, 8);
            input.Margin = new Thickness(0, 0, 0, 16);
            AutomationProperties.SetName(input, label);
            panel.Children.Add(input);
        }
    }
}
