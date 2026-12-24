"""Safe GitHub Releases hot-updater with SHA256 verification, detached replacement, and rollback."""

from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, url2pathname
import zipfile

from .state_migration import LEGACY_POLICY_DIR_NAME
from . import VERSION
from .oauth import _atomic_write_bytes, default_oauth_clients_path, default_user_data_dir

DEFAULT_GITHUB_REPO = "Sakura-0311/open-computeruse"
_USER_AGENT = "Open-Computer-Use-Updater/1.0"
_VERSION_RE = re.compile(
    r"^v?([0-9]+(?:\.[0-9]+)*)(?:-([A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*))?(?:\+([A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*))?$",
    re.IGNORECASE,
)
_PRERELEASE_COMPACT = re.compile(r"^([a-z]+)([0-9]+)$")
_PRERELEASE_STAGES = {"a": "alpha", "alpha": "alpha", "b": "beta", "beta": "beta", "rc": "rc"}
UPDATE_CHECK_TIMEOUT_SECONDS = 4.0
UPDATE_CHECK_INTERVAL_SECONDS = 24 * 3600
_LOGGER = logging.getLogger(__name__)
_METADATA_LIMIT = 4 * 1024 * 1024
_CHECKSUM_LIMIT = 65536
_ZIP_LIMIT = 512 * 1024 * 1024
_EXPANDED_LIMIT = 1024 * 1024 * 1024
_ENTRY_LIMIT = 10000
_RATIO_LIMIT = 500
_RATIO_MIN_SIZE = 10 * 1024 * 1024
SUPPORTED_LOCALES = (
    "zh-CN",
    "zh-TW",
    "en-US",
    "ja-JP",
    "ko-KR",
    "fr-FR",
    "de-DE",
    "it-IT",
    "ru-RU",
)
FALLBACK_LOCALE = "en-US"

# Relative top-level or filename patterns that must NEVER be overwritten or deleted during update.
PRESERVED_TOP_LEVEL_DIRS = frozenset({
    ".git",
    ".state",
    ".venv",
    ".venv-external-attempt",
    "dist",
    "work",
})
PRESERVED_FILENAMES = frozenset({
    "policy.json",
    "mcp-endpoint.json",
    "oauth-clients.json",
    "oauth-access-tokens.json",
    "tunnel-extension.json",
    ".env",
})
PRESERVED_SUFFIXES = (".dpapi", ".log", ".key", ".pem", ".sqlite", ".sqlite3", ".db")


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    zip_url: str
    zip_name: str
    sha256_url: str
    html_url: str = ""
    trusted_repo: str = DEFAULT_GITHUB_REPO
    fixture_api_url: str | None = None


def _parse_prerelease(value: str) -> tuple[tuple[int, int | str], ...]:
    parts = re.split(r"[.-]", value.lower())
    first = parts[0]
    compact = _PRERELEASE_COMPACT.fullmatch(first)
    if compact and compact.group(1) in _PRERELEASE_STAGES:
        parts = [_PRERELEASE_STAGES[compact.group(1)], compact.group(2), *parts[1:]]
    elif first in _PRERELEASE_STAGES:
        parts[0] = _PRERELEASE_STAGES[first]
    return tuple((0, int(part)) if part.isascii() and part.isdecimal() else (1, part) for part in parts)


def parse_version_info(version_str: str) -> tuple[tuple[int, ...], tuple[tuple[int, int | str], ...] | None]:
    """Parse numeric core and optional prerelease. Build metadata does not affect precedence."""
    if not isinstance(version_str, str):
        raise ValueError(f"Invalid version string: {version_str!r}")
    match = _VERSION_RE.fullmatch(version_str.strip())
    if not match:
        raise ValueError(f"Invalid version string: {version_str!r}")
    core = tuple(int(part) for part in match.group(1).split("."))
    return core, _parse_prerelease(match.group(2)) if match.group(2) is not None else None


def parse_version(version_str: str) -> tuple[int, ...]:
    """Preserve the existing numeric-tuple API."""
    return parse_version_info(version_str)[0]


def is_newer_version(remote_version: str, local_version: str = VERSION, *, allow_prerelease: bool = False) -> bool:
    """Check precedence; the stable channel rejects prerelease candidates by default."""
    remote, remote_pre = parse_version_info(remote_version)
    local, local_pre = parse_version_info(local_version)
    if remote_pre is not None and not allow_prerelease:
        return False
    length = max(len(remote), len(local))
    remote += (0,) * (length - len(remote))
    local += (0,) * (length - len(local))
    if remote != local:
        return remote > local
    if remote_pre is None:
        return local_pre is not None
    if local_pre is None:
        return False
    return remote_pre > local_pre


def default_update_log_path() -> Path:
    return (default_user_data_dir() / "update.log").resolve()


def default_update_state_path() -> Path:
    return (default_user_data_dir() / "update-state.json").resolve()


def is_update_check_disabled(state_config: dict | object | None = None, *, user_data_dir: Path | None = None) -> bool:
    """Return True when automatic update checks are disabled by env or config."""
    env_flag = os.environ.get("GEMINI_MCP_DISABLE_UPDATE_CHECK", "").strip().lower()
    if env_flag in {"1", "true", "yes", "on"}:
        return True
    if state_config is not None and hasattr(state_config, "get"):
        if state_config.get("disable_update_check") is True:
            return True
    cfg_path = (user_data_dir or default_user_data_dir()) / "config.toml"
    if cfg_path.is_file():
        try:
            loaded = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            if loaded.get("disable_update_check") is True:
                return True
        except (OSError, ValueError):
            pass
    return False


def is_git_working_tree(install_dir: Path) -> bool:
    """Return True when install_dir contains a .git directory or worktree marker file."""
    try:
        return (Path(install_dir) / ".git").exists()
    except OSError:
        return False


def can_trigger_update(control_activity: str) -> tuple[bool, str]:
    """Allow automatic/manual update installation only when control_activity is idle."""
    if control_activity == "idle":
        return True, ""
    return (
        False,
        f"当前服务处于 {control_activity} 状态（存在活跃或未结束的任务），请等待当前任务完成并恢复 idle 后再执行更新。",
    )


def update_runtime_status(install_dir: Path) -> str:
    """Report stopped only when the shared Windows worker probe confirms it."""
    if sys.platform != "win32":
        return "unknown"
    try:
        worker = Path(__file__).with_name("update-worker.ps1").read_text(encoding="utf-8-sig")
        probe = worker.split("# BEGIN UPDATE RUNTIME PROBE\n", 1)[1].split("# END UPDATE RUNTIME PROBE", 1)[0]
        root = b64encode(str(install_dir).encode("utf-16le")).decode("ascii")
        script = probe + (
            f"\n$root=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('{root}'))"
            f"\nGet-UpdateRuntimeStatus $root {os.getpid()}\n"
        )
        encoded = b64encode(script.encode("utf-16le")).decode("ascii")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        status = result.stdout.strip()
        return status if status in {"running", "stopped"} else "unknown"
    except (OSError, UnicodeError, IndexError, subprocess.SubprocessError):
        return "unknown"


def _secure_https(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.port in (None, 443)
                and not parsed.username and not parsed.password and "@" not in parsed.netloc
                and not parsed.fragment)
    except ValueError:
        return False


def _trusted_repo(repo: str | None) -> str:
    value = (repo or os.environ.get("GEMINI_MCP_GITHUB_REPO") or DEFAULT_GITHUB_REPO).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", value) or value.endswith(("/.", "/..")):
        raise ValueError("Invalid updater repository")
    return value


def _fixture_origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    if parsed.fragment or parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError("Invalid fixture URL")
    if parsed.scheme == "file" and not parsed.netloc and not parsed.query:
        return ("file", "", None)
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}:
        return ("http", parsed.hostname, parsed.port or 80)
    raise ValueError("Explicit update fixtures must be local file or loopback HTTP URLs")


def _local_fixture_path(url: str) -> Path:
    path = Path(url2pathname(urlsplit(url).path))
    if not path.is_absolute():
        raise ValueError("Fixture file URL must use an absolute local path")
    return _assert_lexical_update_path(path)


def _fixture_asset_allowed(url: str, fixture_api_url: str) -> bool:
    try:
        origin = _fixture_origin(fixture_api_url)
        if _fixture_origin(url) != origin:
            return False
        if origin[0] == "file":
            parent = _local_fixture_path(fixture_api_url).parent
            return _local_fixture_path(url).is_relative_to(parent)
        return True
    except (ValueError, OSError):
        return False


def _is_asset_url(url: str, repo: str, tag: str, name: str) -> bool:
    if not _secure_https(url) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", name):
        return False
    parsed = urlsplit(url)
    prefix = f"/{repo}/releases/download/"
    return (parsed.hostname == "github.com" and not parsed.query
            and parsed.path[:len(prefix)].lower() == prefix.lower()
            and parsed.path[len(prefix):] == f"{tag}/{name}")


def _is_cdn_url(url: str) -> bool:
    if not _secure_https(url):
        return False
    parsed = urlsplit(url)
    return (parsed.hostname in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
            and re.fullmatch(r"/github-production-release-asset(?:-[A-Za-z0-9]+)?/[A-Za-z0-9/_.-]+", parsed.path) is not None
            and not any(part in {".", ".."} for part in parsed.path.split("/")))


def _validate_release(release: ReleaseInfo) -> ReleaseInfo:
    if not re.fullmatch(r"[vV]?\d+\.\d+\.\d+", release.tag_name) or release.version != release.tag_name.lstrip("vV"):
        raise ValueError("Invalid release version")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", release.zip_name) or not re.search(r"-win64(?:-[a-z]{2}-[a-z]{2})?\.zip$", release.zip_name, re.I):
        raise ValueError("Invalid release archive name")
    if release.fixture_api_url is not None:
        if not all(_fixture_asset_allowed(url, release.fixture_api_url) for url in (release.zip_url, release.sha256_url)):
            raise ValueError("Fixture assets outside the explicit local source")
        return release
    repo = _trusted_repo(release.trusted_repo)
    checksum = urlsplit(release.sha256_url).path.rsplit("/", 1)[-1]
    if (not _is_asset_url(release.zip_url, repo, release.tag_name, release.zip_name)
            or checksum.lower() not in {"sha256sums.txt", "sha256sums", release.zip_name.lower() + ".sha256"}
            or not _is_asset_url(release.sha256_url, repo, release.tag_name, checksum)):
        raise ValueError("Update assets outside the trusted GitHub release")
    return replace(release, html_url=f"https://github.com/{repo}/releases/tag/{release.tag_name}")


def _release_source(repo: str | None, release_api_url: str | None) -> tuple[str, str, str | None]:
    trusted = _trusted_repo(repo)
    official = f"https://api.github.com/repos/{trusted}/releases/latest"
    if release_api_url is None or release_api_url == official:
        return trusted, official, None
    _fixture_origin(release_api_url)
    _LOGGER.warning("Using an explicitly selected local updater test fixture, not a trusted GitHub release")
    return trusted, release_api_url, release_api_url


class _BoundedRedirect(HTTPRedirectHandler):
    max_redirections = 3
    max_repeats = 1

    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allowed(newurl):
            raise ValueError("Untrusted update redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _copy_bounded(source, sink, limit: int, expected: int | None, deadline: float) -> None:
    if expected is not None and not 0 <= expected <= limit:
        raise ValueError("Update resource exceeds size limit")
    copied = 0
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError("Update resource deadline exceeded")
        chunk = source.read(min(65536, limit - copied + 1))
        if time.monotonic() >= deadline:
            raise TimeoutError("Update resource deadline exceeded")
        if not chunk:
            break
        copied += len(chunk)
        if copied > limit or (expected is not None and copied > expected):
            raise ValueError("Update resource exceeds size limit")
        sink.write(chunk)
    if expected is not None and copied != expected:
        raise ValueError("Truncated update resource")


def _http_get_with_headers(
    url: str, *, accept: str = "application/octet-stream", timeout: float = 30.0,
    headers: dict[str, str] | None = None, limit: int = _METADATA_LIMIT,
    fixture_api_url: str | None = None, asset: bool = False, sink=None,
) -> tuple[int, dict[str, str], bytes]:
    from io import BytesIO
    output = sink if sink is not None else BytesIO()
    deadline = time.monotonic() + timeout
    parsed = urlsplit(url)
    if fixture_api_url is not None:
        if not _fixture_asset_allowed(url, fixture_api_url):
            raise ValueError("Fixture URL outside explicit source")
        redirect_allowed = lambda candidate: _fixture_asset_allowed(candidate, fixture_api_url) and urlsplit(candidate).scheme == "http"
    else:
        if not _secure_https(url) or parsed.hostname != ("github.com" if asset else "api.github.com"):
            raise ValueError("Untrusted update URL")
        redirect_allowed = _is_cdn_url if asset else lambda candidate: False
    if parsed.scheme == "file":
        path = _local_fixture_path(url)
        with path.open("rb") as stream:
            _copy_bounded(stream, output, limit, path.stat().st_size, deadline)
        return 200, {}, output.getvalue() if sink is None else b""
    req_headers = {"Accept": accept, "User-Agent": _USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = Request(url, headers=req_headers)
    handlers = [_BoundedRedirect(redirect_allowed)]
    if fixture_api_url is not None:
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            expected = int(resp_headers["content-length"]) if "content-length" in resp_headers else None
            _copy_bounded(resp, output, limit, expected, deadline)
            return int(resp.status), resp_headers, output.getvalue() if sink is None else b""
    except HTTPError as exc:
        if exc.code == 304 and not asset:
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return 304, resp_headers, b""
        raise RuntimeError(f"Failed to fetch update resource: HTTP {exc.code}") from exc
    except (URLError, OSError, TimeoutError) as exc:
        raise RuntimeError(f"Failed to fetch update resource: {exc}") from exc


def _http_get_bytes(url: str, **kwargs) -> bytes:
    _, _, body = _http_get_with_headers(url, **kwargs)
    return body


def normalize_supported_locale(candidate: str | None) -> str | None:
    """Normalize a locale tag into one of SUPPORTED_LOCALES, or return None."""
    if not candidate or not isinstance(candidate, str):
        return None
    normalized = candidate.strip().replace("_", "-")
    if not normalized:
        return None
    for loc in SUPPORTED_LOCALES:
        if loc.lower() == normalized.lower():
            return loc
    lowered = normalized.lower()
    if lowered.startswith("zh-"):
        if any(tok in lowered for tok in ("hant", "-tw", "-hk", "-mo")):
            return "zh-TW"
        return "zh-CN"
    primary = lowered.split("-", 1)[0]
    primary_map = {
        "zh": "zh-CN",
        "en": "en-US",
        "ja": "ja-JP",
        "ko": "ko-KR",
        "fr": "fr-FR",
        "de": "de-DE",
        "it": "it-IT",
        "ru": "ru-RU",
    }
    return primary_map.get(primary)


def _read_locale_marker(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return normalize_supported_locale(data.get("locale"))
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return None


def _detect_os_locale() -> str | None:
    if sys.platform == "win32":
        try:
            import ctypes
            import locale as py_locale

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            win_tag = py_locale.windows_locale.get(lang_id)
            resolved = normalize_supported_locale(win_tag)
            if resolved:
                return resolved
        except Exception:
            pass
    try:
        import locale as py_locale

        lang, _ = py_locale.getlocale()
        resolved = normalize_supported_locale(lang)
        if resolved:
            return resolved
    except Exception:
        pass
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        raw = os.environ.get(env_key, "").split(".", 1)[0]
        resolved = normalize_supported_locale(raw)
        if resolved:
            return resolved
    return None


def resolve_active_locale(
    *,
    preferred_locale: str | None = None,
    user_data_dir: Path | None = None,
    install_dir: Path | None = None,
) -> str:
    """Resolve active UI locale using desktop priority: preference -> package-locale -> OS UI -> en-US."""
    explicit = normalize_supported_locale(preferred_locale)
    if explicit:
        return explicit
    data_dir = (user_data_dir or default_user_data_dir()).resolve()
    pref = _read_locale_marker(data_dir / "ui-preferences.json")
    if pref:
        return pref
    pkg_dir = install_dir.resolve() if install_dir is not None else Path(__file__).resolve().parents[2]
    packaged = _read_locale_marker(pkg_dir / "package-locale.json")
    if packaged:
        return packaged
    os_loc = _detect_os_locale()
    if os_loc:
        return os_loc
    return FALLBACK_LOCALE


def _select_zip_asset(assets: list[dict], preferred_locale: str | None) -> dict | None:
    zip_assets = [
        asset for asset in assets
        if isinstance(asset, dict)
        and re.search(r"-win64(?:-[a-z]{2}-[a-z]{2})?\.zip$", str(asset.get("name", "")), re.I)
        and asset.get("browser_download_url")
    ]
    if not zip_assets:
        return None

    candidate_suffixes: list[str] = []
    if preferred_locale:
        candidate_suffixes.append(f"-win64-{preferred_locale.lower()}.zip")
    candidate_suffixes.extend([
        "-win64-en-us.zip",
        "-win64-zh-cn.zip",
        "-win64.zip",
    ])
    for suffix in candidate_suffixes:
        for asset in zip_assets:
            if str(asset.get("name", "")).lower().endswith(suffix):
                return asset
    return zip_assets[0]


def _parse_release_payload(
    data: dict,
    *,
    preferred_locale: str | None = None,
    user_data_dir: Path | None = None,
    install_dir: Path | None = None,
) -> ReleaseInfo:
    if not isinstance(data, dict):
        raise ValueError("Release metadata must be a JSON object.")

    tag_name = str(data.get("tag_name", "")).strip()
    if not tag_name:
        raise ValueError("Release metadata missing tag_name.")
    version = tag_name.lstrip("vV")
    parse_version(version)

    assets = data.get("assets", [])
    if not isinstance(assets, list):
        raise ValueError("Release metadata assets must be a list.")

    active_locale = resolve_active_locale(
        preferred_locale=preferred_locale,
        user_data_dir=user_data_dir,
        install_dir=install_dir,
    )
    zip_asset = _select_zip_asset(assets, active_locale)
    sha_asset = None
    if zip_asset is not None:
        exact = str(zip_asset["name"]).lower() + ".sha256"
        for expected in ("sha256sums.txt", "sha256sums", exact):
            sha_asset = next((a for a in assets if isinstance(a, dict) and
                              str(a.get("name", "")).lower() == expected and
                              a.get("browser_download_url")), None)
            if sha_asset is not None:
                break

    if zip_asset is None or not zip_asset.get("browser_download_url"):
        raise ValueError("Release does not contain a .zip asset.")
    if sha_asset is None or not sha_asset.get("browser_download_url"):
        raise ValueError("Release does not contain a SHA256SUMS.txt or .sha256 checksum asset.")

    return ReleaseInfo(
        version=version,
        tag_name=tag_name,
        zip_url=str(zip_asset["browser_download_url"]),
        zip_name=str(zip_asset["name"]),
        sha256_url=str(sha_asset["browser_download_url"]),
        html_url=str(data.get("html_url", "")),
    )


def fetch_latest_release(
    *,
    repo: str | None = None,
    release_api_url: str | None = None,
    timeout: float = 15.0,
    preferred_locale: str | None = None,
    user_data_dir: Path | None = None,
    install_dir: Path | None = None,
) -> ReleaseInfo:
    """Query GitHub Releases API (or a custom release JSON URL) for the latest release."""
    target_repo, url, fixture = _release_source(repo, release_api_url)
    raw = _http_get_bytes(url, accept="application/vnd.github+json", timeout=timeout, fixture_api_url=fixture)
    data = json.loads(raw.decode("utf-8"))
    release = _parse_release_payload(
        data,
        preferred_locale=preferred_locale,
        user_data_dir=user_data_dir,
        install_dir=install_dir,
    )
    return _validate_release(replace(release, trusted_repo=target_repo, fixture_api_url=fixture))


def _load_update_state(state_path: Path) -> dict:
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _save_update_state(state_path: Path, state: dict) -> None:
    try:
        _atomic_write_bytes(state_path, json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))
    except OSError:
        pass


def check_release_with_etag(
    *,
    repo: str | None = None,
    release_api_url: str | None = None,
    state_path: Path | None = None,
    timeout: float = UPDATE_CHECK_TIMEOUT_SECONDS,
    local_version: str = VERSION,
    preferred_locale: str | None = None,
    user_data_dir: Path | None = None,
    install_dir: Path | None = None,
) -> dict:
    """Check GitHub Releases using persisted ETag/If-None-Match (304 avoids quota burn)."""
    resolved_state_path = (state_path or default_update_state_path()).resolve()
    cached = _load_update_state(resolved_state_path)
    target_repo, url, fixture = _release_source(repo, release_api_url)
    active_locale = resolve_active_locale(
        preferred_locale=preferred_locale,
        user_data_dir=user_data_dir or resolved_state_path.parent,
        install_dir=install_dir,
    )

    req_headers: dict[str, str] = {}
    etag = cached.get("etag")
    if (
        isinstance(etag, str)
        and etag.strip()
        and str(cached.get("locale", "")).lower() == active_locale.lower()
        and cached.get("release_source") == url
    ):
        req_headers["If-None-Match"] = etag.strip()

    status, resp_headers, body = _http_get_with_headers(
        url, accept="application/vnd.github+json", timeout=timeout, headers=req_headers, fixture_api_url=fixture
    )
    now_ts = int(time.time())
    if status == 304:
        if not req_headers:
            raise ValueError("Unexpected update cache response")
        _validate_release(ReleaseInfo(str(cached.get("latest_version", "")), str(cached.get("tag_name", "")),
                        str(cached.get("zip_url", "")), str(cached.get("zip_name", "")), str(cached.get("sha256_url", "")),
                        trusted_repo=target_repo, fixture_api_url=fixture))
        cached["last_checked_at"] = now_ts
        latest_ver = cached.get("latest_version")
        cached["update_available"] = bool(latest_ver and is_newer_version(str(latest_ver), local_version))
        _save_update_state(resolved_state_path, cached)
        return {**cached, "not_modified": True}

    data = json.loads(body.decode("utf-8"))
    release = _parse_release_payload(
        data,
        preferred_locale=active_locale,
        user_data_dir=user_data_dir or resolved_state_path.parent,
        install_dir=install_dir,
    )
    release = _validate_release(replace(release, trusted_repo=target_repo, fixture_api_url=fixture))
    new_etag = resp_headers.get("etag") or req_headers.get("If-None-Match") or ""
    update_available = is_newer_version(release.version, local_version)
    state = {
        "etag": new_etag,
        "release_source": url,
        "locale": active_locale,
        "last_checked_at": now_ts,
        "latest_version": release.version,
        "tag_name": release.tag_name,
        "update_available": update_available,
        "release_url": release.html_url,
        "zip_url": release.zip_url,
        "zip_name": release.zip_name,
        "sha256_url": release.sha256_url,
    }
    _save_update_state(resolved_state_path, state)
    return {**state, "not_modified": False}


class UpdateMonitor:
    """Non-blocking startup + 24h background GitHub Release checker with ETag persistence."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        state_config: dict | object | None = None,
        state_path: Path | None = None,
        user_data_dir: Path | None = None,
        install_dir: Path | None = None,
        preferred_locale: str | None = None,
        repo: str | None = None,
        release_api_url: str | None = None,
        local_version: str = VERSION,
        check_timeout: float = UPDATE_CHECK_TIMEOUT_SECONDS,
        interval_seconds: float = UPDATE_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self._state_path = (state_path or default_update_state_path()).resolve()
        self._user_data_dir = user_data_dir
        self._install_dir = install_dir
        self._preferred_locale = preferred_locale
        self._disabled = (not enabled) or is_update_check_disabled(state_config, user_data_dir=user_data_dir)
        self._repo = repo
        self._release_api_url = release_api_url
        self._local_version = local_version
        self._timeout = min(float(check_timeout), UPDATE_CHECK_TIMEOUT_SECONDS)
        self._interval = max(1.0, float(interval_seconds))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        cached = _load_update_state(self._state_path)
        latest_ver = cached.get("latest_version")
        try:
            avail = bool(latest_ver and is_newer_version(str(latest_ver), self._local_version))
        except ValueError:
            latest_ver = None
            avail = False
        self._snapshot = {
            "latest_version": latest_ver if isinstance(latest_ver, str) else None,
            "update_available": avail,
            "release_url": cached.get("release_url") if isinstance(cached.get("release_url"), str) else None,
        }

    def start(self) -> None:
        if self._disabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="update-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)

    def check_once_silent(self) -> bool:
        if self._disabled:
            return False
        try:
            state = check_release_with_etag(
                repo=self._repo,
                release_api_url=self._release_api_url,
                state_path=self._state_path,
                timeout=self._timeout,
                local_version=self._local_version,
                preferred_locale=self._preferred_locale,
                user_data_dir=self._user_data_dir,
                install_dir=self._install_dir,
            )
            with self._lock:
                self._snapshot = {
                    "latest_version": state.get("latest_version"),
                    "update_available": bool(state.get("update_available", False)),
                    "release_url": state.get("release_url") or None,
                }
            return True
        except Exception as exc:
            _LOGGER.debug("Silent update check skipped: %s", exc)
            return False

    def _loop(self) -> None:
        self.check_once_silent()
        while not self._stop_event.wait(self._interval):
            self.check_once_silent()

    def status_snapshot(self) -> dict:
        with self._lock:
            return dict(self._snapshot)


def parse_sha256_text(text: str, target_filename: str | None = None) -> str:
    """Extract the 64-char hex SHA256 digest from a .sha256 file."""
    named = False
    bare = []
    matches = []
    for line in text.splitlines():
        parts = line.split()
        if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            continue
        digest = parts[0].lower()
        if target_filename is None:
            return digest
        if len(parts) == 1:
            bare.append(digest)
            continue
        named = True
        listed = parts[-1].lstrip("*").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if listed.lower() == target_filename.lower():
            matches.append(digest)
    if matches and len(set(matches)) == 1:
        return matches[0]
    if not named and len(bare) == 1:
        return bare[0]
    raise ValueError("No unique matching SHA256 digest found in checksum file.")


def verify_file_sha256(file_path: Path, expected_hex: str) -> bool:
    """Verify SHA256 digest of file_path against expected_hex."""
    hasher = sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest().lower() == expected_hex.strip().lower()


def migrate_legacy_oauth_clients(install_dir: Path) -> Path | None:
    """Migrate oauth-clients.json from install_dir or legacy LocalAppData to OpenComputerUse."""
    target = default_oauth_clients_path()
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    candidates = [
        (base / LEGACY_POLICY_DIR_NAME / "oauth-clients.json").resolve(),
        install_dir / ".state" / "oauth-clients.json",
        install_dir / "oauth-clients.json",
    ]
    migrated: Path | None = None
    for legacy in candidates:
        if not legacy.is_file() or legacy.resolve() == target:
            continue
        try:
            legacy_data = json.loads(legacy.read_text(encoding="utf-8"))
            legacy_clients = legacy_data.get("clients", []) if isinstance(legacy_data, dict) else []
            if not isinstance(legacy_clients, list) or not legacy_clients:
                continue
            existing_data = {"schema_version": 1, "clients": []}
            if target.is_file():
                existing_data = json.loads(target.read_text(encoding="utf-8"))
            merged: dict[str, dict] = {}
            for item in existing_data.get("clients", []):
                if isinstance(item, dict) and item.get("client_id"):
                    merged[item["client_id"]] = item
            added = False
            for item in legacy_clients:
                if isinstance(item, dict) and item.get("client_id") and item["client_id"] not in merged:
                    merged[item["client_id"]] = item
                    added = True
            if added or not target.is_file():
                payload = {"schema_version": 1, "clients": list(merged.values())}
                _atomic_write_bytes(target, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
                migrated = target
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return migrated


def _assert_lexical_update_path(path: Path) -> Path:
    """Retain the caller's lexical root: resolving a junction loses its identity."""
    full = Path(os.path.abspath(path))
    if os.name == "nt" and str(full).startswith("\\\\"):
        raise ValueError("UNC update path refused")
    for part in (*reversed(full.parents), full):
        try:
            info = part.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise ValueError("Redirected update path refused")
    return full


def _safe_zip_components(raw: str) -> list[str]:
    if "\\" in raw or raw.startswith("/") or not raw or len(raw) > 220:
        raise ValueError("Unsafe archive entry name")
    parts = raw.removesuffix("/").split("/")
    for part in parts:
        if (not part or part in (".", "..") or part.endswith((".", " "))
                or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", part, re.I)):
            raise ValueError("Unsafe archive entry name")
    return parts


def _extract_release_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Preflight all archive names before extracting into a private staging tree."""
    dest = _assert_lexical_update_path(dest_dir)
    names = {}
    explicit = set()
    # ZipFile builds its complete central-directory object graph on open.
    # Bound the advertised count and directory bytes first, including ZIP64.
    # These helpers are from the pinned Python 3.13 stdlib used by the updater.
    with zip_path.open("rb") as raw_archive:
        end = zipfile._EndRecData(raw_archive)
        if (end is None or not 0 < end[zipfile._ECD_ENTRIES_TOTAL] <= _ENTRY_LIMIT
                or not 0 < end[zipfile._ECD_SIZE] <= 16 * 1024 * 1024):
            raise ValueError("Update archive directory limit exceeded")
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if not 0 < len(infos) <= _ENTRY_LIMIT:
            raise ValueError("Update archive entry limit exceeded")
        total = 0
        for info in infos:
            total += info.file_size
            if (info.file_size > _ZIP_LIMIT or total > _EXPANDED_LIMIT
                    or (info.is_dir() and info.file_size != 0)
                    or (info.file_size > _RATIO_MIN_SIZE and (info.compress_size <= 0 or info.file_size > _RATIO_LIMIT * info.compress_size))):
                raise ValueError("Update archive size limit exceeded")
            raw = info.filename
            if info.orig_filename != raw:
                raise ValueError("Unsafe archive entry name")
            parts = _safe_zip_components(raw)
            full = "/".join(parts)
            key = full.casefold()
            if key in explicit:
                raise ValueError("Duplicate archive entry")
            explicit.add(key)
            # Reject UNIX links and special files, plus Windows reparse attributes.
            mode = stat.S_IFMT(info.external_attr >> 16)
            if (mode not in (0, stat.S_IFREG, stat.S_IFDIR) or info.external_attr & 0x400
                    or mode == stat.S_IFDIR and not info.is_dir()
                    or mode == stat.S_IFREG and info.is_dir()):
                raise ValueError("Unsafe archive entry type")
            for index in range(len(parts)):
                current = "/".join(parts[:index+1])
                kind = "directory" if index < len(parts)-1 or info.is_dir() else "file"
                value = (current, kind)
                previous = names.setdefault(current.casefold(), value)
                if previous != value:
                    raise ValueError("Conflicting archive entry name or type")
        for info in infos:
            target = dest.joinpath(*_safe_zip_components(info.filename))
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as source, target.open("xb") as output:
                _copy_bounded(source, output, min(_ZIP_LIMIT, info.file_size), info.file_size, time.monotonic() + 300)

    entries = list(dest.iterdir())
    return entries[0] if len(entries) == 1 and entries[0].is_dir() else dest


def download_and_stage_release(release: ReleaseInfo, *, staging_root: Path | None = None) -> tuple[Path, Path]:
    """Download release zip + sha256, verify checksum, and extract to a staging directory.

    Returns (staging_dir, extracted_payload_dir). Cleans up staging_dir on any error.
    """
    release = _validate_release(release)
    base = staging_root or Path(tempfile.gettempdir())
    staging_dir = _assert_lexical_update_path(base / f"gcu-update-{release.version}-{secrets.token_hex(6)}")
    if len(_safe_zip_components(release.zip_name)) != 1:
        raise ValueError("Unsafe archive asset name")
    staging_dir.mkdir(parents=True, exist_ok=True)
    try:
        zip_path = staging_dir / release.zip_name
        sha_text = _http_get_bytes(release.sha256_url, accept="text/plain", timeout=15, limit=_CHECKSUM_LIMIT, fixture_api_url=release.fixture_api_url, asset=True).decode("utf-8-sig")
        expected_sha = parse_sha256_text(sha_text, release.zip_name)

        with zip_path.open("xb") as output:
            _http_get_with_headers(release.zip_url, timeout=120, limit=_ZIP_LIMIT, fixture_api_url=release.fixture_api_url, asset=True, sink=output)

        if not verify_file_sha256(zip_path, expected_sha):
            raise ValueError(f"SHA256 verification failed for {release.zip_name}.")

        extract_root = staging_dir / "extracted"
        extract_root.mkdir(parents=True, exist_ok=True)
        payload_dir = _extract_release_zip(zip_path, extract_root)
        return staging_dir, payload_dir
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def _build_worker_script(
    *,
    target_pid: int,
    install_dir: Path,
    payload_dir: Path,
    staging_dir: Path,
    backup_dir: Path,
    log_path: Path,
    restart_exe: str | None,
    restart_args: list[str],
    wait_timeout_seconds: int = 30,
) -> str:
    preserved_dirs_ps = ", ".join(f"'{d}'" for d in sorted(PRESERVED_TOP_LEVEL_DIRS))
    preserved_files_ps = ", ".join(f"'{f}'" for f in sorted(PRESERVED_FILENAMES))
    preserved_suffixes_ps = ", ".join(f"'{s}'" for s in PRESERVED_SUFFIXES)
    def _quote_ps_arg(arg: str) -> str:
        escaped = arg.replace('"', '\\"').replace("'", "''")
        return f"'\"" + escaped + "\"'"

    restart_args_ps = ", ".join(_quote_ps_arg(a) for a in restart_args)
    restart_exe_ps = "'" + restart_exe.replace("'", "''") + "'" if restart_exe else "''"

    return f"""param([switch]$RecoverOnly)
$ErrorActionPreference = 'Stop'
$TargetPid = {target_pid}
$InstallDir = '{str(install_dir).replace("'", "''")}'
$PayloadDir = '{str(payload_dir).replace("'", "''")}'
$StagingDir = '{str(staging_dir).replace("'", "''")}'
$BackupDir = '{str(backup_dir).replace("'", "''")}'
$LogPath = '{str(log_path).replace("'", "''")}'
$RestartExe = {restart_exe_ps}
$RestartArgs = @({restart_args_ps})
$TimeoutSec = {wait_timeout_seconds}
$PreservedDirs = @({preserved_dirs_ps})
$PreservedFiles = @({preserved_files_ps})
$PreservedSuffixes = @({preserved_suffixes_ps})

""" + Path(__file__).with_name("update-worker.ps1").read_text(encoding="utf-8-sig")



def spawn_detached_updater(
    *,
    install_dir: Path,
    staging_dir: Path,
    payload_dir: Path,
    target_pid: int | None = None,
    log_path: Path | None = None,
    restart_exe: str | None = None,
    restart_args: list[str] | None = None,
    wait_timeout_seconds: int = 30,
    allow_git_overwrite: bool = False,
) -> subprocess.Popen:
    """Launch a detached PowerShell updater that replaces files after target_pid exits."""
    pid = os.getpid() if target_pid is None else target_pid
    resolved_install = _assert_lexical_update_path(install_dir)
    if is_git_working_tree(resolved_install) and not allow_git_overwrite:
        raise RuntimeError(
            f"检测到开发仓库目录（存在 .git）：{resolved_install}，已拒绝自动覆盖。"
            "请改用 git pull 或手动更新；如确需覆盖，请显式确认 allow_git_overwrite=True。"
        )
    payload_dir = _assert_lexical_update_path(payload_dir)
    staging_dir = _assert_lexical_update_path(staging_dir)
    migrate_legacy_oauth_clients(resolved_install)

    backup_dir = staging_dir / "backup"
    worker_path = staging_dir / "update-worker.ps1"
    resolved_log = (log_path or default_update_log_path()).resolve()
    script_text = _build_worker_script(
        target_pid=pid,
        install_dir=resolved_install,
        payload_dir=payload_dir,
        staging_dir=staging_dir,
        backup_dir=backup_dir,
        log_path=resolved_log,
        restart_exe=restart_exe,
        restart_args=restart_args or [],
        wait_timeout_seconds=wait_timeout_seconds,
    )
    worker_path.write_text(script_text, encoding="utf-8-sig")

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        )

    return subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(worker_path),
        ],
        cwd=str(resolved_log.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )
