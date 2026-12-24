"""原生自有域名模式后端单元测试：校验、迁移、5 类报错分类、探测与安全门禁隔离。"""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.custom_domain import (
    classify_custom_domain_error,
    diagnostic_message,
    load_custom_domain_config,
    migrate_legacy_public_url_env,
    probe_custom_domain,
    save_custom_domain_config,
    validate_custom_domain_url,
)
from open_computeruse.full_access import FullAccess
from open_computeruse.full_access_tokens import FullAccessTokenStore
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


class _FakeHeaders(dict):
    def get(self, key, default=None):
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class _FakeResponse:
    def __init__(self, status: int, headers: dict[str, str], body: bytes = b"") -> None:
        self.status = status
        self.headers = _FakeHeaders(headers)
        self._body = body

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class CustomDomainBackendTests(unittest.TestCase):
    def test_url_validation_and_normalization(self):
        self.assertEqual(
            validate_custom_domain_url("https://MCP.Example.COM"),
            ("https://mcp.example.com/mcp", "https://mcp.example.com", "mcp.example.com"),
        )
        self.assertEqual(
            validate_custom_domain_url("https://mcp.example.com/mcp"),
            ("https://mcp.example.com/mcp", "https://mcp.example.com", "mcp.example.com"),
        )
        self.assertEqual(
            validate_custom_domain_url("https://mcp.example.com:8443/ocu/mcp"),
            ("https://mcp.example.com:8443/ocu/mcp", "https://mcp.example.com:8443/ocu", "mcp.example.com:8443"),
        )
        self.assertIsNone(validate_custom_domain_url(""))
        for bad in (
            "http://mcp.example.com/mcp",
            "https://127.0.0.1/mcp",
            "https://localhost/mcp",
            "https://*.example.com/mcp",
            "https://user:pass@mcp.example.com/mcp",
            "https://mcp.example.com/mcp?token=123",
            "https://mcp.example.com/mcp#frag",
            "ftp://mcp.example.com/mcp",
            "not-a-url",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_custom_domain_url(bad)

    def test_five_error_categories_and_remote_disabled(self):
        self.assertEqual(classify_custom_domain_error(socket.gaierror(11001, "getaddrinfo failed")), "dns-failed")
        self.assertEqual(classify_custom_domain_error(URLError(socket.gaierror(11001, "getaddrinfo failed"))), "dns-failed")
        self.assertEqual(classify_custom_domain_error(TimeoutError("timed out")), "connect-timeout")
        self.assertEqual(classify_custom_domain_error(http_status=522), "connect-timeout")
        self.assertEqual(classify_custom_domain_error(http_status=504), "connect-timeout")
        self.assertEqual(classify_custom_domain_error(http_status=407), "proxy-blocked")
        self.assertEqual(classify_custom_domain_error(OSError("Tunnel connection failed: 407 Proxy Authentication Required")), "proxy-blocked")
        self.assertEqual(classify_custom_domain_error(ConnectionRefusedError("refused"), proxy_detected=True), "proxy-blocked")
        self.assertEqual(classify_custom_domain_error(ssl.SSLError("CERTIFICATE_VERIFY_FAILED")), "tls-failed")
        self.assertEqual(classify_custom_domain_error(http_status=526), "tls-failed")
        self.assertEqual(classify_custom_domain_error(ConnectionRefusedError("refused"), proxy_detected=False), "backend-unresponsive")
        self.assertEqual(classify_custom_domain_error(http_status=530), "backend-unresponsive")
        self.assertEqual(classify_custom_domain_error(http_status=502), "backend-unresponsive")
        self.assertEqual(
            classify_custom_domain_error(http_status=403, response_body='{"error":"remote_access_disabled"}'),
            "remote-disabled",
        )
        for cat in ("dns-failed", "connect-timeout", "proxy-blocked", "tls-failed", "backend-unresponsive", "remote-disabled"):
            self.assertTrue(len(diagnostic_message(cat)) >= 10)

    def test_probe_custom_domain_success_and_classified_failures_logged(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            class OkOpener:
                def open(self, req, timeout=4.0):
                    raise HTTPError(
                        req.full_url,
                        401,
                        "Unauthorized",
                        _FakeHeaders({"WWW-Authenticate": 'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource"'}),
                        BytesIO(b""),
                    )

            ok_res = probe_custom_domain("https://mcp.example.com", opener=OkOpener(), log_root=root, proxies={})
            self.assertTrue(ok_res["ok"])
            self.assertTrue(ok_res["tunnel_connected"])
            self.assertTrue(ok_res["entry_verified"])
            self.assertEqual(ok_res["category"], "ok")

            class Cf530Opener:
                def open(self, req, timeout=4.0):
                    raise HTTPError(req.full_url, 530, "Origin DNS Error", _FakeHeaders({}), BytesIO(b"error 1033"))

            err_res = probe_custom_domain("https://mcp.example.com", opener=Cf530Opener(), log_root=root, proxies={})
            self.assertFalse(err_res["ok"])
            self.assertFalse(err_res["tunnel_connected"])
            self.assertFalse(err_res["entry_verified"])
            self.assertEqual(err_res["category"], "backend-unresponsive")
            log_text = (root / ".state" / "ssh-v2" / "tunnel.log").read_text(encoding="utf-8")
            self.assertIn("backend-unresponsive", log_text)
            self.assertIn("后端未响应", log_text)

            class RemoteOffOpener:
                def open(self, req, timeout=4.0):
                    raise HTTPError(req.full_url, 403, "Forbidden", _FakeHeaders({}), BytesIO(b'{"error":"remote_access_disabled"}'))

            off_res = probe_custom_domain("https://mcp.example.com", opener=RemoteOffOpener(), log_root=root, proxies={})
            self.assertFalse(off_res["ok"])
            self.assertTrue(off_res["tunnel_connected"])
            self.assertFalse(off_res["entry_verified"])
            self.assertEqual(off_res["category"], "remote-disabled")

            class DnsOpener:
                def open(self, req, timeout=4.0):
                    raise URLError(socket.gaierror(11001, "getaddrinfo failed"))

            dns_res = probe_custom_domain("https://mcp.example.com", opener=DnsOpener(), log_root=root, proxies={})
            self.assertEqual(dns_res["category"], "dns-failed")
            self.assertIn("DNS 解析失败", dns_res["reason"])

    def test_legacy_env_migration_preserves_existing_config(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "custom-domain.json"
            ext_path = root / "tunnel-extension.json"

            # 1. Auto-migrate from GEMINI_MCP_PUBLIC_URL on first run
            migrated = migrate_legacy_public_url_env(
                cfg_path,
                environ={"GEMINI_MCP_PUBLIC_URL": "https://cf.example.com/mcp"},
                tunnel_ext_path=ext_path,
                log_root=root,
            )
            self.assertTrue(migrated["enabled"])
            self.assertEqual(migrated["url"], "https://cf.example.com/mcp")
            self.assertTrue(migrated["migrated_from_env"])
            self.assertEqual(migrated["migrated_source"], "GEMINI_MCP_PUBLIC_URL")
            self.assertTrue(cfg_path.is_file())
            self.assertIn("GEMINI_MCP_PUBLIC_URL", (root / ".state" / "ssh-v2" / "tunnel.log").read_text(encoding="utf-8"))

            # 2. Must NEVER overwrite user's saved config even if env var changes
            save_custom_domain_config({"enabled": True, "url": "https://user-chosen.example.com"}, cfg_path)
            again = migrate_legacy_public_url_env(
                cfg_path,
                environ={"GEMINI_MCP_PUBLIC_URL": "https://old-env.example.com/mcp"},
                tunnel_ext_path=ext_path,
                log_root=root,
            )
            self.assertEqual(again["url"], "https://user-chosen.example.com/mcp")
            self.assertEqual(load_custom_domain_config(cfg_path)["url"], "https://user-chosen.example.com/mcp")

            # 3. Does not migrate *.ts.net URLs into custom_domain
            ts_cfg_path = root / "ts-custom.json"
            no_ts = migrate_legacy_public_url_env(
                ts_cfg_path,
                environ={"GEMINI_MCP_PUBLIC_URL": "https://box.tail123.ts.net/mcp"},
                tunnel_ext_path=ext_path,
                log_root=root,
            )
            self.assertFalse(no_ts["enabled"])
            self.assertFalse(ts_cfg_path.is_file())

    def test_custom_domain_host_oauth_and_security_invariants(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = LocalState(root / "state")
            state.initialize()
            controls = Controls(state, coordination_db_path=root / "coord.db")
            try:
                hub_token = "hub-local-secret-token"
                with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localappdata")}):
                    app = create_app(
                        state,
                        controls,
                        port=8091,
                        oauth_clients_path=root / "oauth-clients.json",
                        hub_local_token=hub_token,
                    )
                    with TestClient(app, base_url="http://127.0.0.1:8091") as client:
                        # Configure custom domain via loopback admin endpoint
                        resp = client.post(
                            "/_hub/admin/custom-domain/configure",
                            headers={"Host": "127.0.0.1:8091", "Authorization": f"Bearer {hub_token}"},
                            json={"url": "https://cf-fan.example.com", "enabled": True},
                        )
                        self.assertEqual(resp.status_code, 200)
                        self.assertEqual(resp.json()["custom_domain"]["url"], "https://cf-fan.example.com/mcp")

                        # OAuth discovery serves exact custom domain; unrelated host gets 421
                        prm = client.get("/.well-known/oauth-protected-resource", headers={"Host": "cf-fan.example.com"})
                        self.assertEqual(prm.status_code, 200)
                        self.assertEqual(prm.json()["resource"], "https://cf-fan.example.com/mcp")

                        evil = client.get("/.well-known/oauth-protected-resource", headers={"Host": "evil.example.com"})
                        self.assertEqual(evil.status_code, 421)

                        # Unauthenticated /mcp through custom domain returns 401 + Bearer challenge (token gate intact)
                        unauth = client.get(
                            "/mcp",
                            headers={"Host": "cf-fan.example.com", "CF-Connecting-IP": "203.0.113.5"},
                        )
                        self.assertEqual(unauth.status_code, 401)
                        self.assertIn("Bearer", unauth.headers.get("www-authenticate", ""))

                        # Admin API MUST be blocked when arriving via Cloudflare header OR custom domain Host
                        admin_cf = client.get(
                            "/_hub/admin/status",
                            headers={
                                "Host": "127.0.0.1:8091",
                                "Authorization": f"Bearer {hub_token}",
                                "CF-Connecting-IP": "203.0.113.5",
                            },
                        )
                        self.assertEqual(admin_cf.status_code, 403)

                        admin_host = client.get(
                            "/_hub/admin/status",
                            headers={
                                "Host": "cf-fan.example.com",
                                "Authorization": f"Bearer {hub_token}",
                            },
                        )
                        self.assertEqual(admin_host.status_code, 421)
            finally:
                controls.shutdown()

    def test_custom_domain_respects_remote_access_master_switch_and_scoped_tokens(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = LocalState(root / "state")
            state.initialize()
            tokens = FullAccessTokenStore(root / "fa_tokens", use_os_keychain=False)
            tokens.ensure_tokens()
            pub_token = tokens.get_token("public_tunnel")
            local_token = tokens.get_token("local_http")
            controls = Controls(state, full_access=FullAccess.issue(), coordination_db_path=root / "coord.db")
            controls.hotkey_registered = True  # Synthetic gate fixture, no physical registration.
            try:
                with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "localappdata")}):
                    save_custom_domain_config({"enabled": True, "url": "https://cf-full.example.com"})
                    # Use a real Full Access activation with its instance-bound principal.
                    app = create_app(
                        state,
                        controls,
                        port=8092,
                        oauth_clients_path=root / "oauth-clients.json",
                        hub_local_token="hub-secret",
                        full_access_tokens=tokens,
                    )
                    with TestClient(app, base_url="http://127.0.0.1:8092") as client:
                        # Remote switch is OFF -> even with valid public_tunnel token, custom domain is rejected 403
                        r_off = client.get(
                            "/mcp",
                            headers={
                                "Host": "cf-full.example.com",
                                "Authorization": f"Bearer {pub_token}",
                                "CF-Connecting-IP": "198.51.100.7",
                            },
                        )
                        self.assertEqual(r_off.status_code, 403)
                        self.assertEqual(r_off.json()["error"], "remote_access_disabled")

                        # Local token CANNOT be used through custom domain even when remote switch is ON
                        tokens.set_remote_switch(True, auto_close_hours=1)
                        r_wrong_scope = client.get(
                            "/mcp",
                            headers={
                                "Host": "cf-full.example.com",
                                "Authorization": f"Bearer {local_token}",
                                "CF-Connecting-IP": "198.51.100.7",
                            },
                        )
                        self.assertEqual(r_wrong_scope.status_code, 401)
                        # Correct public credential gets through the access gate; this bare GET
                        # intentionally has no active MCP session yet.
                        r_right_scope = client.get(
                            "/mcp",
                            headers={
                                "Host": "cf-full.example.com",
                                "Authorization": f"Bearer {pub_token}",
                                "CF-Connecting-IP": "198.51.100.7",
                                "Accept": "text/event-stream",
                            },
                        )
                        self.assertNotIn(r_right_scope.status_code, (401, 403))
            finally:
                controls.shutdown()


if __name__ == "__main__":
    unittest.main()
