"""Bounded ASGI request buffering before the MCP transport consumes the body."""

import asyncio


BODY_TIMEOUT_SECONDS = 10.0
MAX_BODY_FRAMES = 2048


class RequestBodyError(Exception):
    """A body could not be read completely; never dispatch partial input."""

    def __init__(self, code: str, status_code: int | None):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


async def buffer_request_body(receive, *, limit: int):
    body = bytearray()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BODY_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout_at(deadline):
            for _ in range(MAX_BODY_FRAMES):
                message = await receive()
                if message.get("type") == "http.disconnect":
                    raise RequestBodyError("client_disconnected", None)
                # An immediate-return receive may not yield to the timeout callback.
                if loop.time() >= deadline:
                    raise RequestBodyError("request_body_timeout", 408)
                if message.get("type") != "http.request":
                    raise RequestBodyError("invalid_request_body", 400)
                chunk = message.get("body", b"")
                more = message.get("more_body", False)
                if not isinstance(chunk, bytes) or not isinstance(more, bool):
                    raise RequestBodyError("invalid_request_body", 400)
                if len(chunk) > limit - len(body):
                    raise RequestBodyError("request_body_too_large", 413)
                body.extend(chunk)
                if not more:
                    break
            else:
                raise RequestBodyError("request_body_fragment_limit", 413)
    except TimeoutError:
        raise RequestBodyError("request_body_timeout", 408) from None

    complete_body = bytes(body)
    delivered = False

    async def replay():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": complete_body, "more_body": False}
        # Keep downstream SSE disconnect handling tied to the original receive.
        return await receive()

    return complete_body, replay
