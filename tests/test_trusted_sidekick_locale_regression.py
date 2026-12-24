"""Synthetic display-only regressions for local Sidekick trust."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from open_computeruse.desktop import Desktop
from open_computeruse.approval_locale import trusted_sidekick_text
from open_computeruse.scope_prompt import LOCALES, PromptText, fixed, render


class TrustedSidekickLocaleRegression(TestCase):
    def test_sensitive_action_after_trust_keeps_nested_localization(self):
        action = "点击 UI 控件"
        raw_target = "{title} · original"
        detail = PromptText("{name} · {text}", name=PromptText("未命名控件"), text="{untouched}")
        for trust in (True, False):
            desktop = SimpleNamespace(scopes=SimpleNamespace(enabled=False),
                                      _grant=Mock(return_value=SimpleNamespace(trusted_sidekick=trust)),
                                      require_scope=Mock(), approve=Mock())
            Desktop._approve_window_action(
                desktop, "lease", "click", {"title": raw_target, "process": "fixture.exe"},
                action, detail, high_risk_scope="sensitive_actions")
            args, kwargs = desktop.approve.call_args
            self.assertIsInstance(args[0], PromptText)
            self.assertEqual(args[1], raw_target)
            self.assertIsInstance(args[2], PromptText)
            self.assertEqual(kwargs["risk"], "L3")
            self.assertEqual(kwargs["scope"], "sensitive_actions")
            if trust:
                self.assertTrue(kwargs["require_confirmation"])
            for locale in LOCALES:
                with self.subTest(locale=locale, trust=trust):
                    self.assertEqual(render(args[0], locale), fixed("确认敏感操作", locale))
                    self.assertEqual(render(args[2], locale),
                                     f"{fixed(action, locale)} · {render(detail, locale)}")
                    self.assertIn("{untouched}", render(args[2], locale))
                    if locale != "zh-CN":
                        self.assertNotEqual(render(args[0], locale), str(args[0]))
                        self.assertNotEqual(render(args[2], locale), str(args[2]))

    def test_nine_locales_distinguish_trust_only_and_keep_risk_message(self):
        repo = Path(__file__).resolve().parents[1]
        for locale in LOCALES:
            with self.subTest(locale=locale):
                values = json.loads((repo / "desktop" / "locales" / (locale + ".json")).read_text(encoding="utf-8"))
                self.assertNotEqual(values["grants.state_sidekick_only"], values["grants.state_off"])
                self.assertNotEqual(values["grants.inactive_trusted_sidekick"], values["grants.inactive"])
                self.assertEqual(trusted_sidekick_text(locale)[2], values["grants.trusted_sidekick_help"])
                self.assertNotIn(values["sidekick.guide_trusted_sidekick_hint"], values["grants.trusted_sidekick_help"])
