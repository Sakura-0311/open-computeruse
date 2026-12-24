"""Regression tests for resilient SSH tunnel reconnect and backoff logic."""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]


def load_launcher():
    spec = spec_from_file_location("tunnel_reconnect_under_test", REPO_ROOT / "start-public.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    with patch.dict(sys.modules, {spec.name: module}):
        spec.loader.exec_module(module)
    return module


class _PipeStream:
    """Thread-safe line stream mimicking subprocess stderr."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._lines: list[str] = []
        self._closed = False

    def push(self, line: str) -> None:
        with self._cond:
            self._lines.append(line if line.endswith("\n") else line + "\n")
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def __iter__(self):
        return self

    def __next__(self) -> str:
        with self._cond:
            while not self._lines and not self._closed:
                self._cond.wait(0.05)
            if self._lines:
                return self._lines.pop(0)
            raise StopIteration


class _FakeSSH:
    def __init__(self, *, lines: list[str] | None = None, exit_after: float | None = None, returncode: int = 255) -> None:
        self.stderr = _PipeStream()
        self._returncode: int | None = None
        self._target_rc = returncode
        self.terminated = False
        self.killed = False
        if lines:
            for line in lines:
                self.stderr.push(line)
        if exit_after is not None:
            def _exit():
                time.sleep(exit_after)
                if self._returncode is None:
                    self._returncode = self._target_rc
                    self.stderr.close()

            threading.Thread(target=_exit, daemon=True).start()

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = -15
        self.stderr.close()

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9
        self.stderr.close()

    def wait(self, timeout: float | None = None) -> int:
        if self._returncode is None:
            time.sleep(0.01)
            if self._returncode is None:
                import subprocess
                raise subprocess.TimeoutExpired(cmd="ssh", timeout=timeout or 0)
        return self._returncode


class TunnelReconnectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.launcher = load_launcher()
        self.gateway = SimpleNamespace(
            host="gateway.invalid",
            port=22,
            origin="https://entry.invalid",
            account="tunnel",
            identity=Path("id_ed25519"),
            known_hosts=Path("known_hosts"),
        )
        self.reports: list[tuple[str, str, int]] = []
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app_dir_patch = patch.object(self.launcher, "APP_DIRECTORY", Path(self.tmp.name))
        self.app_dir_patch.start()
        self.addCleanup(self.app_dir_patch.stop)

    def _record_report(self, _gui: bool, state: str, reason: str = "", attempt: int = 0) -> None:
        self.reports.append((state, reason, attempt))

    def _fast_constants(self):
        return [
            patch.object(self.launcher, "report", self._record_report),
            patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 0.05),
            patch.object(self.launcher, "BACKOFF_MAX_SECONDS", 0.1),
            patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0),
            patch.object(self.launcher, "REMOTE_PORT_BUSY_MIN_BACKOFF_SECONDS", 0.05),
            patch.object(self.launcher, "SSH_CONFIRM_TIMEOUT_SECONDS", 0.4),
            patch.object(self.launcher, "GATEWAY_PROBE_OK_SECONDS", 0.05),
            patch.object(self.launcher, "GATEWAY_PROBE_FAIL_SECONDS", 0.05),
            patch.object(self.launcher, "GATEWAY_MISS_REPORT", 1),
            patch.object(self.launcher, "GATEWAY_MISS_RECONNECT", 2),
            patch.object(self.launcher, "GATEWAY_RECONNECT_WINDOW_SECONDS", 0.05),
            patch.object(self.launcher, "GATEWAY_REFRESH_COOLDOWN_SECONDS", 0.0),
        ]

    def test_ssh_process_exit_triggers_reconnect_and_recovers(self) -> None:
        confirm_line = f"debug1: remote forward success for: listen {self.launcher.ENDPOINT.tunnel_host}:{self.launcher.ENDPOINT.tunnel_port}"
        first = _FakeSSH(exit_after=0.05, returncode=255)
        second = _FakeSSH(lines=[confirm_line])
        spawned = [first, second]
        stop = threading.Event()
        online_seen = threading.Event()

        def fake_report(_gui, state, reason="", attempt=0):
            self.reports.append((state, reason, attempt))
            if state == "online":
                online_seen.set()
                stop.set()

        def fake_start_ssh(_gw):
            return spawned.pop(0) if spawned else _FakeSSH(lines=[confirm_line])

        with patch.object(self.launcher, "backend_is_ready", lambda: True), \
             patch.object(self.launcher, "gateway_is_ready", lambda *_args, **_kwargs: True), \
             patch.object(self.launcher, "start_ssh", fake_start_ssh), \
             patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 0.05), \
             patch.object(self.launcher, "BACKOFF_MAX_SECONDS", 0.1), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0), \
             patch.object(self.launcher, "GATEWAY_PROBE_OK_SECONDS", 0.05), \
             patch.object(self.launcher, "report", fake_report):
            self.launcher.supervise_tunnel(
                self.gateway, None, stop, "https://entry.invalid/secret/mcp", access_mode="full",
            )

        self.assertTrue(online_seen.is_set())
        self.assertIn(("reconnecting", "ssh-failed", 1), self.reports)
        self.assertIn(("online", "", 0), self.reports)

    def test_half_open_ssh_without_confirm_times_out_and_reconnects(self) -> None:
        confirm_line = f"debug1: remote forward success for: listen {self.launcher.ENDPOINT.tunnel_host}:{self.launcher.ENDPOINT.tunnel_port}"
        hung = _FakeSSH()  # Never prints confirm and never exits on its own.
        healthy = _FakeSSH(lines=[confirm_line])
        spawned = [hung, healthy]
        stop = threading.Event()
        online_seen = threading.Event()

        def fake_report(_gui, state, reason="", attempt=0):
            self.reports.append((state, reason, attempt))
            if state == "online":
                online_seen.set()
                stop.set()

        def fake_start_ssh(_gw):
            return spawned.pop(0) if spawned else _FakeSSH(lines=[confirm_line])

        with patch.object(self.launcher, "backend_is_ready", lambda: True), \
             patch.object(self.launcher, "gateway_is_ready", lambda *_args, **_kwargs: True), \
             patch.object(self.launcher, "start_ssh", fake_start_ssh), \
             patch.object(self.launcher, "SSH_CONFIRM_TIMEOUT_SECONDS", 0.3), \
             patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 0.05), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0), \
             patch.object(self.launcher, "GATEWAY_PROBE_OK_SECONDS", 0.05), \
             patch.object(self.launcher, "report", fake_report):
            self.launcher.supervise_tunnel(
                self.gateway, None, stop, "https://entry.invalid/secret/mcp", access_mode="full",
            )

        self.assertTrue(hung.terminated or hung.killed)
        self.assertTrue(online_seen.is_set())
        self.assertIn(("reconnecting", "gateway-check", 1), self.reports)

    def test_server_port_disappears_triggers_reconnect_and_recovers(self) -> None:
        confirm_line = f"debug1: remote forward success for: listen {self.launcher.ENDPOINT.tunnel_host}:{self.launcher.ENDPOINT.tunnel_port}"
        first = _FakeSSH(lines=[confirm_line])
        second = _FakeSSH(lines=[confirm_line])
        spawned = [first, second]
        starts = {"count": 0}
        probe_state = {"calls": 0}
        stop = threading.Event()
        recovered = threading.Event()

        def fake_start_ssh(_gw):
            starts["count"] += 1
            return spawned.pop(0) if spawned else _FakeSSH(lines=[confirm_line])

        def fake_gateway(_endpoint, _access_mode="safe"):
            probe_state["calls"] += 1
            if starts["count"] == 1:
                return probe_state["calls"] == 1  # Online once, then port disappears.
            return True

        online_count = {"n": 0}

        def fake_report(_gui, state, reason="", attempt=0):
            self.reports.append((state, reason, attempt))
            if state == "online":
                online_count["n"] += 1
                if online_count["n"] >= 2:
                    recovered.set()
                    stop.set()

        with patch.object(self.launcher, "backend_is_ready", lambda: True), \
             patch.object(self.launcher, "gateway_is_ready", fake_gateway), \
             patch.object(self.launcher, "start_ssh", fake_start_ssh), \
             patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 0.05), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0), \
             patch.object(self.launcher, "GATEWAY_PROBE_OK_SECONDS", 0.05), \
             patch.object(self.launcher, "GATEWAY_PROBE_FAIL_SECONDS", 0.05), \
             patch.object(self.launcher, "GATEWAY_MISS_REPORT", 1), \
             patch.object(self.launcher, "GATEWAY_MISS_RECONNECT", 2), \
             patch.object(self.launcher, "GATEWAY_RECONNECT_WINDOW_SECONDS", 0.05), \
             patch.object(self.launcher, "GATEWAY_REFRESH_COOLDOWN_SECONDS", 0.0), \
             patch.object(self.launcher, "report", fake_report):
            self.launcher.supervise_tunnel(
                self.gateway, None, stop, "https://entry.invalid/secret/mcp", access_mode="full",
            )

        self.assertTrue(recovered.is_set())
        self.assertGreaterEqual(starts["count"], 2)
        self.assertTrue(first.terminated or first.killed)
        self.assertIn(("reconnecting", "gateway-check", 1), self.reports)

    def test_remote_port_busy_stderr_reports_reason_and_logs(self) -> None:
        confirm_line = f"debug1: remote forward success for: listen {self.launcher.ENDPOINT.tunnel_host}:{self.launcher.ENDPOINT.tunnel_port}"
        busy_ssh = _FakeSSH(
            lines=[f"Warning: remote port forwarding failed for listen port {self.launcher.ENDPOINT.tunnel_port}"],
            exit_after=0.1,
            returncode=255,
        )
        ok_ssh = _FakeSSH(lines=[confirm_line])
        spawned = [busy_ssh, ok_ssh]
        stop = threading.Event()
        online_seen = threading.Event()

        def fake_report(_gui, state, reason="", attempt=0):
            self.reports.append((state, reason, attempt))
            if state == "online":
                online_seen.set()
                stop.set()

        with patch.object(self.launcher, "backend_is_ready", lambda: True), \
             patch.object(self.launcher, "gateway_is_ready", lambda *_args, **_kwargs: True), \
             patch.object(self.launcher, "start_ssh", lambda _gw: spawned.pop(0) if spawned else _FakeSSH(lines=[confirm_line])), \
             patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 0.05), \
             patch.object(self.launcher, "REMOTE_PORT_BUSY_MIN_BACKOFF_SECONDS", 0.05), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0), \
             patch.object(self.launcher, "GATEWAY_PROBE_OK_SECONDS", 0.05), \
             patch.object(self.launcher, "report", fake_report):
            self.launcher.supervise_tunnel(
                self.gateway, None, stop, "https://entry.invalid/secret/mcp", access_mode="full",
            )

        self.assertTrue(online_seen.is_set())
        self.assertIn(("reconnecting", "remote-port-busy", 1), self.reports)
        log_path = Path(self.tmp.name) / ".state" / "ssh-v2" / "tunnel.log"
        self.assertTrue(log_path.is_file())
        self.assertIn("Remote forward port busy", log_path.read_text(encoding="utf-8"))

    def test_compute_backoff_exponential_cap_jitter_and_min_delay(self) -> None:
        with patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 2.0), \
             patch.object(self.launcher, "BACKOFF_MAX_SECONDS", 10.0), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.0):
            self.assertEqual(self.launcher.compute_backoff(1), 2.0)
            self.assertEqual(self.launcher.compute_backoff(2), 4.0)
            self.assertEqual(self.launcher.compute_backoff(3), 8.0)
            self.assertEqual(self.launcher.compute_backoff(4), 10.0)
            self.assertEqual(self.launcher.compute_backoff(1, min_delay=5.0), 5.0)
        with patch.object(self.launcher, "BACKOFF_BASE_SECONDS", 4.0), \
             patch.object(self.launcher, "BACKOFF_MAX_SECONDS", 30.0), \
             patch.object(self.launcher, "BACKOFF_JITTER_RATIO", 0.25):
            for _ in range(20):
                val = self.launcher.compute_backoff(1)
                self.assertGreaterEqual(val, 3.0)
                self.assertLessEqual(val, 5.0)

    def test_observe_existing_service_reclaims_after_consecutive_failures(self) -> None:
        stop = threading.Event()
        with patch.object(self.launcher, "backend_is_ready", lambda: True), \
             patch.object(self.launcher, "gateway_is_ready", lambda *_args, **_kwargs: False), \
             patch.object(self.launcher, "OBSERVE_FAIL_RECLAIM_LIMIT", 2), \
             patch.object(self.launcher, "report", self._record_report), \
             patch.object(stop, "wait", lambda _t: False):
            outcome = self.launcher.observe_existing_service("https://entry.invalid/secret/mcp", stop, "full")

        self.assertEqual(outcome, "reclaim")
        self.assertIn(("reclaiming", "", 0), self.reports)


if __name__ == "__main__":
    unittest.main()
