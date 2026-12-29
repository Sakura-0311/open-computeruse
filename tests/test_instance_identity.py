"""Tests for multi-interface instance identity, derived credentials, Esc sharing and L3 guards."""
from __future__ import annotations

import ctypes
from dataclasses import replace
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from open_computeruse import antigravity, full_access_shell, instance_identity
from open_computeruse.approval import StopHotkey, _OWNER_MUTEX_PREFIX
from open_computeruse.core import LocalState
from open_computeruse.desktop_auth import ClientScope
from open_computeruse.full_access import protected_paths
from open_computeruse.full_access_files import FullAccessFiles
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.interop import AgentInteropBus, scan_secret_morphology
from open_computeruse.platform_compat import get_app_state_dir
from open_computeruse.input_devices import ActionRejected

FP1 = "a" * 64
FP2 = "b" * 64
FP3 = "c" * 64


def _secret_payload(fp: str = FP1, secret: str = "1" * 64, state_dir: Path | None = None, db: Path | None = None):
    root = Path(state_dir) if state_dir is not None else Path(os.environ.get("GEMINI_MCP_STATE_DIR", str(Path.cwd())))
    return {
        "schema_version": 1,
        "kind": "claude-code",
        "profile": fp,
        "credential": secret,
        "state_dir": str(root),
        "coordination_db": str(db if db is not None else root / "coordination.db"),
    }


def _write_secret(secrets_dir: Path, payload: dict, *, raw_text: str | None = None) -> Path:
    secrets_dir.mkdir(parents=True, exist_ok=True)
    path = secrets_dir / f"claude-code-{payload['profile']}.secret"
    text = raw_text if raw_text is not None else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


def test_kind_whitelist_and_mapping():
    assert instance_identity.KIND_TO_CLIENT_TYPE["codex"] == "codex"
    assert instance_identity.KIND_TO_CLIENT_TYPE["claude-code"] == "claude"
    assert instance_identity.KIND_TO_CLIENT_TYPE["trae-cn"] == "trae_cn"
    assert instance_identity.KIND_TO_CLIENT_TYPE["qoder-cn"] == "qoder_cn"
    assert instance_identity.KIND_TO_CLIENT_TYPE["antigravity"] == "antigravity"
    assert set(instance_identity.KIND_TO_CLIENT_TYPE) == set(instance_identity.SUPPORTED_INSTANCE_KINDS)
    for bad in ("../evil", "..\\evil", "codex/evil", "CODEX", "", None):
        with pytest.raises(ValueError):
            instance_identity.validate_kind(bad)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            instance_identity.local_credential("gcu-fal.parent", bad, FP1)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            instance_identity.profile_name(Path.cwd(), bad, FP1)  # type: ignore[arg-type]


def test_derived_credentials_and_antigravity_compat():
    token = "gcu-fal.PARENT_TOKEN_EXAMPLE_123456"
    ag1 = instance_identity.local_credential(token, "antigravity", FP1)
    assert ag1 == antigravity.local_credential(token, FP1)
    assert ag1.startswith(f"gcu-fal.ag1.{FP1}.")

    in1 = instance_identity.local_credential(token, "codex", FP1)
    assert in1.startswith(f"gcu-fal.in1.codex.{FP1}.")
    assert in1 != instance_identity.local_credential(token, "cursor", FP1)
    assert in1 != instance_identity.local_credential(token, "codex", FP2)
    assert "ocu_credential" in scan_secret_morphology(in1)

    assert instance_identity.parse_http_credential(f"Bearer {ag1}".encode("ascii"), token) == ("antigravity", FP1)
    assert instance_identity.parse_http_credential(f"Bearer {in1}".encode("ascii"), token) == ("codex", FP1)
    assert instance_identity.parse_http_credential(b"Bearer gcu-fal.other_token_value", token) is None

    # Legacy stdio tuple wrapper compatibility.
    legacy_env = {"OCU_AG_PROFILE": FP1, "OCU_AG_CREDENTIAL": "2" * 64}
    legacy_tuple = antigravity.stdio_binding(legacy_env)
    binding = instance_identity.stdio_binding(legacy_env)
    assert legacy_tuple is not None and binding is not None
    assert legacy_tuple == (binding.profile, binding.key)
    assert binding.kind == "antigravity" and binding.key.startswith("stdio:ag1:")
    assert antigravity.stdio_binding({}) is None
    with pytest.raises(ValueError):
        antigravity.stdio_binding({"OCU_AG_PROFILE": FP1})

    gen_env = {"OCU_AGENT_KIND": "claude-code", "OCU_INSTANCE_PROFILE": FP1, "OCU_INSTANCE_CREDENTIAL": "3" * 64}
    gen_b = instance_identity.stdio_binding(gen_env)
    assert gen_b is not None and gen_b.kind == "claude-code"
    assert gen_b.key.startswith("stdio:in1:claude-code:")
    assert gen_b.auth_scope == f"instance-stdio:claude-code:{FP1}"
    with pytest.raises(ValueError):
        instance_identity.stdio_binding({"OCU_AGENT_KIND": "codex", "OCU_INSTANCE_PROFILE": FP1})
    with pytest.raises(ValueError):
        instance_identity.stdio_binding({**legacy_env, "OCU_AGENT_KIND": "codex"})


def test_token_store_in1_ag1_dual_point_validation_rotation_revoke(tmp_path: Path):
    store = FullAccessTokenStore(tmp_path / "fa-state", use_os_keychain=False)
    store.ensure_tokens()
    parent = store.get_token("local_http")
    assert parent and parent.startswith("gcu-fal.")

    cred_codex = instance_identity.local_credential(parent, "codex", FP1)
    cred_cc = instance_identity.local_credential(parent, "claude-code", FP2)
    cred_ag = antigravity.local_credential(parent, FP3)

    inst = "test-server-instance"
    scope_cx, err_cx = store.authenticate(f"Bearer {cred_codex}".encode("ascii"), "local_http", instance=inst)
    assert scope_cx is not None and err_cx is None
    assert scope_cx.agent_kind == "codex" and scope_cx.agent_profile == FP1
    assert scope_cx.antigravity_profile is None
    assert store.validate_principal(scope_cx, instance=inst) is True

    scope_cc, err_cc = store.authenticate(f"Bearer {cred_cc}".encode("ascii"), "local_http", instance=inst)
    assert scope_cc is not None and err_cc is None
    assert scope_cc != scope_cx and scope_cc.generation != scope_cx.generation
    assert store.validate_principal(scope_cc, instance=inst) is True

    scope_ag, err_ag = store.authenticate(f"Bearer {cred_ag}".encode("ascii"), "local_http", instance=inst)
    assert scope_ag is not None and err_ag is None
    assert scope_ag.antigravity_profile == FP3 and scope_ag.agent_kind == "antigravity"
    assert store.validate_principal(scope_ag, instance=inst) is True

    # Instance field itself is part of scope binding.
    assert store.validate_principal(scope_cx, instance="some-other-instance") is False

    # Tampered principal kind or profile must never validate.
    forged_kind = replace(scope_cx, agent_kind="cursor")
    forged_profile = replace(scope_cx, agent_profile=FP2)
    forged_ag = replace(scope_cx, agent_kind="antigravity", antigravity_profile=FP3, agent_profile=FP3)
    assert not store.validate_principal(forged_kind, instance=inst)
    assert not store.validate_principal(forged_profile, instance=inst)
    assert not store.validate_principal(forged_ag, instance=inst)
    with pytest.raises(ValueError):
        replace(scope_cx, antigravity_profile=FP3)

    # Reserved namespace failures must never fall back (None reason means ordinary bearer fallthrough).
    tampered = cred_codex[:-1] + ("0" if cred_codex[-1] != "0" else "1")
    unknown_kind_cred = f"gcu-fal.in1.evilkind.{FP1}.{'0' * 64}"
    malformed = [
        "gcu-fal.in1.codex.short",
        "gcu-fal.in1.codex." + FP1 + "." + "Z" * 64,
        unknown_kind_cred,
        "gcu-fal.ag1." + FP1 + ".bad",
        "gcu-fal.ag1." + FP1.upper() + "." + "0" * 64,
        tampered,
    ]
    for bad in malformed:
        got, reason = store.authenticate(f"Bearer {bad}".encode("ascii"), "local_http")
        assert got is None and reason == "scoped_token_inactive", (bad, got, reason)

    # public_tunnel never accepts child credentials even when remote switch is enabled.
    store.set_remote_switch(True, auto_close_hours=1.0)
    for val in (cred_codex, cred_ag, cred_cc):
        got_pub, reason_pub = store.authenticate(f"Bearer {val}".encode("ascii"), "public_tunnel")
        assert got_pub is None and reason_pub == "scoped_token_inactive"

    # Parent rotation invalidates all previously derived credentials and principals.
    store.rotate("local_http")
    assert store.get_token("local_http") != parent
    got_after_rot, reason_after_rot = store.authenticate(f"Bearer {cred_codex}".encode("ascii"), "local_http")
    assert got_after_rot is None and reason_after_rot == "scoped_token_inactive"
    assert not store.validate_principal(scope_cx, instance=inst)
    assert not store.validate_principal(scope_ag, instance=inst)

    # New parent derives a fresh working child credential.
    new_parent = store.get_token("local_http")
    assert new_parent is not None
    new_cred = instance_identity.local_credential(new_parent, "codex", FP1)
    assert new_cred != cred_codex
    scope_new, err_new = store.authenticate(f"Bearer {new_cred}".encode("ascii"), "local_http", instance=inst)
    assert scope_new is not None and err_new is None
    assert store.validate_principal(scope_new, instance=inst)

    # Revocation invalidates derived credentials as well; re-enabling mints a fresh parent.
    store.revoke("local_http")
    got_rev, reason_rev = store.authenticate(f"Bearer {new_cred}".encode("ascii"), "local_http")
    assert got_rev is None and reason_rev == "scoped_token_inactive"
    assert not store.validate_principal(scope_new, instance=inst)
    store.ensure_tokens()
    got_reissued, reason_reissued = store.authenticate(f"Bearer {new_cred}".encode("ascii"), "local_http")
    assert got_reissued is None and reason_reissued == "scoped_token_inactive"


def test_secret_file_load_and_strict_rejection(tmp_path: Path, monkeypatch):
    state_dir = tmp_path / "userdata"
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(state_dir))
    secrets_dir = state_dir / "agent-secrets"
    payload = _secret_payload(FP1, "4" * 64, state_dir=state_dir)
    path = _write_secret(secrets_dir, payload)

    loaded = instance_identity.load_secret_file(path)  # uses GEMINI_MCP_STATE_DIR
    assert loaded["profile"] == FP1 and loaded["credential"] == "4" * 64
    assert instance_identity.load_secret_file(path, state_dir=state_dir) == loaded

    # Secret file -> stdio binding contract (what __main__.py injects before LocalState).
    env = {
        "OCU_AGENT_KIND": loaded["kind"],
        "OCU_INSTANCE_PROFILE": loaded["profile"],
        "OCU_INSTANCE_CREDENTIAL": loaded["credential"],
    }
    b = instance_identity.stdio_binding(env)
    assert b is not None and b.profile == FP1 and b.kind == "claude-code"

    # Outside agent-secrets or nested subdirectory.
    outside = tmp_path / "outside" / f"claude-code-{FP1}.secret"
    outside.parent.mkdir(parents=True)
    outside.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        instance_identity.load_secret_file(outside, state_dir=state_dir)
    nested = secrets_dir / "sub"
    _write_secret(nested, payload)
    with pytest.raises(ValueError):
        instance_identity.load_secret_file(nested / path.name, state_dir=state_dir)

    # Relative path refused.
    monkeypatch.chdir(state_dir)
    with pytest.raises(ValueError):
        instance_identity.load_secret_file(str(Path("agent-secrets") / path.name))

    # Bad schemas.
    bad_variants = [
        {**payload, "schema_version": 2},
        {**payload, "kind": "codex"},
        {**payload, "profile": FP2},
        {**payload, "credential": "short"},
        {**payload, "state_dir": "relative/path"},
        {**payload, "coordination_db": ""},
        {k: v for k, v in payload.items() if k != "credential"},
    ]
    fixed_name = secrets_dir / f"claude-code-{FP1}.secret"
    for bad in bad_variants:
        fixed_name.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError):
            instance_identity.load_secret_file(fixed_name, state_dir=state_dir)

    # Oversized file (> 2048 bytes).
    p_over = _write_secret(secrets_dir, payload, raw_text=json.dumps(payload) + " " * 2100)
    assert p_over.stat().st_size > 2048
    with pytest.raises(ValueError):
        instance_identity.load_secret_file(p_over, state_dir=state_dir)

    # Hard link (st_nlink != 1) refused.
    good = _write_secret(secrets_dir, payload)
    second_dir = tmp_path / "links"
    second_dir.mkdir()
    linked = second_dir / good.name
    os.link(good, linked)
    assert good.stat().st_nlink == 2
    with pytest.raises(ValueError):
        instance_identity.load_secret_file(good, state_dir=state_dir)
    # Move hardlink count back to 1 and verify symlink refusal (if symlink privilege available).
    linked.unlink()
    assert good.stat().st_nlink == 1
    sym_target_dir = tmp_path / "sym-target"
    target_file = _write_secret(sym_target_dir, payload)
    link_path = secrets_dir / ("claude-code-" + FP1 + ".secret")  # same name, replace temporarily
    link_path.unlink()
    try:
        os.symlink(target_file, link_path)
    except OSError:
        # Restore real file for remaining assertions.
        _write_secret(secrets_dir, payload)
        return
    try:
        with pytest.raises(ValueError):
            instance_identity.load_secret_file(link_path, state_dir=state_dir)
    finally:
        link_path.unlink(missing_ok=True)
        _write_secret(secrets_dir, payload)


def test_stop_hotkey_and_state_dir_anchor_under_isolated_localappdata(tmp_path: Path, monkeypatch):
    isolated_local = tmp_path / "isolated-localappdata"
    real_state = tmp_path / "real-userdata"
    real_state.mkdir()
    isolated_local.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(isolated_local))
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(real_state))
    monkeypatch.delenv("OCU_STOP_BROADCAST_FILE", raising=False)

    from open_computeruse.__main__ import default_state_dir

    assert Path(default_state_dir()).resolve() == real_state.resolve()
    state = LocalState(default_state_dir())
    assert state.folder.resolve() == real_state.resolve()
    assert (state.folder / "desktop-authorization.json").parent.resolve() == real_state.resolve()

    h1 = StopHotkey(lambda: None)
    h2 = StopHotkey(lambda: None, broadcast_path=real_state / "esc-stop-broadcast.json")
    expected_path = real_state / "esc-stop-broadcast.json"
    assert h1._broadcast_path == expected_path
    assert h1._owner_mutex_name() == h2._owner_mutex_name()
    assert h1._owner_mutex_name().startswith(_OWNER_MUTEX_PREFIX + "_")

    # Explicit OCU_STOP_BROADCAST_FILE on same path still shares the exact same mutex name.
    monkeypatch.setenv("OCU_STOP_BROADCAST_FILE", str(expected_path))
    h3 = StopHotkey(lambda: None)
    assert h3._owner_mutex_name() == h1._owner_mutex_name()
    monkeypatch.delenv("OCU_STOP_BROADCAST_FILE", raising=False)

    # Different state dirs produce distinct mutex names (no cross-test collisions).
    other = StopHotkey(lambda: None, broadcast_path=tmp_path / "other-broadcast.json")
    assert other._owner_mutex_name() != h1._owner_mutex_name()

    # Real Windows named mutex + real broadcast file sharing.
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = h1._acquire_owner_mutex(kernel32)
        try:
            assert handle is not None
            assert h2._ocu_owner_mutex_alive(kernel32) is True
            assert h2._acquire_owner_mutex(kernel32) is None
        finally:
            if handle:
                kernel32.ReleaseMutex(handle)
                kernel32.CloseHandle(handle)
    assert h1._write_signal_ts(987654.25) is True
    assert h2._read_signal_ts() == 987654.25
    assert expected_path.is_file()
    assert not (isolated_local / "OpenComputerUse" / "esc-stop-broadcast.json").exists()


def test_full_access_shell_and_files_block_instance_secrets(tmp_path: Path):
    cwd = tmp_path / "workspace"
    cwd.mkdir()
    pool = full_access_shell.ShellPool((), memory_mib=64, process_limit=1, default_timeout=1, max_timeout=1)
    commands = [
        r"type agent-secrets\claude-code-test.secret",
        r"Get-Content agent-backups\config.json.bak",
        r"Get-ChildItem antigravity-profiles",
        r"type agent-profiles\codex\abc.json",
        r"Get-Content local-agent-verification.json",
        r"type C:\Users\test\AppData\Local\OpenComputerUse\agent-secrets\foo.secret",
    ]
    with patch.object(full_access_shell, "_create") as create_mock:
        for cmd in commands:
            with pytest.raises(ActionRejected) as err:
                pool.run("task", "cmd", cmd, cwd, 1, lambda: True)
            assert err.value.code == "shell_policy_denied", cmd
        assert create_mock.call_count == 0

        # Ordinary commands are not blocked by the new regex (fail later at token gate).
        with patch.object(full_access_shell, "operator_token_accepted", return_value=False):
            for ok_cmd in ("echo hello.txt", "Get-ChildItem"):
                with pytest.raises(ActionRejected) as err:
                    pool.run("task", "cmd", ok_cmd, cwd, 1, lambda: True)
                assert err.value.code != "shell_policy_denied", ok_cmd

    # full_access_files boundary covers the same state directory via protected paths.
    from open_computeruse.full_access import FullAccess

    activation = FullAccess.issue(console_hwnd=None)
    state_dir = tmp_path / "ocu-state"
    secret_dir = state_dir / "agent-secrets"
    secret_dir.mkdir(parents=True)
    sec_file = secret_dir / ("claude-code-" + FP1 + ".secret")
    sec_file.write_text("private", encoding="utf-8")
    with patch.dict(os.environ, {"GEMINI_MCP_STATE_DIR": str(state_dir)}):
        protected = protected_paths(activation, state_dir)
        assert state_dir in protected
    files = FullAccessFiles([str(tmp_path)], protected)
    normal_file = tmp_path / "notes.txt"
    normal_file.write_text("hello", encoding="utf-8")
    assert files.run("read", str(normal_file), None, None, lambda: None, lambda *a: True)["text"] == "hello"
    with pytest.raises(ActionRejected) as err:
        files.run("read", str(sec_file), None, None, lambda: None, lambda *a: True)
    assert err.value.code == "FILE_PATH_DENIED"
    with pytest.raises(ActionRejected) as err2:
        files.run("list", str(secret_dir), None, None, lambda: None, lambda *a: True)
    assert err2.value.code == "FILE_PATH_DENIED"


def test_interop_instance_scope_redaction_alias_and_transport(tmp_path: Path):
    db_path = tmp_path / "coordination.db"
    bus = AgentInteropBus(db_path, stale_node_s=60.0)
    try:
        kind, profile = "codex", FP1
        meta = tmp_path / "agent-profiles" / kind / (profile + ".json")
        meta.parent.mkdir(parents=True)
        meta.write_text(json.dumps({"kind": kind, "alias": "Codex 工作号"}), encoding="utf-8")

        n1 = bus.touch_node(
            "fp-node-1",
            display_name="caller-spoof",
            client_type="claude",
            auth_scope_summary=instance_identity.instance_http_scope(kind, profile),
        )
        assert n1["display_name"] == "Codex 工作号"
        assert n1["client_type"] == "codex"
        assert n1["auth_scope_summary"] == "instance:codex"
        assert n1["transport_kind"] == "local_http"
        assert n1["is_stale"] is False

        n2 = bus.touch_node(
            "fp-node-2",
            display_name="another-spoof",
            client_type="codex",
            auth_scope_summary=instance_identity.instance_stdio_scope("claude-code", FP2),
        )
        assert n2["client_type"] == "claude"
        assert n2["auth_scope_summary"] == "instance:claude-code"
        assert n2["transport_kind"] == "stdio"
        assert FP2 not in n2["display_name"]

        # Antigravity legacy scope unchanged and redacted.
        n3 = bus.touch_node(
            "fp-node-3",
            client_type="codex",
            auth_scope_summary=antigravity.SCOPE + FP3,
        )
        assert n3["client_type"] == "antigravity"
        assert n3["auth_scope_summary"] == "antigravity"

        snap = bus.admin_snapshot()
        dump = json.dumps(snap, ensure_ascii=False)
        assert FP1 not in dump and FP2 not in dump and FP3 not in dump
        names = {n["fingerprint"]: n for n in snap["nodes"]}
        assert names["fp-node-1"]["display_name"] == "Codex 工作号"
        assert names["fp-node-2"]["transport_kind"] == "stdio"
        assert names["fp-node-3"]["client_type"] == "antigravity"
    finally:
        bus.close()


def test_client_scope_compatibility_fields():
    s1 = ClientScope("full-access-local_http", "gen1", "inst1", antigravity_profile=FP1)
    assert s1.antigravity_profile == FP1 and s1.agent_profile == FP1 and s1.agent_kind == "antigravity"
    s2 = ClientScope("full-access-local_http", "gen2", "inst1", agent_kind="codex", agent_profile=FP2)
    assert s2.agent_kind == "codex" and s2.agent_profile == FP2 and s2.antigravity_profile is None
    assert s1 != s2

@pytest.mark.skipif(os.name != "nt", reason="L3 shell pool")
def test_l3_shell_blocks_env_glob_and_concat_bypasses(tmp_path, monkeypatch):
    local = tmp_path / "LocalAppData"
    state_dir = local / "OpenComputerUse"
    state_dir.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(state_dir))
    monkeypatch.setenv("OCU_SECRET_DIR_NAME", "agent-secrets")
    ordinary_cwd = tmp_path / "workspace"
    ordinary_cwd.mkdir()
    pool = full_access_shell.ShellPool((), memory_mib=64, process_limit=1, default_timeout=5, max_timeout=10)

    blocked = [
        # Exact reviewer reproductions
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-se*\*.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-back*\*.bak",
        r"$d='agent-'+'secrets'; Get-Content $env:LOCALAPPDATA\OpenComputerUse\$d\claude-code-x.secret",
        # Environment variable expansion variants
        r"Get-Content ${env:LOCALAPPDATA}\OpenComputerUse\agent-pro*\*.json",
        r"type %LOCALAPPDATA%\OpenComputerUse\agent-secrets\a.secret",
        r"Get-Content ([Environment]::GetEnvironmentVariable('LOCALAPPDATA'))\OpenComputerUse\antigravity-pro*\*.json",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\$env:OCU_SECRET_DIR_NAME\cursor-x.secret",
        # String concatenation (variable chains, inline, double-quote interpolation, env concat)
        r'$a="agent-"; $b="backups"; Get-Content "$env:LOCALAPPDATA\OpenComputerUse\$a$b\x.bak"',
        r"$x = $env:LOCALAPPDATA + '\OpenComputerUse\agent-secrets\k.secret'; type $x",
        r"Get-Content ($env:LOCALAPPDATA + '\OpenComputerUse\agent-secrets\k.secret')",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-'sec'+'rets'\a.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-`secrets\a.secret",
        # Wildcards / char classes over each protected directory or file
        r"Get-ChildItem C:\OpenComputerUse\agent-\*",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\*\*.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\a*secret*\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\local-agent-verification.*",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\local-agent-ver*",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\antigrav*\*.json",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\[ag]gent-secrets\*.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-p*\*.json",
        # Relative paths and .. traversal
        r"Get-Content .\OpenComputerUse\agent-se*\*.secret",
        r"Get-Content ..\Local\OpenComputerUse\agent-pro*\*.json",
        r"Get-Content C:\fake\a\..\..\OpenComputerUse\agent-backups\x.bak",
        # Case-insensitivity and slash direction
        r"GET-CONTENT $ENV:LOCALAPPDATA\OPENCOMPUTERUSE\AGENT-SE*\*.SECRET",
        r"Get-Content C:/FakeUser/AppData/Local/OpenComputerUse/local-agent-verification.json",
        # cmd engine also gated before launch
        r"type %LOCALAPPDATA%\OpenComputerUse\agent-back*\*.bak",
    ]

    with patch.object(full_access_shell, "_create") as create, patch.object(
        full_access_shell, "operator_token_accepted", return_value=True
    ):
        create.side_effect = AssertionError("Blocked command must never spawn a child process")
        for idx, command in enumerate(blocked):
            engine = "cmd" if idx == len(blocked) - 1 else "powershell"
            with pytest.raises(ActionRejected) as err:
                pool.run("t-bypass", engine, command, ordinary_cwd, 5, lambda: True)
            assert err.value.code == "shell_policy_denied", (command, err.value.code)

        for command in (r"Get-Content .\agent-se*\*.secret", r"Get-ChildItem .\*"):
            with pytest.raises(ActionRejected) as err:
                pool.run("t-cwd", "powershell", command, state_dir, 5, lambda: True)
            assert err.value.code == "shell_policy_denied", (command, err.value.code)

        create.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="L3 shell pool")
def test_l3_shell_normalization_preserves_benign_commands(tmp_path, monkeypatch):
    local = tmp_path / "LocalAppData"
    (local / "OpenComputerUse").mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(local / "OpenComputerUse"))
    cwd = tmp_path / "ordinary-workspace"
    cwd.mkdir()
    pool = full_access_shell.ShellPool((), memory_mib=64, process_limit=1, default_timeout=5, max_timeout=10)

    benign = [
        "echo hello",
        "Get-ChildItem",
        "Get-ChildItem *.py",
        "Get-ChildItem agent-*",
        r"Get-ChildItem C:\repo\agent-backlog-*",
        "Get-Content notes.txt",
        r"$x = 'hello' + 'world'; Write-Host $x",
        r"$p = $env:USERPROFILE; Get-ChildItem $p\Documents",
        r"Get-ChildItem $env:LOCALAPPDATA\Temp\*.log",
        r"Get-Content C:\repo\secrets\readme.md",
        r"Get-ChildItem $env:LOCALAPPDATA\OpenComputerUse2\*",
        r"$x = 'hello','world' -join '-'; Write-Host $x",
        r"Write-Host ([string]::Concat('foo','bar'))",
        r"Write-Host ('a{0}' -f 'b')",
        r"Write-Host $(-join('foo','bar'))",
    ]
    with patch.object(full_access_shell, "_create") as create, patch.object(
        full_access_shell, "operator_token_accepted", return_value=False
    ):
        for command in benign:
            with pytest.raises(ActionRejected) as err:
                pool.run("t-benign", "powershell", command, cwd, 5, lambda: True)
            assert err.value.code != "shell_policy_denied", (command, err.value.code)
        create.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="L3 shell pool")
def test_l3_shell_round2_encoding_and_assembly_bypasses(tmp_path, monkeypatch):
    """Round-2 hardening: nested -EncodedCommand, -join/::Concat/-f assembly and 8.3 short names."""
    import base64 as _b64

    local = tmp_path / "LocalAppData"
    state = local / "OpenComputerUse"
    state.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("GEMINI_MCP_STATE_DIR", str(state))
    cwd = tmp_path / "work"
    cwd.mkdir()
    pool = full_access_shell.ShellPool((), memory_mib=64, process_limit=1, default_timeout=5, max_timeout=10)

    inner = r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\agent-secrets\x.secret"
    b64 = _b64.b64encode(inner.encode("utf-16-le")).decode("ascii")
    blocked = [
        f"powershell -EncodedCommand {b64}",
        f"powershell -enc {b64}",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\$(-join('agent-','secrets'))\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\('agent-','secrets' -join '')\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\([string]::Concat('agent-','secrets'))\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\([string]::Join('', 'agent-','secrets'))\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OpenComputerUse\$('agent-{0}' -f 'secrets')\x.secret",
        r"Get-Content C:\Users\x\AppData\Local\OPENCO~1\AGENT-~1\x.secret",
        r"Get-Content $env:LOCALAPPDATA\OPENCO~1\agent-*\*.secret",
    ]
    with patch.object(full_access_shell, "_create") as create, patch.object(
        full_access_shell, "operator_token_accepted", return_value=True
    ):
        create.side_effect = AssertionError("Blocked command must never spawn a child process")
        for command in blocked:
            with pytest.raises(ActionRejected) as err:
                pool.run("t-r2", "powershell", command, cwd, 5, lambda: True)
            assert err.value.code == "shell_policy_denied", (command, err.value.code)
        create.assert_not_called()
