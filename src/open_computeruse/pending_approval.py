"""Keep the original MCP call alive while the operator decides locally."""

import asyncio
from contextvars import ContextVar
import json
import secrets


notify_pending = ContextVar("notify_pending", default=None)


def _reply(body, error=False):
    return {"content": [{"type": "text", "text": json.dumps(body)}],
            "structuredContent": body, "isError": error}


class PendingApprovals:
    def __init__(self):
        self.requests = {}

    def _waiting(self, key):
        return _reply({"status": "pending", "approval_id": key,
                       "next": "Call get_status with approval_id. Do not repeat the original operation."})

    def _finish(self, key, task):
        if not task.cancelled():
            task.exception()
        asyncio.get_running_loop().call_later(120, self.requests.pop, key, None)

    def poll(self, key, owner):
        item = self.requests.get(key) if isinstance(key, str) else None
        if not item or item[0] != owner:
            return _reply({"status": "unavailable", "next": "Verify the result before retrying."}, True)
        task = item[1]
        if not task.done():
            return self._waiting(key)
        self.requests.pop(key)
        if task.cancelled() or task.exception() is not None:
            return _reply({"status": "unknown", "next": "Verify the result before retrying."}, True)
        return task.result()

    async def run(self, ctx, call_next, owner):
        if len(self.requests) >= 32:
            return _reply({"status": "busy"}, True)
        loop = asyncio.get_running_loop()
        signal = asyncio.Event()
        token = notify_pending.set(lambda: loop.call_soon_threadsafe(signal.set))
        try:
            work = asyncio.create_task(call_next(ctx))
        finally:
            notify_pending.reset(token)
        waiting = asyncio.create_task(signal.wait())
        try:
            await asyncio.wait([work, waiting], return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            key = secrets.token_hex(32)
            self.requests[key] = (owner, work)
            work.add_done_callback(lambda task: self._finish(key, task))
            return self._waiting(key)
        except asyncio.CancelledError:
            work.cancel()
            raise
        finally:
            waiting.cancel()
