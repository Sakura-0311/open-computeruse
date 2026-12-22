"""Independent emergency-stop launch gates and detached Windows UI restart regression."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from contextlib import ExitStack
import importlib.util
import json
import os
import subprocess
import sys
import threading
import unittest
from open_computeruse import __main__ as launcher

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


class EmergencyLaunchTests(unittest.TestCase):
    def test_stdio_hotkey_unavailable_closes_before_any_server(self):
        controls, hotkey, state = MagicMock(), MagicMock(), MagicMock()
        hotkey.start.return_value = False
        state.folder = Path("fixture")
        with (patch.object(launcher, "LocalState", return_value=state),
              patch.object(launcher, "default_state_dir", return_value=state.folder),
              patch.object(launcher, "initialize_policy"),
              patch.object(launcher, "Controls", return_value=controls),
              patch.object(launcher, "is_macos", return_value=False),
              patch.object(launcher, "StopHotkey", return_value=hotkey),
              patch.object(launcher, "create_stdio_server") as create):
            self.assertEqual(launcher.serve_stdio(no_bridge=True), launcher.EMERGENCY_HOTKEY_UNAVAILABLE_EXIT)
        controls.stop.assert_called_once()
        controls.shutdown.assert_called_once()
        hotkey.close.assert_called_once()
        create.assert_not_called()

    def test_http_hotkey_unavailable_never_creates_app_or_runtime(self):
        state, controls, hotkey, listener = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        state.folder = Path("fixture")
        listener.getsockname.return_value = ("127.0.0.1", 8001)
        hotkey.start.return_value = False
        with ExitStack() as stack:
            fixtures = {
                "enable_per_monitor_dpi": None, "LocalState": state, "default_state_dir": state.folder,
                "initialize_policy": None, "Controls": controls, "is_macos": False, "is_windows": True,
                "StopHotkey": hotkey, "listen": listener, "wgc_status": (True, None),
                "_env_hub_port": None, "default_hub_runtime_path": Path("fixture/hub.json"),
                "clear_hub_runtime": None,
            }
            for name,value in fixtures.items():
                stack.enter_context(patch.object(launcher,name,return_value=value))
            stack.enter_context(patch.object(sys,"argv",["open-computeruse","serve","--access-mode","safe"]))
            create=stack.enter_context(patch.object(launcher,"create_app"))
            publish=stack.enter_context(patch.object(launcher,"write_hub_runtime"))
            self.assertEqual(launcher.main(), launcher.EMERGENCY_HOTKEY_UNAVAILABLE_EXIT)
        controls.stop.assert_called_once()
        controls.shutdown.assert_called_once()
        hotkey.close.assert_called_once()
        create.assert_not_called()
        publish.assert_not_called()

    def test_supervisor_preserves_specific_stop_reason(self):
        spec=importlib.util.spec_from_file_location("stop_supervisor_fixture", ROOT/"start-public.py")
        module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{spec.name:module}):
            spec.loader.exec_module(module)
        proc=MagicMock()
        proc.poll.return_value=proc.returncode=launcher.EMERGENCY_HOTKEY_UNAVAILABLE_EXIT
        with patch.object(module,"backend_is_ready") as probe:
            with self.assertRaises(module.LauncherError) as error:
                module.wait_for_backend(proc,threading.Event())
        self.assertIn("emergency-hotkey-unavailable", str(vars(error.exception)))
        probe.assert_not_called()

    def test_layout_wrap_and_localized_hotkey_error(self):
        import xml.etree.ElementTree as ET
        xaml=ET.parse(ROOT/"desktop/View.xaml")
        names={x.attrib.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name"): x for x in xaml.iter()}
        for name in ("LocalLabel","LocalAddress","LocalState","TunnelLabel","TunnelAddress","TunnelState"):
            self.assertEqual(names[name].attrib.get("TextWrapping"),"Wrap",name)
        for locale in (ROOT/"desktop/locales").glob("*.json"):
            data=json.loads(locale.read_text(encoding="utf-8-sig"))
            for key in ("explain.safe_emergency_hotkey","sidekick.voice_hotkey_invalid","sidekick.voice_stop_enable"):
                self.assertIn("Ctrl+Alt+F11",data[key],locale.name)
            self.assertIn("Esc",data["explain.full_emergency_hotkey"],locale.name)


@unittest.skipUnless(os.name=="nt" and CSC.is_file(), "Windows WPF compiler required")
class DetachedConsoleTests(unittest.TestCase):
    def test_real_restart_and_layout(self):
        with TemporaryDirectory(prefix="ocufix-") as dirname:
            work=Path(dirname);state=work/"fixture";state.mkdir()
            candidate=work/"fixture.exe"
            env={k:os.environ[k] for k in ("SystemRoot","WINDIR","PATH","COMSPEC") if k in os.environ}
            env.update({"TEMP":dirname,"TMP":dirname,"GEMINI_MCP_STATE_DIR":str(state),"APPDATA":dirname,
                        "LOCALAPPDATA":dirname,"USERPROFILE":dirname,"HOME":dirname})
            def run(cmd):
                p=subprocess.run(cmd, cwd=work,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=90)
                self.assertEqual(p.returncode,0,p.stdout+"\n"+p.stderr)
                return p.stdout
            desktop=ROOT/"desktop"
            refs=[CSC.parent/"WPF"/x for x in ("WindowsBase.dll","PresentationFramework.dll","PresentationCore.dll")]
            refs.append(CSC.parent/"System.Xaml.dll")
            apprefs=refs+[CSC.parent/x for x in ("System.Drawing.dll","System.Windows.Forms.dll",
                     "System.IO.Compression.dll","System.IO.Compression.FileSystem.dll","System.Security.dll","System.Net.Http.dll",
                     "System.Web.Extensions.dll")]
            build=run([str(CSC),"/nologo","/target:winexe","/platform:x64","/langversion:5","/codepage:65001",
                 f"/out:{candidate}",f"/win32manifest:{desktop/'application.manifest'}",
                 f"/win32icon:{desktop/'App.ico'}",f"/resource:{desktop/'View.xaml'},OpenComputerUseDesktop.View.xaml",
                 f"/resource:{desktop/'App.ico'},OpenComputerUseDesktop.App.ico",
                 f"/resource:{ROOT/'src/open_computeruse/update-worker.ps1'},OpenComputerUseDesktop.update-worker.ps1",
                 *[f"/resource:{x},OpenComputerUseDesktop.locales.{x.name}" for x in (desktop/"locales").glob("*.json")],
                 *[f"/reference:{r}" for r in apprefs],*map(str,desktop.glob("*.cs"))])
            self.assertTrue(candidate.is_file(),build)
            fixture=work/"probe.exe"
            run([str(CSC),"/nologo","/target:exe","/platform:x64","/langversion:5",f"/out:{fixture}",
                 *[f"/reference:{r}" for r in refs],str(ROOT/"tests/fixtures/sidekick_restart_fixture.cs")])
            self.assertIn("SAVE OK",run([str(fixture),str(candidate),"save"]))
            output=run([str(fixture),str(candidate),"restart"])
            self.assertIn("PLANNER DRAFT GUARDS AND EFFECTIVE ROUTE LABEL OK",output)
            self.assertIn("SCOPED GRANTS UI, SUBJECT, BOUNDARY AND 9 LOCALES OK",output)
            self.assertIn("PINNED CONTROL REAL XAML, 10 ROUTES, 9 LOCALES, 5 STATES OK",output)
            self.assertIn("REMEMBERED LAUNCH DEFAULT-OFF, EXACT BADGE AND UI CONTRACT OK",output)
            self.assertIn("RESTART, 9 LANGUAGES, PERSISTENCE AND RESPONSIVE LAYOUT OK",output)
