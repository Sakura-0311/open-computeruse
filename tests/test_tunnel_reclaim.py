"""The launcher must not silently observe a lock holder whose tunnel is dead."""

from __future__ import annotations

from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_launcher():
    spec = spec_from_file_location("tunnel_launcher_under_test", REPO_ROOT / "start-public.py")
    module = module_from_spec(spec)
    with patch.dict(sys.modules, {spec.name: module}):
        spec.loader.exec_module(module)
    return module


class TunnelReclaimTests(unittest.TestCase):
    def setUp(self):
        self.launcher = load_launcher()
        self.reports = []
        self.observed = 0
        self.supervised = 0
        self.acquire_calls = 0

    def run_main(self, mutex_outcomes, *, gateway_ready, reclaim_seconds=0.0):
        launcher = self.launcher
        outcomes = list(mutex_outcomes)
        state = {"acquires": 0}

        @contextmanager
        def fake_launcher(_kernel):
            state["acquires"] += 1
            acquired = outcomes.pop(0) if outcomes else False
            if not acquired:
                raise launcher.LauncherError("The V2 tunnel supervisor is already running.", "already-running")
            yield

        def observe(*_args, **_kwargs):
            self.observed += 1

        def supervise(*_args, **_kwargs):
            self.supervised += 1

        def report(_gui, state_name, reason=""):
            self.reports.append((state_name, reason))

        patches = [
            patch.object(sys, "argv", ["start-public.py", "--gui", "--tunnel-only", "--access-mode", "full"]),
            patch.object(launcher, "single_launcher", fake_launcher),
            patch.object(launcher, "attach_cleanup_job", lambda _kernel: None),
            patch.object(launcher, "watch_gui_input", lambda *_args, **_kwargs: None),
            patch.object(launcher, "load_gateway", lambda _path: SimpleNamespace(origin="https://entry.invalid")),
            patch.object(launcher, "read_public_url", lambda _path, _origin: "https://entry.invalid/secret/mcp"),
            patch.object(launcher, "backend_is_ready", lambda: True),
            patch.object(launcher, "wait_for_backend", lambda *_args, **_kwargs: None),
            patch.object(launcher, "hub_funnel_call", lambda *_args: {"ok": False}),
            patch.object(launcher, "gateway_is_ready", lambda *_args, **_kwargs: gateway_ready),
            patch.object(launcher, "observe_existing_service", observe),
            patch.object(launcher, "supervise_tunnel", supervise),
            patch.object(launcher, "report", report),
            patch.object(launcher, "TUNNEL_RECLAIM_SECONDS", reclaim_seconds),
            patch.object(launcher, "TUNNEL_RECHECK_SECONDS", 0.0),
            patch.object(launcher, "TUNNEL_RETRY_SECONDS", 0.0),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        code = launcher.main()
        return code, state["acquires"]

    def test_healthy_lock_holder_is_observed_without_new_tunnel(self):
        code, acquires = self.run_main([False], gateway_ready=True)
        self.assertEqual(code, 0)
        self.assertEqual(acquires, 1)
        self.assertEqual(self.observed, 1)
        self.assertEqual(self.supervised, 0)

    def test_dead_lock_holder_is_reclaimed_and_supervised(self):
        code, acquires = self.run_main([False, True], gateway_ready=False, reclaim_seconds=60.0)
        self.assertEqual(code, 0)
        self.assertEqual(acquires, 2)
        self.assertEqual(self.supervised, 1)
        self.assertIn(("reclaiming", ""), self.reports)

    def test_unresponsive_lock_holder_reports_tunnel_blocked(self):
        with self.assertRaises(self.launcher.LauncherError) as caught:
            self.run_main([False] * 6, gateway_ready=False)
        self.assertEqual(caught.exception.reason, "tunnel-blocked")
        self.assertIn(("reclaiming", ""), self.reports)
        self.assertIn(("error", "tunnel-blocked"), self.reports)


if __name__ == "__main__":
    unittest.main()
