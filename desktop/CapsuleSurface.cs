using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using Ellipse = System.Windows.Shapes.Ellipse;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal sealed class CapsuleSurface
    {
        internal readonly Border Root;
        internal readonly StackPanel Body;
        internal readonly Button Mic, Stop, Pause, Expand, Close;
        internal readonly WaveformMeter Wave;
        internal readonly TextBlock Caption, History, Model, Phase, Steps;
        internal readonly FrameworkElement Grip;
        private string visualPhase;
        private readonly SolidColorBrush edge = new SolidColorBrush(Color.FromRgb(91,103,123));
        private readonly Ellipse dot = new Ellipse { Width=7,Height=7,Margin=new Thickness(0,0,4,0),VerticalAlignment=VerticalAlignment.Center };
        private readonly DispatcherTimer captionPan=new DispatcherTimer();
        private string captionFull="";
        private int panIndex;
        private readonly Queue<string> history = new Queue<string>();
        private string lastHistory = "";
        private bool expanded;
        internal bool Expanded { get { return expanded; } }
        internal event Action<bool> ExpandedChanged;
        internal Func<bool> RenderAllowed;
        private bool CanRender(){return RenderAllowed==null||RenderAllowed();}
        private static Brush B(string color) { return (Brush)new BrushConverter().ConvertFromString(color); }
        private static TextBlock Label(double size, string color) { return new TextBlock { FontSize=size, Foreground=B(color), TextTrimming=TextTrimming.CharacterEllipsis, VerticalAlignment=VerticalAlignment.Center }; }
        private static Button ActionButton(string symbol, string key)
        {
            var b = new Button { Content=symbol, ToolTip=I18n.T("capsule."+key), Width=25, Height=25, Margin=new Thickness(1,0,0,0), FontSize=14, Foreground=B("#E9F2FF"), Background=B("#273242"), BorderThickness=new Thickness(0), Cursor=Cursors.Hand, Focusable=false };
            System.Windows.Automation.AutomationProperties.SetName(b, I18n.T("capsule."+key));
            var template=new ControlTemplate(typeof(Button));
            var border=new FrameworkElementFactory(typeof(Border));
            border.SetValue(Border.CornerRadiusProperty,new CornerRadius(13));
            border.SetBinding(Border.BackgroundProperty,new System.Windows.Data.Binding("Background"){ RelativeSource=new System.Windows.Data.RelativeSource(System.Windows.Data.RelativeSourceMode.TemplatedParent) });
            var cp=new FrameworkElementFactory(typeof(ContentPresenter));
            cp.SetValue(FrameworkElement.HorizontalAlignmentProperty,HorizontalAlignment.Center);
            cp.SetValue(FrameworkElement.VerticalAlignmentProperty,VerticalAlignment.Center);
            border.AppendChild(cp); template.VisualTree=border; b.Template=template;
            b.MouseEnter+=delegate{ if(b.IsEnabled)b.Background=B("#3C4B60"); }; b.MouseLeave+=delegate{b.Background=B("#273242");};
            return b;
        }

        internal CapsuleSurface()
        {
            var container=new StackPanel();
            Root=new Border { CornerRadius=new CornerRadius(18), Background=B("#F21A2130"), BorderBrush=edge, BorderThickness=new Thickness(1), Margin=new Thickness(4), Padding=new Thickness(5,2,5,2),UseLayoutRounding=true,SnapsToDevicePixels=true, Child=container,
                Effect=new DropShadowEffect { Color=Colors.Black, BlurRadius=10, ShadowDepth=2, Opacity=0.55 } };
            var row=new Grid { Height=28,UseLayoutRounding=true,SnapsToDevicePixels=true };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=new GridLength(63) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=new GridLength(32) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=new GridLength(29) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=new GridLength(1,GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=new GridLength(57) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width=GridLength.Auto });
            var grip=new StackPanel { Orientation=Orientation.Horizontal, VerticalAlignment=VerticalAlignment.Center, Cursor=Cursors.SizeAll, Background=Brushes.Transparent, Margin=new Thickness(2,0,1,0) };
            Phase=Label(11.5,"#F7F9FF"); Phase.FontWeight=FontWeights.SemiBold; Phase.MaxWidth=49;
            grip.Children.Add(dot);grip.Children.Add(Phase);Grip=grip;
            Grid.SetColumn(grip,0);row.Children.Add(grip);
            Wave=new WaveformMeter {Width=30,Height=15,Visibility=Visibility.Visible,Margin=new Thickness(1,0,1,0),MeterBrush=B("#63DACA")};
            Grid.SetColumn(Wave,1);row.Children.Add(Wave);
            Steps=Label(11,"#8AD5FB"); Steps.HorizontalAlignment=HorizontalAlignment.Center;
            Grid.SetColumn(Steps,2);row.Children.Add(Steps);
            Caption=Label(13,"#F2F5FA"); Caption.TextTrimming=TextTrimming.WordEllipsis; Caption.TextWrapping=TextWrapping.NoWrap; Caption.Margin=new Thickness(2,0,3,0);
            Grid.SetColumn(Caption,3);row.Children.Add(Caption);
            captionPan.Interval=TimeSpan.FromMilliseconds(1150);
            captionPan.Tick+=delegate {
                if(!CanRender()){ClearSensitive();return;}
                if(Caption.ActualWidth<=0||panIndex>=captionFull.Length-1){captionPan.Stop();return;}
                var visible=captionFull.Substring(panIndex);
                var measure=new FormattedText(visible,System.Globalization.CultureInfo.CurrentUICulture,FlowDirection.LeftToRight,
                    new Typeface(Caption.FontFamily,Caption.FontStyle,Caption.FontWeight,Caption.FontStretch),Caption.FontSize,Caption.Foreground,VisualTreeHelper.GetDpi(Caption).PixelsPerDip);
                if(measure.Width<=Caption.ActualWidth){captionPan.Stop();return;}
                int next=captionFull.IndexOf(' ',panIndex);
                if(next<0)
                {
                    // CJK commonly has no word separators; advance whole text
                    // elements, never an individual surrogate or combining mark.
                    if(!Regex.IsMatch(visible,@"[\u2E80-\u9FFF\uAC00-\uD7AF]")){captionPan.Stop();return;}
                    int[] elements=System.Globalization.StringInfo.ParseCombiningCharacters(visible);
                    if(elements.Length<7){captionPan.Stop();return;}
                    panIndex+=elements[6];
                }
                else panIndex=next+1;
                Caption.Text=captionFull.Substring(panIndex);
            };
            Model=Label(10,"#B9C7DC"); Model.Margin=new Thickness(2,0,2,0);
            Grid.SetColumn(Model,4);row.Children.Add(Model);
            Mic=ActionButton("","mic");Mic.FontFamily=new FontFamily("Segoe MDL2 Assets"); Pause=ActionButton("Ⅱ","pause");Stop=ActionButton("■","stop");Expand=ActionButton("⌄","expand");Close=ActionButton("×","close");
            var actions=new StackPanel { Orientation=Orientation.Horizontal,VerticalAlignment=VerticalAlignment.Center };
            foreach (var button in new[]{Mic,Pause,Stop,Expand,Close})actions.Children.Add(button);
            Grid.SetColumn(actions,5);row.Children.Add(actions);
            container.Children.Add(row);
            Body=new StackPanel { Visibility=Visibility.Collapsed, Margin=new Thickness(3,6,3,2) };
            History=new TextBlock { TextWrapping=TextWrapping.Wrap, FontSize=12, Foreground=B("#D3DCEB"), Margin=new Thickness(8,4,8,4) };
            container.Children.Add(Body);
            SetPhase("idle","","");
            Wave.Reset();
        }

        internal void ApplyLanguage()
        {
            if(!CanRender()){ClearSensitive();return;}
            UpdateExpandButton(expanded);
            foreach (var pair in new[] { Tuple.Create(Mic,"mic"), Tuple.Create(Pause,"pause"), Tuple.Create(Stop,"stop"), Tuple.Create(Close,"close") })
            {
                string lbl=I18n.T("capsule."+pair.Item2);
                pair.Item1.ToolTip=lbl;
                System.Windows.Automation.AutomationProperties.SetName(pair.Item1,lbl);
            }
            if(!String.IsNullOrEmpty(visualPhase))
            {
                Phase.Text=I18n.T("capsule."+visualPhase);
                Phase.ToolTip=Phase.Text;
                System.Windows.Automation.AutomationProperties.SetName(Phase,Phase.Text);
            }
        }

        internal void SetExpanded(bool value)
        {
            if(!CanRender()){ClearSensitive();return;}
            bool changed=expanded!=value;
            expanded=value;Body.Visibility=value?Visibility.Visible:Visibility.Collapsed;
            UpdateExpandButton(value);Root.CornerRadius=new CornerRadius(value?20:18);
            if(changed&&ExpandedChanged!=null)ExpandedChanged(value);
        }
        private void UpdateExpandButton(bool value)
        {
            Expand.Content=value?"⌃":"⌄";
            string label=I18n.T(value?"capsule.collapse":"capsule.expand");
            Expand.ToolTip=label;
            System.Windows.Automation.AutomationProperties.SetName(Expand,label);
        }
        internal void SetPhase(string phase,string step,string model,bool canPause=false,bool canStop=false,string detail=null)
        {
            if(!CanRender()){ClearSensitive();return;}
            string key="unknown", color="#E88C86";
            if(phase=="idle") {key="idle";color="#8390A3";}
            else if(phase=="listening"){key="listening";color="#4CE5C3";}
            else if(phase=="waiting"||phase=="request"||phase=="clarify"){key="waiting";color="#F4B95B";}
            else if(phase=="pick"){key="pick";color="#F4B95B";}
            else if(phase=="paused"||phase=="stale"||phase=="busy"||phase=="uncertain"){key="paused";color="#E9B565";}
            else if(phase=="observing"||phase=="planning"||phase=="executing"||phase=="feedback"){key="executing";color="#61B8FF";}
            else if(phase=="offline"||phase=="failed"||phase=="disconnected"||phase=="excluded"||phase=="invalid"){key="offline";color="#E88C86";}
            else if(phase=="transcribing"){key="transcribing";color="#61B8FF";}
            else if(phase=="stopping"){key="stopping";color="#E9B565";}
            else if(phase=="stopped"){key="stopped";color="#E88C86";}
            else if(phase=="rejected"){key="rejected";color="#E88C86";}
            else if(phase=="unpaired"){key="unpaired";color="#F4B95B";}
            else if(phase=="configure"){key="configure";color="#F4B95B";}
            else if(phase=="done"||phase=="answered"||phase=="changed"||phase=="unchanged"||phase=="finished"){key="complete";color="#4CE5C3";}
            Phase.Text=I18n.T("capsule."+key);Phase.ToolTip=String.IsNullOrWhiteSpace(detail)?Phase.Text:detail;System.Windows.Automation.AutomationProperties.SetName(Phase,Phase.ToolTip as string);
            if (visualPhase != key)
            {
                visualPhase=key;dot.Fill=B(color);edge.Color=((SolidColorBrush)B(color)).Color;
                edge.BeginAnimation(Brush.OpacityProperty,null);edge.Opacity=0.7;
                if(SystemParameters.ClientAreaAnimation&&(key=="waiting"||key=="executing"||key=="listening"||key=="transcribing"))edge.BeginAnimation(Brush.OpacityProperty,new DoubleAnimation(.42,1.0,TimeSpan.FromSeconds(1.15)){AutoReverse=true,RepeatBehavior=RepeatBehavior.Forever});
                if(key!="listening")Wave.Reset();
            }
            Steps.Text=CapsuleText.Safe(step,20);
            Model.Text=CapsuleText.Safe(model,70);Model.ToolTip=Model.Text;
            Pause.IsEnabled=canPause; Stop.IsEnabled=canStop;
        }
        internal void SetCaption(string text,bool complete,bool remember=true)
        {
            if(!CanRender()){ClearSensitive();return;}
            captionPan.Stop();
            captionFull=text??"";panIndex=0;
            if(!complete && captionFull.Length>52)
            {
                var split=captionFull.IndexOf(' ',captionFull.Length-52);
                if(split>=0 && split+1<captionFull.Length)panIndex=split+1;
            }
            Caption.Text=captionFull.Substring(panIndex);
            if(complete&&captionFull.Length>20)captionPan.Start();
            if(remember&&complete&&!String.IsNullOrWhiteSpace(text)&&text!=lastHistory)
            {
                lastHistory=text;history.Enqueue(text);
                while(history.Count>12)history.Dequeue();
                History.Text=String.Join("\n\n",history.ToArray());
            }
        }
        internal void ClearCaption(){captionPan.Stop();captionFull="";panIndex=0;Caption.Text="";}
        internal void ClearSensitive()
        {
            ClearCaption();history.Clear();lastHistory="";History.Text="";Model.Text="";Model.ToolTip=null;
            Steps.Text="";Phase.Text="";visualPhase=null;Wave.Reset();edge.BeginAnimation(Brush.OpacityProperty,null);
            expanded=false;Body.Visibility=Visibility.Collapsed;UpdateExpandButton(false);
            Mic.IsEnabled=false;Pause.IsEnabled=false;Stop.IsEnabled=false;Expand.IsEnabled=false;
        }
    }

    // Same surface, no separate overlay HWND. All displays require the owner's
    // verified expected WDA; a capture-policy failure never exposes model content.
    internal sealed class CapsuleSubtitle
    {
        private readonly CapsuleSurface surface;
        private readonly Func<bool> excluded;
        private readonly Dispatcher dispatcher;
        private readonly DispatcherTimer fadeTimer;
        private SubtitleSettings settings;
        private bool disposed, privateCaption;
        private int generation;
        private object streamOwner;
        private bool Streaming { get { return streamOwner != null; } }
        internal event Action<string> DetailAvailable;
        internal CapsuleSubtitle(CapsuleSurface value,SubtitleSettings initial,Func<bool> captureExcluded)
        {
            surface=value;settings=initial;excluded=captureExcluded;dispatcher=surface.Root.Dispatcher;
            fadeTimer=new DispatcherTimer();fadeTimer.Tick+=delegate{fadeTimer.Stop();if(!excluded()){surface.ClearSensitive();return;}if(!settings.Pinned&&!Streaming)surface.ClearCaption();};
            ApplySettings(initial);
        }
        private void Run(Action action)
        {
            int current=generation;
            if(dispatcher.CheckAccess()){if(!disposed&&current==generation)action();}
            else dispatcher.BeginInvoke(new Action(delegate{if(!disposed&&current==generation)action();}));
        }
        private void Display(string text,bool persistent,bool complete,bool trusted=false,bool sensitive=false)
        {
            if(disposed||!excluded()){surface.ClearSensitive();return;}
            if(!settings.Enabled){surface.ClearCaption();return;}
            var clean=CapsuleText.Safe(text,2000,trusted);
            privateCaption=sensitive;
            surface.SetCaption(clean,complete,!sensitive);
            if(!sensitive&&complete&&clean.Length>72&&DetailAvailable!=null)DetailAvailable(clean);
            fadeTimer.Stop();
            if(!persistent&&!settings.Pinned){fadeTimer.Interval=TimeSpan.FromSeconds(settings.AutoFadeSeconds);fadeTimer.Start();}
        }
        internal void ApplySettings(SubtitleSettings next)
        {
            if(next==null)return;settings=next;settings.Clamp();
            Run(delegate{
                double scaled=Math.Max(14,Math.Min(26,settings.FontSize));
                surface.Caption.FontSize=scaled;
                surface.Caption.Opacity=settings.Opacity;
                var row=surface.Caption.Parent as Grid;
                if(row!=null)row.Height=Math.Max(30,Math.Min(46,scaled+16));
                surface.Caption.MinWidth=220;
                if(!settings.Enabled)surface.ClearCaption();
            });
        }
        internal bool IsCaptureExcluded(){return excluded();}
        internal void AttachTargetWindow(IntPtr hwnd) { }
        internal void ShowMessage(string text,string stepBadge=null,bool persistent=false){Run(delegate{streamOwner=null;Display(text,persistent,true);});}
        // Approval/Guide captions never enter history or expanded details, which
        // become capture-visible again only after their backend has retired.
        internal void ShowTrustedApproval(string text,string stepBadge=null){Run(delegate{streamOwner=null;Display(text,true,true,true,true);});}
        internal void ShowPrivateMessage(string text,string stepBadge=null,bool persistent=true){Run(delegate{streamOwner=null;Display(text,persistent,true,false,true);});}
        internal void RetirePrivateCaption(){generation++;streamOwner=null;if(privateCaption){privateCaption=false;fadeTimer.Stop();surface.ClearCaption();}}
        internal void ShowPreview(string text){ShowMessage(String.IsNullOrWhiteSpace(text)?I18n.T("capsule.preview"):text);}
        private bool OwnsStream(object owner) { return owner != null && Object.ReferenceEquals(owner,streamOwner); }
        internal void BeginStream(object owner){Run(delegate{streamOwner=owner;fadeTimer.Stop();surface.ClearCaption();});}
        internal void UpdateStream(object owner,string accumulated){Run(delegate{if(OwnsStream(owner)&&settings.StreamingEnabled)Display(CapsuleText.CompleteStream(accumulated),true,false);});}
        internal void FinishStream(object owner,string text){Run(delegate{if(!OwnsStream(owner))return;streamOwner=null;Display(text,false,true);});}
        internal void CancelStream(object owner){Run(delegate{if(!OwnsStream(owner))return;streamOwner=null;fadeTimer.Stop();surface.ClearCaption();});}
        internal void CancelPending(){generation++;streamOwner=null;fadeTimer.Stop();}
        internal void ShowStopped(){generation++;Run(delegate{streamOwner=null;Display(I18n.T("bar.stopped"),false,true);});}
        internal void Close(){generation++;disposed=true;fadeTimer.Stop();surface.ClearCaption();}
    }

    internal sealed class CapsulePlacement
    {
        public string Screen {get;set;} public double X {get;set;} public double Y {get;set;}
        private static string FileName {get{return Path.Combine(AppPaths.GetUserDataDir(),"capsule-position.json");}}
        internal static CapsulePlacement Read()
        {
            try{var p=new JavaScriptSerializer().Deserialize<CapsulePlacement>(File.ReadAllText(FileName));if(p!=null&&p.X>=0&&p.X<=1&&p.Y>=0&&p.Y<=1)return p;}catch{}
            return null;
        }
        internal void Save()
        {
            try{var file=FileName;Directory.CreateDirectory(Path.GetDirectoryName(file));var tmp=file+"."+Guid.NewGuid().ToString("N")+".tmp";File.WriteAllText(tmp,new JavaScriptSerializer().Serialize(this));if(File.Exists(file))File.Replace(tmp,file,null);else File.Move(tmp,file);}catch{}
        }
    }
}
