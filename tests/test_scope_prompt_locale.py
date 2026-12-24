"""Display-only scope localization; no device, file, account or OS dialog access."""
from pathlib import Path
from string import Formatter
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_computeruse import approval
from open_computeruse.approval_locale import labels
from open_computeruse.scope_auth import ScopedActions
from open_computeruse.scope_prompt import LOCALES, PromptText, _ROWS, fixed
from open_computeruse.scope_store import ACTIONS


class Fixture(ScopedActions):
    def __init__(self, reusable):
        self._approval_lock = Lock()
        self._request = SimpleNamespace(operation="synthetic", receipts=[])
        # Synthetic, already-validated ordinary local HTTP SDK session.
        # The source text remains the fixture's display-only override below.
        self.transport = "fixture-local-http-session"
        self.resolved = []
        def resolve(scope, session, prompt, *_):
            self.resolved.append((scope, session))
            return prompt(scope)
        self.scopes = SimpleNamespace(may_reuse=lambda _: reusable, resolve=resolve)
    def require_running(self):
        pass
    def _source(self):
        return "MCP synthetic-client"
    def _approval_interrupted(self):
        return False


class ScopePromptLocaleTests(unittest.TestCase):
    def test_table_complete_and_placeholders_identical(self):
        keys = [r[0] for r in _ROWS]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertLessEqual(set(ACTIONS.values()), set(keys))
        for row in _ROWS:
            self.assertEqual(len(row), len(LOCALES))
            fields = lambda s: sorted((key, spec, conv or "") for _, key, spec, conv in Formatter().parse(s) if key is not None)
            for entry in row:
                self.assertTrue(entry.strip())
                self.assertEqual(fields(entry), fields(row[0]))

    def test_real_observation_and_click_scope_prompt_in_every_locale(self):
        # Path is synthetic/absolute on both Windows and POSIX. No stat/open.
        app = (str(Path.cwd() / "fixture.exe"), "a" * 64)
        session = "fixture-task"
        for locale in LOCALES:
            for category, reusable in (("observe", True), ("click", True), ("click", False)):
                with self.subTest(locale=locale, category=category, reusable=reusable), \
                     patch("open_computeruse.scope_auth.local_locale", return_value=locale), \
                     patch("open_computeruse.scope_auth.current_step", SimpleNamespace(get=lambda: None)), \
                     patch("open_computeruse.scope_auth.confirm_scope", return_value="30d" if reusable else "once") as confirm:
                    f = Fixture(reusable)
                    if category == "observe":
                        f._observe_scope(app, session, {"process":"fixture.exe"}, False)
                        expected_detail = fixed("读取界面和窗口截图", locale)
                        expected_action = fixed("观察应用窗口", locale)
                    else:
                        f._authorize_scope("click", "滚动窗口", "Synthetic window", PromptText("横向 {horizontal} · 纵向 {vertical}", horizontal=2, vertical=-3),
                                           session=session, application=app, risk="L2", boundary="foreground")
                        expected_detail = fixed("横向 {horizontal} · 纵向 {vertical}", locale).format(horizontal=2, vertical=-3)
                        expected_action = fixed("滚动窗口", locale)
                    heading, path, details, risk, callback, got_reusable = confirm.call_args.args
                    self.assertIn(expected_action, heading)
                    self.assertIn(fixed(ACTIONS[category], locale), heading)
                    self.assertEqual(path, app[0])
                    self.assertIn(expected_detail, details)
                    self.assertIn(labels(locale)["source"] + ": MCP synthetic-client", details)
                    self.assertIn(fixed("授权范围", locale) + ": " + fixed("前台窗口", locale) + " [foreground] · SHA-256 " + app[1], details)
                    self.assertEqual(got_reusable, reusable)
                    self.assertEqual(risk, "L1" if category == "observe" else "L2")
                    self.assertIn(fixed("仅限下方所选期限内的同类操作", locale) if reusable else labels(locale)["once"], details)
                    scope, stored_session = f.resolved[0]
                    self.assertEqual((scope.path, scope.sha256, scope.action, scope.boundary, stored_session), (*app, category, "foreground", session))
                    summary = approval._approval_summary(heading, path, details, risk, locale)
                    _, _, rows = approval._dialog_layout(summary, durations=reusable, default_once=False, locale=locale)
                    by_id = {r[2]: r for r in rows}
                    self.assertEqual(by_id[107][4], labels(locale)["default30" if reusable else "hint_once"])
                    self.assertEqual(approval._FIRST_DURATION in by_id, reusable)
                    if locale in ("en-US", "de-DE", "fr-FR", "it-IT", "ru-RU", "ko-KR"):
                        self.assertNotRegex(summary, r"[\u3400-\u9fff]")

    def test_dynamic_text_is_not_translated_or_interpreted(self):
        dynamic = "读取界面和窗口截图 {horizontal} / 用户目录"
        target = "观察应用窗口"
        app = (str(Path.cwd() / "fixture.exe"), "a"*64)
        with patch("open_computeruse.scope_auth.local_locale", return_value="en-US"), \
             patch("open_computeruse.scope_auth.current_step", SimpleNamespace(get=lambda: None)), \
             patch("open_computeruse.scope_auth.confirm_scope", return_value="once") as confirm:
            f = Fixture(False)
            f._authorize_scope("input", "输入以下文字", target, dynamic, application=app, boundary="foreground")
            self.assertTrue(confirm.call_args.args[2].endswith(target + " · " + dynamic))
            f._authorize_scope("file_write", "移动文件", target,
                               PromptText("{name} → {destination} · 不覆盖", name=dynamic, destination="当前应用"),
                               application=app, boundary="/synthetic/观察")
            self.assertTrue(confirm.call_args.args[2].endswith(target + " · " + dynamic + " → 当前应用 · no overwrite"))
            self.assertIn("/synthetic/观察", confirm.call_args.args[2])

    def test_shell_and_egolite_risk_text_all_locales_no_dispatch(self):
        from open_computeruse.core import Controls
        from open_computeruse.scope_prompt import render
        from unittest.mock import Mock
        # Exercise actual Shell prompt producer; no shell, process, or real dialog.
        command = "echo {literal} 测试"
        for macos in (False, True):
            for locale in LOCALES:
                with self.subTest(macos=macos, locale=locale), \
                     patch("open_computeruse.core.is_macos", return_value=macos), \
                     patch("open_computeruse.core.is_protected_directory", return_value=False), \
                     patch("open_computeruse.core.fixed_path", return_value=Path.cwd()), \
                     patch("open_computeruse.core.process_file_identity", return_value=(str(Path.cwd() / "fixture.exe"), "a"*64)), \
                     patch.dict("os.environ", {"SystemRoot": "synthetic-root"}):
                    desktop = Mock()
                    desktop.scopes.enabled = True
                    fixture = SimpleNamespace(desktop=desktop, full_access=object(),
                                              shell=Mock(protected=()), _check_full_task=Mock())
                    desktop._authorize_scope.side_effect = RuntimeError("synthetic denial")
                    with self.assertRaisesRegex(RuntimeError, "synthetic denial"):
                        Controls.shell_run(fixture, "fixture", "zsh" if macos else "cmd",
                                           command, str(Path.cwd()), 5)
                    args = desktop._authorize_scope.call_args.args
                    self.assertEqual(args[:2], ("command", "非隔离 Shell（确认风险）"))
                    self.assertEqual(desktop._authorize_scope.call_args.kwargs["risk"], "L3")
                    details = render(args[3], locale)
                    self.assertTrue(details.endswith("\n" + command))
                    self.assertIn("data_roots", details)
                    self.assertEqual("macOS" in details, macos)
                    self.assertEqual("Windows Job" in details, macos)
                    self.assertNotEqual(fixed(args[1], locale), args[1]) if locale != "zh-CN" else None
                    fixture.shell.run.assert_not_called()
                ego = PromptText("读取固定离线合成测试数据；不访问网站")
                self.assertTrue(render(ego, locale))
                self.assertNotEqual(render(ego, locale), str(ego)) if locale != "zh-CN" else None
