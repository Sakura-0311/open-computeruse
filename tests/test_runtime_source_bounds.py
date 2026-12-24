"""Synthetic-only trust, archive and UIA identity regressions."""
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import time
from unittest.mock import patch
from urllib.request import Request
import zipfile

import pytest
from open_computeruse import updater as u


def release():
    prefix = f"https://github.com/{u.DEFAULT_GITHUB_REPO}/releases/download/v4.0.1/"
    return u.ReleaseInfo("4.0.1", "v4.0.1", prefix + "ocu-win64.zip", "ocu-win64.zip", prefix + "SHA256SUMS.txt")


@pytest.mark.parametrize("host", ["http://github.com", "https://github.com.evil.invalid", "https://github.com@evil.invalid", "https://github.com:444"])
def test_official_release_origin_rejected(host):
    r = release()
    with pytest.raises(ValueError):
        u._validate_release(replace(r, zip_url=r.zip_url.replace("https://github.com", host)))


def test_release_exact_repo_tag_and_checksum_binding():
    r = release()
    assert u._validate_release(r).html_url.endswith("/releases/tag/v4.0.1")
    for altered in (replace(r, sha256_url=r.sha256_url.replace("v4.0.1", "v4.0.2")),
                    replace(r, zip_url=r.zip_url.replace(u.DEFAULT_GITHUB_REPO, "other/repo")),
                    replace(r, zip_url=r.zip_url + "?x=1"),
                    replace(r, zip_url=r.zip_url + "#x")):
        with pytest.raises(ValueError):
            u._validate_release(altered)
    with pytest.raises(ValueError):
        u._release_source("../repo", None)
    with pytest.raises(ValueError):
        u._release_source(None, "https://example.invalid/metadata")


def test_redirect_allowlist_before_request():
    handler = u._BoundedRedirect(u._is_cdn_url)
    req = Request(release().zip_url)
    good = "https://release-assets.githubusercontent.com/github-production-release-asset/123/abc?sig=xyz"
    assert handler.redirect_request(req, None, 302, "", {}, good).full_url == good
    for url in (good.replace("https:", "http:"), good.replace("release-assets.githubusercontent.com", "evil.invalid"),
                "https://objects.githubusercontent.com/other/abc", "file:///D:/test"):
        with pytest.raises(ValueError):
            handler.redirect_request(req, None, 302, "", {}, url)


def test_explicit_local_release_fixture_and_bounded_zip(tmp_path):
    name = "ocu-win64.zip"
    archive = tmp_path / name
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("payload/hello.txt", "hello")
    checksum = tmp_path / "SHA256SUMS.txt"
    checksum.write_text(f"{sha256(archive.read_bytes()).hexdigest()}  {name}\n", encoding="utf-8")
    metadata = tmp_path / "latest.json"
    metadata.write_text(json.dumps({"tag_name":"v4.0.1", "assets":[
        {"name":name,"browser_download_url":archive.as_uri()},
        {"name":checksum.name,"browser_download_url":checksum.as_uri()}]}), encoding="utf-8")
    r = u.fetch_latest_release(release_api_url=metadata.as_uri(), preferred_locale="en-US", user_data_dir=tmp_path, install_dir=tmp_path)
    _, payload = u.download_and_stage_release(r, staging_root=tmp_path / "staging")
    assert (payload / "hello.txt").read_text() == "hello"
    with pytest.raises(ValueError):
        u._validate_release(replace(r, zip_url="http://127.0.0.1:1234/ocu-win64.zip"))
    assert not u._fixture_asset_allowed("http://127.0.0.1:2/a", "http://127.0.0.1:1/metadata")
    assert not u._fixture_asset_allowed("https://evil.invalid/a", "http://127.0.0.1:1/metadata")


def test_expanded_archive_rejected_before_write(tmp_path):
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("one", b"x" * 1000)
        z.writestr("two", b"y" * 1000)
    dest = tmp_path / "extract"; dest.mkdir()
    for limits in ({"_EXPANDED_LIMIT": 1500}, {"_ENTRY_LIMIT": 1}, {"_RATIO_MIN_SIZE": 10, "_RATIO_LIMIT": 2}):
        with patch.multiple(u, **limits), pytest.raises(ValueError):
            u._extract_release_zip(archive, dest)
        assert list(dest.iterdir()) == []


def test_bounded_copy_rejects_unknown_size_overflow_and_truncation():
    for data, expected in ((b"x"*11, None), (b"abc", 4), (b"abc", 11)):
        with pytest.raises(ValueError):
            u._copy_bounded(BytesIO(data), BytesIO(), 10, expected, time.monotonic()+2)


@pytest.mark.parametrize("entries", [[("../escaped", b"x")], [("file", b"x"), ("FILE", b"y")], [("a", b"x"), ("a/child", b"y")]])
def test_existing_archive_path_collision_gates(tmp_path, entries):
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name, data in entries: z.writestr(name, data)
    dest = tmp_path / "extract"; dest.mkdir()
    with pytest.raises(ValueError):
        u._extract_release_zip(archive, dest)
    assert list(dest.iterdir()) == []


def test_symlink_archive_rejected(tmp_path):
    import stat
    archive = tmp_path / "test.zip"
    link = zipfile.ZipInfo("link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as z: z.writestr(link, "target")
    dest = tmp_path / "extract"; dest.mkdir()
    with pytest.raises(ValueError):
        u._extract_release_zip(archive, dest)
    assert list(dest.iterdir()) == []
