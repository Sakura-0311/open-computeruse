using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Markup;

namespace OpenComputerUseDesktop
{
    // A real single-selection control: keyboard and accessibility use the same
    // draft selection as a pointer click, without a separate popup window.
    internal sealed class ModelRoutePicker : ListBox
    {
        private const string Palette = @"
<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'
                    xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'>
  <Style x:Key='RouteCard' TargetType='ListBoxItem'>
    <Setter Property='Foreground' Value='{DynamicResource DsInk}'/>
    <Setter Property='HorizontalContentAlignment' Value='Stretch'/>
    <Setter Property='VerticalContentAlignment' Value='Center'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='FocusVisualStyle' Value='{x:Null}'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ListBoxItem'>
          <Border x:Name='Frame' MinHeight='44' Margin='0,0,6,6' Padding='10,6'
                  CornerRadius='8' Background='{DynamicResource DsSurface}'
                  BorderBrush='{DynamicResource DsLine}' BorderThickness='1'
                  SnapsToDevicePixels='True'>
            <Grid>
              <Grid.ColumnDefinitions><ColumnDefinition Width='21'/><ColumnDefinition Width='*'/></Grid.ColumnDefinitions>
              <Grid HorizontalAlignment='Left' VerticalAlignment='Center' Width='14' Height='14'>
                <Ellipse Stroke='{DynamicResource DsMuted}' StrokeThickness='1.2'/>
                <Ellipse x:Name='Dot' Width='6' Height='6' Fill='{DynamicResource DsInk}' Visibility='Collapsed'/>
              </Grid>
              <TextBlock Grid.Column='1' Text='{Binding Content, RelativeSource={RelativeSource TemplatedParent}}'
                         TextWrapping='Wrap' VerticalAlignment='Center'/>
            </Grid>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsHover}'/>
            </Trigger>
            <Trigger Property='IsSelected' Value='True'>
              <Setter TargetName='Frame' Property='Background' Value='{DynamicResource DsAccent}'/>
              <Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/>
              <Setter TargetName='Dot' Property='Visibility' Value='Visible'/>
              <Setter Property='FontWeight' Value='SemiBold'/>
            </Trigger>
            <Trigger Property='IsKeyboardFocusWithin' Value='True'>
              <Setter TargetName='Frame' Property='BorderBrush' Value='{DynamicResource DsFocus}'/>
              <Setter TargetName='Frame' Property='BorderThickness' Value='2'/>
              <Setter TargetName='Frame' Property='Padding' Value='9,5'/>
            </Trigger>
            <Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.65'/></Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <ControlTemplate x:Key='RouteList' TargetType='ListBox'>
    <ItemsPresenter/>
  </ControlTemplate>
</ResourceDictionary>";
        private static readonly ResourceDictionary Assets = (ResourceDictionary)XamlReader.Parse(Palette);

        internal ModelRoutePicker()
        {
            SelectionMode = SelectionMode.Single;
            ItemContainerStyle = (Style)Assets["RouteCard"];
            Template = (ControlTemplate)Assets["RouteList"];
            ItemsPanel = new ItemsPanelTemplate(new FrameworkElementFactory(typeof(AdaptiveRouteGrid)));
            Margin = new Thickness(0, 0, -6, 10);
            KeyboardNavigation.SetTabNavigation(this, KeyboardNavigationMode.Once);
            KeyboardNavigation.SetDirectionalNavigation(this, KeyboardNavigationMode.Contained);
        }
    }

    internal sealed class AdaptiveRouteGrid : UniformGrid
    {
        private const double TwoColumnMinimumWidth = 430;

        protected override Size MeasureOverride(Size availableSize)
        {
            // Keep the same item containers and focus when the layout reflows.
            int columns = availableSize.Width < TwoColumnMinimumWidth ? 1 : 2;
            if (Columns != columns) Columns = columns;
            return base.MeasureOverride(availableSize);
        }
    }
}
