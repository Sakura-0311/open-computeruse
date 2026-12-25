"""WPF design-system contract without reading user data or starting a service."""
from pathlib import Path
import re
import json
import unittest
import xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parents[1] / "desktop"
NS="{http://schemas.microsoft.com/winfx/2006/xaml/presentation}"
NAME="{http://schemas.microsoft.com/winfx/2006/xaml}Name"

class DesignSystemTests(unittest.TestCase):
    def test_shared_editing_and_navigation_parts(self):
        src=(ROOT / "DesignSystem.cs").read_text(encoding="utf-8-sig")
        xml=re.search(r'private const string Xaml = @"(.*?)";',src,re.S).group(1)
        tree=ET.fromstring(xml)
        styles={e.attrib.get("TargetType"):e for e in tree if e.tag == NS+"Style" and "TargetType" in e.attrib and "{http://schemas.microsoft.com/winfx/2006/xaml}Key" not in e.attrib}
        for control in ("TextBox","PasswordBox","ComboBox","Button","CheckBox","MenuItem","ScrollBar"):
            self.assertIn(control, styles)
        for control in ("TextBox","PasswordBox"):
            hosts=[e for e in styles[control].iter() if e.attrib.get(NAME)=="PART_ContentHost"]
            self.assertEqual(len(hosts),1)
            self.assertEqual(hosts[0].attrib["Margin"],"0")
        self.assertEqual(next(e for e in styles["TextBox"].iter() if e.attrib.get(NAME)=="PART_ContentHost").attrib["VerticalScrollBarVisibility"],"{TemplateBinding ScrollViewer.VerticalScrollBarVisibility}")
        combo_names={e.attrib[NAME] for e in styles["ComboBox"].iter() if NAME in e.attrib}
        self.assertTrue({"PART_Popup","PART_EditableTextBox","Ring"} <= combo_names)
        self.assertIn("SystemParameters.HighContrast",src)
        self.assertIn("SystemColors.WindowTextBrush",src)
        self.assertIn("IsKeyboardFocused",src)
        self.assertIn("IsKeyboardFocusWithin",src)
        self.assertIn("StyleTertiary",src)

    def test_main_and_secondary_install_same_theme(self):
        for file in ("DesktopApp.cs","DialogTheme.cs","OAuthConsentWindow.cs"):
            src=(ROOT/file).read_text(encoding="utf-8-sig")
            self.assertIn("DesignSystem.Apply(",src,file)
        grants_src=(ROOT/"GrantsWindow.cs").read_text(encoding="utf-8-sig")
        self.assertTrue("DialogTheme.Apply(" in grants_src or "DesignSystem.Apply(" in grants_src,"GrantsWindow.cs")
        for file in ("DesktopApp.cs","DialogTheme.cs"):
            self.assertIn("DesignSystem.NormalizeForm(",(ROOT/file).read_text(encoding="utf-8-sig"))

    def test_critical_settings_controls_keep_types_and_defaults(self):
        tree=ET.parse(ROOT/"View.xaml")
        named={e.attrib[NAME]:e for e in tree.iter() if NAME in e.attrib}
        for n,t in (("PublicEntryModeRow","Grid"),("RemoteAccessSwitchToggle","CheckBox"),("TabEnabled","CheckBox"),("EgoBackend","ComboBox"),("CustomDomainUrlBox","TextBox"),("FullAccessTokensCard","Border")):
            self.assertEqual(named[n].tag,NS+t)
        self.assertEqual(named["EgoBackend"].attrib["SelectedIndex"],"0")
        self.assertEqual(named["TabEnabled"].attrib["IsEnabled"],"False")
        self.assertEqual(named["FullAccessTokensCard"].attrib["Visibility"],"Collapsed")
        self.assertIn("ElementName=FullAccessTokensCard",named["RemoteMasterCard"].attrib["Visibility"])
        self.assertEqual(named["TabSites"].attrib["MaxLength"],"9000")
        self.assertEqual(named["TabSites"].attrib["VerticalScrollBarVisibility"],"Auto")

    def test_remote_duration_labels_and_compact_live_status(self):
        tree=ET.parse(ROOT/"View.xaml")
        named={e.attrib[NAME]:e for e in tree.iter() if NAME in e.attrib}
        choices=list(named["RemoteAccessHoursCombo"])
        self.assertEqual([e.attrib["Tag"] for e in choices], ["1","4","8","24","168","720","0"])
        self.assertEqual([e.attrib["Tag"] for e in choices if e.attrib.get("IsSelected")=="True"], ["8"])
        for path in (ROOT/"locales").glob("*.json"):
            data=json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(all(data.get("tokens.hours_"+e.attrib["Tag"]) for e in choices),path.name)
            self.assertTrue(data.get("tokens.confirm_permanent"),path.name)
            self.assertTrue(data.get("tokens.remote_permanent_status"),path.name)
        self.assertIn("RemoteFeedback",named)
        for part in ("Local","Tunnel","Entry","Sidekick"):
            self.assertIn("Bar"+part+"Layout",named)
            self.assertEqual(named["Bar"+part+"Value"].attrib["TextWrapping"],"Wrap")
        code=(ROOT/"DesktopApp.cs").read_text(encoding="utf-8")
        self.assertIn('I18n.T("tokens.hours_" + option.Tag.ToString())',code)
        self.assertIn('AutomationProperties.SetName(remoteAccessSwitchToggle, I18n.T("tokens.remote_switch_label"))',code)

    def test_token_admin_failure_is_contained_without_retry(self):
        code=(ROOT/"DesktopApp.cs").read_text(encoding="utf-8")
        for method, action in (("HandleTokenRotate", "Rotate"), ("HandleTokenRevoke", "Revoke")):
            body=code.split("private void "+method,1)[1].split("private void ",1)[0]
            self.assertEqual(body.count("FullAccessTokenClient."+action+"(scope)"),1)
            self.assertIn("catch (Exception)",body)
            self.assertIn('RefreshFullAccessTokensUi(false);',body)
            self.assertIn('ShowTokensFeedback(I18n.T("connector.tool_unknown"), SemanticTone.Error);',body)
            self.assertNotIn("ex.Message",body)
        client=(ROOT/"FullAccessTokenClient.cs").read_text(encoding="utf-8")
        body=client.split("internal static string GetActiveToken",1)[1].split("internal static ",1)[0]
        self.assertIn("using (AcquireMetaLock())",body)
        self.assertIn("EnsureAndLoadStatus(true)",code)
        self.assertIn("EnsureAndLoadStatus(false)",code)
        self.assertIn("ValidateReadSnapshot(meta, secrets);",client)
