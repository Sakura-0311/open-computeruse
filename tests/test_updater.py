"""Tests for GitHub Releases hot-update, SHA256 verification, rollback, and OAuth preservation."""

from __future__ import annotations

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
import zipfile

from update_fixture import reserve_stopped_endpoint

from desktop_smoke import Client
from open_computeruse import VERSION
from open_computeruse.oauth import OAuthEndpoints, OAuthServer, default_oauth_clients_path, default_user_data_dir
from open_computeruse.state import LocalState
from open_computeruse.updater import (
    UpdateMonitor,
    _parse_release_payload,
    can_trigger_update,
    check_release_with_etag,
    download_and_stage_release,
    fetch_latest_release,
    is_git_working_tree,
    is_newer_version,
    is_update_check_disabled,
    parse_sha256_text,
    parse_version,
    resolve_active_locale,
    spawn_detached_updater,
)
from test_full_access_phase_one import instance


def _make_release_zip(zip_path: Path, files: dict[str, str], *, top_dir: str = "Gemini-Computer-Use-MCP-v1.7.5-win64") -> str:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(f"{top_dir}/{rel}", content)
    return sha256(zip_path.read_bytes()).hexdigest().lower()


class UpdaterTests(unittest.TestCase):
    def test_version_comparison(self):
        self.assertEqual(parse_version("v1.7.5"), (1, 7, 5))
        self.assertTrue(is_newer_version("v1.7.6", "1.7.5"))
        self.assertTrue(is_newer_version("2.0.0", "1.9.9"))
        self.assertFalse(is_newer_version("1.7.5", "1.7.5"))
        self.assertFalse(is_newer_version("1.7.4", "1.7.5"))

    def test_bad_sha256_aborts_and_cleans_staging(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            zip_path = root / "app-v1.7.6-win64.zip"
            _make_release_zip(zip_path, {"src/open_computeruse/__init__.py": 'VERSION = "1.7.6"\n'})
            sha_path = root / "app-v1.7.6-win64.zip.sha256"
            sha_path.write_text("0" * 64 + "  app-v1.7.6-win64.zip\n", encoding="utf-8")

            release_json = root / "latest.json"
            release_json.write_text(json.dumps({
                "tag_name": "v1.7.6",
                "assets": [
                    {"name": zip_path.name, "browser_download_url": zip_path.as_uri()},
                    {"name": sha_path.name, "browser_download_url": sha_path.as_uri()},
                ],
            }), encoding="utf-8")

            release = fetch_latest_release(release_api_url=release_json.as_uri())
            staging_root = root / "staging"
            staging_root.mkdir()
            with self.assertRaises(ValueError):
                download_and_stage_release(release, staging_root=staging_root)

            # Staging directory must be completely cleaned up on SHA256 mismatch
            self.assertEqual(list(staging_root.iterdir()), [])

    def test_end_to_end_detached_update_preserves_oauth_and_restarts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_dir = root / "install"
            (install_dir / "src" / "open_computeruse").mkdir(parents=True)
            (install_dir / "src" / "open_computeruse" / "__init__.py").write_text('VERSION = "1.7.0"\n', encoding="utf-8")

            # Preserved user data & OAuth state
            (install_dir / ".state").mkdir()
            (install_dir / ".state" / "config.toml").write_text('public_url = "https://mcp.example.com/p/mcp"\n', encoding="utf-8")
            (install_dir / ".state" / "token.dpapi").write_bytes(b"dpapi-secret")
            (install_dir / "policy.json").write_text('{"mode":"safe"}\n', encoding="utf-8")

            clients_path = root / "localappdata" / "GeminiComputerUse" / "oauth-clients.json"
            clients_path.parent.mkdir(parents=True)
            clients_payload = {
                "schema_version": 1,
                "clients": [{
                    "client_id": "gcu-client-MmA2lF6_lVA2idCretsPTg",
                    "redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-0c0a13baaefce5cf0470a592"],
                    "client_name": "Google Custom MCP Client",
                    "token_endpoint_auth_method": "none",
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                }],
            }
            clients_path.write_text(json.dumps(clients_payload), encoding="utf-8")

            # Build mock release zip with new version + attempted overwrite of .state/config.toml (must be skipped!)
            zip_path = root / "Gemini-Computer-Use-MCP-v1.7.6-win64.zip"
            digest = _make_release_zip(zip_path, {
                "src/open_computeruse/__init__.py": 'VERSION = "1.7.6"\n',
                "NEW_FILE.txt": "updated\n",
                ".state/config.toml": "OVERWRITTEN\n",
                "policy.json": "OVERWRITTEN\n",
            })
            sha_path = root / f"{zip_path.name}.sha256"
            sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
            self.assertEqual(parse_sha256_text(sha_path.read_text(encoding="utf-8"), zip_path.name), digest)

            release_json = root / "latest.json"
            release_json.write_text(json.dumps({
                "tag_name": "v1.7.6",
                "assets": [
                    {"name": zip_path.name, "browser_download_url": zip_path.as_uri()},
                    {"name": sha_path.name, "browser_download_url": sha_path.as_uri()},
                ],
            }), encoding="utf-8")

            release = fetch_latest_release(release_api_url=release_json.as_uri())
            self.assertTrue(is_newer_version(release.version, "1.7.0"))

            staging_dir, payload_dir = download_and_stage_release(release, staging_root=root / "staging")
            restart_marker = root / "restarted.txt"
            log_path = root / "update.log"

            # Spawn a dummy target process that exits after 0.5s, and run detached updater against its PID
            dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
            worker = spawn_detached_updater(
                install_dir=install_dir,
                staging_dir=staging_dir,
                payload_dir=payload_dir,
                target_pid=dummy.pid,
                log_path=log_path,
                restart_exe=sys.executable,
                restart_args=[
                    "-c",
                    # Release the stub's temporary installation CWD before
                    # publishing the restart receipt. The worker separately
                    # waits for the short-lived stub and is joined below.
                    f"import os, sys; from pathlib import Path; version = (Path({str(install_dir)!r}) / 'src/open_computeruse/__init__.py').read_text(encoding='utf-8'); os.chdir(Path(sys.executable).parent); Path({str(restart_marker)!r}).write_text(version, encoding='utf-8')",
                ],
                wait_timeout_seconds=15,
            )

            deadline = time.time() + 15
            while time.time() < deadline and not restart_marker.is_file():
                time.sleep(0.2)

            # The marker can appear before the detached PowerShell worker
            # exits. Its CWD is the temporary root on Windows, so join the
            # exact test-owned child processes before directory cleanup.
            dummy.wait(timeout=5)
            self.assertEqual(worker.wait(timeout=20), 0,
                             msg=f"Updater failed. Log: {log_path.read_text(encoding='utf-8') if log_path.is_file() else 'missing'}")
            self.assertTrue(restart_marker.is_file(), msg=f"Updater did not restart process. Log: {log_path.read_text(encoding='utf-8') if log_path.is_file() else 'missing'}")
            self.assertIn('VERSION = "1.7.6"', restart_marker.read_text(encoding="utf-8"))
            self.assertTrue((install_dir / "NEW_FILE.txt").is_file())

            # Preserved user data must be completely untouched
            self.assertEqual((install_dir / ".state" / "config.toml").read_text(encoding="utf-8"), 'public_url = "https://mcp.example.com/p/mcp"\n')
            self.assertEqual((install_dir / ".state" / "token.dpapi").read_bytes(), b"dpapi-secret")
            self.assertEqual((install_dir / "policy.json").read_text(encoding="utf-8"), '{"mode":"safe"}\n')

            # OAuthServer still resolves the persisted client without re-authorization
            oauth = OAuthServer(
                OAuthEndpoints.from_public_url("https://mcp.example.com/p/mcp"),
                state=LocalState(install_dir / ".state"),
                persist_tokens=False,
                clients_path=clients_path,
            )
            client = oauth._resolve_client("gcu-client-MmA2lF6_lVA2idCretsPTg")
            self.assertIsNotNone(client)
            self.assertIn(
                "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-0c0a13baaefce5cf0470a592",
                client.redirect_uris,
            )

    def test_etag_304_caching_and_sha256sums_txt_selection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "GeminiComputerUseMCP" / "update-state.json"
            seen_if_none_match = []
            payload = {
                "tag_name": "v1.8.0",
                "html_url": "https://github.com/Sakura-0311/Gemini-computeruse/releases/tag/v1.8.0",
                "assets": [
                    {
                        "name": "Gemini-Computer-Use-MCP-v1.8.0-win64.zip",
                        "browser_download_url": "https://example.invalid/app.zip",
                    },
                    {
                        "name": "SHA256SUMS.txt",
                        "browser_download_url": "https://example.invalid/SHA256SUMS.txt",
                    },
                ],
            }

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    pass

                def do_GET(self):
                    inm = self.headers.get("If-None-Match")
                    seen_if_none_match.append(inm)
                    if inm == '"etag-v180"':
                        self.send_response(304)
                        self.send_header("ETag", '"etag-v180"')
                        self.end_headers()
                        return
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("ETag", '"etag-v180"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            server = HTTPServer(("127.0.0.1", 0), Handler)
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                api_url = f"http://127.0.0.1:{server.server_port}/releases/latest"
                for asset in payload["assets"]:
                    asset["browser_download_url"] = f"http://127.0.0.1:{server.server_port}/" + asset["name"]
                first = check_release_with_etag(release_api_url=api_url, state_path=state_path, local_version="1.7.5")
                self.assertFalse(first["not_modified"])
                self.assertEqual(first["etag"], '"etag-v180"')
                self.assertEqual(first["latest_version"], "1.8.0")
                self.assertTrue(first["update_available"])
                self.assertTrue(first["sha256_url"].endswith("SHA256SUMS.txt"))

                second = check_release_with_etag(release_api_url=api_url, state_path=state_path, local_version="1.7.5")
                self.assertTrue(second["not_modified"])
                self.assertEqual(second["latest_version"], "1.8.0")
                self.assertTrue(second["update_available"])
                self.assertEqual(seen_if_none_match, [None, '"etag-v180"'])
            finally:
                server.shutdown()
                server.server_close()

    def test_offline_timeout_silent_skip_disable_flag_and_non_idle_gate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path = root / "update-state.json"

            # Find an unbound port (connection refused -> immediate silent skip)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                dead_port = s.getsockname()[1]

            t0 = time.monotonic()
            monitor = UpdateMonitor(
                enabled=True,
                state_path=state_path,
                user_data_dir=root,
                release_api_url=f"http://127.0.0.1:{dead_port}/releases/latest",
                check_timeout=0.5,
            )
            monitor.start()
            self.assertLess(time.monotonic() - t0, 0.2)
            self.assertFalse(monitor.check_once_silent())
            self.assertEqual(
                monitor.status_snapshot(),
                {"latest_version": None, "update_available": False, "release_url": None},
            )
            monitor.stop()

            # disable_update_check config stops update monitor completely
            (root / "config.toml").write_text("disable_update_check = true\n", encoding="utf-8")
            self.assertTrue(is_update_check_disabled(None, user_data_dir=root))
            self.assertTrue(is_update_check_disabled({"disable_update_check": True}, user_data_dir=root / "other"))

            # Non-idle control_activity blocks update trigger
            self.assertEqual(can_trigger_update("idle"), (True, ""))
            for busy_state in ("active", "pausing", "paused", "emergency"):
                allowed, reason = can_trigger_update(busy_state)
                self.assertFalse(allowed)
                self.assertIn(busy_state, reason)

            # Unified user data dir path check (new name or fallback legacy name)
            self.assertIn(default_user_data_dir().name, {"OpenComputerUse", "GeminiComputerUseMCP"})
            self.assertEqual(default_oauth_clients_path().parent, default_user_data_dir())

    def test_get_status_exposes_non_breaking_update_fields(self):
        with TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "update-state.json"
            state_path.write_text(json.dumps({
                "latest_version": "1.9.0",
                "update_available": True,
                "release_url": "https://github.com/Sakura-0311/Gemini-computeruse/releases/tag/v1.9.0",
            }), encoding="utf-8")
            with instance(full=False) as runtime:
                runtime.controls.update_monitor = UpdateMonitor(
                    enabled=False,
                    state_path=state_path,
                    local_version="1.7.5",
                )
                client = Client(runtime.port, runtime.credential)
                try:
                    status = client.tool("get_status")
                    self.assertEqual(status["version"], VERSION)
                    self.assertEqual(status["latest_version"], "1.9.0")
                    self.assertTrue(status["update_available"])
                    self.assertEqual(
                        status["release_url"],
                        "https://github.com/Sakura-0311/Gemini-computeruse/releases/tag/v1.9.0",
                    )
                finally:
                    client.request("DELETE")

    def test_multi_locale_asset_selection_fallback_and_language_switch(self):
        locales = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            user_dir = root / "user_data"
            install_dir = root / "install"
            user_dir.mkdir()
            install_dir.mkdir()

            # Package marker selects fr-FR, then user preference overrides it with de-DE
            (install_dir / "package-locale.json").write_text(json.dumps({"locale": "fr-FR"}), encoding="utf-8")
            self.assertEqual(resolve_active_locale(user_data_dir=user_dir, install_dir=install_dir), "fr-FR")
            (user_dir / "ui-preferences.json").write_text(json.dumps({"locale": "de-DE"}), encoding="utf-8")
            self.assertEqual(resolve_active_locale(user_data_dir=user_dir, install_dir=install_dir), "de-DE")

            assets = [
                {
                    "name": f"Gemini-Computer-Use-MCP-v1.9.0-win64-{loc}.zip",
                    "browser_download_url": f"https://example.invalid/{loc}.zip",
                }
                for loc in locales
            ]
            assets.append({"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"})
            payload = {"tag_name": "v1.9.0", "assets": assets}

            # Exact locale match via user preference (de-DE)
            info = _parse_release_payload(payload, user_data_dir=user_dir, install_dir=install_dir)
            self.assertEqual(info.zip_name, "Gemini-Computer-Use-MCP-v1.9.0-win64-de-DE.zip")
            self.assertEqual(info.zip_url, "https://example.invalid/de-DE.zip")

            # Fallback to en-US when requested locale archive is absent
            partial_payload = {
                "tag_name": "v1.9.0",
                "assets": [
                    {
                        "name": "Gemini-Computer-Use-MCP-v1.9.0-win64-zh-CN.zip",
                        "browser_download_url": "https://example.invalid/zh-CN.zip",
                    },
                    {
                        "name": "Gemini-Computer-Use-MCP-v1.9.0-win64-en-US.zip",
                        "browser_download_url": "https://example.invalid/en-US.zip",
                    },
                    {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
                ],
            }
            fallback_info = _parse_release_payload(partial_payload, preferred_locale="ru-RU")
            self.assertEqual(fallback_info.zip_name, "Gemini-Computer-Use-MCP-v1.9.0-win64-en-US.zip")

            # SHA256SUMS.txt lookup picks the matching hash for the specific locale zip
            sums_text = "\n".join(
                f"{sha256(loc.encode()).hexdigest()}  Gemini-Computer-Use-MCP-v1.9.0-win64-{loc}.zip"
                for loc in locales
            )
            self.assertEqual(
                parse_sha256_text(sums_text, "Gemini-Computer-Use-MCP-v1.9.0-win64-ru-RU.zip"),
                sha256(b"ru-RU").hexdigest(),
            )

            # Switching language invalidates cached ETag so the new locale ZIP URL is retrieved
            state_path = user_dir / "update-state.json"

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    pass

                def do_GET(self):
                    if self.headers.get("If-None-Match") == '"etag-multi"':
                        self.send_response(304)
                        self.end_headers()
                        return
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("ETag", '"etag-multi"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            server = HTTPServer(("127.0.0.1", 0), Handler)
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                api_url = f"http://127.0.0.1:{server.server_port}/releases/latest"
                for asset in payload["assets"]:
                    asset["browser_download_url"] = f"http://127.0.0.1:{server.server_port}/" + asset["name"]
                first = check_release_with_etag(
                    release_api_url=api_url,
                    state_path=state_path,
                    local_version="1.7.5",
                    preferred_locale="zh-CN",
                    user_data_dir=user_dir,
                    install_dir=install_dir,
                )
                self.assertEqual(first["zip_name"], "Gemini-Computer-Use-MCP-v1.9.0-win64-zh-CN.zip")
                second = check_release_with_etag(
                    release_api_url=api_url,
                    state_path=state_path,
                    local_version="1.7.5",
                    preferred_locale="ru-RU",
                    user_data_dir=user_dir,
                    install_dir=install_dir,
                )
                self.assertFalse(second["not_modified"])
                self.assertEqual(second["zip_name"], "Gemini-Computer-Use-MCP-v1.9.0-win64-ru-RU.zip")
            finally:
                server.shutdown()
                server.server_close()

    def test_git_working_tree_protection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) Normal directory without .git is allowed
            normal_dir = root / "install-normal"
            normal_dir.mkdir()
            normal_endpoint = reserve_stopped_endpoint(normal_dir)
            self.addCleanup(normal_endpoint.close)
            self.assertFalse(is_git_working_tree(normal_dir))

            staging = root / "staging"
            payload = root / "payload"
            (payload / ".git").mkdir(parents=True)
            (payload / ".git" / "HEAD").write_text("bad", encoding="utf-8")
            (payload / "app.txt").write_text("v2", encoding="utf-8")
            staging.mkdir()
            log_path = root / "update.log"

            waiter = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
            proc = spawn_detached_updater(
                install_dir=normal_dir,
                staging_dir=staging,
                payload_dir=payload,
                target_pid=waiter.pid,
                log_path=log_path,
            )
            waiter.wait(timeout=5)
            self.assertEqual(proc.wait(timeout=15), 0,
                             msg=log_path.read_text(encoding="utf-8") if log_path.is_file() else "missing update log")
            self.assertEqual((normal_dir / "app.txt").read_text(encoding="utf-8"), "v2")

            # 2) Directory containing .git folder is blocked by default
            git_dir = root / "install-git"
            (git_dir / ".git").mkdir(parents=True)
            git_endpoint = reserve_stopped_endpoint(git_dir)
            self.addCleanup(git_endpoint.close)
            (git_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (git_dir / "README.md").write_text("original", encoding="utf-8")
            self.assertTrue(is_git_working_tree(git_dir))

            staging2 = root / "staging2"
            payload2 = root / "payload2"
            (payload2 / ".git").mkdir(parents=True)
            (payload2 / ".git" / "HEAD").write_text("overwritten", encoding="utf-8")
            (payload2 / "README.md").write_text("release-copy", encoding="utf-8")
            staging2.mkdir()
            with self.assertRaises(RuntimeError) as ctx:
                spawn_detached_updater(
                    install_dir=git_dir,
                    staging_dir=staging2,
                    payload_dir=payload2,
                    target_pid=999999,
                    log_path=log_path,
                )
            self.assertIn(".git", str(ctx.exception))
            self.assertEqual((git_dir / "README.md").read_text(encoding="utf-8"), "original")

            # 3) Worktree .git file marker is also detected and blocked
            wt_dir = root / "install-worktree"
            wt_dir.mkdir()
            (wt_dir / ".git").write_text("gitdir: ../.git/worktrees/wt\n", encoding="utf-8")
            self.assertTrue(is_git_working_tree(wt_dir))
            with self.assertRaises(RuntimeError):
                spawn_detached_updater(
                    install_dir=wt_dir,
                    staging_dir=staging2,
                    payload_dir=payload2,
                    target_pid=999999,
                    log_path=log_path,
                )

            # 4) Explicit override updates normal files while still preserving .git/
            waiter2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
            proc2 = spawn_detached_updater(
                install_dir=git_dir,
                staging_dir=staging2,
                payload_dir=payload2,
                target_pid=waiter2.pid,
                log_path=log_path,
                allow_git_overwrite=True,
            )
            waiter2.wait(timeout=5)
            self.assertEqual(proc2.wait(timeout=15), 0,
                             msg=log_path.read_text(encoding="utf-8") if log_path.is_file() else "missing update log")
            self.assertEqual((git_dir / "README.md").read_text(encoding="utf-8"), "release-copy")
            self.assertEqual((git_dir / ".git" / "HEAD").read_text(encoding="utf-8"), "ref: refs/heads/main\n")
            self.assertIn("contains .git", log_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
