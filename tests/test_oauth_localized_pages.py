
"""OAuth owner-language consent and failure pages; all clients and codes are synthetic."""
from __future__ import annotations

import json
import html
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from starlette.responses import Response
from starlette.testclient import TestClient

from open_computeruse.oauth import OAuthClient, OAuthEndpoints, OAuthServer, MCP_SCOPE
from open_computeruse.oauth_ui import ERROR_KEYS, TEXT, display_client_id, display_origin, select_locale


PUBLIC = "https://ocu-fixture.invalid/synthetic/mcp"
CALLBACK = "https://client-fixture.invalid/callback?fixture_q=never-echo"
LOCAL_STATE = "synthetic-state-do-not-echo"
CHALLENGE = "c" * 43
CLIENT_ID = "gcu-client-synthetic"


def server_for(folder: Path, mode="safe"):
    pending = []
    server = OAuthServer(OAuthEndpoints.from_public_url(PUBLIC), access_mode=mode,
                         persist_tokens=False, persist_access_tokens=False,
                         clients_path=folder / "oauth-clients.json",
                         on_pending_code=pending.append)
    server._clients[CLIENT_ID] = OAuthClient(
        client_id=CLIENT_ID, redirect_uris=(CALLBACK,),
        client_name="Demo <script>alert('fixture')</script>\u202e",
        issuer=server.endpoints.issuer)
    return server, pending


def webclient(server):
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type":"lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type":"lifespan.shutdown.complete"})
                    return
        if not await server.handle_http(scope, receive, send):
            await Response(status_code=404)(scope, receive, send)
    return TestClient(app, base_url="https://ocu-fixture.invalid")


def params(**updates):
    query = dict(client_id=CLIENT_ID, redirect_uri=CALLBACK, state=LOCAL_STATE,
                 response_type="code", code_challenge=CHALLENGE, code_challenge_method="S256",
                 resource=PUBLIC, scope=MCP_SCOPE)
    query.update(updates)
    return query


def assert_secure_page(response, locale):
    body = response.text
    assert f'<html lang="{locale}">' in body
    assert response.headers["content-language"] == locale
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    csp = response.headers["content-security-policy"]
    assert "form-action 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "form-action 'self' https:" not in csp
    assert "<script>" not in body and "\u202e" not in body
    assert LOCAL_STATE not in body and CHALLENGE not in body and "never-echo" not in body


def test_all_nine_locales_render_actual_asgi_consent_and_errors():
    for locale, words in TEXT.items():
        for mode in ("safe", "full"):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "ui-preferences.json").write_text(json.dumps({"locale": locale}), encoding="utf-8")
                server, pending = server_for(folder, mode)
                with webclient(server) as client:
                    # Header cannot override the installed owner's selection.
                    headers = {"accept-language": "ru-RU, <script>alert(1)</script>"}
                    invalid = client.get("/authorize", params=params(client_id="missing<svg>"), headers=headers)
                    assert invalid.status_code == 400
                    assert_secure_page(invalid, locale)
                    assert words["invalid_client"] in html.unescape(invalid.text) and "missing" not in invalid.text
                    wrong = client.get("/authorize", params=params(redirect_uri="https://bad.invalid/secret"), headers=headers)
                    assert wrong.status_code == 400
                    assert_secure_page(wrong, locale)
                    assert words["invalid_redirect_uri"] in html.unescape(wrong.text) and "bad.invalid" not in wrong.text
                    page = client.get("/authorize", params=params(), headers=headers)
                    assert page.status_code == 200
                    assert_secure_page(page, locale)
                    assert len(pending) == 1
                    body = page.text
                    assert f'<title>{words["title"]}</title>' in body
                    assert words[mode] in body
                    assert words["risk_common"] in html.unescape(body) and words["risk_" + mode] in html.unescape(body)
                    assert words["unverified"] in html.unescape(body) and words["code_help"] in html.unescape(body)
                    assert words["deny"] in body and words["approve"] in body
                    assert "https://ocu-fixture.invalid" in body
                    assert "https://client-fixture.invalid" in body
                    assert "&lt;script&gt;" in body
                    assert pending[0].local_code not in body
                    assert f'action="{urlsplit(server.endpoints.authorization_endpoint).path}"' in body
                    assert "autocomplete=\"off\"" in body and "autofocus" not in body
                    assert body.count('type="hidden"') == 1
                    busy = client.get("/authorize", params=params(), headers=headers)
                    assert busy.status_code == 429
                    assert_secure_page(busy, locale)
                    assert words["rate_limited"] in html.unescape(busy.text)
                    # Wrong pending ID never approves or writes credentials.
                    stale = client.post("/authorize", data={"req_id": "fixture-missing", "action": "approve", "local_code": "123456"},
                                        headers={**headers, "Origin": "https://ocu-fixture.invalid"})
                    assert stale.status_code == 400
                    assert_secure_page(stale, locale)
                    assert words["expired"] in html.unescape(stale.text) and "123456" not in stale.text
                for key in ERROR_KEYS - {"code_mismatch"}:
                    response = server._render_error_page(key, status_code=429 if key == "rate_limited" else 400)
                    content = response.body.decode("utf-8")
                    assert words[key] in html.unescape(content)
                    assert response.headers["content-language"] == locale


def test_unknown_error_is_not_reflected_and_retry_only_displays_count():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "ui-preferences.json").write_text('{"locale":"en-US"}', encoding="utf-8")
        server, pending = server_for(folder)
        with webclient(server) as client:
            resp = client.get("/authorize", params=params())
            assert resp.status_code == 200
        malicious = "secret-fixture <img src=x onerror=alert(1)>"
        page = server._render_error_page(malicious)
        assert malicious not in page.body.decode("utf-8")
        assert TEXT["en-US"]["error_generic"] in page.body.decode("utf-8")
        retry = server._render_consent_page(pending[0], error_message="code_mismatch", remaining_attempts=3,
                                            status_code=400)
        assert "Attempts remaining: 3" in retry.body.decode("utf-8")
        assert pending[0].local_code not in retry.body.decode("utf-8")
        assert display_origin("https://secret:pass@example.invalid/x?q=secret") == "—"
        assert display_origin("https://EXAMPLE.invalid:443/private?q=token") == "https://example.invalid:443"
        assert "token" not in display_client_id("https://example.invalid/private?token=secret")


def test_locale_precedence_and_bounded_header_fallback():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        state = folder / "state"; state.mkdir()
        package = folder / "pkg"; package.mkdir()
        with patch("open_computeruse.updater._detect_os_locale", return_value=None):
            assert select_locale(state, package, "fr-FR;q=0.4,de-DE;q=0.9") == "de-DE"
            assert select_locale(state, package, "de-DE;q=0, *;q=1") == "en-US"
            assert select_locale(state, package, "zh-Hant;q=1.0") == "zh-TW"
            assert select_locale(state, package, "ru-RU;q=99,<script>") == "en-US"
            assert select_locale(state, package, "ru-RU," * 100) == "en-US"
            (package / "package-locale.json").write_text('{"locale":"ko-KR"}', encoding="utf-8")
            assert select_locale(state, package, "en-US") == "ko-KR"
            (state / "ui-preferences.json").write_text('{"locale":"ja-JP"}', encoding="utf-8")
            assert select_locale(state, package, "de-DE") == "ja-JP"
        with patch("open_computeruse.updater._detect_os_locale", return_value="fr-FR"):
            (state / "ui-preferences.json").unlink()
            (package / "package-locale.json").unlink()
            assert select_locale(state, package, "en-US") == "fr-FR"
    expected = set(TEXT["en-US"])
    for loc, row in TEXT.items():
        assert set(row) == expected and all(isinstance(value, str) and value.strip() for value in row.values()), loc
        assert row["code_mismatch"].count("{remaining}") == 1
