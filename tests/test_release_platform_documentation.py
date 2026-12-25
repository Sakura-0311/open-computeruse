"""Offline public-text contracts; never execute binaries or contact services."""
from pathlib import Path
import json
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


class ReleasePlatformDocumentation(unittest.TestCase):
    def test_platform_status_is_explicit_in_public_metadata(self):
        manifest = json.loads(read("server.json"))
        project = tomllib.loads(read("pyproject.toml"))["project"]
        self.assertIn("Windows primary, macOS Beta", project["description"])
        self.assertIn("Windows Computer Use MCP (macOS Beta)", manifest["description"])

    def test_readmes_distinguish_released_scope_from_unverified(self):
        en = read("README.md")
        zh = read("README.zh-CN.md")
        self.assertIn("Windows is the primary platform; macOS is Beta", en)
        self.assertIn("Windows 为主要支持平台；macOS 为 Beta", zh)
        self.assertNotIn("**Candidate status:**", en)
        self.assertNotIn("**候选版状态：**", zh)
        self.assertNotIn("7bb6dbb", en)
        self.assertNotIn("7bb6dbb", zh)
        self.assertIn("unverified scenarios", en)
        self.assertIn("未覆盖场景", zh)

    def test_project_individual_voice(self):
        en, zh = read("README.md"), read("README.zh-CN.md")
        self.assertIn("An independent project by Sakura-0311", en)
        self.assertIn("本项目由 Sakura-0311 独立开发", zh)
        self.assertNotIn("our open recreation", en)
        self.assertNotIn("We studied Skydive", en)
        self.assertNotIn("我们", zh)

    def test_release_notes_keep_platform_and_scope_limits_bilingual(self):
        notes = read(".github/workflows/release.yml")
        self.assertIn("Windows is the primary platform; macOS remains Beta", notes)
        self.assertIn("Windows 为主要支持平台；macOS 仍为 Beta", notes)
        self.assertIn("synthetic test alone is not acceptance", notes)
        self.assertIn("合成测试通过均不能单独作为验收依据", notes)
