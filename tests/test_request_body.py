"""Synthetic, in-memory ASGI body-reader fixtures; no network or service."""

import asyncio
import unittest
from unittest.mock import patch

from open_computeruse.request_body import RequestBodyError, buffer_request_body


def receiver(*messages):
    pending = iter(messages)

    async def receive():
        return next(pending)

    return receive


def frame(body=b"", more=False):
    return {"type": "http.request", "body": body, "more_body": more}


class RequestBodyTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_small_body_and_original_disconnect(self):
        disconnect = {"type": "http.disconnect"}
        body, replay = await buffer_request_body(
            receiver(frame(b"hi", True), frame(b"!"), disconnect), limit=3)
        self.assertEqual(body, b"hi!")
        self.assertEqual(await replay(), frame(b"hi!"))
        self.assertEqual(await replay(), disconnect)

    async def test_empty_complete_body(self):
        body, replay = await buffer_request_body(receiver(frame()), limit=3)
        self.assertEqual(body, b"")
        self.assertEqual(await replay(), frame())

    async def test_configured_small_limit(self):
        with self.assertRaises(RequestBodyError) as raised:
            await buffer_request_body(receiver(frame(b"hi", True), frame(b"!")), limit=2)
        self.assertEqual(raised.exception.status_code, 413)

    async def test_incomplete_request_does_not_return_replay(self):
        disconnect = {"type": "http.disconnect"}
        for messages in [(disconnect,), (frame(b"hi", True), disconnect)]:
            with self.subTest(messages=messages), self.assertRaises(RequestBodyError) as raised:
                await buffer_request_body(receiver(*messages), limit=3)
            self.assertIsNone(raised.exception.status_code)

    async def test_small_fragment_bound(self):
        with patch("open_computeruse.request_body.MAX_BODY_FRAMES", 1):
            with self.assertRaises(RequestBodyError) as raised:
                await buffer_request_body(receiver(frame(b"h", True), frame(b"i")), limit=3)
            self.assertEqual(raised.exception.code, "request_body_fragment_limit")

    async def test_body_read_timeout_cleans_up_receive(self):
        waiting = asyncio.Event()
        cleaned = asyncio.Event()

        async def receive():
            try:
                await waiting.wait()
            finally:
                cleaned.set()

        with patch("open_computeruse.request_body.BODY_TIMEOUT_SECONDS", 0.01):
            with self.assertRaises(RequestBodyError) as raised:
                await buffer_request_body(receive, limit=3)
        self.assertEqual(raised.exception.status_code, 408)
        self.assertTrue(cleaned.is_set())

    async def test_caller_cancellation_propagates(self):
        started = asyncio.Event()
        cleaned = asyncio.Event()

        async def receive():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        task = asyncio.create_task(buffer_request_body(receive, limit=3))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(cleaned.is_set())
