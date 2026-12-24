"""Pure ASGI integration fixtures using an in-memory response-only app."""

import unittest

from starlette.responses import Response
from open_computeruse.server import BearerGate


class RequestBodyGateTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, messages, *, limit=3):
        calls = []
        sent = []
        pending = iter(messages)

        async def receive():
            return next(pending)

        async def send(message):
            sent.append(message)

        async def app(scope, receive, send):
            calls.append(await receive())
            await Response(status_code=204)(scope, receive, send)

        gate = BearerGate(app, app, "fixture", ["localhost:1234"], [], lambda *_: None,
                          max_request_body_size=limit)
        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"host", b"localhost:1234"), (b"authorization", b"Bearer fixture")],
                 "client": ("127.0.0.1", 10), "query_string": b""}
        await gate(scope, receive, send)
        return calls, sent

    async def test_complete_fixture_is_dispatched(self):
        calls, sent = await self.call([{"type": "http.request", "body": b"{}", "more_body": False}])
        self.assertEqual(calls, [{"type": "http.request", "body": b"{}", "more_body": False}])
        self.assertEqual(sent[0]["status"], 204)

    async def test_incomplete_fixture_is_not_dispatched(self):
        calls, sent = await self.call([{"type": "http.request", "body": b"{", "more_body": True},
                                      {"type": "http.disconnect"}])
        self.assertEqual(calls, [])
        self.assertEqual(sent, [])

    async def test_small_configured_limit_is_applied_before_dispatch(self):
        calls, sent = await self.call([{"type": "http.request", "body": b"{}", "more_body": False}], limit=1)
        self.assertEqual(calls, [])
        self.assertEqual(sent[0]["status"], 413)
