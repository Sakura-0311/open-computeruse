"""CIMD network boundary tests; sockets, DNS and TLS are always synthetic."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import threading
import time
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

import pytest

from open_computeruse import cimd_transport as transport
from open_computeruse import oauth


def v4(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))


def v6(ip):
    return (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443, 0, 0))


@pytest.mark.parametrize("url", (
    "http://client.example.org/meta",
    "https://localhost/meta",
    "https://my.local/meta",
    "https://127.0.0.1:443/meta",
    "https://127.0.0.1:8443/meta",
    "https://10.0.0.1/meta",
    "https://169.254.169.254/meta",
    "https://192.168.1.2/meta",
    "https://100.64.0.1/meta",
    "https://0.0.0.0/meta",
    "https://224.0.0.1/meta",
    "https://240.0.0.1/meta",
    "https://[::1]/meta",
    "https://[fe80::1]/meta",
    "https://[fc00::1]/meta",
    "https://[::ffff:8.8.8.8]/meta",
    "https://[64:ff9b::a00:1]/meta",
    "https://client.example.org:444/meta",
    "https://user@client.example.org/meta",
    "https://client.example.org/meta#fragment",
    "https://client.example.org:/meta",
    "https://127.1/meta",
    "https://client.example.org/\\private",
))
def test_forbidden_initial_url_never_resolves(url):
    with patch.object(transport.socket, "getaddrinfo") as dns, patch.object(transport.socket, "socket") as sock:
        assert not oauth.is_cimd_client_id(url)
        with pytest.raises(ValueError):
            oauth.default_cimd_fetcher(url)
        dns.assert_not_called()
        sock.assert_not_called()


@pytest.mark.parametrize("answers", (
    [],
    [v4("127.0.0.1")],
    [v4("8.8.8.8"), v4("192.168.1.1")],
    [v6("2606:4700::1111"), v6("::ffff:8.8.8.8")],
    [v4("8.8.8.8"), v6("fc00::1")],
    [v6("ff02::1")],
    [v4("203.0.113.1")],
    [v4("8.8.8.8")] * 65,
))
def test_fail_closed_on_invalid_or_mixed_dns(answers):
    with patch.object(transport.socket, "getaddrinfo", return_value=answers), patch.object(transport.socket,"socket") as sock:
        with pytest.raises(ValueError):
            oauth.default_cimd_fetcher("https://client.example.org/meta")
        sock.assert_not_called()


def mock_transport(status=200, body=b'{"client_id":"https://client.example.org/meta"}', peer=("8.8.8.8",443)):
    raw, tls, ctx, response = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    raw.getpeername.return_value = peer
    ctx.wrap_socket.return_value = tls
    response.status = status
    response.getheader.side_effect = lambda name, default=None: default
    response.read.return_value = body
    return raw, tls, ctx, response


def test_dns_connection_is_pinned_and_tls_uses_original_host():
    raw, tls, ctx, response = mock_transport()
    with (
        patch.object(transport.socket,"getaddrinfo",side_effect=[[v4("8.8.8.8")],[v4("127.0.0.1")]]) as dns,
        patch.object(transport.socket,"socket",return_value=raw) as create_socket,
        patch.object(transport.ssl,"create_default_context",return_value=ctx) as make_tls,
        patch.object(transport.http.client,"HTTPResponse",return_value=response),
    ):
        assert oauth.default_cimd_fetcher("https://client.example.org/meta")["client_id"] == "https://client.example.org/meta"
        dns.assert_called_once_with("client.example.org",443,socket.AF_UNSPEC,socket.SOCK_STREAM,socket.IPPROTO_TCP)
        create_socket.assert_called_once_with(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP)
        raw.connect.assert_called_once_with(("8.8.8.8",443))
        make_tls.assert_called_once_with()
        ctx.wrap_socket.assert_called_once_with(raw,server_hostname="client.example.org",do_handshake_on_connect=False)
        tls.do_handshake.assert_called_once_with()
        assert b"Host: client.example.org\r\n" in tls.sendall.call_args.args[0]
        assert b"GET /meta HTTP/1.1\r\n" in tls.sendall.call_args.args[0]
        tls.close.assert_called_once_with()


@pytest.mark.parametrize("status", (301,302,303,307,308))
def test_redirect_is_rejected_without_second_network_connection(status):
    raw,tls,ctx,response = mock_transport(status=status)
    response.getheader.side_effect = lambda name,default=None: "http://127.0.0.1/admin" if name=="Location" else default
    with (
        patch.object(transport.socket,"getaddrinfo",return_value=[v4("8.8.8.8")]) as dns,
        patch.object(transport.socket,"socket",return_value=raw) as sock,
        patch.object(transport.ssl,"create_default_context",return_value=ctx),
        patch.object(transport.http.client,"HTTPResponse",return_value=response),
    ):
        with pytest.raises(ValueError,match="HTTP 200"):
            oauth.default_cimd_fetcher("https://client.example.org/meta")
        dns.assert_called_once()
        sock.assert_called_once()
        response.getheader.assert_not_called()
        response.read.assert_not_called()


def test_unexpected_connected_peer_cannot_reach_tls_or_http():
    raw,tls,ctx,response=mock_transport(peer=("127.0.0.1",443))
    with (
        patch.object(transport.socket,"getaddrinfo",return_value=[v4("8.8.8.8")]),
        patch.object(transport.socket,"socket",return_value=raw),
        patch.object(transport.ssl,"create_default_context",return_value=ctx) as make_tls,
    ):
        with pytest.raises(ValueError):
            oauth.default_cimd_fetcher("https://client.example.org/meta")
        make_tls.assert_not_called()


def test_response_body_bound():
    raw,tls,ctx,response=mock_transport(body=b"x"*(transport.MAX_CIMD_BYTES+1))
    with (
        patch.object(transport.socket,"getaddrinfo",return_value=[v4("8.8.8.8")]),
        patch.object(transport.socket,"socket",return_value=raw),
        patch.object(transport.ssl,"create_default_context",return_value=ctx),
        patch.object(transport.http.client,"HTTPResponse",return_value=response),
    ):
        with pytest.raises(ValueError,match="size limit"):
            oauth.default_cimd_fetcher("https://client.example.org/meta")
        response.read.assert_called_once_with(transport.MAX_CIMD_BYTES+1)


RESOURCE = "https://mcp.example.org/mcp"
CIMD = "https://client.example.org/meta"
REDIRECT = "https://client.example.org/callback"


def server(folder,fetcher):
    return oauth.OAuthServer(oauth.OAuthEndpoints.from_public_url(RESOURCE),
        clients_path=Path(folder)/"clients.json",persist_tokens=False,persist_access_tokens=False,
        cimd_fetcher=fetcher)


def request(**overrides):
    params=dict(client_id=CIMD,redirect_uri=REDIRECT,response_type="code",
                resource=RESOURCE,scope=oauth.MCP_SCOPE,code_challenge="a"*43,code_challenge_method="S256")
    params.update(overrides)
    return {"query_string":urlencode(params).encode(),"path":"/authorize","method":"GET","type":"http"}


@pytest.mark.parametrize("overrides", (
    {"redirect_uri":"file:///x"},
    {"redirect_uri":"https://client.example.org:invalid/callback"},
    {"response_type":"token"},
    {"resource":"https://wrong.example.org/mcp"},
    {"scope":"admin"},
    {"code_challenge_method":"plain"},
    {"code_challenge":"too-short"},
    {"code_challenge":"a"*44},
))
def test_invalid_oauth_prerequisite_does_not_fetch(overrides):
    fetcher=MagicMock()
    with TemporaryDirectory() as folder:
        auth=server(folder,fetcher)
        result=asyncio.run(auth._handle_authorize_get(request(**overrides)))
        assert result.status_code==400
        assert not auth._pending
        fetcher.assert_not_called()


def test_valid_cimd_authorize_is_async_and_cached():
    fetcher=MagicMock(return_value={"client_id":CIMD,"redirect_uris":[REDIRECT],"client_name":"Test"})
    with TemporaryDirectory() as folder:
        auth=server(folder,fetcher)
        result=asyncio.run(auth._handle_authorize_get(request()))
        assert result.status_code==200
        assert auth._resolve_client(CIMD).is_cimd
        fetcher.assert_called_once_with(CIMD)


def test_nonpublic_or_confidential_cimd_never_creates_consent():
    with TemporaryDirectory() as folder:
        fetcher=MagicMock(return_value={"client_id":CIMD,"redirect_uris":[REDIRECT],"token_endpoint_auth_method":"client_secret_post"})
        auth=server(folder,fetcher)
        result=asyncio.run(auth._handle_authorize_get(request(client_id="https://127.0.0.1/meta")))
        assert result.status_code==400
        fetcher.assert_not_called()
        result=asyncio.run(auth._handle_authorize_get(request()))
        assert result.status_code==400
        assert not auth._pending


def test_cimd_concurrency_has_no_queue_and_loop_remains_live():
    started=threading.Event()
    release=threading.Event()
    def stalled(url):
        started.set()
        release.wait(2)
        return {"client_id":url,"redirect_uris":[REDIRECT]}

    async def exercise(auth):
        task=asyncio.create_task(auth._resolve_client_async(CIMD))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(.01)
            assert started.is_set()
            t=time.monotonic()
            assert await auth._resolve_client_async("https://other.example.org/meta") is None
            assert time.monotonic()-t < .25
            assert not task.done()
        finally:
            release.set()
        assert (await task).is_cimd

    with TemporaryDirectory() as folder, patch.object(oauth,"_CIMD_LOOKUP_SLOTS",threading.BoundedSemaphore(1)):
        asyncio.run(exercise(server(folder,stalled)))


def test_tls_verification_failure_never_reaches_http():
    raw,tls,ctx,response=mock_transport()
    tls.do_handshake.side_effect=transport.ssl.SSLCertVerificationError("synthetic certificate mismatch")
    with (
        patch.object(transport.socket,"getaddrinfo",return_value=[v4("8.8.8.8")]),
        patch.object(transport.socket,"socket",return_value=raw),
        patch.object(transport.ssl,"create_default_context",return_value=ctx),
        patch.object(transport.http.client,"HTTPResponse",return_value=response) as http,
    ):
        with pytest.raises(ValueError):
            oauth.default_cimd_fetcher("https://client.example.org/meta")
        http.assert_not_called()
        tls.close.assert_called_once_with()


def test_fallback_only_uses_other_prevalidated_numeric_address():
    raw,tls,ctx,response=mock_transport()
    ipv6=MagicMock()
    ipv6.connect.side_effect=OSError("synthetic unreachable IPv6")
    with (
        patch.object(transport.socket,"getaddrinfo",return_value=[v6("2606:4700::1111"),v4("8.8.8.8")]) as dns,
        patch.object(transport.socket,"socket",side_effect=[ipv6,raw]),
        patch.object(transport.ssl,"create_default_context",return_value=ctx),
        patch.object(transport.http.client,"HTTPResponse",return_value=response),
    ):
        assert oauth.default_cimd_fetcher("https://client.example.org/meta")["client_id"]==CIMD
        dns.assert_called_once()
        ipv6.connect.assert_called_once_with(("2606:4700::1111",443,0,0))
        ipv6.close.assert_called_once_with()
        raw.connect.assert_called_once_with(("8.8.8.8",443))


def test_duplicate_and_oversized_authorize_query_never_fetch():
    with TemporaryDirectory() as folder:
        fetcher=MagicMock()
        auth=server(folder,fetcher)
        duplicate=request()
        duplicate["query_string"]+=b"&client_id=other"
        too_large=request(state="x"*17000)
        for scope in (duplicate,too_large):
            assert asyncio.run(auth._handle_authorize_get(scope)).status_code==400
        fetcher.assert_not_called()


def test_timed_out_lookup_does_not_release_slot_while_worker_still_running():
    release=threading.Event()
    started=threading.Event()
    slots=threading.BoundedSemaphore(1)
    def slow(url):
        started.set()
        release.wait(2)
        return {"client_id":url,"redirect_uris":[REDIRECT]}

    async def exercise(auth):
        try:
            assert await auth._resolve_client_async(CIMD) is None
            assert started.is_set()
            assert not slots.acquire(blocking=False)
            assert await auth._resolve_client_async("https://other.example.org/meta") is None
        finally:
            release.set()
        for _ in range(200):
            if slots.acquire(blocking=False):
                slots.release()
                break
            await asyncio.sleep(.01)
        else:
            pytest.fail("worker did not release its bounded admission slot")
        assert auth._resolve_client(CIMD) is None

    with TemporaryDirectory() as folder, patch.object(oauth,"_CIMD_LOOKUP_SLOTS",slots), patch.object(oauth,"CIMD_TIMEOUT_SECONDS",.1):
        asyncio.run(exercise(server(folder,slow)))
