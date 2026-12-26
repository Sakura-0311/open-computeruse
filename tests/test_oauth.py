"""Comprehensive tests for MCP OAuth 2.1 (RFC 9728, 8414, 7591, CIMD, PKCE S256, RFC 8707/9207)."""

from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

from open_computeruse.core import Controls
from open_computeruse.full_access import FullAccess
from open_computeruse.oauth import (
    MCP_SCOPE,
    REFRESH_RETRY_GRACE_SECONDS,
    OAuthEndpoints,
    OAuthClient,
    OAuthServer,
    PendingAuthorization,
    UsedRefreshToken,
    default_oauth_access_tokens_path,
    default_oauth_clients_path,
)
from open_computeruse.server import create_app
from open_computeruse.state import LocalState


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def _fixture_token_pair(server, client_id, scope, audience, family_id):
    # Unit tests bypass the interactive consent page, not the client registry.
    with server._lock:
        server._clients[client_id] = OAuthClient(client_id, ("http://127.0.0.1:9999/cb",), "Fixture", issuer=server.endpoints.issuer)
        assert server._save_persisted_clients_locked()
    return server._issue_token_pair(client_id, scope, audience, family_id)


def _extract_req_id(html_text: str) -> str:
    match = re.search(r'name="req_id"\s+value="([^"]+)"', html_text)
    if not match:
        raise AssertionError("req_id hidden input not found in consent page")
    return match.group(1)


class OAuthFlowTests(unittest.TestCase):
    PUBLIC_URL = "https://mcp.example.com/secret_prefix/mcp"
    PORT = 49171

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = LocalState(Path(self.tmp.name))
        self.state.initialize()
        self.controls = Controls(self.state)
        self.addCleanup(self.controls.shutdown)
        self.pending_codes: list[PendingAuthorization] = []
        self.cimd_docs: dict[str, dict] = {}
        self.clients_path = Path(self.tmp.name) / "oauth-clients.json"
        self.app = create_app(
            self.state,
            self.controls,
            port=self.PORT,
            public_url=self.PUBLIC_URL,
            oauth_on_pending_code=self.pending_codes.append,
            hub_local_token="fixture-oauth-admin",
            oauth_cimd_fetcher=self._fetch_cimd,
            oauth_clients_path=self.clients_path,
        )
        self.client = TestClient(self.app, base_url=f"http://127.0.0.1:{self.PORT}", client=("127.0.0.1", 43210))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def _fetch_cimd(self, url: str) -> dict:
        if url not in self.cimd_docs:
            raise ValueError("unknown CIMD URL")
        return self.cimd_docs[url]

    def _register_client(self, redirect_uri: str = "https://gemini.google.com/oauth/callback") -> str:
        resp = self.client.post("/register", json={
            "client_name": "Gemini Test Client",
            "redirect_uris": [redirect_uri],
        })
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["client_id"].startswith("gcu-client-"))
        return data["client_id"]

    def _local_approve(self, pending, client=None, token="fixture-oauth-admin"):
        client = client or self.client
        response = client.post("/_hub/admin/oauth-consent", headers={"Authorization": "Bearer " + token},
                               json={"req_id": pending.req_id, "nonce": pending.local_nonce, "action": "approve"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["local_code"], pending.local_code)

    def _authorize_and_get_code(
        self,
        client_id: str,
        redirect_uri: str,
        challenge: str,
        *,
        state_val: str = "xyz123",
    ) -> str:
        get_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
            "scope": MCP_SCOPE,
            "state": state_val,
        })
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(len(self.pending_codes), 1)
        pending = self.pending_codes[-1]
        req_id = _extract_req_id(get_resp.text)
        self._local_approve(pending)

        post_resp = self.client.post(
            "/authorize",
            data={"req_id": req_id, "action": "approve", "local_code": pending.local_code},
            follow_redirects=False,
        )
        self.assertEqual(post_resp.status_code, 302)
        location = post_resp.headers["location"]
        parsed = urlsplit(location)
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["state"], [state_val])
        self.assertEqual(qs["iss"], ["https://mcp.example.com/secret_prefix"])
        return qs["code"][0]

    def test_401_challenge_and_metadata_discovery_with_prefix(self):
        # Unauthenticated MCP request (both stripped /mcp and unstripped /secret_prefix/mcp)
        for path in ("/mcp", "/secret_prefix/mcp"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 401)
            www_auth = resp.headers.get("WWW-Authenticate", "")
            self.assertIn(
                'resource_metadata="https://mcp.example.com/secret_prefix/.well-known/oauth-protected-resource"',
                www_auth,
            )
            self.assertIn(f'scope="{MCP_SCOPE}"', www_auth)

        # RFC 9728 Protected Resource Metadata on all supported paths
        for prm_path in (
            "/.well-known/oauth-protected-resource",
            "/secret_prefix/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/secret_prefix/mcp",
        ):
            prm = self.client.get(prm_path)
            self.assertEqual(prm.status_code, 200)
            body = prm.json()
            self.assertEqual(body["resource"], self.PUBLIC_URL)
            self.assertEqual(body["authorization_servers"], ["https://mcp.example.com/secret_prefix"])
            self.assertEqual(body["bearer_methods_supported"], ["header"])
            self.assertEqual(body["scopes_supported"], [MCP_SCOPE])
            self.assertNotIn("offline_access", body["scopes_supported"])

        # RFC 8414 Authorization Server Metadata on all supported paths
        for asm_path in (
            "/.well-known/oauth-authorization-server",
            "/secret_prefix/.well-known/oauth-authorization-server",
            "/.well-known/oauth-authorization-server/secret_prefix",
        ):
            asm = self.client.get(asm_path)
            self.assertEqual(asm.status_code, 200)
            body = asm.json()
            self.assertEqual(body["issuer"], "https://mcp.example.com/secret_prefix")
            self.assertEqual(body["authorization_endpoint"], "https://mcp.example.com/secret_prefix/authorize")
            self.assertEqual(body["token_endpoint"], "https://mcp.example.com/secret_prefix/token")
            self.assertEqual(body["registration_endpoint"], "https://mcp.example.com/secret_prefix/register")
            self.assertEqual(body["response_types_supported"], ["code"])
            self.assertEqual(body["grant_types_supported"], ["authorization_code", "refresh_token"])
            self.assertEqual(body["code_challenge_methods_supported"], ["S256"])
            self.assertTrue(body["authorization_response_iss_parameter_supported"])
            self.assertTrue(body["client_id_metadata_document_supported"])

    def test_dcr_redirect_uri_validation(self):
        # Valid loopback http
        ok = self.client.post("/register", json={"redirect_uris": ["http://127.0.0.1:51234/cb"]})
        self.assertEqual(ok.status_code, 201)

        # Reject non-loopback http, javascript:, and fragment
        for bad_uri in (
            "http://evil.example.com/cb",
            "javascript:alert(1)",
            "https://app.example.com/cb#frag",
            "file:///tmp/cb",
        ):
            bad = self.client.post("/register", json={"redirect_uris": [bad_uri]})
            self.assertEqual(bad.status_code, 400, msg=f"Expected 400 for {bad_uri}")
            self.assertEqual(bad.json()["error"], "invalid_redirect_uri")

    def _progress(self) -> dict:
        return json.loads((self.state.folder / "oauth-progress.json").read_text(encoding="utf-8"))

    def test_authorization_progress_tracks_each_stage(self):
        redirect_uri = "https://gemini.google.com/oauth/callback"
        client_id = self._register_client(redirect_uri)
        verifier, challenge = _pkce_pair()

        get_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
            "scope": MCP_SCOPE,
            "state": "xyz123",
        })
        self.assertEqual(get_resp.status_code, 200)
        progress = self._progress()
        self.assertEqual(progress["stage"], "consent_pending")
        self.assertEqual(progress["client_name"], "Gemini Test Client")
        self.assertGreater(progress["expires_at"], progress["updated_at"])

        pending = self.pending_codes[-1]
        self._local_approve(pending)
        post_resp = self.client.post(
            "/authorize",
            data={"req_id": _extract_req_id(get_resp.text), "action": "approve",
                  "local_code": pending.local_code},
            follow_redirects=False,
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(self._progress()["stage"], "code_accepted")

        code = parse_qs(urlsplit(post_resp.headers["location"]).query)["code"][0]
        tok = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": self.PUBLIC_URL,
        })
        self.assertEqual(tok.status_code, 200)
        self.assertEqual(self._progress()["stage"], "token_exchanged")

    def test_authorization_progress_records_rejection_and_wrong_code(self):
        redirect_uri = "https://gemini.google.com/oauth/callback"
        client_id = self._register_client(redirect_uri)
        _, challenge = _pkce_pair()

        bad = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": "https://gemini.google.com/other",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
            "scope": MCP_SCOPE,
        })
        self.assertEqual(bad.status_code, 400)
        progress = self._progress()
        self.assertEqual(progress["stage"], "authorize_rejected")
        self.assertEqual(progress["detail"], "invalid_redirect_uri")

        get_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
            "scope": MCP_SCOPE,
        })
        self.assertEqual(get_resp.status_code, 200)
        pending = self.pending_codes[-1]
        self._local_approve(pending)
        wrong_code = "000000" if pending.local_code != "000000" else "111111"
        wrong = self.client.post(
            "/authorize",
            data={"req_id": _extract_req_id(get_resp.text), "action": "approve",
                  "local_code": wrong_code},
            follow_redirects=False,
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(self._progress()["stage"], "code_rejected")

    def test_authorization_progress_expired_derivation(self):
        endpoints = OAuthEndpoints.from_public_url(self.PUBLIC_URL)
        server = OAuthServer(endpoints, state=self.state, access_mode="safe", persist_tokens=False,
                             clients_path=Path(self.tmp.name) / "unit-clients.json")
        self.assertIsNone(server.authorization_progress())
        server._record_auth_progress("consent_pending", client_name="Unit", expires_at=time.time() - 1)
        self.assertTrue(server.authorization_progress()["expired"])
        server._record_auth_progress("token_exchanged", client_name="Unit")
        self.assertFalse(server.authorization_progress()["expired"])

    def test_cimd_client_discovery_and_mismatch_rejection(self):
        cimd_url = "https://client.example.com/oauth/client-metadata.json"
        redirect_uri = "https://client.example.com/callback"
        self.cimd_docs[cimd_url] = {
            "client_id": cimd_url,
            "client_name": "CIMD Client",
            "redirect_uris": [redirect_uri],
        }
        verifier, challenge = _pkce_pair()
        code = self._authorize_and_get_code(cimd_url, redirect_uri, challenge)
        tok = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": cimd_url,
            "code_verifier": verifier,
            "resource": self.PUBLIC_URL,
        })
        self.assertEqual(tok.status_code, 200)
        self.assertIn("access_token", tok.json())

        # Mismatched client_id in CIMD doc must be rejected
        bad_cimd = "https://evil.example.com/meta.json"
        self.cimd_docs[bad_cimd] = {
            "client_id": "https://other.example.com/meta.json",
            "redirect_uris": ["https://evil.example.com/cb"],
        }
        resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": bad_cimd,
            "redirect_uri": "https://evil.example.com/cb",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
        })
        self.assertEqual(resp.status_code, 400)

    def test_authorize_security_checks_and_local_code_binding(self):
        redirect_uri = "https://gemini.google.com/oauth/callback"
        client_id = self._register_client(redirect_uri)
        _, challenge = _pkce_pair()

        # Wrong redirect_uri -> 400 direct error, no redirect
        bad_redir = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": "https://attacker.example.com/cb",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
        }, follow_redirects=False)
        self.assertEqual(bad_redir.status_code, 400)

        # Wrong PKCE method (plain) -> redirect with error
        plain_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "plain",
            "resource": self.PUBLIC_URL,
            "state": "s1",
        }, follow_redirects=False)
        self.assertEqual(plain_resp.status_code, 302)
        self.assertEqual(parse_qs(urlsplit(plain_resp.headers["location"]).query)["error"], ["invalid_request"])

        # Wrong resource (RFC 8707) -> redirect with invalid_target
        res_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.example.com/other/mcp",
            "state": "s2",
        }, follow_redirects=False)
        self.assertEqual(res_resp.status_code, 302)
        self.assertEqual(parse_qs(urlsplit(res_resp.headers["location"]).query)["error"], ["invalid_target"])

        # Wrong 6-digit local confirmation code must NOT approve
        get_resp = self.client.get("/authorize", params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.PUBLIC_URL,
            "state": "s3",
        })
        req_id = _extract_req_id(get_resp.text)
        self._local_approve(self.pending_codes[-1])
        wrong_code = "000000" if self.pending_codes[-1].local_code != "000000" else "999999"
        bad_approve = self.client.post(
            "/authorize",
            data={"req_id": req_id, "action": "approve", "local_code": wrong_code},
            follow_redirects=False,
        )
        self.assertEqual(bad_approve.status_code, 400)

        # User deny -> redirect with access_denied + iss
        deny_resp = self.client.post(
            "/authorize",
            data={"req_id": req_id, "action": "deny", "local_code": ""},
            follow_redirects=False,
        )
        self.assertEqual(deny_resp.status_code, 302)
        deny_qs = parse_qs(urlsplit(deny_resp.headers["location"]).query)
        self.assertEqual(deny_qs["error"], ["access_denied"])
        self.assertEqual(deny_qs["iss"], ["https://mcp.example.com/secret_prefix"])

    def test_pkce_verification_token_rotation_and_mcp_access(self):
        redirect_uri = "https://gemini.google.com/oauth/callback"
        client_id = self._register_client(redirect_uri)
        verifier, challenge = _pkce_pair()
        code = self._authorize_and_get_code(client_id, redirect_uri, challenge)

        # Wrong code_verifier fails and consumes code (single-use)
        wrong_verifier = secrets.token_urlsafe(48)
        bad_tok = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": wrong_verifier,
        })
        self.assertEqual(bad_tok.status_code, 400)
        self.assertEqual(bad_tok.json()["error"], "invalid_grant")

        # Replaying consumed code with right verifier also fails
        replay_tok = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        })
        self.assertEqual(replay_tok.status_code, 400)

        # Fresh code -> valid token exchange
        self.pending_codes.clear()
        verifier2, challenge2 = _pkce_pair()
        code2 = self._authorize_and_get_code(client_id, redirect_uri, challenge2)
        tok_resp = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code2,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier2,
            "resource": self.PUBLIC_URL,
        })
        self.assertEqual(tok_resp.status_code, 200)
        tokens = tok_resp.json()
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        # Access MCP endpoint with OAuth access token (should pass BearerGate, not 401!)
        mcp_resp = self.client.post(
            "/secret_prefix/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        self.assertNotEqual(mcp_resp.status_code, 401)

        # Refresh token rotation
        ref_resp = self.client.post("/token", data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        })
        self.assertEqual(ref_resp.status_code, 200)
        rotated = ref_resp.json()
        self.assertNotEqual(rotated["refresh_token"], refresh_token)
        self.assertNotEqual(rotated["access_token"], access_token)

        # Reusing the old refresh_token inside the retry grace window (the
        # rotation response was lost to a network drop) redeems again in the
        # same family instead of revoking it; revocation is covered by the
        # aged-reuse case in the persistence test below.
        reuse_resp = self.client.post("/token", data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        })
        self.assertEqual(reuse_resp.status_code, 200)
        alive_mcp = self.client.get(
            "/mcp",
            headers={"Authorization": f"Bearer {rotated['access_token']}"},
        )
        self.assertNotEqual(alive_mcp.status_code, 401)

        # Static Bearer token backward compatibility
        static_mcp = self.client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {self.state.token()}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        self.assertNotEqual(static_mcp.status_code, 401)

    def test_confidential_registration_capacity_code_and_refresh_binding(self):
        endpoint = "http://127.0.0.1:12345/cb"
        reg = self.client.post("/register",json={"redirect_uris":[endpoint],"token_endpoint_auth_method":"client_secret_post"})
        self.assertEqual(reg.status_code,201)
        client_id, secret = reg.json()["client_id"],reg.json()["client_secret"]
        verifier, challenge = _pkce_pair()
        code = self._authorize_and_get_code(client_id,endpoint,challenge)
        server = self.app.oauth
        self.assertEqual(server._codes[code].token_endpoint_auth_method,"client_secret_post")
        self.assertEqual(server._codes[code].client_secret_hash,sha256(secret.encode()).hexdigest())
        with patch("open_computeruse.oauth.MAX_REGISTERED_CLIENTS",2):
            self.assertEqual(self.client.post("/register",json={"redirect_uris":[endpoint]}).status_code,201)
            for _ in range(3):
                self.assertEqual(self.client.post("/register",json={"redirect_uris":[endpoint]}).status_code,429)
        self.assertIn(client_id,server._clients)
        form={"grant_type":"authorization_code","code":code,"redirect_uri":endpoint,"client_id":client_id,"code_verifier":verifier}
        for bad in (None,"wrong-secret","非ASCII"):
            payload=dict(form)
            if bad is not None: payload["client_secret"]=bad
            self.assertEqual(self.client.post("/token",data=payload).status_code,401)
        # Even possessing valid code+PKCE+secret is insufficient after DCR registration disappears.
        known=server._clients.pop(client_id)
        self.assertEqual(self.client.post("/token",data={**form,"client_secret":secret}).status_code,401)
        server._clients[client_id]=OAuthClient(client_id,(endpoint,),"downgraded",issuer=server.endpoints.issuer)
        self.assertEqual(self.client.post("/token",data=form).status_code,401)
        server._clients[client_id]=known
        valid=self.client.post("/token",data={**form,"client_secret":secret})
        self.assertEqual(valid.status_code,200)
        pair=valid.json()
        form={"grant_type":"refresh_token","refresh_token":pair["refresh_token"],"client_id":client_id}
        for bad in (None,"wrong-secret","非ASCII"):
            payload=dict(form)
            if bad is not None: payload["client_secret"]=bad
            self.assertEqual(self.client.post("/token",data=payload).status_code,401)
        server._clients.pop(client_id)
        self.assertEqual(self.client.post("/token",data={**form,"client_secret":secret}).status_code,401)
        self.assertIsNone(server.authenticate_bearer(f"Bearer {pair['access_token']}".encode()))
        server._clients[client_id]=known
        rotated=self.client.post("/token",data={**form,"client_secret":secret})
        self.assertEqual(rotated.status_code,200)
        self.assertEqual(self.client.post("/token",data=form).status_code,401)
        self.assertIn(rotated.json()["refresh_token"],server._refresh_tokens)
        self.assertEqual(self.client.post("/token",data={**form,"client_secret":secret}).status_code,200)
        disk=json.loads(server._access_tokens_path.read_text(encoding="utf-8"))["tokens"]
        self.assertTrue(any(item["client_id"]==client_id and item["token_endpoint_auth_method"]=="client_secret_post" and item["client_secret_hash"]==sha256(secret.encode()).hexdigest() for item in disk))

    def test_shared_registry_capacity_does_not_overwrite_other_instance(self):
        import asyncio
        from starlette.testclient import TestClient
        path=Path(self.tmp.name)/"shared-clients.json"
        endpoint=OAuthEndpoints.from_public_url(self.PUBLIC_URL)
        first=OAuthServer(endpoint,state=self.state,clients_path=path,persist_tokens=False,persist_access_tokens=False)
        second=OAuthServer(endpoint,state=self.state,clients_path=path,persist_tokens=False,persist_access_tokens=False)
        async def register(server):
            body=json.dumps({"redirect_uris":["http://127.0.0.1:12345/cb"]}).encode()
            async def receive(): return {"type":"http.request","body":body}
            return await server._handle_register({},receive)
        with patch("open_computeruse.oauth.MAX_REGISTERED_CLIENTS",2):
            a=asyncio.run(register(first)); b=asyncio.run(register(second)); blocked=asyncio.run(register(first))
        self.assertEqual((a.status_code,b.status_code,blocked.status_code),(201,201,429))
        ids={json.loads(a.body)["client_id"],json.loads(b.body)["client_id"]}
        final=OAuthServer(endpoint,state=self.state,clients_path=path,persist_tokens=False,persist_access_tokens=False)
        self.assertEqual(set(final._clients),ids)

    def test_confidential_auth_binding_persisted_and_legacy_fail_closed(self):
        from dataclasses import replace
        for mode in ("safe","full"):
            root=Path(self.tmp.name)/mode
            root.mkdir()
            clients=root/"clients.json"; access=root/"access.json"; refresh=root/"refresh.dpapi"
            def make(): return OAuthServer(OAuthEndpoints.from_public_url(self.PUBLIC_URL),state=self.state,access_mode=mode,persist_tokens=True,clients_path=clients,access_tokens_path=access,refresh_tokens_path=refresh)
            server=make()
            client_id=f"synthetic-{mode}"; secret="fixture-confidential-secret"; hashed=sha256(secret.encode()).hexdigest()
            server._clients[client_id]=OAuthClient(client_id,("http://127.0.0.1:12345/cb",),"Fixture",token_endpoint_auth_method="client_secret_post",client_secret_hash=hashed,issuer=server.endpoints.issuer)
            self.assertTrue(server._save_persisted_clients_locked())
            pair=json.loads(server._issue_token_pair(client_id,MCP_SCOPE,self.PUBLIC_URL,"family").body)
            restarted=make()
            form={"refresh_token":pair["refresh_token"],"client_id":client_id}
            self.assertEqual(restarted._exchange_refresh_token(form).status_code,401)
            self.assertEqual(restarted._exchange_refresh_token({**form,"client_secret":"wrong"}).status_code,401)
            self.assertIsNotNone(restarted.authenticate_bearer(f"Bearer {pair['access_token']}".encode()))
            # Simulate a pre-upgrade token whose binding fields are absent.
            legacy=restarted._refresh_tokens[pair["refresh_token"]]
            restarted._refresh_tokens[pair["refresh_token"]]=replace(legacy,token_endpoint_auth_method=None,client_secret_hash=None,is_cimd=None)
            known=restarted._clients.pop(client_id)
            self.assertEqual(restarted._exchange_refresh_token({**form,"client_secret":secret}).status_code,401)
            restarted._clients[client_id]=known
            self.assertEqual(restarted._exchange_refresh_token(form).status_code,401)
            rotated=restarted._exchange_refresh_token({**form,"client_secret":secret})
            self.assertEqual(rotated.status_code,200)
            new=json.loads(rotated.body)["refresh_token"]
            self.assertEqual(restarted._refresh_tokens[new].client_secret_hash,hashed)
            self.assertEqual(make()._exchange_refresh_token({"refresh_token":new,"client_secret":secret}).status_code,200)
            self.assertEqual(server._issue_token_pair("missing",MCP_SCOPE,self.PUBLIC_URL,"missing").status_code,401)

    def test_refresh_reuse_within_grace_keeps_family_alive(self):
        endpoints = OAuthEndpoints.from_public_url(self.PUBLIC_URL)
        server = OAuthServer(endpoints, state=self.state, access_mode="safe", persist_tokens=False)
        pair = json.loads(_fixture_token_pair(server, "c1", MCP_SCOPE, self.PUBLIC_URL, "fam-grace").body)
        rotated = server._exchange_refresh_token({"refresh_token": pair["refresh_token"], "client_id": "c1"})
        self.assertEqual(rotated.status_code, 200)
        # Retry with the just-consumed token (rotation response lost): redeemed, not revoked.
        retry = server._exchange_refresh_token({"refresh_token": pair["refresh_token"], "client_id": "c1"})
        self.assertEqual(retry.status_code, 200)
        # The newest refresh token still exchanges: the family survived.
        newest = json.loads(rotated.body)["refresh_token"]
        followup = server._exchange_refresh_token({"refresh_token": newest, "client_id": "c1"})
        self.assertEqual(followup.status_code, 200)

    def test_safe_mode_persists_refresh_tokens_and_full_mode_flow_works(self):
        # Safe mode persistence across OAuthServer restart
        endpoints = OAuthEndpoints.from_public_url(self.PUBLIC_URL)
        safe_server_1 = OAuthServer(
            endpoints, state=self.state, access_mode="safe", persist_tokens=True, clients_path=self.clients_path
        )
        resp = _fixture_token_pair(safe_server_1, "c1", MCP_SCOPE, self.PUBLIC_URL, "fam1")
        refresh_tok = resp.body
        import json
        rt_val = json.loads(refresh_tok)["refresh_token"]

        safe_server_2 = OAuthServer(
            endpoints, state=self.state, access_mode="safe", persist_tokens=True, clients_path=self.clients_path
        )
        refreshed = safe_server_2._exchange_refresh_token({"refresh_token": rt_val, "client_id": "c1"})
        self.assertEqual(refreshed.status_code, 200)

        # Full access mode: ephemeral in-memory only, plus full_access principal compatibility
        full_access = FullAccess.issue()
        full_controls = Controls(self.state, full_access=full_access)
        full_controls.hotkey_registered = True
        self.addCleanup(full_controls.shutdown)
        full_pending: list[PendingAuthorization] = []
        full_app = create_app(
            self.state,
            full_controls,
            port=self.PORT + 1,
            public_url=self.PUBLIC_URL,
            oauth_on_pending_code=full_pending.append,
            hub_local_token="fixture-full-admin",
            oauth_clients_path=self.clients_path,
        )
        with TestClient(full_app, base_url=f"http://127.0.0.1:{self.PORT + 1}", client=("127.0.0.1", 43210)) as full_client:
            reg = full_client.post("/register", json={"redirect_uris": ["http://127.0.0.1:9999/cb"]}).json()
            verifier, challenge = _pkce_pair()
            get_auth = full_client.get("/authorize", params={
                "response_type": "code",
                "client_id": reg["client_id"],
                "redirect_uri": "http://127.0.0.1:9999/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": self.PUBLIC_URL,
            })
            req_id = _extract_req_id(get_auth.text)
            self._local_approve(full_pending[-1], full_client, "fixture-full-admin")
            post_auth = full_client.post("/authorize", data={
                "req_id": req_id,
                "action": "approve",
                "local_code": full_pending[-1].local_code,
            }, follow_redirects=False)
            code = parse_qs(urlsplit(post_auth.headers["location"]).query)["code"][0]
            tok = full_client.post("/token", data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://127.0.0.1:9999/cb",
                "client_id": reg["client_id"],
                "code_verifier": verifier,
            }).json()
            # OAuth token works on full_access MCP endpoint
            mcp_resp = full_client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {tok['access_token']}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            self.assertNotEqual(mcp_resp.status_code, 401)
            # Ephemeral FullAccess credential still works too
            ephemeral_resp = full_client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {full_access.local_credential()}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            )
            self.assertNotEqual(ephemeral_resp.status_code, 401)

    def test_full_mode_refresh_persists_isolated_from_safe_and_revokes(self):
        from open_computeruse.oauth import FULL_REFRESH_TOKEN_TTL_SECONDS, REFRESH_TOKEN_TTL_SECONDS
        from open_computeruse.state import dpapi

        endpoints = OAuthEndpoints.from_public_url(self.PUBLIC_URL)

        # Full Access restarts get a fresh per-instance state folder; only
        # the stable parent directory survives, so refresh tokens live there.
        full_root = Path(self.tmp.name) / "full-access"
        stable_refresh_path = full_root / "oauth-refresh-full.dpapi"
        full_states = []
        for instance in ("instance-1", "instance-2", "instance-3", "instance-4"):
            instance_state = LocalState(full_root / instance)
            instance_state.initialize()
            full_states.append(instance_state)

        def make(mode, state=None):
            return OAuthServer(
                endpoints, state=state or self.state, access_mode=mode,
                persist_tokens=True, clients_path=self.clients_path,
                refresh_tokens_path=stable_refresh_path if mode == "full" else None,
            )

        # Full-mode refresh token survives a restart (new instance folder)
        # and lives 7 days.
        full_1 = make("full", full_states[0])
        pair = json.loads(_fixture_token_pair(full_1, "c-full", MCP_SCOPE, self.PUBLIC_URL, "fam-full").body)
        full_rec = full_1._refresh_tokens[pair["refresh_token"]]
        self.assertEqual(full_rec.access_mode, "full")
        self.assertAlmostEqual(full_rec.expires_at - time.time(), FULL_REFRESH_TOKEN_TTL_SECONDS, delta=60)
        self.assertTrue(stable_refresh_path.is_file())
        self.assertFalse((full_states[0].folder / "oauth-refresh-full.dpapi").exists())

        full_2 = make("full", full_states[1])
        refreshed = full_2._exchange_refresh_token({"refresh_token": pair["refresh_token"], "client_id": "c-full"})
        self.assertEqual(refreshed.status_code, 200)
        pair2 = json.loads(refreshed.body)

        # A safe-mode server sharing the state folder must not redeem it,
        # and a safe-mode token must not redeem in full mode (escalation).
        safe_1 = make("safe")
        cross = safe_1._exchange_refresh_token({"refresh_token": pair2["refresh_token"], "client_id": "c-full"})
        self.assertEqual(cross.status_code, 400)
        safe_pair = json.loads(_fixture_token_pair(safe_1, "c-safe", MCP_SCOPE, self.PUBLIC_URL, "fam-safe").body)
        safe_rec = safe_1._refresh_tokens[safe_pair["refresh_token"]]
        self.assertAlmostEqual(safe_rec.expires_at - time.time(), REFRESH_TOKEN_TTL_SECONDS, delta=60)
        cross2 = make("full")._exchange_refresh_token(
            {"refresh_token": safe_pair["refresh_token"], "client_id": "c-safe"})
        self.assertEqual(cross2.status_code, 400)

        # Legacy persisted items (no access_mode field) load only in safe mode.
        legacy = [{
            "token": "legacy-refresh-token", "client_id": "c-legacy", "scope": MCP_SCOPE,
            "issuer": endpoints.issuer, "audience": self.PUBLIC_URL,
            "family_id": "fam-legacy", "expires_at": time.time() + 3600,
        }]
        (self.state.folder / "oauth-refresh.dpapi").write_bytes(
            dpapi(json.dumps(legacy).encode("utf-8"), protect=True))
        self.assertIn("legacy-refresh-token", make("safe")._refresh_tokens)
        self.assertNotIn("legacy-refresh-token", make("full")._refresh_tokens)

        # Emergency-stop revocation clears persisted full credentials.
        full_3 = make("full", full_states[2])
        pair3 = json.loads(_fixture_token_pair(full_3, "c-full", MCP_SCOPE, self.PUBLIC_URL, "fam-full-3").body)
        full_3.revoke_all_sessions()
        full_4 = make("full", full_states[3])
        gone = full_4._exchange_refresh_token({"refresh_token": pair3["refresh_token"], "client_id": "c-full"})
        self.assertEqual(gone.status_code, 400)
        self.assertIsNone(full_4.authenticate_bearer(f"Bearer {pair3['access_token']}".encode("ascii")))

    def test_dcr_clients_persist_across_restart_and_split_authorize_logs(self):
        self.assertTrue(default_oauth_clients_path().is_absolute())

        redirect_uri = "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-0c0a13baaefce5cf0470a592"
        client_id = self._register_client(redirect_uri)
        self.assertTrue(self.clients_path.is_file())

        # Restart OAuthServer with a brand-new LocalState folder (simulating full-access ephemeral state dir)
        new_state = LocalState(Path(self.tmp.name) / "restarted-state")
        new_state.initialize()
        new_controls = Controls(new_state)
        self.addCleanup(new_controls.shutdown)
        restarted_pending: list[PendingAuthorization] = []
        restarted_app = create_app(
            new_state,
            new_controls,
            port=self.PORT + 2,
            public_url=self.PUBLIC_URL,
            oauth_on_pending_code=restarted_pending.append,
            oauth_clients_path=self.clients_path,
        )
        _, challenge = _pkce_pair()
        with TestClient(restarted_app, base_url=f"http://127.0.0.1:{self.PORT + 2}") as restarted_client:
            # Previously registered client_id works immediately without re-registering
            ok_resp = restarted_client.get("/authorize", params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": self.PUBLIC_URL,
                "scope": MCP_SCOPE,
            })
            self.assertEqual(ok_resp.status_code, 200)
            # One pending request cannot be overwritten by a second authorization.
            denied = restarted_client.post("/authorize", data={"req_id": _extract_req_id(ok_resp.text), "action": "deny"}, follow_redirects=False)
            self.assertEqual(denied.status_code, 302)

            # Unknown client_id -> invalid_client log & page
            with self.assertLogs("open_computeruse.oauth", level="WARNING") as cm_client:
                missing_resp = restarted_client.get("/authorize", params={
                    "response_type": "code",
                    "client_id": "gcu-client-missing",
                    "redirect_uri": redirect_uri,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": self.PUBLIC_URL,
                })
            self.assertEqual(missing_resp.status_code, 400)
            self.assertIn("invalid_client", missing_resp.text)
            self.assertTrue(any("invalid_client" in line for line in cm_client.output))

            # Mismatched redirect_uri -> fixed reason log & page, no attacker URI contents.
            with self.assertLogs("open_computeruse.oauth", level="WARNING") as cm_redir:
                bad_redir = restarted_client.get("/authorize", params={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri + "/",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": self.PUBLIC_URL,
                })
            self.assertEqual(bad_redir.status_code, 400)
            self.assertIn("invalid_redirect_uri", bad_redir.text)
            self.assertTrue(any("invalid_redirect_uri" in line for line in cm_redir.output))
            self.assertTrue(all(redirect_uri not in line and client_id not in line for line in cm_redir.output))

    def test_access_token_hashed_persistence_across_restarts_and_revocation(self):
        with TemporaryDirectory() as tmp:
            local_appdata = Path(tmp) / "localappdata"
            # GEMINI_MCP_STATE_DIR redirects the store on every OS; without
            # it, non-Windows runs merge into the real per-user store and
            # tokens[0] goes stale across runs within the token TTL.
            with patch.dict(os.environ, {
                "LOCALAPPDATA": str(local_appdata),
                "GEMINI_MCP_STATE_DIR": str(local_appdata / "GeminiComputerUseMCP"),
            }):
                expected_store = default_oauth_access_tokens_path()
                self.assertEqual(expected_store.parent.name, "GeminiComputerUseMCP")

                # 1. Safe mode issues access_token and persists only SHA-256 hash
                std_ep = OAuthEndpoints.from_public_url(self.PUBLIC_URL)
                safe_1 = OAuthServer(std_ep, state=self.state, access_mode="safe", persist_tokens=True)
                pair_1 = json.loads(_fixture_token_pair(safe_1, "c-safe", MCP_SCOPE, std_ep.resource, "fam-safe").body)
                tok_safe = pair_1["access_token"]
                rt_safe = pair_1["refresh_token"]

                self.assertTrue(expected_store.is_file())
                raw_disk = expected_store.read_text(encoding="utf-8")
                self.assertNotIn(tok_safe, raw_disk)
                stored = json.loads(raw_disk)
                expected_hash = sha256(tok_safe.encode("ascii")).hexdigest()
                self.assertEqual(stored["tokens"][0]["token_hash"], expected_hash)
                self.assertEqual(stored["tokens"][0]["issuer"], std_ep.issuer)
                self.assertEqual(stored["tokens"][0]["client_id"], "c-safe")
                self.assertEqual(stored["tokens"][0]["scope"], MCP_SCOPE)

                # Simulate expired token record on disk alongside live record
                expired_hash = sha256(b"gcu-oa.expired-token").hexdigest()
                stored["tokens"].append({
                    "token_hash": expired_hash,
                    "client_id": "c-expired",
                    "scope": MCP_SCOPE,
                    "issuer": std_ep.issuer,
                    "audience": std_ep.resource,
                    "family_id": "fam-expired",
                    "access_mode": "safe",
                    "expires_at": time.time() - 60,
                })
                expected_store.write_text(json.dumps(stored), encoding="utf-8")

                # 2. Restart OAuthServer in safe mode -> old unexpired token works, expired token pruned
                safe_2 = OAuthServer(std_ep, state=self.state, access_mode="safe", persist_tokens=True)
                self.assertIsNotNone(safe_2.authenticate_bearer(f"Bearer {tok_safe}".encode("ascii")))
                self.assertIsNone(safe_2.authenticate_bearer(b"Bearer gcu-oa.expired-token"))
                pruned_hashes = {item["token_hash"] for item in json.loads(expected_store.read_text(encoding="utf-8"))["tokens"]}
                self.assertEqual(pruned_hashes, {expected_hash})

                # 3. Cross-issuer isolation (Standard vs Tailscale Funnel) + preserves existing records
                ts_ep = OAuthEndpoints.from_public_url("https://demo-pc.tail1234.ts.net/mcp")
                ts_server = OAuthServer(ts_ep, state=self.state, access_mode="safe", persist_tokens=True)
                self.assertIsNone(ts_server.authenticate_bearer(f"Bearer {tok_safe}".encode("ascii")))
                pair_ts = json.loads(_fixture_token_pair(ts_server, "c-ts", MCP_SCOPE, ts_ep.resource, "fam-ts").body)
                tok_ts = pair_ts["access_token"]
                ts_restarted = OAuthServer(ts_ep, state=self.state, access_mode="safe", persist_tokens=True)
                self.assertIsNotNone(ts_restarted.authenticate_bearer(f"Bearer {tok_ts}".encode("ascii")))
                safe_after_ts = OAuthServer(std_ep, state=self.state, access_mode="safe", persist_tokens=True)
                self.assertIsNotNone(safe_after_ts.authenticate_bearer(f"Bearer {tok_safe}".encode("ascii")))

                # 4. Full access mode (persist_tokens=False) also persists hashed access_token across restart,
                #    and remains isolated from safe mode tokens
                full_1 = OAuthServer(std_ep, state=self.state, access_mode="full", persist_tokens=False)
                self.assertIsNone(full_1.authenticate_bearer(f"Bearer {tok_safe}".encode("ascii")))
                tok_full = json.loads(_fixture_token_pair(full_1, "c-full", MCP_SCOPE, std_ep.resource, "fam-full").body)["access_token"]
                full_2 = OAuthServer(std_ep, state=self.state, access_mode="full", persist_tokens=False)
                self.assertIsNotNone(full_2.authenticate_bearer(f"Bearer {tok_full}".encode("ascii")))
                self.assertNotIn(tok_full, expected_store.read_text(encoding="utf-8"))

                # 5. Revocation (refresh token reuse after the retry grace window)
                #    deletes access_token both in memory and on disk
                res_rotate = safe_after_ts._exchange_refresh_token({"refresh_token": rt_safe, "client_id": "c-safe"})
                self.assertEqual(res_rotate.status_code, 200)
                tok_rotated = json.loads(res_rotate.body)["access_token"]
                used_entry = safe_after_ts._used_refresh_tokens[rt_safe]
                safe_after_ts._used_refresh_tokens[rt_safe] = UsedRefreshToken(
                    record=used_entry.record,
                    used_at=time.time() - REFRESH_RETRY_GRACE_SECONDS - 1,
                )
                res_reuse = safe_after_ts._exchange_refresh_token({"refresh_token": rt_safe, "client_id": "c-safe"})
                self.assertEqual(res_reuse.status_code, 400)
                safe_after_revoke = OAuthServer(std_ep, state=self.state, access_mode="safe", persist_tokens=True)
                self.assertIsNone(safe_after_revoke.authenticate_bearer(f"Bearer {tok_safe}".encode("ascii")))
                self.assertIsNone(safe_after_revoke.authenticate_bearer(f"Bearer {tok_rotated}".encode("ascii")))
                remaining_hashes = {item["token_hash"] for item in json.loads(expected_store.read_text(encoding="utf-8"))["tokens"]}
                self.assertNotIn(expected_hash, remaining_hashes)
                self.assertNotIn(sha256(tok_rotated.encode("ascii")).hexdigest(), remaining_hashes)

    def test_v430_refresh_grace_idempotent_dcr_eviction_and_admin_client_revoke(self):
        from open_computeruse.oauth import (
            UNAUTHORIZED_DCR_CLIENT_TTL_SECONDS,
            UNAUTHORIZED_DCR_EVICT_AFTER_SECONDS,
        )
        # 1. Refresh grace returns EXACT same replacement pair idempotently;
        #    replaying old token after replacement was rotated revokes the family.
        reg = self.client.post("/register", json={"redirect_uris": ["http://127.0.0.1:12345/cb"], "client_name": "GraceClient"})
        self.assertEqual(reg.status_code, 201)
        cid = reg.json()["client_id"]
        verifier, challenge = _pkce_pair()
        code = self._authorize_and_get_code(cid, "http://127.0.0.1:12345/cb", challenge)
        tok_resp = self.client.post("/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://127.0.0.1:12345/cb",
            "client_id": cid,
            "code_verifier": verifier,
        })
        self.assertEqual(tok_resp.status_code, 200)
        pair0 = tok_resp.json()
        r1 = self.client.post("/token", data={"grant_type": "refresh_token", "refresh_token": pair0["refresh_token"], "client_id": cid})
        self.assertEqual(r1.status_code, 200)
        pair1 = r1.json()
        r_retry = self.client.post("/token", data={"grant_type": "refresh_token", "refresh_token": pair0["refresh_token"], "client_id": cid})
        self.assertEqual(r_retry.status_code, 200)
        pair_retry = r_retry.json()
        self.assertEqual(pair_retry["access_token"], pair1["access_token"])
        self.assertEqual(pair_retry["refresh_token"], pair1["refresh_token"])
        self.assertEqual(len(self.app.oauth._refresh_tokens), 1)
        # Rotate pair1 -> pair2; now pair0 replay MUST revoke the entire family.
        r2 = self.client.post("/token", data={"grant_type": "refresh_token", "refresh_token": pair1["refresh_token"], "client_id": cid})
        self.assertEqual(r2.status_code, 200)
        pair2 = r2.json()
        r_replay = self.client.post("/token", data={"grant_type": "refresh_token", "refresh_token": pair0["refresh_token"], "client_id": cid})
        self.assertEqual(r_replay.status_code, 400)
        self.assertIsNone(self.app.oauth.authenticate_bearer(f"Bearer {pair2['access_token']}".encode("ascii")))

        # 2. Unauthorized DCR clients prune after TTL and LRU-evict oldest when full (never evicting authorized clients).
        server = self.app.oauth
        now = int(time.time())
        auth_cid = "gcu-client-auth-keep"
        stale_cid = "gcu-client-stale-unauth"
        evict_cid = "gcu-client-evict-oldest"
        server._clients[auth_cid] = OAuthClient(
            auth_cid, ("http://127.0.0.1:12345/cb",), "Authorized",
            client_id_issued_at=now - UNAUTHORIZED_DCR_CLIENT_TTL_SECONDS - 100,
            authorized_at=now - 50,
            issuer=server.endpoints.issuer,
        )
        server._clients[stale_cid] = OAuthClient(
            stale_cid, ("http://127.0.0.1:12345/cb",), "Stale",
            client_id_issued_at=now - UNAUTHORIZED_DCR_CLIENT_TTL_SECONDS - 10,
            authorized_at=0,
            issuer=server.endpoints.issuer,
        )
        server._prune_locked(float(now))
        self.assertIn(auth_cid, server._clients)
        self.assertNotIn(stale_cid, server._clients)

        server._clients[evict_cid] = OAuthClient(
            evict_cid, ("http://127.0.0.1:12345/cb",), "OldUnauth",
            client_id_issued_at=now - UNAUTHORIZED_DCR_EVICT_AFTER_SECONDS - 10,
            authorized_at=0,
            issuer=server.endpoints.issuer,
        )
        with patch("open_computeruse.oauth.MAX_REGISTERED_CLIENTS", len(server._clients)):
            r_new = self.client.post("/register", json={"redirect_uris": ["http://127.0.0.1:12345/cb"], "client_name": "Newcomer"})
            self.assertEqual(r_new.status_code, 201)
            self.assertNotIn(evict_cid, server._clients)
            self.assertIn(auth_cid, server._clients)

        # 3. Single-client list & revoke removes registration and invalidates active token immediately.
        pair_keep = json.loads(_fixture_token_pair(server, auth_cid, MCP_SCOPE, server.endpoints.resource, "fam-keep").body)
        listed = server.list_clients()
        entry = next(item for item in listed if item["client_id"] == auth_cid)
        self.assertTrue(entry["has_active_session"])
        self.assertEqual(entry["active_access_tokens"], 1)
        revoked = server.revoke_client(auth_cid)
        self.assertTrue(revoked["ok"])
        self.assertTrue(revoked["removed_registration"])
        self.assertIsNone(server.authenticate_bearer(f"Bearer {pair_keep['access_token']}".encode("ascii")))
        self.assertNotIn(auth_cid, server._clients)
        self.assertFalse(server.revoke_client("gcu-client-nonexistent")["ok"])


if __name__ == "__main__":
    unittest.main()
