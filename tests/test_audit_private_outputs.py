import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_computeruse.cli_dispatcher import _capture_redacted_output
from open_computeruse.hub_daemon import write_hub_runtime
from open_computeruse.gemini_subagent import GeminiSubagentManager
from open_computeruse.oauth import OAuthServer
from open_computeruse.private_files import filtered_child_env, write_private_text
from open_computeruse.sidekick_replay import TaskReplayStore, new_task_id
from open_computeruse.subtitle_filter import sanitize_subtitle, split_conclusion_and_detail


class PrivateOutputTests(unittest.TestCase):
    def assert_owner_only(self, path):
        if os.name == "nt":
            import win32api
            import win32con
            import win32security
            token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
            try:
                user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            finally:
                token.Close()
            descriptor = win32security.GetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION)
            acl = descriptor.GetSecurityDescriptorDacl()
            self.assertEqual(acl.GetAceCount(), 1)
            self.assertEqual(acl.GetAce(0)[2], user)
            self.assertTrue(descriptor.GetSecurityDescriptorControl()[0] & win32security.SE_DACL_PROTECTED)
        else:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_redaction_and_detail(self):
        cases = [
            ('{"password": "quoted synthetic value"}', 'quoted synthetic value'),
            ('api_key="multiple words\nstill secret"', 'still secret'),
            ('verification code is 483927', '483927'),
            ('api key: synthetic-short', 'synthetic-short'),
            ('{"type":"arbitrary typed synthetic text"}', 'arbitrary typed synthetic text'),
            ('{"key":"arbitrary typed synthetic key"}', 'arbitrary typed synthetic key'),
            ('\u9a8c\u8bc1\u7801\u4e3a 483927', '483927'),
            ('local code is 483927', '483927'),
            ('token: Basic shortsynthetic', 'shortsynthetic'),
            ('password = Bearer shortsynthetic', 'shortsynthetic'),
            ('OTP: 834729', '834729'),
            ('Basic c3ludGhldGljOmZha2U=', 'c3ludGhldGljOmZha2U='),
            ('AKIA1234567890ABCDEF', 'AKIA1234567890ABCDEF'),
            ('xoxb-fake-123456-abcdef', 'xoxb-fake-123456-abcdef'),
            ('Read C:\\root-secret.txt', 'root-secret.txt'),
            ('Read D:/root-secret.txt', 'root-secret.txt'),
        ]
        for raw, secret in cases:
            with self.subTest(raw=raw):
                self.assertNotIn(secret, sanitize_subtitle(raw, 0))
                subtitle, detail = split_conclusion_and_detail("Completed. " * 20 + raw, 36)
                self.assertIsNotNone(detail)
                self.assertNotIn(secret, subtitle)
                self.assertNotIn(secret, detail)
        self.assertIn("https://example.invalid/page", sanitize_subtitle("https://example.invalid/page"))

    def test_keyboard_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TaskReplayStore(Path(tmp))
            tid = new_task_id()
            store.start_task(tid, "Demo")
            raw = '{"type":"arbitrary typed synthetic text"}'
            store.record_step(tid, 1, "Typing", raw, "done", "ok")
            path = Path(tmp) / tid / "steps.jsonl"
            self.assertNotIn("arbitrary typed synthetic text", path.read_text(encoding="utf-8"))
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"Action":raw, "Step":2}) + "\n")
            self.assertNotIn("arbitrary typed synthetic text", json.dumps(store.get_task(tid)))

    def test_private_files_and_oauth(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "private.json"
            write_private_text(path, "synthetic")
            self.assert_owner_only(path)
            write_private_text(path, "replacement")
            self.assertEqual(path.read_text(encoding="utf-8"), "replacement")
            self.assert_owner_only(path)
            runtime = folder / "hub-runtime.json"
            write_hub_runtime({"local_token": "dummy-only"}, runtime)
            self.assert_owner_only(runtime)
            pending = SimpleNamespace(req_id="request-fake", client=SimpleNamespace(client_id="client-fake",
                client_name="Synthetic"), local_code="483927", expires_at=123456)
            target = SimpleNamespace(on_pending_code=None, state=SimpleNamespace(folder=folder))
            # Simulate an owner-only pending file left by the previous version.
            # The new protocol releases the code only after explicit local admin
            # approval and must not retain or recreate this legacy file.
            pending_path = folder / "oauth-pending.json"
            write_private_text(pending_path, json.dumps({"local_code": "483927"}))
            self.assert_owner_only(pending_path)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                OAuthServer._notify_pending_code(target, pending)
                self.assertFalse(pending_path.exists())
                OAuthServer._notify_pending_code(target, pending)
            self.assertNotIn("483927", stdout.getvalue())
            self.assertFalse(pending_path.exists())

    def test_gemini_cli_error_display_is_sanitized_but_success_unchanged(self):
        run = SimpleNamespace(prompt="synthetic prompt", model="gemini-fixture")

        class _FakeChild:
            def __init__(self, args, stdout, stderr, returncode):
                self.args = args
                self._stdout = stdout
                self._stderr = stderr
                self.returncode = returncode
                self.pid = 4242

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def poll(self):
                return self.returncode

            def communicate(self, timeout=None):
                return self._stdout, self._stderr

        for stderr in ('password="synthetic private output" C:\\root-secret.txt',
                       'rate limit password="synthetic private output" C:\\root-secret.txt'):
            def _make_err(argv, **kwargs):
                return _FakeChild(argv, "", stderr, 1)
            with patch("open_computeruse.gemini_subagent.shutil.which", return_value="gemini"), \
                 patch("open_computeruse.gemini_subagent.subprocess.Popen", side_effect=_make_err):
                with self.assertRaises(RuntimeError) as error:
                    GeminiSubagentManager._call_gemini_cli(None, run)
                self.assertNotIn("synthetic private output", str(error.exception))
                self.assertNotIn("root-secret.txt", str(error.exception))
        expected_out = '{"type":"arbitrary typed synthetic text"}'
        def _make_ok(argv, **kwargs):
            return _FakeChild(argv, expected_out, "", 0)
        with patch("open_computeruse.gemini_subagent.shutil.which", return_value="gemini"), \
             patch("open_computeruse.gemini_subagent.subprocess.Popen", side_effect=_make_ok) as launch:
            self.assertEqual(GeminiSubagentManager._call_gemini_cli(None, run)["output"], expected_out)
            self.assertEqual(launch.call_args.args[0], ["gemini", "--model", "gemini-fixture", "-p", "synthetic prompt"])

    def test_child_env_and_persisted_log(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY":"fake", "anthropic_auth_token":"fake",
                "CUSTOM_API_KEY":"fake", "GEMINI_MCP_LOCAL_TOKEN":"fake", "OCU_TOKEN":"fake", "GOOGLE_APPLICATION_CREDENTIALS":"fake", "PATH":"synthetic"}, clear=True):
            self.assertEqual(filtered_child_env(), {"PATH":"synthetic"})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dispatch.log"
            _capture_redacted_output(io.BytesIO(b'hello\npassword="line one\nline two"\nBasic ZmFrZQ==\n'), path.open("wb"))
            result = path.read_text(encoding="utf-8")
            self.assertIn("hello", result)
            self.assertNotIn("line one", result)
            self.assertNotIn("line two", result)
            self.assertNotIn("ZmFrZQ==", result)

    def test_audit_client_id_and_detail_retention_with_redaction(self):
        from open_computeruse.state import LocalState
        with tempfile.TemporaryDirectory() as tmp:
            state = LocalState(Path(tmp))
            state.audit(
                "interop_matrix_update", "L0", "success", 0,
                client_id="fp_0123456789abcdef",
                detail="commander_fp=fp_0123456789abcdef target_fp=fp_fedcba9876543210 prev=off level=message ack=True",
            )
            state.audit(
                "interop_user_interject", "L0", "success", 0,
                client_id="local_user",
                detail="msg=msg_123456 chain=ch_abcd to=*",
            )
            state.audit(
                "tool_call", "L0", "success", 0,
                client_id="full-access-session1",
                detail="ok [retry] (1+2)",
            )
            state.audit(
                "bad_client", "L0", "denied", 0,
                client_id="arbitrary-spoof!",
                detail="token=sk-abcdefghijklmnopqrstuvwxyz0123 " + ("x" * 240),
            )
            state.audit(
                "interop_chain_pause", "L0", "success", 0,
                client_id="local_user",
                detail="全部协同链已暂停（2 条）",
            )
            entries = state.recent_audit(10)
        self.assertEqual(len(entries), 5)
        self.assertEqual(entries[0]["client_id"], "fp_0123456789abcdef")
        self.assertIn("commander_fp=fp_0123456789abcdef", entries[0]["detail"])
        self.assertEqual(entries[1]["client_id"], "local_user")
        self.assertEqual(entries[1]["detail"], "msg=msg_123456 chain=ch_abcd to=*")
        self.assertEqual(entries[2]["client_id"], "full-access-session1")
        self.assertEqual(entries[2]["detail"], "ok [retry] (1+2)")
        self.assertNotIn("client_id", entries[3])
        self.assertTrue(entries[3]["detail"].startswith("[redacted:"))
        self.assertNotIn("sk-", entries[3]["detail"])
        self.assertEqual(entries[4]["client_id"], "local_user")
        self.assertEqual(entries[4]["detail"], "全部协同链已暂停（2 条）")
