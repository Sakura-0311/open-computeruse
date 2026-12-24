"""Isolated release updater and immutable digest regressions."""
from pathlib import Path
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from update_fixture import reserve_stopped_endpoint

from open_computeruse.updater import _build_worker_script, _parse_release_payload, _extract_release_zip, _assert_lexical_update_path, parse_sha256_text

ROOT = Path(__file__).resolve().parents[1]


def load_guard():
    spec = importlib.util.spec_from_file_location("verify_frozen_release", ROOT / "scripts/verify_frozen_release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ReleaseHardeningTests(unittest.TestCase):
    def test_sidecar_selected_by_exact_asset_and_named_checksum_required(self):
        assets = []
        for locale in ('en-US','zh-CN','de-DE'):
            name=f'Open-Computer-Use-v3.8.0-win64-{locale}.zip'
            assets.extend([{'name': name, 'browser_download_url': name}, {'name': name+'.sha256', 'browser_download_url': name+'.sha256'}])
        release = _parse_release_payload({'tag_name':'v3.8.0', 'assets': assets[::-1]}, preferred_locale='en-US')
        self.assertEqual(release.sha256_url, release.zip_name+'.sha256')
        with self.assertRaises(ValueError):
            _parse_release_payload({'tag_name':'v3.8.0','assets':[{'name':'Open-Computer-Use-v3.8.0-macOS-Beta.zip','browser_download_url':'mac.zip'},{'name':'SHA256SUMS.txt','browser_download_url':'sums'}]},preferred_locale='en-US')
        with self.assertRaises(ValueError):
            parse_sha256_text('1'*64+'  other.zip', release.zip_name)
        with self.assertRaises(ValueError):
            parse_sha256_text(('1'*64+' '+release.zip_name+'\n'+'0'*64+' '+release.zip_name),release.zip_name)
        self.assertEqual(parse_sha256_text('1'*64+' '+release.zip_name, release.zip_name),'1'*64)

    def test_frozen_existing_distribution_rejects_missing_extra_or_changed(self):
        guard = load_guard()
        expected = {'x.whl':'aa','x.tar.gz':'bb'}
        guard.check_named_digests(expected, expected.copy())
        for observed in ({'x.whl':'aa'}, {'x.whl':'ab','x.tar.gz':'bb'}, {**expected,'other':'cc'}):
            with self.subTest(observed=observed), self.assertRaises(RuntimeError):
                guard.check_named_digests(expected, observed)

    def test_archive_rejects_special_and_conflicting_entries_before_extraction(self):
        bad = [('root/ok.txt','root/../escape'),('root/ok.txt','root/file:ads'),('root/Foo/a','root/foo/b'),('root/ok.txt','root/CON.txt'),('root/ok.txt','root/ok.txt/a')]
        for names in bad:
            with self.subTest(names=names), tempfile.TemporaryDirectory() as temp:
                root=Path(temp); archive=root/'payload.zip'; dest=root/'out'; dest.mkdir()
                with zipfile.ZipFile(archive,'w') as z:
                    for name in names: z.writestr(name,'fixture')
                with self.assertRaises(ValueError): _extract_release_zip(archive,dest)
                self.assertEqual(list(dest.iterdir()),[])
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); archive=root/'payload.zip';dest=root/'out';dest.mkdir()
            with zipfile.ZipFile(archive,'w') as z:
                link=zipfile.ZipInfo('root/link');link.create_system=3;link.external_attr=0xa000<<16;z.writestr(link,'target')
            with self.assertRaises(ValueError): _extract_release_zip(archive,dest)

    @unittest.skipUnless(os.name == 'nt', 'Windows PowerShell worker')
    def test_locked_rollback_keeps_verified_backup_and_recovery_retries(self):
        with tempfile.TemporaryDirectory(prefix='ocu-release-') as temp:
            root=Path(temp); install=root/'app'; stage=root/'stage'; payload=stage/'payload'
            install.mkdir(); payload.mkdir(parents=True)
            for name in ('opencomputeruse.exe','core.py','second.py'):
                (install/name).write_text('old'); (payload/name).write_text('new')
            (payload/'new.txt').write_text('added')
            worker=root/'worker.ps1'; log=root/'update.log'
            worker.write_text(_build_worker_script(target_pid=2147483647, install_dir=install,
                payload_dir=payload, staging_dir=stage, backup_dir=stage/'backup', log_path=log,
                restart_exe=str(install/'opencomputeruse.exe'), restart_args=[]),encoding='utf-8-sig')
            host=root/'host.ps1'
            host.write_text('''$ErrorActionPreference='Stop'
function Get-Process { param($Id,$ErrorAction); return $null }
function Get-CimInstance { param($ClassName,$Filter,$ErrorAction); return @() }
function Start-Process {
 param($FilePath,$WorkingDirectory,$ArgumentList,[switch]$PassThru)
 if (Test-Path -LiteralPath (Join-Path $WorkingDirectory '.state/update-recovery/journal.json')) { throw 'launch occurred before commit' }
 $global:lock=[IO.File]::Open((Join-Path $WorkingDirectory 'core.py'),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)
 throw 'fixture launch failure'
}
try { & (Join-Path $PSScriptRoot 'worker.ps1'); exit $LASTEXITCODE }
finally { if ($global:lock) { $global:lock.Dispose() } }
''',encoding='utf-8-sig')
            ps=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File']
            result=subprocess.run(ps+[str(host)],capture_output=True,timeout=20)
            self.assertEqual(result.returncode,3, (result.stdout,result.stderr,log.read_text(encoding='utf-8-sig')))
            recovery=install/'.state'/'update-recovery'; journal=recovery/'journal.json'
            self.assertTrue(journal.is_file()); self.assertEqual((recovery/'files'/'core.py').read_text(),'old')
            self.assertEqual((install/'second.py').read_text(),'old'); self.assertFalse((install/'new.txt').exists())
            self.assertFalse(stage.exists())
            rows=json.loads(journal.read_text(encoding='utf-8-sig'))
            self.assertTrue(any(row['rel']=='core.py' and row['attempted'] for row in rows))
            result=subprocess.run(ps+[str(recovery/'Recover.ps1'),'-RecoverOnly'],capture_output=True,timeout=20)
            self.assertEqual(result.returncode,0,(result.stdout,result.stderr,log.read_text(encoding='utf-8-sig')))
            self.assertEqual((install/'core.py').read_text(),'old'); self.assertFalse(recovery.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows consecutive update fixture')
    def test_verified_update_drift_requires_exact_repair_and_recheck(self):
        with tempfile.TemporaryDirectory(prefix='ocu-release-') as temp:
            root=Path(temp); install=root/'app'; install.mkdir()
            endpoint_reservation = reserve_stopped_endpoint(install)
            self.addCleanup(endpoint_reservation.close)
            log=root/'update.log'
            ps=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File']
            recovery=install/'.state'/'update-recovery'
            verified=recovery/'journal-verified.json'
            previous=recovery/'journal-previous.json'
            files=('README.md','core.py','install.ps1')
            for name in files: (install/name).write_text('older')
            def worker(version, attempt):
                stage=root/f'stage-{attempt}'; payload=stage/'payload'; payload.mkdir(parents=True)
                for name in files: (payload/name).write_text(version)
                script=root/f'worker-{attempt}.ps1'
                script.write_text(_build_worker_script(target_pid=2147483647,install_dir=install,
                    payload_dir=payload,staging_dir=stage,backup_dir=stage/'backup',log_path=log,
                    restart_exe=None,restart_args=[]),encoding='utf-8-sig')
                return subprocess.run(ps+[str(script)],capture_output=True,timeout=30)
            first=worker('v1','initial')
            self.assertEqual(first.returncode,0,(first.stdout,first.stderr,log.read_text(encoding='utf-8-sig') if log.is_file() else 'missing log'))
            original=verified.read_bytes()
            # A running process causes timeout, but must not strand the prior
            # verified handoff. Observe the marker while the lock is held.
            stage=root/'timeout-stage'; payload=stage/'payload'; payload.mkdir(parents=True)
            (payload/'core.py').write_text('v2')
            timeout_worker=root/'timeout-worker.ps1'
            timeout_worker.write_text(_build_worker_script(target_pid=2147483647,install_dir=install,
                payload_dir=payload,staging_dir=stage,backup_dir=stage/'backup',log_path=log,
                restart_exe=None,restart_args=[],wait_timeout_seconds=0),encoding='utf-8-sig')
            host=root/'timeout-host.ps1'
            host.write_text('''function Get-Process {
                if (Test-Path (Join-Path $PSScriptRoot 'app/.state/update-recovery/journal-verified.json')) { throw 'Stale verified handoff while waiting' }
                return $true
            }
            & (Join-Path $PSScriptRoot 'timeout-worker.ps1')
            exit $LASTEXITCODE
''',encoding='utf-8-sig')
            timed=subprocess.run(ps+[str(host)],capture_output=True,timeout=30)
            self.assertEqual(timed.returncode,2,(timed.stdout,timed.stderr))
            self.assertFalse(previous.exists()); self.assertEqual(verified.read_bytes(),original)
            # Simulate an old installed recovery script from a prior release.
            (recovery/'Recover.ps1').write_text('exit 0',encoding='utf-8-sig')
            for name in files: (install/name).write_text('changed')
            blocked=worker('v2','blocked')
            self.assertEqual(blocked.returncode,5,(blocked.stdout,blocked.stderr))
            self.assertFalse(verified.exists()); self.assertEqual(previous.read_bytes(),original)
            for name in files:
                self.assertEqual((install/name).read_text(),'changed')
                self.assertEqual((recovery/'files'/name).read_text(),'older')
                self.assertIn(name,log.read_text(encoding='utf-8-sig'))
            self.assertIn('expected SHA256=',log.read_text(encoding='utf-8-sig'))
            def recheck(): return subprocess.run(ps+[str(recovery/'Recover.ps1'),'-RecoverOnly'],capture_output=True,timeout=30)
            self.assertEqual(recheck().returncode,5)
            (install/'README.md').write_text('v1')  # user restores exact prior document
            self.assertEqual(recheck().returncode,5) # altered program/script cannot be blessed
            (install/'core.py').write_text('v1'); (install/'install.ps1').write_text('v1')
            checked=recheck()
            self.assertEqual(checked.returncode,0,(checked.stdout,checked.stderr))
            self.assertFalse(previous.exists()); self.assertEqual(verified.read_bytes(),original)
            final=worker('v2','repaired')
            self.assertEqual(final.returncode,0,(final.stdout,final.stderr))
            for name in files:
                self.assertEqual((install/name).read_text(),'v2')
                self.assertEqual((recovery/'files'/name).read_text(),'v1')
            self.assertNotEqual(verified.read_bytes(),original)

    @unittest.skipUnless(os.name == 'nt', 'Windows process launch fixture')
    def test_immediately_failing_restart_rolls_back(self):
        with tempfile.TemporaryDirectory(prefix='ocu-release-') as temp:
            root=Path(temp); install=root/'app'; stage=root/'stage'; payload=stage/'payload'
            install.mkdir(); payload.mkdir(parents=True)
            (install/'core.py').write_text('old'); (payload/'core.py').write_text('new')
            worker=root/'worker.ps1'; log=root/'update.log'
            worker.write_text(_build_worker_script(target_pid=2147483647,install_dir=install,payload_dir=payload,staging_dir=stage,backup_dir=stage/'backup',log_path=log,restart_exe=str(Path(os.environ['SystemRoot'])/'System32'/'cmd.exe'),restart_args=['/d','/c','exit','13']),encoding='utf-8-sig')
            result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(worker)],capture_output=True,timeout=20)
            self.assertEqual(result.returncode,1,(result.stdout,result.stderr,log.read_text(encoding='utf-8-sig')))
            self.assertEqual((install/'core.py').read_text(),'old')
            self.assertFalse((install/'.state'/'update-recovery').exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows hardlink and mutex fixture')
    def test_hardlink_and_concurrent_update_rejected_before_mutation(self):
        for kind in ('hardlink','lock'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(prefix='ocu-release-') as temp:
                root=Path(temp); install=root/'app'; stage=root/'stage'; payload=stage/'payload'
                install.mkdir(); payload.mkdir(parents=True); (install/'.state').mkdir()
                outside=root/'outside';outside.write_text('outside')
                (payload/'target.txt').write_text('new')
                if kind=='hardlink': os.link(outside,install/'target.txt')
                else: (install/'target.txt').write_text('old')
                worker=root/'worker.ps1';log=root/'update.log'
                worker.write_text(_build_worker_script(target_pid=2147483647,install_dir=install,payload_dir=payload,staging_dir=stage,backup_dir=stage/'backup',log_path=log,restart_exe=None,restart_args=[]),encoding='utf-8-sig')
                ps=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File']
                if kind=='lock':
                    host=root/'held.ps1';host.write_text("$lock=[IO.File]::Open((Join-Path $PSScriptRoot 'app/.state/update-recovery.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None);try { & (Join-Path $PSScriptRoot 'worker.ps1'); exit $LASTEXITCODE } finally {$lock.Dispose()}",encoding='utf-8-sig')
                    result=subprocess.run(ps+[str(host)],capture_output=True,timeout=15)
                    self.assertEqual(result.returncode,4,(result.stdout,result.stderr))
                else:
                    result=subprocess.run(ps+[str(worker)],capture_output=True,timeout=15)
                    self.assertNotEqual(result.returncode,0)
                self.assertEqual(outside.read_text(),'outside')
                self.assertEqual((install/'target.txt').read_text(),'outside' if kind=='hardlink' else 'old')

    @unittest.skipUnless(os.name == 'nt', 'Windows junction fixture')
    def test_existing_destination_junction_blocks_update_before_mutation(self):
        with tempfile.TemporaryDirectory(prefix='ocu-release-') as temp:
            root=Path(temp); install=root/'app'; stage=root/'stage'; payload=stage/'payload'; outside=root/'outside'
            install.mkdir(); outside.mkdir(); (payload/'link').mkdir(parents=True)
            (outside/'target.txt').write_text('outside'); (payload/'link'/'target.txt').write_text('new')
            (install/'first.txt').write_text('old'); (payload/'first.txt').write_text('new')
            link=install/'link'; env=dict(os.environ,OCU_TEST_LINK=str(link),OCU_TEST_TARGET=str(outside))
            make=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command', 'New-Item -ItemType Junction -Path $env:OCU_TEST_LINK -Target $env:OCU_TEST_TARGET | Out-Null'],env=env,capture_output=True,timeout=10)
            self.assertEqual(make.returncode,0,make.stderr)
            try:
                with self.assertRaises(ValueError): _assert_lexical_update_path(link)
                worker=root/'worker.ps1'; log=root/'update.log'
                worker.write_text(_build_worker_script(target_pid=2147483647,install_dir=install,payload_dir=payload,staging_dir=stage,backup_dir=stage/'backup',log_path=log,restart_exe=None,restart_args=[]),encoding='utf-8-sig')
                result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(worker)],capture_output=True,timeout=15)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual((outside/'target.txt').read_text(),'outside')
                self.assertEqual((install/'first.txt').read_text(),'old')
            finally:
                os.rmdir(link)
