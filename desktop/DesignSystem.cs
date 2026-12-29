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
        private const string Xaml = @"<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml' xmlns:ds='clr-namespace:OpenComputerUseDesktop;assembly=opencomputeruse'><ds:PillCornersConverter x:Key='DsPillCorners'/><DropShadowEffect x:Key='DsPopupShadow' Color='#000000' BlurRadius='18' ShadowDepth='4' Opacity='0.12' Direction='270'/>
<Style x:Key='DsFieldBase' TargetType='Control'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='{DynamicResource DsField}'/><Setter Property='BorderBrush' Value='{DynamicResource DsLineStrong}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='FontSize' Value='13'/><Setter Property='MinHeight' Value='32'/><Setter Property='Padding' Value='{DynamicResource ControlPadding}'/><Setter Property='VerticalContentAlignment' Value='Center'/><Setter Property='SnapsToDevicePixels' Value='True'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
</Style>
<Style TargetType='TextBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='TextBox'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{DynamicResource ControlRadius}'><ScrollViewer x:Name='PART_ContentHost' Focusable='False' Margin='0' VerticalAlignment='Stretch' HorizontalScrollBarVisibility='{TemplateBinding ScrollViewer.HorizontalScrollBarVisibility}' VerticalScrollBarVisibility='{TemplateBinding ScrollViewer.VerticalScrollBarVisibility}'/></Border><Border x:Name='Ring' CornerRadius='{DynamicResource ControlRadius}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='PasswordBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='PasswordBox'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{DynamicResource ControlRadius}'><ScrollViewer x:Name='PART_ContentHost' Focusable='False' Margin='0' VerticalAlignment='Stretch'/></Border><Border x:Name='Ring' CornerRadius='{DynamicResource ControlRadius}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsButtonBase' TargetType='Button' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Background' Value='{DynamicResource DsBtnBg}'/><Setter Property='BorderBrush' Value='{DynamicResource DsBtnLine}'/><Setter Property='Cursor' Value='Hand'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Opacity' Value='0.86'/><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Opacity' Value='0.74'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.5'/><Setter TargetName='Face' Property='Opacity' Value='0.6'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='Button' BasedOn='{StaticResource DsButtonBase}'/>
<Style x:Key='DsPrimaryButton' TargetType='Button' BasedOn='{StaticResource DsButtonBase}'>
 <Setter Property='Background' Value='{DynamicResource DsPrimaryBg}'/><Setter Property='Foreground' Value='{DynamicResource DsPrimaryFg}'/><Setter Property='BorderBrush' Value='{DynamicResource DsPrimaryLine}'/><Setter Property='FontWeight' Value='SemiBold'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsPrimaryHover}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsPrimaryPressed}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.5'/><Setter TargetName='Face' Property='Opacity' Value='0.6'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsDangerButton' TargetType='Button' BasedOn='{StaticResource DsButtonBase}'>
 <Setter Property='Background' Value='{DynamicResource DsDangerBg}'/><Setter Property='Foreground' Value='{DynamicResource DsDangerFg}'/><Setter Property='BorderBrush' Value='{DynamicResource DsDangerLine}'/><Setter Property='FontWeight' Value='SemiBold'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsDangerFg}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsDangerHover}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsDangerPressed}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.5'/><Setter TargetName='Face' Property='Opacity' Value='0.6'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='ComboBoxItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Padding' Value='10,6'/><Setter Property='MinHeight' Value='32'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ComboBoxItem'><Border x:Name='Item' CornerRadius='{DynamicResource ControlRadius}' Padding='{TemplateBinding Padding}' Margin='2,1' Background='Transparent'><ContentPresenter VerticalAlignment='Center'/></Border><ControlTemplate.Triggers><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsSelected' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsAccent}'/><Setter Property='Foreground' Value='{DynamicResource DsPrimaryFg}'/><Setter Property='FontWeight' Value='SemiBold'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Item' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter TargetName='Item' Property='BorderThickness' Value='1'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='ComboBox' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Cursor' Value='Hand'/><Setter Property='Background' Value='{DynamicResource DsField}'/><Setter Property='BorderBrush' Value='{DynamicResource DsLineStrong}'/><Setter Property='MaxDropDownHeight' Value='320'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ComboBox'><Grid><ToggleButton x:Name='DropToggle' Focusable='False' ClickMode='Press' IsChecked='{Binding IsDropDownOpen, RelativeSource={RelativeSource TemplatedParent}, Mode=TwoWay}'><ToggleButton.Template><ControlTemplate TargetType='ToggleButton'><Border x:Name='Frame' CornerRadius='{DynamicResource ControlRadius}' Background='{Binding Background, RelativeSource={RelativeSource AncestorType=ComboBox}}' BorderBrush='{Binding BorderBrush, RelativeSource={RelativeSource AncestorType=ComboBox}}' BorderThickness='1'><Grid><Path Data='M 1,1 L 4.5,4.5 L 8,1' Stroke='{DynamicResource DsMuted}' StrokeThickness='1.5' StrokeStartLineCap='Round' StrokeEndLineCap='Round' StrokeLineJoin='Round' HorizontalAlignment='Right' Margin='0,0,11,0' VerticalAlignment='Center' Width='8' Height='5' Stretch='Uniform'/></Grid></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></ToggleButton.Template></ToggleButton>
 <ContentPresenter x:Name='ContentSite' Content='{TemplateBinding SelectionBoxItem}' ContentTemplate='{TemplateBinding SelectionBoxItemTemplate}' ContentTemplateSelector='{TemplateBinding ItemTemplateSelector}' ContentStringFormat='{TemplateBinding SelectionBoxItemStringFormat}' IsHitTestVisible='False' Margin='12,0,32,0' VerticalAlignment='Center'/><TextBox x:Name='PART_EditableTextBox' Visibility='Collapsed' BorderThickness='0' Background='Transparent' Margin='10,0,30,0' Padding='2,0' IsReadOnly='{TemplateBinding IsReadOnly}'/>
 <Border x:Name='Ring' CornerRadius='{DynamicResource ControlRadius}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/><Popup x:Name='PART_Popup' Placement='Bottom' AllowsTransparency='True' Focusable='False' IsOpen='{TemplateBinding IsDropDownOpen}' PopupAnimation='None'><Border Background='Transparent' Padding='8' Margin='-8,0,-8,0'><Border MinWidth='{TemplateBinding ActualWidth}' MaxHeight='{TemplateBinding MaxDropDownHeight}' Background='{DynamicResource DsSurface}' BorderBrush='{DynamicResource DsLineStrong}' BorderThickness='1' CornerRadius='{DynamicResource InsetRadius}' Padding='4' Margin='0,2,0,0' Effect='{DynamicResource DsPopupShadow}'><ScrollViewer CanContentScroll='True' VerticalScrollBarVisibility='Auto'><ItemsPresenter KeyboardNavigation.DirectionalNavigation='Contained'/></ScrollViewer></Border></Border></Popup></Grid>
 <ControlTemplate.Triggers><Trigger Property='IsEditable' Value='True'><Setter TargetName='PART_EditableTextBox' Property='Visibility' Value='Visible'/><Setter TargetName='ContentSite' Property='Visibility' Value='Collapsed'/></Trigger><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsDropDownOpen' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='DropToggle' Property='Opacity' Value='0.55'/><Setter TargetName='ContentSite' Property='Opacity' Value='0.55'/><Setter TargetName='PART_EditableTextBox' Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='CheckBox'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='FontSize' Value='13'/><Setter Property='MinHeight' Value='30'/><Setter Property='Cursor' Value='Hand'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='CheckBox'><Grid Background='Transparent'><Grid.ColumnDefinitions><ColumnDefinition Width='Auto'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Grid Width='24' Height='24' VerticalAlignment='Center'><Border x:Name='Box' Width='18' Height='18' CornerRadius='5' Background='{DynamicResource DsField}' BorderBrush='{DynamicResource DsLineStrong}' BorderThickness='1' VerticalAlignment='Center' HorizontalAlignment='Center'/><Path x:Name='Tick' Data='M 2,6 L 5,9 L 10,3' Stroke='{DynamicResource DsPrimaryFg}' StrokeThickness='2' StrokeStartLineCap='Round' StrokeEndLineCap='Round' StrokeLineJoin='Round' Width='11' Height='9' Stretch='Uniform' Visibility='Collapsed' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' Width='24' Height='24' CornerRadius='7' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False' VerticalAlignment='Center' HorizontalAlignment='Center'/></Grid><ContentPresenter Grid.Column='1' Margin='8,0,0,0' VerticalAlignment='Center' RecognizesAccessKey='True'/></Grid><ControlTemplate.Triggers><Trigger Property='IsChecked' Value='True'><Setter TargetName='Box' Property='Background' Value='{DynamicResource DsPrimaryBg}'/><Setter TargetName='Box' Property='BorderBrush' Value='{DynamicResource DsPrimaryBg}'/><Setter TargetName='Tick' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Box' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsMenuTopTemplate' TargetType='MenuItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='{DynamicResource DsBtnBg}'/><Setter Property='BorderBrush' Value='{DynamicResource DsLine}'/><Setter Property='FontSize' Value='13'/><Setter Property='Padding' Value='14,6'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='MenuItem'><Grid><Border x:Name='Top' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='1' Padding='{TemplateBinding Padding}'><ContentPresenter ContentSource='Header' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/></Border><Border x:Name='Ring' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/><Popup x:Name='PART_Popup' Placement='Bottom' IsOpen='{TemplateBinding IsSubmenuOpen}' AllowsTransparency='True' Focusable='False' PopupAnimation='None'><Border Background='Transparent' Padding='8' Margin='-8,0,-8,0'><Border Background='{DynamicResource DsSurface}' BorderBrush='{DynamicResource DsLineStrong}' BorderThickness='1' Padding='4' CornerRadius='{DynamicResource InsetRadius}' MinWidth='188' Margin='0,2,0,0' Effect='{DynamicResource DsPopupShadow}'><ScrollViewer VerticalScrollBarVisibility='Auto' MaxHeight='420'><ItemsPresenter KeyboardNavigation.DirectionalNavigation='Contained'/></ScrollViewer></Border></Border></Popup></Grid><ControlTemplate.Triggers><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Top' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsSubmenuOpen' Value='True'><Setter TargetName='Top' Property='Background' Value='{DynamicResource DsAccent}'/><Setter Property='Foreground' Value='{DynamicResource DsPrimaryFg}'/><Setter TargetName='Top' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Top' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='MenuItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='FontSize' Value='13'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='MenuItem'><Border x:Name='Item' Background='Transparent' BorderBrush='Transparent' BorderThickness='1' CornerRadius='{DynamicResource ControlRadius}' Padding='10,6' Margin='2,1' MinHeight='34'><Grid><Grid.ColumnDefinitions><ColumnDefinition Width='20'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Path x:Name='Tick' Data='M 1,5 L 4,8 L 10,1' Stroke='{DynamicResource DsPrimaryBg}' StrokeThickness='1.8' StrokeStartLineCap='Round' StrokeEndLineCap='Round' Visibility='Collapsed' VerticalAlignment='Center'/><ContentPresenter Grid.Column='1' ContentSource='Header' RecognizesAccessKey='True' VerticalAlignment='Center'/></Grid></Border><ControlTemplate.Triggers><Trigger Property='IsChecked' Value='True'><Setter TargetName='Tick' Property='Visibility' Value='Visible'/><Setter TargetName='Tick' Property='Stroke' Value='{DynamicResource DsPrimaryFg}'/><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsAccent}'/><Setter Property='Foreground' Value='{DynamicResource DsPrimaryFg}'/><Setter Property='FontWeight' Value='SemiBold'/></Trigger><Trigger Property='IsHighlighted' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Item' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsScrollTrack' TargetType='RepeatButton'><Setter Property='Focusable' Value='False'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='RepeatButton'><Border Background='Transparent'/></ControlTemplate></Setter.Value></Setter></Style>
<Style TargetType='ScrollBar'>
 <Setter Property='Width' Value='10'/><Setter Property='Margin' Value='2'/><Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ScrollBar'><Grid Background='Transparent'><Track x:Name='PART_Track' Orientation='{TemplateBinding Orientation}' IsDirectionReversed='True'><Track.DecreaseRepeatButton><RepeatButton x:Name='Lower' Style='{StaticResource DsScrollTrack}' Command='{x:Static ScrollBar.PageUpCommand}'/></Track.DecreaseRepeatButton><Track.Thumb><Thumb><Thumb.Template><ControlTemplate TargetType='Thumb'><Border x:Name='Face' Background='{DynamicResource DsLineStrong}' CornerRadius='4' Margin='2'/><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Face' Property='Background' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsDragging' Value='True'><Setter TargetName='Face' Property='Background' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Thumb.Template></Thumb></Track.Thumb><Track.IncreaseRepeatButton><RepeatButton x:Name='Upper' Style='{StaticResource DsScrollTrack}' Command='{x:Static ScrollBar.PageDownCommand}'/></Track.IncreaseRepeatButton></Track></Grid><ControlTemplate.Triggers><Trigger Property='Orientation' Value='Horizontal'><Setter TargetName='PART_Track' Property='IsDirectionReversed' Value='False'/><Setter TargetName='Lower' Property='Command' Value='{x:Static ScrollBar.PageLeftCommand}'/><Setter TargetName='Upper' Property='Command' Value='{x:Static ScrollBar.PageRightCommand}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter><Style.Triggers><Trigger Property='Orientation' Value='Horizontal'><Setter Property='Width' Value='Auto'/><Setter Property='Height' Value='10'/></Trigger></Style.Triggers>
</Style>
<Style TargetType='ListBox'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='{DynamicResource DsField}'/><Setter Property='BorderBrush' Value='{DynamicResource DsLineStrong}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='Padding' Value='4'/><Setter Property='FontSize' Value='13'/><Setter Property='SnapsToDevicePixels' Value='True'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ListBox'><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{DynamicResource ControlRadius}' Padding='{TemplateBinding Padding}'><ScrollViewer Focusable='False' Padding='0' VerticalScrollBarVisibility='Auto' HorizontalScrollBarVisibility='Disabled'><ItemsPresenter SnapsToDevicePixels='{TemplateBinding SnapsToDevicePixels}'/></ScrollViewer></Border><ControlTemplate.Triggers><Trigger Property='IsKeyboardFocusWithin' Value='True'><Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter TargetName='Frame' Property='Opacity' Value='0.55'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='ListBoxItem'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='Transparent'/><Setter Property='Padding' Value='10,6'/><Setter Property='Margin' Value='2,1'/><Setter Property='MinHeight' Value='30'/><Setter Property='Cursor' Value='Hand'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ListBoxItem'><Border x:Name='Item' Background='{TemplateBinding Background}' BorderBrush='Transparent' BorderThickness='1' CornerRadius='6' Padding='{TemplateBinding Padding}' Margin='{TemplateBinding Margin}'><ContentPresenter VerticalAlignment='Center'/></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsSelected' Value='True'><Setter TargetName='Item' Property='Background' Value='{DynamicResource DsAccent}'/><Setter Property='Foreground' Value='{DynamicResource DsPrimaryFg}'/><Setter TargetName='Item' Property='BorderBrush' Value='{DynamicResource DsFocus}'/><Setter Property='FontWeight' Value='SemiBold'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Item' Property='BorderBrush' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style TargetType='Expander'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='Background' Value='Transparent'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Expander'><StackPanel><ToggleButton x:Name='HeaderSite' IsChecked='{Binding IsExpanded, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}' Content='{TemplateBinding Header}' ContentTemplate='{TemplateBinding HeaderTemplate}' Foreground='{TemplateBinding Foreground}' Cursor='Hand' FocusVisualStyle='{x:Null}'><ToggleButton.Template><ControlTemplate TargetType='ToggleButton'><Border x:Name='Hdr' Background='Transparent' CornerRadius='6' Padding='2,4'><Grid><Grid.ColumnDefinitions><ColumnDefinition Width='22'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Path x:Name='Chevron' Data='M 1,1 L 5,4.5 L 1,8' Stroke='{DynamicResource DsMuted}' StrokeThickness='1.6' StrokeStartLineCap='Round' StrokeEndLineCap='Round' StrokeLineJoin='Round' Width='8' Height='10' Stretch='Uniform' HorizontalAlignment='Center' VerticalAlignment='Center'/><ContentPresenter Grid.Column='1' VerticalAlignment='Center' RecognizesAccessKey='True'/></Grid></Border><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Hdr' Property='Background' Value='{DynamicResource DsHover}'/><Setter TargetName='Chevron' Property='Stroke' Value='{DynamicResource DsFocus}'/></Trigger><Trigger Property='IsChecked' Value='True'><Setter TargetName='Chevron' Property='Data' Value='M 1,2 L 4.5,6 L 8,2'/><Setter TargetName='Chevron' Property='Stroke' Value='{DynamicResource DsFocus}'/></Trigger></ControlTemplate.Triggers></ControlTemplate></ToggleButton.Template></ToggleButton><ContentPresenter x:Name='ExpandSite' Visibility='Collapsed' Margin='0,4,0,0'/></StackPanel><ControlTemplate.Triggers><Trigger Property='IsExpanded' Value='True'><Setter TargetName='ExpandSite' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsCard' TargetType='Border'>
 <Setter Property='Background' Value='{DynamicResource CardBg}'/><Setter Property='BorderBrush' Value='{DynamicResource CardBorder}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='CornerRadius' Value='{DynamicResource CardRadius}'/><Setter Property='Padding' Value='{DynamicResource CardPadding}'/>
</Style>
<Style x:Key='DsCompactCard' TargetType='Border'>
 <Setter Property='Background' Value='{DynamicResource CardBg}'/><Setter Property='BorderBrush' Value='{DynamicResource CardBorder}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='CornerRadius' Value='{DynamicResource StatusCardRadius}'/><Setter Property='Padding' Value='{DynamicResource CompactCardPadding}'/>
</Style>
<Style x:Key='DsInsetBox' TargetType='Border'>
 <Setter Property='Background' Value='{DynamicResource Inset}'/><Setter Property='BorderBrush' Value='{DynamicResource Line}'/><Setter Property='BorderThickness' Value='1'/><Setter Property='CornerRadius' Value='{DynamicResource InsetRadius}'/><Setter Property='Padding' Value='{DynamicResource InsetPadding}'/>
</Style>
<Style x:Key='DsToggleSwitch' TargetType='CheckBox'>
 <Setter Property='Foreground' Value='{DynamicResource DsInk}'/><Setter Property='FontSize' Value='13'/><Setter Property='MinHeight' Value='28'/><Setter Property='Cursor' Value='Hand'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='CheckBox'><Grid Background='Transparent'><Grid.ColumnDefinitions><ColumnDefinition Width='Auto'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions><Grid Width='42' Height='24' VerticalAlignment='Center'><Border x:Name='Track' Width='40' Height='22' CornerRadius='11' Background='{DynamicResource ToggleTrackOff}' HorizontalAlignment='Center' VerticalAlignment='Center'/><Border x:Name='Thumb' Width='16' Height='16' CornerRadius='8' Background='{DynamicResource ToggleThumb}' HorizontalAlignment='Left' VerticalAlignment='Center' Margin='4,0,0,0'/><Border x:Name='Ring' Width='44' Height='26' CornerRadius='13' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' HorizontalAlignment='Center' VerticalAlignment='Center' IsHitTestVisible='False'/></Grid><ContentPresenter x:Name='ContentHost' Grid.Column='1' Margin='8,0,0,0' VerticalAlignment='Center' RecognizesAccessKey='True'/></Grid><ControlTemplate.Triggers><Trigger Property='Content' Value='{x:Null}'><Setter TargetName='ContentHost' Property='Margin' Value='0'/></Trigger><Trigger Property='IsChecked' Value='True'><Setter TargetName='Track' Property='Background' Value='{DynamicResource ToggleTrackOn}'/><Setter TargetName='Thumb' Property='HorizontalAlignment' Value='Right'/><Setter TargetName='Thumb' Property='Margin' Value='0,0,4,0'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsNavRailItem' TargetType='Button' BasedOn='{StaticResource DsFieldBase}'>
 <Setter Property='Background' Value='Transparent'/><Setter Property='BorderBrush' Value='Transparent'/><Setter Property='BorderThickness' Value='1'/><Setter Property='Foreground' Value='{DynamicResource DsMuted}'/><Setter Property='HorizontalContentAlignment' Value='Left'/><Setter Property='Padding' Value='10,8'/><Setter Property='MinHeight' Value='36'/><Setter Property='Cursor' Value='Hand'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='10'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' VerticalAlignment='Center' HorizontalAlignment='{TemplateBinding HorizontalContentAlignment}' RecognizesAccessKey='True'/><Border x:Name='Ring' CornerRadius='10' Margin='-2' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsHover}'/><Setter Property='Foreground' Value='{DynamicResource DsInk}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsPressed}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsNavRailItemActive' TargetType='Button' BasedOn='{StaticResource DsNavRailItem}'>
 <Setter Property='Background' Value='{DynamicResource NavItemActiveBg}'/><Setter Property='BorderBrush' Value='{DynamicResource NavItemActiveBorder}'/><Setter Property='Foreground' Value='{DynamicResource NavIndicator}'/><Setter Property='FontWeight' Value='SemiBold'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='10'/><Border x:Name='Indicator' Width='3' CornerRadius='2' Background='{DynamicResource NavIndicator}' HorizontalAlignment='Left' Margin='0,7,0,7'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' VerticalAlignment='Center' HorizontalAlignment='{TemplateBinding HorizontalContentAlignment}' RecognizesAccessKey='True'/><Border x:Name='Ring' CornerRadius='10' Margin='-2' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource AccentSoft}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
<Style x:Key='DsSoftButton' TargetType='Button' BasedOn='{StaticResource DsButtonBase}'>
 <Setter Property='Background' Value='{DynamicResource AccentSoft}'/><Setter Property='BorderBrush' Value='{DynamicResource AccentSoftBorder}'/><Setter Property='Foreground' Value='{DynamicResource AccentSoftInk}'/><Setter Property='FontWeight' Value='SemiBold'/>
</Style>
<Style x:Key='DsGhostButton' TargetType='Button' BasedOn='{StaticResource DsButtonBase}'>
 <Setter Property='Background' Value='Transparent'/><Setter Property='BorderBrush' Value='Transparent'/><Setter Property='Foreground' Value='{DynamicResource DsInk}'/>
 <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'><Grid><Border x:Name='Frame' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}'/><ContentPresenter x:Name='Face' Margin='{TemplateBinding Padding}' RecognizesAccessKey='True' VerticalAlignment='Center' HorizontalAlignment='Center'/><Border x:Name='Ring' CornerRadius='{Binding ActualHeight, RelativeSource={RelativeSource Self}, Converter={StaticResource DsPillCorners}}' Margin='-3' BorderThickness='1.5' BorderBrush='{DynamicResource DsFocus}' Visibility='Collapsed' IsHitTestVisible='False'/></Grid><ControlTemplate.Triggers><Trigger Property='IsMouseOver' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsHover}'/></Trigger><Trigger Property='IsPressed' Value='True'><Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsPressed}'/></Trigger><Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='Ring' Property='Visibility' Value='Visible'/></Trigger><Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.5'/></Trigger></ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
</Style>
</ResourceDictionary>";
        internal static void Apply(Window window)
        {
            DesktopTheme.Attach(window);
            var theme = (ResourceDictionary)XamlReader.Parse(Xaml);
            if (SystemParameters.HighContrast)
            {
                theme["DsInk"] = SystemColors.WindowTextBrush;
                theme["DsMuted"] = SystemColors.WindowTextBrush;
                theme["DsSurface"] = SystemColors.WindowBrush;
                theme["DsField"] = SystemColors.WindowBrush;
                theme["DsLine"] = SystemColors.WindowTextBrush;
                theme["DsHover"] = SystemColors.ControlBrush;
                theme["DsAccent"] = SystemColors.HighlightBrush;
                theme["DsPressed"] = SystemColors.ControlBrush;
                theme["DsFocus"] = SystemColors.HighlightBrush;
                theme["DsError"] = SystemColors.WindowTextBrush;
                theme["DsLineStrong"] = SystemColors.WindowTextBrush;
                theme["DsBtnBg"] = SystemColors.ControlBrush; theme["DsBtnLine"] = SystemColors.WindowTextBrush;
                theme["DsBtnHover"] = SystemColors.ControlBrush; theme["DsBtnPressed"] = SystemColors.ControlDarkBrush;
                theme["DsPrimaryBg"] = SystemColors.HighlightBrush; theme["DsPrimaryHover"] = SystemColors.HighlightBrush;
                theme["DsPrimaryPressed"] = SystemColors.HighlightBrush; theme["DsPrimaryFg"] = SystemColors.HighlightTextBrush; theme["DsPrimaryLine"] = SystemColors.HighlightBrush;
                theme["DsDangerBg"] = SystemColors.WindowBrush; theme["DsDangerFg"] = SystemColors.WindowTextBrush;
                theme["DsDangerLine"] = SystemColors.WindowTextBrush; theme["DsDangerHover"] = SystemColors.ControlBrush; theme["DsDangerPressed"] = SystemColors.ControlBrush;
                theme["CardBg"] = SystemColors.WindowBrush; theme["CardBorder"] = SystemColors.WindowTextBrush;
                theme["NavRailBg"] = SystemColors.WindowBrush; theme["NavItemActiveBg"] = SystemColors.HighlightBrush;
                theme["NavItemActiveBorder"] = SystemColors.WindowTextBrush; theme["NavIndicator"] = SystemColors.HighlightTextBrush;
                theme["ToggleTrackOff"] = SystemColors.ControlBrush; theme["ToggleTrackOn"] = SystemColors.HighlightBrush;
                theme["ToggleThumb"] = SystemColors.HighlightTextBrush;
                theme["AccentSoft"] = SystemColors.ControlBrush; theme["AccentSoftBorder"] = SystemColors.WindowTextBrush;
                theme["AccentSoftInk"] = SystemColors.WindowTextBrush; theme["BottomBarBg"] = SystemColors.WindowBrush;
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
                    if (c.MaxHeight >= 40) c.MinHeight = Math.Max(32, c.MinHeight);
                    c.Padding = new Thickness(12, 6, 12, 6);
                    // Keep MinHeight=32 without locking Height=32 so tall CJK/Cyrillic glyphs
                    // and 125%-200% DPI scaling never clip vertically inside inputs or ComboBoxes.
                }
                else if (c is Button && Double.IsNaN(c.Width))
                {
                    if (c.MaxHeight >= 40) c.MinHeight = Math.Max(32, c.MinHeight);
                    c.Padding = new Thickness(12, 6, 12, 6);
                }
            }
            foreach (var child in LogicalTreeHelper.GetChildren(root))
            {
                var dep = child as DependencyObject;
                if (dep != null) NormalizeForm(dep);
            }
        }

        private static readonly DependencyProperty DotBreathingProperty =
            DependencyProperty.RegisterAttached("DotBreathingActive", typeof(bool), typeof(DesignSystem), new PropertyMetadata(false));

        internal static void UpdateDotBreathing(System.Windows.Shapes.Ellipse dot, bool active)
        {
            if (dot == null) return;
            bool enabled = SystemParameters.ClientAreaAnimation;
            var raw = Environment.GetEnvironmentVariable("OCU_REDUCED_MOTION");
            if (!String.IsNullOrEmpty(raw) && raw.Trim() != "0") enabled = false;
            bool want = active && enabled;
            bool current = (bool)dot.GetValue(DotBreathingProperty);
            if (want == current) return;
            dot.SetValue(DotBreathingProperty, want);
            dot.BeginAnimation(UIElement.OpacityProperty, null);
            if (want)
            {
                var anim = new System.Windows.Media.Animation.DoubleAnimation(1.0, 0.38, new Duration(TimeSpan.FromMilliseconds(700)))
                {
                    AutoReverse = true,
                    RepeatBehavior = System.Windows.Media.Animation.RepeatBehavior.Forever,
                    EasingFunction = new System.Windows.Media.Animation.SineEase { EasingMode = System.Windows.Media.Animation.EasingMode.EaseInOut }
                };
                dot.BeginAnimation(UIElement.OpacityProperty, anim);
            }
            else
            {
                dot.Opacity = 1.0;
            }
        }

        internal static void PlayEntrance(FrameworkElement target)
        {
            if (target == null || !SystemParameters.ClientAreaAnimation) return;
            var raw = Environment.GetEnvironmentVariable("OCU_REDUCED_MOTION");
            if (!String.IsNullOrEmpty(raw) && raw.Trim() != "0") return;
            target.BeginAnimation(UIElement.OpacityProperty, null);
            target.Opacity = 1.0;
            var tt = new System.Windows.Media.TranslateTransform(0, 0);
            target.RenderTransform = tt;
            var fade = new System.Windows.Media.Animation.DoubleAnimation(0.0, 1.0, new Duration(TimeSpan.FromMilliseconds(220)))
            {
                EasingFunction = new System.Windows.Media.Animation.CubicEase { EasingMode = System.Windows.Media.Animation.EasingMode.EaseOut },
                FillBehavior = System.Windows.Media.Animation.FillBehavior.Stop
            };
            var slide = new System.Windows.Media.Animation.DoubleAnimation(5.0, 0.0, new Duration(TimeSpan.FromMilliseconds(220)))
            {
                EasingFunction = new System.Windows.Media.Animation.CubicEase { EasingMode = System.Windows.Media.Animation.EasingMode.EaseOut },
                FillBehavior = System.Windows.Media.Animation.FillBehavior.Stop
            };
            target.BeginAnimation(UIElement.OpacityProperty, fade);
            tt.BeginAnimation(System.Windows.Media.TranslateTransform.YProperty, slide);
        }

        internal static void StyleAction(Button button, bool primary = false, bool destructive = false)
        {
            button.MinHeight = 32;
            button.Padding = DesktopTheme.Space("ControlPadding");
            button.Margin = new Thickness(0, 0, 8, 8);
            button.FontWeight = FontWeights.SemiBold;
            // Resolve the style from the owning window when the button joins its tree.
            if (primary) button.SetResourceReference(FrameworkElement.StyleProperty, "DsPrimaryButton");
            else if (destructive) button.SetResourceReference(FrameworkElement.StyleProperty, "DsDangerButton");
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
            input.MinHeight = 32;
            input.Padding = new Thickness(12, 6, 12, 6);
            input.Margin = new Thickness(0, 0, 0, 16);
            AutomationProperties.SetName(input, label);
            panel.Children.Add(input);
        }
    }

    // Pure visual mapping from status dot brush saturation to lit/glow opacity. No app state access.
    public sealed class StatusLitOpacityConverter : System.Windows.Data.IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, System.Globalization.CultureInfo culture)
        {
            var b = value as SolidColorBrush;
            if (b == null) return 0.0;
            var c = b.Color;
            int max = Math.Max(c.R, Math.Max(c.G, c.B));
            int min = Math.Min(c.R, Math.Min(c.G, c.B));
            bool lit = (max - min) >= 34;
            string mode = parameter != null ? parameter.ToString() : "";
            if (mode == "node") return lit ? 1.0 : 0.84;
            if (mode == "label") return lit ? 1.0 : 0.85;
            if (!lit) return 0.0;
            return mode == "glow" ? 0.14 : 1.0;
        }

        public object ConvertBack(object value, Type targetType, object parameter, System.Globalization.CultureInfo culture)
        {
            throw new NotSupportedException();
        }
    }
}
