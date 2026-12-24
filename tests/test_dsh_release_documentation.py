"""Static release-document contract; no Host, credentials, network or runtime."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_current_dsh_guides_match_manifest_and_acceptance_scope():
    package = json.loads((ROOT / "dsh_host/package.json").read_text(encoding="utf-8"))
    versions = package["engines"]["dsh"].split(" || ")
    assert versions == ["0.1.7-alpha.1", "0.3.0-rc.3"]

    for name in ("docs/sidekick-v3.8.0.md", "docs/dsh-host-companion.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            if all(version in line for version in versions):
                assert "protected discovery-file creation" in line or "受保护发现文件生成已验证" in line
                assert "full Sidekick task integration and voice on either version remain unverified; a real authenticated arithmetic reply (42) was verified on 0.3.0-rc.3 only" in line or "两个版本的完整伴行任务联调与语音仍待验；仅 0.3.0-rc.3 已验证真实登录模型返回算术答案 42" in line
        assert all(version in text for version in versions)
        assert "protected discovery-file creation" in text
        assert "受保护发现文件生成已验证" in text
        assert "两个版本的完整伴行任务联调与语音仍待验；仅 0.3.0-rc.3 已验证真实登录模型返回算术答案 42" in text
        assert "actual alpha.1 Host loading" in text

    readme = (ROOT / "dsh_host/README.md").read_text(encoding="utf-8")
    for version in versions:
        assert version in readme.splitlines()[1]
    assert "actual Desktop installation and protected discovery-file creation verified" in readme
    assert "actual alpha.1 Host loading and full Sidekick task integration and voice on either version remain unverified; a real authenticated arithmetic reply (42) was verified on 0.3.0-rc.3 only" in readme
