"""Synthetic routing only: no actual desktop, credentials, profiles or execution."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from threading import Lock
from dataclasses import asdict
from open_computeruse.scope_auth import ScopedActions
from open_computeruse.desktop_auth import ClientScope, DesktopAuthorizationError
from open_computeruse.foreground_guard import current_step
from open_computeruse.input_devices import ActionRejected
from open_computeruse.text_step import Step
from open_computeruse.target_identity import PinnedTarget


class Fixture(ScopedActions):
    def __init__(self):
        self.transport = None
        self.full_access = None
        self.verify_client = Mock(return_value=None)
        self.session_key = "fixture"
        self._request = SimpleNamespace(operation="fixture", receipts=[])
        self._approval_lock = Lock()
        self.scopes = Mock()
        self.scopes.enabled = True
        self.scopes.valid.return_value = True
        self.scopes.resolve.side_effect = self.resolve
        self.observer = Mock()
        self.window = dict(hwnd=9,pid=8,thread_id=7,process_started=6,class_name="Fixture",process="fixture.exe",title="Fixture",rect=[0,0,100,100])
        self.observer.foreground_window.return_value = self.window
    def require_running(self):
        self._check_receipts()
    def resolve(self, scope, session, prompt, check, operation, **kwargs):
        return {"scope": asdict(scope), "duration": "console_pregrant" if kwargs else "once", **kwargs}


class ConsoleRoutingTests(TestCase):
    def test_verified_source_matrix(self):
        f=Fixture()
        for transport in (None,"spark-web","mcp:opaque","full-access-local_http",ClientScope("unidentified","x"),ClientScope("spark-web","x","wrong")):
            f.transport=transport
            self.assertIsNone(f._console_source())
        f.transport="stdio"; self.assertEqual(f._console_source(),"local_stdio")
        for label in ("spark-web","gemini-windows"):
            f.transport=ClientScope(label,"generation")
            self.assertEqual(f._console_source(),label)
        f.verify_client.side_effect=DesktopAuthorizationError("revoked")
        self.assertIsNone(f._console_source())
        f.verify_client.side_effect=None
        f.full_access=SimpleNamespace(instance="fixture")
        for label in ("full-access-local_http","full-access-public_tunnel","full-access-oauth-local_http","full-access-oauth-public_tunnel"):
            f.transport=ClientScope(label,"generation","fixture")
            self.assertEqual(f._console_source(),label)
            f.transport=ClientScope(label,"generation","different")
            self.assertIsNone(f._console_source())
        for transport in ("stdio",ClientScope("full-access","generation","fixture"),ClientScope("full-access-legacy-public_tunnel","generation","fixture")):
            f.transport=transport
            self.assertIsNone(f._console_source())

    def test_actual_pinned_step_only_and_foreground_recheck(self):
        f=Fixture()
        pin=PinnedTarget.parse(PinnedTarget.wire_from_window(f.window),f.window["hwnd"])
        step=object.__new__(Step);step.desktop=f;step.owner="bar:"+"a"*32;step.target_identity=pin
        f.transport=step.owner
        fake=SimpleNamespace(desktop=f,owner=step.owner,target_identity=pin)
        token=current_step.set(fake)
        try:self.assertIsNone(f._console_source("foreground"))
        finally:current_step.reset(token)
        token=current_step.set(step)
        try:
            self.assertEqual(f._console_source("foreground"),"sidekick")
            self.assertIsNone(f._console_source("background"))
            f.observer.foreground_window.return_value={**f.window,"pid":99}
            self.assertIsNone(f._console_source("foreground"))
        finally:current_step.reset(token)

    def test_passed_alias_and_revoked_receipt_fail_closed(self):
        f=Fixture();f.transport="stdio"
        app=(str(Path.cwd()/"synthetic.exe"),"a"*64)
        receipt=f._authorize_scope("file_write","Delete","Fixture","Fixture",application=app,risk="L3",console_action="file_delete")
        self.assertEqual(receipt["console_source"],"local_stdio")
        self.assertEqual(receipt["console_action"],"file_delete")
        self.assertEqual(receipt["scope"]["action"],"file_write")
        f._check_receipts()
        f.transport="legacy-remote"
        with self.assertRaises(ActionRejected):f._check_receipts()
        f.transport="stdio";f.scopes.valid.return_value=False
        with self.assertRaises(ActionRejected):f._check_receipts()
        f.scopes.valid.return_value=True;f._request.receipts=[]
        f.transport="legacy-remote"
        receipt=f._authorize_scope("file_write","Delete","Fixture","Fixture",application=app,risk="L3",console_action="file_delete")
        self.assertEqual(receipt["duration"],"once")
        self.assertNotIn("console_source",receipt)
        f.transport="stdio";f._request.receipts=[]
        receipt=f._authorize_scope("command","Delegation","Fixture","Fixture",application=app,risk="L3",console_eligible=False)
        self.assertEqual(receipt["duration"],"once")

    def test_same_group_different_verified_generation_cannot_reuse_receipt(self):
        f=Fixture();f.transport=ClientScope("spark-web","first")
        app=(str(Path.cwd()/"synthetic.exe"),"a"*64)
        f._authorize_scope("observe","Read","Fixture","Fixture",application=app,risk="L1")
        f.transport=ClientScope("spark-web","replacement")
        with self.assertRaises(ActionRejected):f._check_receipts()

    def test_full_shell_routes_l3_command_only_after_existing_gates_and_rechecks(self):
        from open_computeruse.core import Controls
        f=Fixture();f.full_access=SimpleNamespace(instance="fixture")
        f.transport=ClientScope("full-access-local_http","generation","fixture")
        f.require_scope=Mock();f._full_task=Mock()
        shell=Mock();shell.protected=[]
        c=SimpleNamespace(desktop=f,full_access=f.full_access,full_files=SimpleNamespace(roots=[Path.cwd()]),shell=shell,cancelled=Mock())
        c.cancelled.is_set.return_value=False
        c._check_full_task=lambda task:Controls._check_full_task(c,task)
        def fake_run(task,engine,command,folder,timeout,live):
            self.assertTrue(live())
            self.assertEqual(f._request.receipts[-1]["scope"]["risk"],"L3")
            self.assertEqual(f._request.receipts[-1]["scope"]["action"],"command")
            self.assertEqual(f._request.receipts[-1]["console_source"],"full-access-local_http")
            f.scopes.valid.return_value=False
            self.assertFalse(live())
            return {"state":"synthetic"}
        shell.run.side_effect=fake_run
        with patch("open_computeruse.core.process_file_identity",return_value=(str(Path.cwd()/"synthetic.exe"),"a"*64)):
            self.assertEqual(Controls.shell_run(c,"fixture","cmd","echo synthetic",None,None),{"state":"synthetic"})
            f.scopes.valid.return_value=True;f._request.receipts=[]; shell.run.reset_mock()
            f._full_task.side_effect=DesktopAuthorizationError("wrong task")
            with self.assertRaises(DesktopAuthorizationError):Controls.shell_run(c,"wrong","cmd","echo synthetic",None,None)
            shell.run.assert_not_called()

    def test_generic_workspace_write_never_claims_click_input_or_download_alias(self):
        f=Fixture();f.existing_mcp_task=Mock(return_value="fixture")
        f.authorizations=Mock();f._authorize_scope=Mock()
        for capability in ("workspace_create","workspace_move"):
            f._mcp_scope("fixture",capability,"Write","Fixture","Fixture",None,None,"fixture-root",False)
            args,kwargs=f._authorize_scope.call_args
            self.assertEqual(args[0],"file_write")
            self.assertIsNone(kwargs["console_action"])
            self.assertEqual(kwargs["risk"],"L2")
        f._mcp_scope("fixture","browser_download","Download","Fixture","Fixture",None,None,"fixture-origin",True)
        args,kwargs=f._authorize_scope.call_args
        self.assertEqual(args[0],"file_write")
        self.assertEqual(kwargs["console_action"],"browser_download")
        self.assertEqual(kwargs["risk"],"L3")


    def test_registered_mcp_dispatch_keeps_direct_stdio_separate_from_shared_http(self):
        """Capture the registered handler, then run its real dispatcher with synthetic controls.

        A real StdioHttpBridge provides the same headers as default --stdio. No
        network, credentials, local policy state or desktop operations are used.
        """
        import asyncio
        import os
        from unittest.mock import AsyncMock
        from open_computeruse import server
        from open_computeruse.stdio_bridge import StdioHttpBridge

        fixture = Fixture()
        controls = Mock(full_access=None, tab_bridge=None, browser=None)
        controls.desktop.approval_settings.scope_only = False
        state = SimpleNamespace(folder=Path.cwd(), config={"tool_profile": "gemini_v1_full"})
        app = (str(Path.cwd() / "synthetic.exe"), "a" * 64)
        handlers = {}
        register = server.MCPServer.tool

        def capture(mcp, *args, **kwargs):
            bind = register(mcp, *args, **kwargs)
            def save(function):
                if function.__name__ == "select_window":
                    handlers["select_window"] = function
                return bind(function)
            return save

        async def run(name, risk, function, *args, **kwargs):
            self.assertEqual(name, "select_window")
            fixture.start_request(name)
            fixture.transport = kwargs["transport"]
            fixture.session_key = kwargs["session_key"]
            return fixture._authorize_scope("observe", "Read", "Fixture", "Fixture",
                                            risk="L1", application=app)

        controls.run = AsyncMock(side_effect=run)
        with patch.dict(os.environ, {"GEMINI_MCP_TOOL_PROFILE": "gemini_v1_full"}), patch.object(
            server.MCPServer, "tool", new=capture
        ):
            server.create_stdio_server(state, controls)
            direct = handlers.pop("select_window")
            server._build_mcp_server(state, controls, port=48176)
            shared_http = handlers.pop("select_window")

        def dispatch(handler, version, headers):
            ctx = SimpleNamespace(protocol_version=version, headers=headers)
            return asyncio.run(handler(ctx, "synthetic-window"))

        # Independent stdio's real registered handler selects the trusted local
        # role; the fixture emits a pregrant receipt only if that group is passed.
        receipt = dispatch(direct, "2024-11-05", {})
        self.assertEqual(receipt.get("console_source"), "local_stdio")
        self.assertEqual(receipt["duration"], "console_pregrant")

        bridge = StdioHttpBridge({"url": "http://127.0.0.1:48176/mcp",
                                  "local_token": "synthetic-hub-bearer"},
                                 bridge_id="synthetic-bridge")
        bridge.mcp_session_id = "synthetic-session"
        real_headers = {k.lower(): v for k, v in bridge._base_headers().items()}
        for headers in (real_headers,
                        {"mcp-session-id": "synthetic-session",
                         "x-gemini-bridge-id": "spoofed-local-agent",
                         "authorization": "Bearer synthetic-ordinary-bearer"}):
            for version in ("2024-11-05", *server.MODERN_PROTOCOL_VERSIONS):
                with self.subTest(version=version, headers=headers):
                    receipt = dispatch(shared_http, version, headers)
                    self.assertEqual(receipt["duration"], "once")
                    self.assertNotIn("console_source", receipt)

    def test_default_stdio_launcher_preserves_shared_bridge(self):
        from open_computeruse import __main__ as launcher
        runtime = {"access_mode": "safe", "port": 48176, "local_token": "synthetic"}
        with patch.object(launcher, "read_hub_runtime", return_value=runtime), patch.object(
            launcher, "_env_truthy", return_value=False
        ), patch.object(launcher, "ensure_hub_daemon", return_value=runtime), patch.object(
            launcher, "run_stdio_bridge", return_value=0
        ) as bridge, patch.object(launcher, "create_stdio_server") as direct:
            self.assertEqual(launcher.serve_stdio(), 0)
            bridge.assert_called_once()
            direct.assert_not_called()
