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

    def test_readmes_distinguish_candidate_from_acceptance(self):
        en = read("README.md")
        zh = read("README.zh-CN.md")
        self.assertIn("Windows is the primary platform; macOS is Beta", en)
        self.assertIn("Windows 为主要支持平台；macOS 为 Beta", zh)
        self.assertIn("not proof of publication or acceptance", en)
        self.assertIn("不代表已发布或已验收", zh)
        self.assertIn("not the latest candidate", en)
        self.assertIn("并非最新候选", zh)
        self.assertIn("7bb6dbb", en)
        self.assertIn("7bb6dbb", zh)

    def test_project_individual_voice(self):
        en, zh = read("README.md"), read("README.zh-CN.md")
        self.assertIn("An independent project by Sakura-0311", en)
        self.assertIn("本项目由 Sakura-0311 独立开发", zh)
        self.assertNotIn("our open recreation", en)
        self.assertNotIn("We studied Skydive", en)
        self.assertNotIn("我们", zh)

    def test_release_notes_keep_platform_and_binary_limits_bilingual(self):
        notes = read(".github/workflows/release.yml")
        self.assertIn("Windows is the primary platform; macOS remains Beta", notes)
        self.assertIn("Windows 为主要支持平台；macOS 仍为 Beta", notes)
        self.assertIn("original Windows EXE committed at 7bb6dbb", notes)
        self.assertIn("原 Windows EXE 提交于 7bb6dbb", notes)
        self.assertIn("synthetic test alone is not acceptance", notes)
        self.assertIn("合成测试通过均不能单独作为验收依据", notes)
