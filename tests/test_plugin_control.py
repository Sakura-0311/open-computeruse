"""Companion auto registration and live policy tests; no browser/registry access."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from open_computeruse.core import Controls
from open_computeruse.plugin_control import PluginPolicy, read_policy, update_policy
from open_computeruse.tab_bridge import RealTabBridge
from open_computeruse.tab_leases import TabError
from open_computeruse.tab_settings import configure

ORIGIN = "https://example.com"
OTHER = "https://other.example.com"


def replace(path, prior, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    assert (path.read_bytes() if path.exists() else None) == prior
    temp = path.with_suffix(".temporary")
    temp.write_bytes(data)
    os.replace(temp, path)


def remove_keys(source, keys):
    return "".join(line for line in source.splitlines(keepends=True) if line.split("=", 1)[0].strip() not in keys)


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name).resolve() / "project"
        self.project.mkdir()
        self.local = Path(self.tmp.name).resolve() / "local"
        self.local.mkdir()
        self.policy = self.local / "OpenComputerUse/plugin-control.json"
        self.state = self.project / ".state"
        p = patch.dict(os.environ, {"LOCALAPPDATA": str(self.local), "GEMINI_MCP_STATE_DIR": str(self.state),
                                    "GEMINI_MCP_TOOL_PROFILE": ""})
        p.start(); self.addCleanup(p.stop)
        for target, value in (("registered", False), ("browser_installed", True)):
            handle = patch(f"open_computeruse.tab_settings.{target}", return_value=value)
            setattr(self, target, handle.start()); self.addCleanup(handle.stop)
        handle = patch("open_computeruse.tab_settings.subprocess.run")
        self.run = handle.start(); self.addCleanup(handle.stop)

    def edit(self, action, full=False, **kwargs):
        return configure(self.project, {"full":full, "browser":"chrome", "action":action, **kwargs}, remove_keys, replace)

    def change(self, enabled, full_access_enabled=False, confirm_full=False, confirmation_method="local"):
        return self.edit("set_switches", enabled=enabled, full_access_enabled=full_access_enabled,
                         confirm_full=confirm_full, confirmation_method=confirmation_method)

    def test_auto_registers_only_native_host_without_grants_or_profile(self):
        state = self.edit("auto")
        self.run.assert_called_once()
        args = self.run.call_args.args[0]
        self.assertIn("-Prepare", args)
        self.assertNotIn("-PreviousDirectory", args)
        self.assertFalse(state["enabled"])
        self.assertFalse(state["full_access_enabled"])
        self.assertEqual(state["sites"], "")
        self.assertFalse(state["extension_supported_install"])
        self.assertEqual(state["extension_status"], "manual_required")
        self.assertFalse(self.policy.exists())
        self.assertFalse((self.state / "config.toml").exists())

    def test_no_browser_no_registration_and_failed_registration_is_explicit(self):
        self.browser_installed.return_value = False
        self.assertEqual(self.edit("auto")["auto_error"], "browser_missing")
        self.run.assert_not_called()
        self.browser_installed.return_value = True
        self.run.side_effect = subprocess.CalledProcessError(1, [])
        self.assertEqual(self.edit("auto")["auto_error"], "registration_failed")

    def test_security_switches_and_site_permissions_are_separate(self):
        self.assertEqual(self.change(True, True), {"error": "confirm_full"})
        self.assertFalse(self.policy.exists())
        self.edit("save", full=True, sites=ORIGIN)
        self.assertEqual(read_policy(self.policy).allowed(True), set())
        self.assertFalse(read_policy(self.policy).enabled)
        self.assertTrue(self.change(True)["enabled"])
        self.assertEqual(read_policy(self.policy).allowed(True), set())
        self.assertEqual(read_policy(self.policy).allowed(False), set())
        self.change(True, True, True)
        self.assertEqual(read_policy(self.policy).allowed(True), {ORIGIN})
        self.assertEqual(read_policy(self.policy).allowed(False), set())
        self.assertEqual(self.edit("save", sites="https://*.example.com"), {"error":"invalid"})
        self.edit("save", sites=OTHER)
        self.assertEqual(read_policy(self.policy).allowed(False), {OTHER})
        self.assertEqual(read_policy(self.policy).allowed(True), {ORIGIN})
        self.change(False, True)
        self.assertFalse(read_policy(self.policy).full_access_enabled)
        self.assertEqual(read_policy(self.policy).allowed(True), set())
        self.assertEqual(read_policy(self.policy).allowed(False), set())
        with self.assertRaises(ValueError):
            self.change(True, confirmation_method="auto")


class LivePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / "plugin-control.json"
        self.host = self.root / "host"
        self.host.mkdir()

    def update(self, **kwargs):
        return update_policy(self.path, read_policy(self.path), replace, **kwargs)

    def pair(self, *, full=False):
        bridge = RealTabBridge([ORIGIN, OTHER], self.host, control_path=self.path, full=full)
        key = bridge.leases.offer("task", "client", "window", ORIGIN, time.monotonic()+60, "session")
        lease = bridge.leases.claim(key, "connection", 17, ORIGIN, "doc")
        with patch.object(bridge,'rpc',return_value={'title':'Fixture','elements':[{'element_ref':'e1','role':'button','name':'Click'}]}):
            snapshot = bridge.snapshot(lease)
        return bridge, lease, snapshot

    def test_missing_and_corrupt_policy_fail_closed(self):
        bridge = RealTabBridge([ORIGIN], self.host, control_path=self.path, full=False)
        for _ in range(2):
            with self.assertRaises(TabError):
                bridge.leases.offer("task","client","window",ORIGIN,time.monotonic()+60,"session")
            self.path.write_text('{"enabled":true}',encoding='utf-8')
        self.assertEqual(read_policy(self.path), PluginPolicy())

    def test_switch_off_revokes_idle_lease_and_disconnects_before_new_operations(self):
        self.update(enabled=True, ordinary_origins=(ORIGIN,))
        bridge, lease, snap = self.pair()
        bridge.connection_status("chrome")
        self.assertTrue((self.host / "connected-chrome").exists())
        stop=threading.Event()
        watcher=threading.Thread(target=bridge._watch_policy,args=(stop,))
        watcher.start()
        try:
            self.update(enabled=False)
            deadline=time.monotonic()+1
            while bridge.leases.lease is not None and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertIsNone(bridge.leases.lease)
            self.assertFalse((self.host / "connected-chrome").exists())
            with self.assertRaises(TabError): bridge.leases.current()
            with self.assertRaises(TabError): bridge.message("connection", {"type":"poll"})
            with self.assertRaises(TabError): bridge.check_snapshot(lease,snap["snapshot_id"],"e1")
            with self.assertRaises(TabError): bridge.leases.offer("task","client","window",ORIGIN,time.monotonic()+60,"session")
            self.update(enabled=True)
            with self.assertRaises(TabError): bridge.leases.owned(lease.token,"client","session")
        finally:
            stop.set(); watcher.join(1)

    def test_fast_off_on_revokes_old_lease_even_when_no_watcher_runs(self):
        self.update(enabled=True, ordinary_origins=(ORIGIN,))
        bridge, lease, _ = self.pair()
        self.update(enabled=False)
        self.update(enabled=True)
        with self.assertRaises(TabError): bridge.leases.owned(lease.token,"client","session")
        self.assertIsNone(bridge.leases.lease)

    def test_full_switch_and_restricted_scope_are_enforced_live(self):
        self.update(enabled=True, full_access_enabled=True, ordinary_origins=(ORIGIN,), full_origins=(ORIGIN,))
        bridge, lease, _ = self.pair(full=True)
        self.update(full_access_enabled=False)
        with self.assertRaises(TabError): bridge.leases.current()
        ordinary, lease, _ = self.pair()
        self.update(ordinary_origins=(OTHER,))
        with self.assertRaises(TabError): ordinary.leases.current()
        with self.assertRaises(TabError): ordinary.leases.offer("task","client","window",ORIGIN,time.monotonic()+60,"session")

    def test_reject_method_blocks_l3_before_prompt(self):
        self.update(enabled=True, ordinary_origins=(ORIGIN,), confirmation_method="deny")
        bridge, lease, snap = self.pair()
        controls = Mock(tab_bridge=bridge)
        controls.desktop.transport=lease.transport
        with self.assertRaises(TabError): Controls.fixture_tab_action(controls,"click",snap["snapshot_id"],"e1")
        controls.desktop.approve.assert_not_called()
        controls.desktop.click_fixture_tab.assert_not_called()

    def test_policy_writer_waits_for_final_delivery_mutex(self):
        self.update(enabled=True, ordinary_origins=(ORIGIN,))
        bridge, lease, _ = self.pair()
        entered=threading.Event()
        done=threading.Event()
        errors=[]
        def writer():
            entered.set()
            try:
                self.update(enabled=False)
            except Exception as exc:
                errors.append(exc)
            finally:
                done.set()
        worker=threading.Thread(target=writer)
        with bridge.commit_guard():
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(done.wait(.1))
            self.assertTrue(read_policy(self.path).enabled)
        self.assertTrue(done.wait(1))
        worker.join(1)
        self.assertFalse(errors)
        self.assertFalse(read_policy(self.path).enabled)
        with self.assertRaises(TabError): bridge.leases.owned(lease.token,"client","session")

    def test_approved_inflight_click_cannot_commit_after_disable(self):
        self.update(enabled=True, ordinary_origins=(ORIGIN,))
        bridge, lease, snap = self.pair()
        controls = Mock(tab_bridge=bridge)
        controls.desktop.transport=lease.transport
        delivered=Mock()
        def call_click(_window,_title,_target,check,commit,**kwargs):
            self.update(enabled=False)
            return commit(delivered)
        controls.desktop.click_fixture_tab.side_effect=call_click
        with self.assertRaises(TabError): Controls.fixture_tab_action(controls,"click",snap["snapshot_id"],"e1")
        self.assertEqual(controls.desktop.approve.call_args.kwargs['risk'], 'L3')
        self.assertTrue(controls.desktop.approve.call_args.kwargs['require_confirmation'])
        delivered.assert_not_called()


if __name__ == "__main__": unittest.main()
