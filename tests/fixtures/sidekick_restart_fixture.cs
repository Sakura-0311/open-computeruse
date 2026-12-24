using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;

internal static class SidekickRestartFixture
{
    private static Assembly source;
    private const BindingFlags BF = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
    private static Type T(string name) { return source.GetType("OpenComputerUseDesktop."+name,true); }
    private static object New(string name, params object[] args) { return Activator.CreateInstance(T(name),BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic,null,args,null); }
    private static object Get(object val,string key) { return val.GetType().GetProperty(key,BF).GetValue(val,null); }
    private static void Set(object val,string key,object data) { val.GetType().GetProperty(key,BF).SetValue(val,data,null); }
    private static object F(object val,string key) { return val.GetType().GetField(key,BF).GetValue(val); }
    private static object Invoke(object val,string key,params object[] args)
    {
        var type=val as Type??val.GetType();
        return type.GetMethods(BF).Single(x=>x.Name==key&&x.GetParameters().Length==args.Length).Invoke(val is Type ? null : val,args);
    }
    private static void Check(bool value,string label) { if(!value)throw new Exception(label); }
    private static void Page(object page)
    {
        Check(((ComboBox)F(page,"voiceRoute")).SelectedIndex==2,"Voice route");
        Check(((ComboBox)F(page,"voiceLangCombo")).SelectedIndex==8,"Saved de-DE selection");
        Check(((ComboBox)F(page,"retentionCombo")).SelectedIndex==2,"Saved 7 days selection");
        Check(((FrameworkElement)F(page,"voiceCloudPanel")).Visibility==Visibility.Visible,"Cloud panel hidden on first open");
        Check(((FrameworkElement)F(page,"voiceLocalPanel")).Visibility==Visibility.Collapsed,"Wrong local panel");
        Check(((PasswordBox)F(page,"voiceCloudKey")).Password=="","Voice credential shown");
        Check(((ComboBox)F(page,"voiceHotkeyPreset")).SelectedItem.ToString()=="Ctrl+Shift+F7","Custom hotkey lost");
    }
    private static void PlannerDrafts(object page)
    {
        var listener=new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback,0);
        listener.Start();
        try
        {
            var endpoint="http://127.0.0.1:"+((System.Net.IPEndPoint)listener.LocalEndpoint).Port+"/v1/chat/completions";
            var saved=New("PlannerSettings");
            Set(saved,"Provider",4);Set(saved,"Endpoint",endpoint);Set(saved,"Model","fixture-model-A");Set(saved,"Key","fixture-secret");
            Invoke(saved,"Save");
            var provider=(ComboBox)F(page,"plannerProvider");
            var model=(TextBox)F(page,"plannerModel");
            var url=(TextBox)F(page,"plannerEndpoint");
            var secret=(PasswordBox)F(page,"plannerKey");
            var pixels=(CheckBox)F(page,"plannerPixels");
            var status=(TextBlock)F(page,"plannerTestResult");
            Action reload=()=>Invoke(page,"SyncExternalSettings",null,Invoke(T("PlannerSettings"),"Read"),null,null);
            Action blocked=()=>{
                Invoke(page,"TestPlannerConnection");
                Check(F(page,"plannerTestCancellation")==null,"An unsaved planner draft opened a request");
                Check(status.Visibility==Visibility.Visible&&status.Text==(string)Invoke(T("I18n"),"T","sidekick.planner_test_save_first"),"Missing localized draft warning");
                Check(!listener.Pending(),"A request reached the previous saved route");
            };
            reload();
            Check(!(bool)Invoke(page,"HasUnsavedPlannerDraft"),"Clean saved form marked dirty");
            model.Text="fixture-model-B"; blocked();
            reload();url.Text="http://127.0.0.1:1/v1/chat/completions";blocked();
            reload();secret.Password="fixture-new-secret";blocked();
            reload();pixels.IsChecked=true;blocked();
            reload();provider.SelectedIndex=0;blocked();
            foreach(var lang in new[]{"zh-CN","zh-TW","en-US","de-DE","fr-FR","it-IT","ja-JP","ko-KR","ru-RU"})
            {
                Invoke(T("I18n"),"SetLocale",lang,false);Invoke(page,"ApplyLanguage");
                reload();model.Text="fixture-model-B";blocked();
            }
            reload();
            Check(!(bool)Invoke(page,"HasUnsavedPlannerDraft"),"Saved form remains dirty after reload");
            var locked=New("PlannerSettings");
            Set(locked,"Provider",4);Set(locked,"Endpoint",endpoint);Set(locked,"Model","fixture-locked-model");Set(locked,"Key","fixture-lock-secret");
            Invoke(locked,"SaveLocked");
            var route=Invoke(T("PlannerSettings"),"ResolveEffective",new object[]{null});
            string label=(string)Invoke(T("SidekickPage"),"PlannerTestRoute",route);
            Check(label.Contains("fixture-locked-model")&&label.Contains(endpoint)&&!label.Contains("fixture-lock-secret")&&!label.Contains("fixture-model-A"),"Test target omits effective lock or reveals a secret");
            Invoke(T("PlannerSettings"),"ClearLocked");
            Invoke(T("PlannerSettings"),"Clear");
            reload();
            provider.SelectedIndex=4;url.Text=endpoint;model.Text="fixture-new-first-model";blocked();
            Console.WriteLine("PLANNER DRAFT GUARDS AND EFFECTIVE ROUTE LABEL OK");
        }
        finally {listener.Stop();}
    }
    private static System.Collections.Generic.IEnumerable<string> LogicalText(DependencyObject root)
    {
        var text=root as TextBlock;
        if(text!=null)yield return text.Text;
        foreach(var child in LogicalTreeHelper.GetChildren(root))
        {
            var dep=child as DependencyObject;
            if(dep!=null)foreach(var value in LogicalText(dep))yield return value;
        }
    }
    private static void ScopedGrantsUi(string state)
    {
        // Render only synthetic records in a never-shown window. Do not invoke
        // the grant store or any real approval action.
        var scope=new System.Collections.Generic.Dictionary<string,object>{
            {"path",Path.Combine(state,"fixture.exe")},{"sha256",new string('a',64)},
            {"action","observe"},{"risk","L1"},{"source","fixture-client"},{"boundary",""}};
        var entry=new System.Collections.Generic.Dictionary<string,object>{
            {"scope",scope},{"id","fixture-id"},{"created",100.0},{"last_used",101.0},
            {"duration","30d"},{"expires",102.0}};
        var data=new System.Collections.Generic.Dictionary<string,object>{
            {"enabled",false},{"grants",new object[]{entry}}};
        foreach(var lang in new[]{"zh-CN","zh-TW","en-US","de-DE","fr-FR","it-IT","ja-JP","ko-KR","ru-RU"})
        {
            Invoke(T("I18n"),"SetLocale",lang,false);
            var win=New("GrantsWindow",null,state);
            var rows=(StackPanel)F(win,"rows");
            var notice=(TextBlock)F(win,"notice");
            var launch=(CheckBox)F(win,"rememberedLaunch");
            var launchCard=(Border)F(win,"rememberedLaunchCard");
            data.Remove("allow_remembered_launch");
            scope["action"]="observe";scope["risk"]="L1";scope["source"]="fixture-client";scope["boundary"]="";
            Check(launchCard.Visibility==Visibility.Collapsed&&launch.IsChecked==false&&!launch.IsEnabled,"Unverified opt-in visible before store response");
            data["enabled"]=false;
            Invoke(win,"RenderEntries",data);
            Check(rows.Children.Count==1&&notice.Text==(string)Invoke(T("I18n"),"T","grants.inactive"),"Disabled grant state not disclosed");
            var texts=LogicalText(rows).ToArray();
            string boundary=(string)Invoke(T("I18n"),"T","grants.boundary")+"  "+(string)Invoke(T("I18n"),"T","grants.current_app");
            string subject=(string)Invoke(T("I18n"),"T","grants.source")+"  fixture-client";
            Check(texts.Contains(boundary)&&texts.Contains(subject),"Scope and subject not separately disclosed");
            Check(texts.Any(x=>x.Contains((string)Invoke(T("I18n"),"T","grants.expired"))),"Expired grant state not disclosed");
            data["enabled"]=true;
            Invoke(win,"RenderEntries",data);
            Check(notice.Visibility==Visibility.Collapsed&&rows.Children.Count==1,"Enabled grant display incorrect");
            Check(launchCard.Visibility==Visibility.Collapsed&&!launch.IsEnabled,"Unsupported backend exposes fake opt-in");
            data["allow_remembered_launch"]=false;
            Invoke(win,"RenderEntries",data);
            Check(launchCard.Visibility==Visibility.Visible&&launch.IsChecked==false&&launch.IsEnabled,"Supported default must be visible and off");
            data["enabled"]=false;
            Invoke(win,"RenderEntries",data);
            Check(launch.IsChecked==false&&!launch.IsEnabled,"Scoped master off must block enabling high-risk opt-in");
            data["enabled"]=true;data["allow_remembered_launch"]=true;
            scope["action"]="launch";scope["risk"]="L3";scope["source"]="MCP full-access-local_http fixture";scope["boundary"]="typed-installed-launch:no-args";
            Invoke(win,"RenderEntries",data);
            Check(launch.IsChecked==true&&launch.IsEnabled,"Confirmed backend opt-in state not shown");
            string exact=(string)Invoke(T("I18n"),"T","grants.launch_exact");
            Check(LogicalText(rows).Contains(exact),"Scoped GUI launch not identified");
            scope["source"]="MCP tunnel fixture";
            Invoke(win,"RenderEntries",data);
            Check(!LogicalText(rows).Contains(exact),"Unrelated remote L3 mislabeled as local verified launch");
            data["enabled"]=false;
            Invoke(win,"RenderEntries",data);
            Check(launch.IsChecked==true&&launch.IsEnabled,"Existing opt-in must be revocable even with master off");
            data["allow_remembered_launch"]=false;
            Invoke(win,"RenderEntries",data);
            Check(launch.IsChecked==false&&!launch.IsEnabled,"Confirmed disable did not clear UI");
            string opt=(string)Invoke(T("I18n"),"T","grants.launch_optin_help");
            Check(!String.IsNullOrWhiteSpace(opt)&&opt.Contains("L3")&&opt.Contains("HTTP"),"Localized risk contract incomplete");
        }
        var grantsType=T("GrantsWindow");
        Check(Invoke(grantsType,"RememberedLaunchOperation",null,true,true)==null,"Unknown backend must not admit enable");
        Check(Invoke(grantsType,"RememberedLaunchOperation",false,true,false)==null,"Scoped master off admitted enabling");
        Check((string)Invoke(grantsType,"RememberedLaunchOperation",false,true,true)=="enable_remembered_launch","Wrong opt-in action");
        Check((string)Invoke(grantsType,"RememberedLaunchOperation",true,false,false)=="disable_remembered_launch","Wrong immediate revocation action");
        Check(Invoke(grantsType,"RememberedLaunchOperation",false,false,true)==null,"No-op queued an authorization change");
        Check(!File.Exists(Path.Combine(state,"scope-grants.dpapi")),"Synthetic UI wrote authorization state");
        Console.WriteLine("SCOPED GRANTS UI, SUBJECT, BOUNDARY AND 9 LOCALES OK");
        Console.WriteLine("REMEMBERED LAUNCH DEFAULT-OFF, EXACT BADGE AND UI CONTRACT OK");
    }
    private static void PinnedPauseRoutes()
    {
        // Parse the actual resource but never show the window or construct
        // DesktopView's live controller. Only WPF binding and layout are used.
        Window window;
        using(var stream=source.GetManifestResourceStream("OpenComputerUseDesktop.View.xaml"))
            window=(Window)System.Windows.Markup.XamlReader.Load(stream);
        var strip=(Grid)window.FindName("PinnedControlStrip");
        var pinned=(Button)window.FindName("PinnedControlButton");
        var pinnedLabel=(TextBlock)window.FindName("PinnedControlLabel");
        var pinnedStatus=(TextBlock)window.FindName("PinnedControlStatus");
        var original=(Button)window.FindName("ControlButton");
        var label=(TextBlock)window.FindName("ControlLabel");
        var status=(TextBlock)window.FindName("ControlStatus");
        Check(window.FindName("LegacyPauseLink")==null,"Misleading pause navigation remains");
        Check(strip.Parent==window.FindName("StatusBarGrid")&&Grid.GetRow(strip)==1,"Pause not pinned outside scroll routes");
        var routes=new[]{"Home","Sidekick","Connection","Plugin","Isolated","Authorization","Remote","LocalAgent","Advanced","About"};
        var langs=new[]{"zh-CN","zh-TW","en-US","de-DE","fr-FR","it-IT","ja-JP","ko-KR","ru-RU"};
        foreach(var lang in langs)
        {
            Invoke(T("I18n"),"SetLocale",lang,false);
            foreach(var route in routes)
            {
                ((FrameworkElement)window.FindName("ConsolePage")).Visibility=route=="Home"?Visibility.Visible:Visibility.Collapsed;
                ((FrameworkElement)window.FindName("SidekickPageHost")).Visibility=route=="Sidekick"?Visibility.Visible:Visibility.Collapsed;
                ((FrameworkElement)window.FindName("SettingsPages")).Visibility=route=="Home"||route=="Sidekick"?Visibility.Collapsed:Visibility.Visible;
                foreach(var item in routes.Where(x=>x!="Home"&&x!="Sidekick"))
                    ((FrameworkElement)window.FindName("Settings"+item+"Page")).Visibility=route==item?Visibility.Visible:Visibility.Collapsed;
                original.Visibility=Visibility.Visible;
                foreach(var state in new[]{"pause","resume","pausing","unavailable","full_running_unavailable"})
                {
                    bool enabled=state=="pause"||state=="resume";
                    original.IsEnabled=enabled;
                    label.Text=(string)Invoke(T("I18n"),"T","control."+(state=="resume"?"resume":state=="pausing"?"pausing":"pause"));
                    status.Text=(string)Invoke(T("I18n"),"T","control."+(state=="pause"?"active":state=="resume"?"paused_detail":state=="pausing"?"pausing_detail":state));
                    System.Windows.Threading.Dispatcher.CurrentDispatcher.Invoke(new Action(delegate {}),System.Windows.Threading.DispatcherPriority.DataBind);
                    Check(pinned.IsEnabled==enabled&&pinnedLabel.Text==label.Text&&pinnedStatus.Text==status.Text,"Pinned pause status diverges: "+lang+"/"+route+"/"+state);
                    Check(pinned.Visibility==Visibility.Visible&&strip.Visibility==Visibility.Visible,"Pinned control hidden by route");
                }
            }
            // Actual row layout at narrow and wide supported widths.
            foreach(double width in new[]{360.0,520.0,900.0})
            {
                strip.Measure(new Size(width,200));strip.Arrange(new Rect(0,0,width,strip.DesiredSize.Height));
                Check(pinned.ActualWidth>0&&pinnedStatus.ActualWidth>0&&pinned.ActualWidth+pinned.Margin.Right+pinnedStatus.ActualWidth<=width+1,"Pinned control row overlap");
            }
        }
        Console.WriteLine("PINNED CONTROL REAL XAML, 10 ROUTES, 9 LOCALES, 5 STATES OK");
    }
    [STAThread]
    private static int Main(string[] args)
    {
        string state=Environment.GetEnvironmentVariable("GEMINI_MCP_STATE_DIR");
        Check(!String.IsNullOrEmpty(state)&&Path.GetFileName(state)=="fixture"&&Directory.Exists(state),"Fixture state required");
        source=Assembly.LoadFile(Path.GetFullPath(args[0]));
        Check((string)Invoke(T("AppPaths"),"GetUserDataDir")==state,"Wrong state directory");
        if(args[1]=="save")
        {
            var sk=New("SidekickSettings");
            Set(sk,"LogRetentionDays",7);
            Invoke(sk,"Save");
            var voice=New("VoiceSettings");
            Set(voice,"Configured",true);Set(voice,"Route",2);
            Set(voice,"LanguageMode","de-DE");Set(voice,"CloudEndpoint","http://127.0.0.1:1/v1/audio/transcriptions");Set(voice,"CloudKey","fixture");
            Set(voice,"HotkeyModifiers",(uint)6);Set(voice,"HotkeyVk",(uint)0x76);
            Set(voice,"HotkeyLabel","Ctrl+Shift+F7");Invoke(voice,"Save");
            Console.WriteLine("SAVE OK");
            return 0;
        }
        var vpath=Path.Combine(state,"voice-settings.dpapi");
        var spath=Path.Combine(state,"sidekick-settings.json");
        var vbefore=File.ReadAllBytes(vpath);var sbefore=File.ReadAllBytes(spath);
        Invoke(T("I18n"),"SetLocale","en-US",false);
        var page=New("SidekickPage",Invoke(T("SidekickSettings"),"Read"));
        Page(page);
        foreach(var lang in new[]{"zh-CN","zh-TW","en-US","de-DE","fr-FR","it-IT","ja-JP","ko-KR","ru-RU"})
        {
            Invoke(T("I18n"),"SetLocale",lang,false);Invoke(page,"ApplyLanguage");Page(page);
            Check(File.ReadAllBytes(vpath).SequenceEqual(vbefore)&&File.ReadAllBytes(spath).SequenceEqual(sbefore),"Initialization/retranslation wrote settings");
        }
        PlannerDrafts(page);
        ScopedGrantsUi(state);
        PinnedPauseRoutes();
        ((CheckBox)F(page,"voiceHotkeyToggle")).RaiseEvent(new RoutedEventArgs(ButtonBase.ClickEvent));
        var read=Invoke(T("VoiceSettings"),"Read");
        Check((string)Get(read,"LanguageMode")=="de-DE","Unrelated auto save overwrote language");
        Check((int)Get(Invoke(T("SidekickSettings"),"Read"),"LogRetentionDays")==7,"Retention changed");
        // Detached actual layout helper, measure and arrange controls without displaying a window.
        var health=new Grid();health.ColumnDefinitions.Add(new ColumnDefinition());health.ColumnDefinitions.Add(new ColumnDefinition());
        var local=new Border();var tunnel=new Border();health.Children.Add(local);health.Children.Add(tunnel);
        foreach(bool narrow in new[]{true,false,true})
        {
            Invoke(T("DesktopView"),"ArrangeHealthCards",health,local,tunnel,narrow);
            double width=narrow?520:900;
            health.Measure(new Size(width,500));health.Arrange(new Rect(0,0,width,500));
            Check(Grid.GetColumnSpan(local)==(narrow?2:1)&&Grid.GetColumnSpan(tunnel)==(narrow?2:1),"Span incorrect");
            Check(Grid.GetColumn(tunnel)==(narrow?0:1)&&Grid.GetRow(tunnel)==(narrow?1:0),"Row/column incorrect");
            Check(local.ActualWidth > (narrow?width-1:width*0.45),"Local width");
            Check(tunnel.ActualWidth > (narrow?width-1:width*0.45),"Tunnel width");
        }
        Console.WriteLine("RESTART, 9 LANGUAGES, PERSISTENCE AND RESPONSIVE LAYOUT OK");
        return 0;
    }
}
