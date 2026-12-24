"""Production OCU DSH client against a synthetic loopback peer; no DSH installation/account/mic."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
ROOT=Path(__file__).resolve().parents[1]
CSC=Path(os.environ.get('WINDIR',r'C:\Windows'))/'Microsoft.NET'/'Framework64'/'v4.0.30319'/'csc.exe'

class DshHostClientTests(unittest.TestCase):
    def test_locale_and_scoped_contract(self):
        keys={"route","hint","consent","status","saved_route","ready","unavailable","changed","failed","invalid_response","too_large","asr_route","asr_hint","asr_check_consent","asr_consent","asr_ready","asr_unavailable","revoke_failed","busy","not_ready","cancelled","replay"}
        for p in (ROOT/'desktop'/'locales').glob('*.json'):
            data=json.loads(p.read_text(encoding='utf-8'));self.assertTrue(all(data.get('dsh.'+k) for k in keys),p.name)
        src=(ROOT/'desktop'/'DshHostClient.cs').read_text(encoding='utf-8-sig')
        self.assertIn('UseProxy=false, AllowAutoRedirect=false',src)
        self.assertIn('Fingerprint(discovery)==settings.DshIdentity',src)
        self.assertIn('CheckCurrent(d);if(!stillAllowed())',src)
        self.assertNotIn('auth.json',src)
        self.assertNotIn('FromMinutes(15)',src)
        bar=(ROOT/'desktop'/'TextBar.cs').read_text(encoding='utf-8-sig')
        self.assertLess(bar.index('await VoiceRoutePlan.ProbeCapture(route,pending.Token)'),bar.index('if (!recorder.Start())'))
        self.assertIn('if(recorder!=null&&recorder.IsRecording)StopVoiceCaptureAndTranscribe();else CancelVoiceCapture();',bar)

    @unittest.skipUnless(os.name=='nt' and CSC.exists(),'Windows C# error classification fixture')
    def test_conflict_codes_remain_distinct(self):
        # Pure parser branch: no synthetic peer, account, registry or microphone.
        with TemporaryDirectory() as t:
            folder=Path(t);exe=folder/'DshErrors.exe'
            framework=CSC.parent;wpf=framework/'WPF'
            cmd=[str(CSC),'/nologo','/target:exe','/platform:x64','/langversion:5','/codepage:65001',f'/out:{exe}',
                 *[f'/reference:{wpf/n}' for n in ('PresentationFramework.dll','PresentationCore.dll','WindowsBase.dll')],
                 *[f'/reference:{framework/n}' for n in ('System.Xaml.dll','System.Net.Http.dll','System.Security.dll','System.Web.Extensions.dll')],
                 str(ROOT/'tests'/'fixtures'/'dsh_host_client_fixture.cs'),
                 *[str(ROOT/'desktop'/n) for n in ('AppPaths.cs','TextPlanner.cs','AcpAgentClient.cs','CandidateUnicode.cs','DshHostClient.cs','VoiceInput.cs')]]
            c=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40);self.assertEqual(c.returncode,0,c.stdout+c.stderr)
            run=subprocess.run([str(exe),'--errors-only'],cwd=t,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            for key in ('busy','not_ready','cancelled','changed','generation_exhausted','replay','invalid_response'):
                self.assertIn('PASS DSH 409 '+key,run.stdout)

    @unittest.skipUnless(os.name=='nt' and CSC.exists(),'Windows C# synthetic loopback fixture')
    def test_actual_client_scoped_mock_and_revocation(self):
        with TemporaryDirectory() as t:
            folder=Path(t);exe=folder/'DshFixture.exe';state=folder/'state';state.mkdir()
            framework=CSC.parent;wpf=framework/'WPF'
            cmd=[str(CSC),'/nologo','/target:exe','/platform:x64','/langversion:5','/codepage:65001',f'/out:{exe}',
                 *[f'/reference:{wpf/n}' for n in ('PresentationFramework.dll','PresentationCore.dll','WindowsBase.dll')],
                 *[f'/reference:{framework/n}' for n in ('System.Xaml.dll','System.Net.Http.dll','System.Security.dll','System.Web.Extensions.dll')],
                 str(ROOT/'tests'/'fixtures'/'dsh_host_client_fixture.cs'),
                 *[str(ROOT/'desktop'/n) for n in ('AppPaths.cs','TextPlanner.cs','AcpAgentClient.cs','CandidateUnicode.cs','DshHostClient.cs','VoiceInput.cs')]]
            c=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40);self.assertEqual(c.returncode,0,c.stdout+c.stderr)
            run=subprocess.run([str(exe)],cwd=t,env=dict(os.environ,GEMINI_MCP_STATE_DIR=str(state)),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=45)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr);self.assertIn('PASS same-generation token/identity replacement invalidates consent',run.stdout);self.assertIn('PASS fresh process rejects locked old consent after independent registry tombstone',run.stdout);self.assertIn('PASS no OCU bearer read or created',run.stdout);self.assertIn('PASS fresh process verifies live host before capture',run.stdout);self.assertIn('PASS unready host blocks capture before audio',run.stdout);self.assertIn('PASS cancelled capture preflight sends no audio',run.stdout)
            for result in ('invalid replacement leaves old route and consent',
                           'stale editor leaves old route and consent',
                           'failed atomic save leaves old route and consent',
                           'valid replacement committed then prior consent revoked',
                           'new route active and prior consent unavailable',
                           'in-flight old request rejected and cancelled after commit',
                           'no old request admitted after successful transition',
                           'obsolete locked DSH route fails closed after local replacement',
                           'explicit unlock exposes committed replacement'):
                self.assertIn('PASS '+result,run.stdout)

    def test_transition_and_subtitle_controls_contract(self):
        form=(ROOT/'desktop'/'LocalModelConnectionWindow.cs').read_text(encoding='utf-8')
        self.assertIn('candidate.SaveLocalReplacing(original)',form)
        planner=(ROOT/'desktop'/'TextPlanner.cs').read_text(encoding='utf-8')
        transition=planner.split('internal bool SaveLocalReplacing',1)[1].split('private void SaveFile',1)[0]
        self.assertLess(transition.index('!Valid()'),transition.index('SaveFileCore(LocalFile)'))
        self.assertLess(transition.index('SaveFileCore(LocalFile)'),transition.index('DshHostClient.Disable()'))
        self.assertIn('RouteCommitSync',transition)
        client=(ROOT/'desktop'/'DshHostClient.cs').read_text(encoding='utf-8')
        self.assertIn('lock (PlannerSettings.RouteCommitSync)',client)
        page=(ROOT/'desktop'/'SidekickPage.cs').read_text(encoding='utf-8')
        self.assertIn('subtitlePositionHint.Text = T("subtitle_follows_capsule")',page)
        self.assertNotIn('subtitleSettings.Position =',page)
        self.assertNotIn('subtitlePosTopBtn',page)
        self.assertNotIn('subtitlePosBottomBtn',page)
        settings=(ROOT/'desktop'/'SubtitleOverlay.cs').read_text(encoding='utf-8')
        self.assertIn('public string Position { get; set; }',settings)
        self.assertIn('Position = "bottom"',settings)
        for locale in (ROOT/'desktop'/'locales').glob('*.json'):
            data=json.loads(locale.read_text(encoding='utf-8'))
            self.assertTrue(data['sidekick.subtitle_follows_capsule'],locale.name)
