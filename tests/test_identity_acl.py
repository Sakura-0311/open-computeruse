"""Tests for V2 SSH identity file ACL inspection, backup, auto-tightening and error classification."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from open_computeruse import identity_acl as acl_mod
from open_computeruse import tunnel_network as net
from test_tunnel_reconnect import _FakeSSH, load_launcher


def test_classify_failure_separates_identity_acl_from_ssh_security():
    assert net.classify_failure("WARNING: UNPROTECTED PRIVATE KEY FILE!") == "identity-acl-failed"
    assert net.classify_failure('Load key "id_ed25519": bad permissions') == "identity-acl-failed"
    assert net.classify_failure("Bad owner or permissions on id_ed25519") == "identity-acl-failed"
    assert net.classify_failure("Host key verification failed.") == "ssh-security"
    assert net.classify_failure("Permission denied (publickey).") == "ssh-security"


def test_ensure_identity_acl_backs_up_and_tightens_broad_file():
    if os.name != "nt":
        return
    with TemporaryDirectory() as tmp:
        state_dir = Path(tmp) / ".state" / "ssh-v2"
        state_dir.mkdir(parents=True)
        key = state_dir / "id_ed25519"
        content = b"-----BEGIN OPENSSH PRIVATE KEY-----\ntest-key\n-----END OPENSSH PRIVATE KEY-----\n"
        key.write_bytes(content)

        # Freshly created file under temp inherits broad ACLs (or at least inheritance is enabled).
        before = acl_mod.inspect_identity_acl(key)
        assert before.needs_tightening

        logs: list[str] = []
        result = acl_mod.ensure_identity_acl(key, backup_dir=state_dir, log_fn=logs.append)
        assert result.ok is True
        assert result.changed is True
        assert result.reason == "acl-auto-tightened"
        assert result.backup_path is not None and result.backup_path.is_file()

        backup_data = json.loads(result.backup_path.read_text(encoding="utf-8"))
        assert backup_data["inheritance_enabled"] == before.inheritance_enabled
        assert backup_data["sddl"] == before.sddl
        assert isinstance(backup_data["principals"], list) and len(backup_data["principals"]) >= 1

        # Verify file content untouched.
        assert key.read_bytes() == content

        # Verify tightened ACL: inheritance disabled, only current user + SYSTEM.
        after = acl_mod.inspect_identity_acl(key)
        assert after.inheritance_enabled is False
        assert after.needs_tightening is False
        assert set(e.sid for e in after.entries) == {before.current_user_sid, acl_mod.SYSTEM_SID}

        # Verify log entry has acl-auto-tightened and before/after principals.
        assert any("acl-auto-tightened" in line and "before=[" in line and "after=[" in line for line in logs)

        # Second call is a silent no-op.
        logs_second: list[str] = []
        result2 = acl_mod.ensure_identity_acl(key, backup_dir=state_dir, log_fn=logs_second.append)
        assert result2.ok is True
        assert result2.changed is False
        assert logs_second == []


def test_supervise_tunnel_stops_with_identity_acl_failed_when_tightening_fails():
    la = load_launcher()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        state_dir = root / ".state" / "ssh-v2"
        state_dir.mkdir(parents=True)
        key = state_dir / "id_ed25519"
        key.write_bytes(b"fixture")
        gateway = SimpleNamespace(host="example.invalid", port=22, origin="https://example.invalid", identity=key)
        stop = threading.Event()
        spawn = Mock()
        wait = Mock(return_value=False)
        fail_res = acl_mod.AclEnsureResult(ok=False, changed=False, reason="identity-acl-failed", error="Access denied")
        with patch.object(la, "APP_DIRECTORY", root), \
                patch.multiple(
                    la,
                    getproxies=lambda: {},
                    backend_is_ready=lambda: True,
                    ensure_identity_acl=lambda *a, **k: fail_res,
                    start_ssh=spawn,
                    wait_for_recovery=wait,
                    report=Mock(),
                ):
            la.supervise_tunnel(gateway, None, stop, "https://example.invalid/private/mcp")
        spawn.assert_not_called()
        wait.assert_called_once()
        assert wait.call_args.kwargs["reason"] == "identity-acl-failed"
        assert wait.call_args.kwargs["fallback_reason"] == "fallback-disabled"
        advice = la._console_advice("identity-acl-failed")
        assert "身份文件权限过宽且自动修复失败" in advice
        assert "icacls" in advice


def test_supervise_tunnel_prefers_identity_acl_failed_over_ssh_security_in_stderr():
    la = load_launcher()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        gateway = SimpleNamespace(host="example.invalid", port=22, origin="https://example.invalid")
        stop = threading.Event()
        wait = Mock(return_value=False)

        def spawn(_):
            child = _FakeSSH(lines=[
                "WARNING: UNPROTECTED PRIVATE KEY FILE!",
                'Load key "id_ed25519": bad permissions',
                "Permission denied (publickey).",
            ])
            child._returncode = 255
            child.stderr.close()
            return child

        with patch.object(la, "APP_DIRECTORY", root), \
                patch.multiple(
                    la,
                    getproxies=lambda: {},
                    backend_is_ready=lambda: True,
                    start_ssh=spawn,
                    wait_for_recovery=wait,
                    report=Mock(),
                    ssh_proxy=lambda *_: None,
                ):
            la.supervise_tunnel(gateway, None, stop, "https://example.invalid/private/mcp")
        wait.assert_called_once()
        assert wait.call_args.kwargs["reason"] == "identity-acl-failed"
        assert wait.call_args.kwargs["fallback_reason"] == "fallback-disabled"
