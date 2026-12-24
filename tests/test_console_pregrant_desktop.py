"""Offline desktop preauthorization writer and mode-isolation regression."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
HARNESS = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using OpenComputerUseDesktop;
class Fixture {
  static void Check(bool b,string why){if(!b)throw new Exception(why);}
  static void Reject(Action operation,string why){try{operation();}catch(InvalidDataException){return;}catch(IOException){return;}catch(InvalidOperationException){return;}catch(ArgumentException){return;}catch(CryptographicException){return;}throw new Exception(why);}
  static void Master(string folder,bool enabled,string pending=null){Directory.CreateDirectory(folder);File.WriteAllBytes(Path.Combine(folder,"scope-grants.dpapi"),ProtectedData.Protect(Encoding.UTF8.GetBytes("{\"enabled\":"+(enabled?"true":"false")+",\"revision\":\"fixture\",\"grants\":[]" +(pending==null?"":",\"console_revoke_pending\":"+pending)+"}"),null,DataProtectionScope.CurrentUser));}
  static int Main(string[] args){try{Run(args);return 0;}catch(Exception ex){Console.Error.WriteLine(ex);return 1;}}
  static void Run(string[] args){
    string safe=args[0],full=args[1];Directory.CreateDirectory(safe);Directory.CreateDirectory(full);
    var s=new ConsolePregrantStore(safe,false);var f=new ConsolePregrantStore(full,true);
    var init=s.Read();Check(init.rules.Count==0&&init.revision==""&&!File.Exists(Path.Combine(safe,"console-pregrants.dpapi")),"default absent/off");
    Reject(()=>s.Save(init.revision,"sidekick",new[]{"observe"},"L1","30d",false),"save without master");
    Master(safe,true);Check(s.MasterEnabled()&&!f.MasterEnabled(),"separate master");
    Check(!ConsolePregrantStore.ValidDraft(true,false,"sidekick",new[]{"command"},"L3","30d",false),"high risk starts unchecked");
    Check(Array.IndexOf(ConsolePregrantStore.SelectableActions,"clipboard")<0,"generic clipboard must not be presented");
    Check(!ConsolePregrantStore.ValidDraft(true,false,"sidekick",new[]{"clipboard"},"L3","30d",true),"generic clipboard draft accepted");
    Check(ConsolePregrantStore.ValidDraft(true,false,"sidekick",new[]{"clipboard_read","clipboard_write"},"L3","30d",true),"distinct clipboard rules rejected");
    Check(!ConsolePregrantStore.ValidDraft(true,false,"full-access-public_tunnel",new[]{"observe"},"L1","30d",true),"cross-mode source denied");
    var first=s.Save(init.revision,"sidekick",new[]{"observe","click"},"L2","30d",false);
    Check(first.rules.Count==2&&first.revision.Length==32&&first.rules[0].expires==first.rules[0].created+30L*86400,"multi action and exact expiry");
    Check(s.Read().revision==first.revision&&f.Read().rules.Count==0,"DPAPI roundtrip and full isolation");
    // Same persisted state left by the Python interrupted-clear revocation barrier.
    Master(safe,true,"true");
    Check(!s.MasterEnabled()&&s.MasterStatus()==ConsolePregrantStore.MasterState.RevocationPending,"interrupted clear must block console save even with enabled=true");
    Reject(()=>s.Save(first.revision,"sidekick",new[]{"input"},"L1","7d",false),"pending clear allowed save");
    Check(s.Read().revision==first.revision&&s.Read().rules.Count==2,"pending clear modified rules");
    Master(safe,false,"true");
    Check(!s.MasterEnabled()&&s.MasterStatus()==ConsolePregrantStore.MasterState.RevocationPending,"interrupted disable must be visible as pending");
    Reject(()=>s.Save(first.revision,"sidekick",new[]{"input"},"L1","7d",false),"pending disable allowed save");
    Master(safe,true,"1");
    Check(!s.MasterEnabled(),"malformed revocation barrier allowed save");
    Reject(()=>s.Save(first.revision,"sidekick",new[]{"input"},"L1","7d",false),"malformed pending clear allowed save");
    Master(safe,true,"false");
    Check(s.MasterEnabled()&&s.MasterStatus()==ConsolePregrantStore.MasterState.Enabled,"cleared barrier must restore saving");
    Reject(()=>s.Save(first.revision,"sidekick",new[]{"clipboard"},"L3","forever",true),"generic clipboard writer accepted");
    Check(!Encoding.UTF8.GetString(File.ReadAllBytes(Path.Combine(safe,"console-pregrants.dpapi"))).Contains("sidekick"),"DPAPI ciphertext");
    Reject(()=>s.Save(init.revision,"sidekick",new[]{"input"},"L1","7d",false),"stale save accepted");
    Reject(()=>s.Save(first.revision,"sidekick",new[]{"command"},"L3","forever",false),"unacknowledged L3");
    var replaced=s.Save(first.revision,"sidekick",new[]{"observe"},"L3","forever",true);
    Check(replaced.rules.Count==2&&replaced.revision!=first.revision&&replaced.rules.Find(row=>row.action=="observe").expires==null,"replace unique rule and permanent");
    Reject(()=>s.Revoke(first.revision,first.rules[1].id),"stale revoke accepted");
    Master(safe,false);Check(!s.MasterEnabled(),"disabled master");
    var detached=s.Revoke(replaced.revision,replaced.rules.Find(row=>row.action=="click").id);
    Check(detached.rules.Count==1&&detached.revision!=replaced.revision,"revoke even while master disabled");
    Master(full,true);var remote=f.Save(f.Read().revision,"full-access-oauth-public_tunnel",new[]{"file_delete"},"L3","7d",true);
    Check(remote.rules.Count==1&&remote.rules[0].expires==remote.rules[0].created+7L*86400&&s.Read().rules.Count==1,"full independent exact rule");
    Reject(()=>f.Save(remote.revision,"local_stdio",new[]{"file_read"},"L1","7d",false),"cross-mode write accepted");
    var ser=new System.Web.Script.Serialization.JavaScriptSerializer();var raw=ser.Serialize(remote);
    foreach(string malformed in new[]{raw.Replace("\"version\":1","\"version\":1,\"version\":1"),raw.Replace("\"version\":1","\"version\":1.0"),raw.Replace("file_delete","unknown_action"),raw.Replace("L3","L4"),raw.Replace("7d","forever"),raw.Replace("full-access-oauth-public_tunnel","anonymous"),raw.Replace("\"created\":"+remote.rules[0].created,"\"created\":"+(remote.rules[0].created+10000)),raw+"x"}) Reject(()=>ConsolePregrantStore.Parse(malformed),"malformed rule accepted");
    string policy=Path.Combine(safe,"console-pregrants.dpapi");File.WriteAllBytes(policy,new byte[]{1,2,3});Reject(()=>s.Read(),"corrupt ciphertext accepted");
    Reject(()=>s.Save(detached.revision,"sidekick",new[]{"observe"},"L1","7d",false),"corrupt store overwritten");
    Console.WriteLine("desktop pregrant fixtures OK");
  }
}
'''

class ConsolePregrantDesktopTests(unittest.TestCase):
    def test_ui_default_off_and_high_risk_guard(self):
        source=(ROOT/'desktop/GrantsWindow.cs').read_text(encoding='utf-8-sig')
        self.assertIn('preAck = new CheckBox { IsChecked = false }',source)
        self.assertIn('preDuration.SelectedIndex = 1',source)
        self.assertIn('preSource.SelectedIndex = -1',source)
        save=source.split('private async void SavePregrant',1)[1].split('private async void RevokePregrant',1)[0]
        self.assertIn('ConsolePregrantStore.ValidDraft',save)
        self.assertIn('selectedStore.Save(revision, source, actions, risk, duration, ack)',save)
        self.assertNotIn('MessageBox',save)
        self.assertIn('preActions.UnselectAll()',source)
        self.assertIn('store.GrantsForMode(operation, id, fullMode)',source)
        self.assertIn('list.Children.Add(BuildPregrantCard())',source)
        self.assertIn('AutomationProperties.SetLabeledBy(control, label)',source)
        self.assertIn('preState = null; preMasterState = ConsolePregrantStore.MasterState.Disabled; UpdatePreDraft()',source)
        self.assertIn('preMasterState == ConsolePregrantStore.MasterState.Enabled && ConsolePregrantStore.ValidDraft',source)
        self.assertIn('preMasterState == ConsolePregrantStore.MasterState.RevocationPending ? Pre("pending")',source)
        self.assertIn('ConsolePregrantStore.SelectableActions',source)
        keys=None
        for file in (ROOT/'desktop/locales').glob('*.json'):
            locale=json.loads(file.read_text(encoding='utf-8-sig'))
            current={k for k in locale if k.startswith('grants.pre_')}
            self.assertGreaterEqual(len(current),32)
            self.assertIn('grants.pre_pending',current)
            self.assertIn('--no-bridge',locale['grants.pre_source_local_stdio'])
            self.assertIn('--stdio --no-bridge',locale['grants.pre_help'])
            quickstart=ROOT / 'docs/locales' / ('README.' + file.stem + '.md')
            self.assertIn('--stdio --no-bridge',quickstart.read_text(encoding='utf-8-sig'))
            self.assertTrue(all(locale[k] and locale[k]!=k for k in current))
            if keys is None: keys=current
            self.assertEqual(keys,current)

    def test_shell_warning_explains_matching_preapproval_in_all_nine_locales(self):
        # Each language must explain the default approval, explicit console
        # choice, matching and validity, and not claim an OS sandbox.
        terms = {
            "en-US": ("By default", "matching, unexpired", "explicitly saved in the console", "Non-isolated"),
            "zh-CN": ("默认", "匹配、未过期", "明确保存", "非隔离"),
            "zh-TW": ("預設", "相符、未過期", "明確儲存", "非隔離"),
            "de-DE": ("Standardmäßig", "passende und gültige", "ausdrücklich in der Konsole", "nicht isolierte"),
            "fr-FR": ("Par défaut", "correspondante et non expirée", "explicite", "non isolé"),
            "it-IT": ("Per impostazione predefinita", "corrispondente e non scaduta", "esplicita", "non isolata"),
            "ja-JP": ("既定では", "条件に一致し有効期限内", "明示的に保存", "非隔離"),
            "ko-KR": ("기본적으로", "일치하고 만료되지 않은", "명시적으로 저장", "비격리"),
            "ru-RU": ("По умолчанию", "подходящее и действующее", "явно сохранённое", "изолированная"),
        }
        import ast
        module = ast.parse((ROOT/'src/open_computeruse/oauth_ui.py').read_text(encoding='utf-8-sig'))
        TEXT = ast.literal_eval(next(node.value for node in module.body
                                     if isinstance(node, ast.Assign) and any(
                                         isinstance(target, ast.Name) and target.id == 'TEXT' for target in node.targets)))
        self.assertEqual(set(TEXT), set(terms))
        for locale, fragments in terms.items():
            messages = json.loads((ROOT/'desktop/locales'/f'{locale}.json').read_text(encoding='utf-8-sig'))
            for key in ('mode.desc_full','mode.banner_body'):
                with self.subTest(locale=locale,key=key):
                    warning = messages[key]
                    self.assertIn('L3',warning)
                    self.assertIn('data_roots',warning)
                    for fragment in fragments:
                        self.assertIn(fragment,warning)
            for fragment in fragments[:3]:
                self.assertIn(fragment,TEXT[locale]['risk_full'])
            self.assertIn('L3',TEXT[locale]['risk_full'])

    @unittest.skipUnless(os.name=='nt' and CSC.exists(),'Windows DPAPI and native file handle checks')
    def test_dpapi_revision_mode_isolation_and_python_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); src=base/'Fixture.cs';exe=base/'Fixture.exe';safe=base/'safe';full=base/'full'
            src.write_text(HARNESS,encoding='utf-8')
            result=subprocess.run([str(CSC),'/nologo','/target:exe','/platform:x64','/langversion:5',f'/out:{exe}',
                f'/reference:{CSC.parent / "System.Security.dll"}',f'/reference:{CSC.parent / "System.Web.Extensions.dll"}',str(src),
                str(ROOT/'desktop/AppPaths.cs'),str(ROOT/'desktop/ConsolePregrantStore.cs')],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            result=subprocess.run([str(exe),str(safe),str(full)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('desktop pregrant fixtures OK',result.stdout)
            from open_computeruse.console_pregrants import ConsolePregrants
            reader=ConsolePregrants(full)
            found=reader.match('file_delete','full-access-oauth-public_tunnel','L3',time.time())
            self.assertIsNotNone(found)
            self.assertIsNone(reader.match('file_delete','local_stdio','L1',time.time()))
            self.assertIsNone(ConsolePregrants(safe).read(time.time()))

if __name__=='__main__': unittest.main()
