"""Transparent async stdio <-> local HTTP Streamable MCP bridge (pure stdlib)."""

from __future__ import annotations

import asyncio
import http.client
import json
import sys
from collections.abc import Callable
from typing import Any, BinaryIO
from urllib.parse import urlparse
import uuid


class StdioHttpBridge:
    """Forwards JSON-RPC newline frames over stdio to a shared local MCP HTTP endpoint."""

    def __init__(
        self,
        runtime_info: dict[str, Any],
        *,
        stdin: BinaryIO | None = None,
        stdout: BinaryIO | None = None,
        bridge_id: str | None = None,
        request_timeout_s: float = 120.0,
        recover_runtime: Callable[[], dict[str, Any] | None] | None = None,
    ) -> None:
        self.bridge_id = bridge_id or uuid.uuid4().hex
        self.request_timeout_s = max(5.0, float(request_timeout_s))
        self.stdin: BinaryIO = stdin if stdin is not None else sys.stdin.buffer
        self.stdout: BinaryIO = stdout if stdout is not None else sys.stdout.buffer
        self.mcp_session_id: str | None = None
        self.protocol_version: str | None = None
        self._write_lock: asyncio.Lock | None = None
        self._pending: set[asyncio.Task[None]] = set()
        # Called when the hub looks dead or its token rotated: re-read the
        # runtime descriptor and restart the hub if needed (ensure_hub_daemon).
        self._recover_runtime = recover_runtime
        self._last_initialize: dict[str, Any] | None = None
        self._apply_runtime(runtime_info)

    def _apply_runtime(self, runtime_info: dict[str, Any]) -> None:
        self.url = str(runtime_info["url"])
        parsed = urlparse(self.url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = int(parsed.port or 80)
        self.path = parsed.path or "/mcp"
        if parsed.query:
            self.path = f"{self.path}?{parsed.query}"
        self.local_token = str(runtime_info["local_token"])

    def _base_headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.local_token}",
            "X-Gemini-Bridge-Id": self.bridge_id,
            "Accept": "application/json, text/event-stream",
            "Connection": "close",
        }
        if self.mcp_session_id:
            headers["Mcp-Session-Id"] = self.mcp_session_id
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        return headers

    async def _emit_json(self, obj: Any) -> None:
        if obj is None:
            return
        if isinstance(obj, list):
            for item in obj:
                await self._emit_json(item)
            return
        line = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        assert self._write_lock is not None
        async with self._write_lock:
            self.stdout.write(line)
            self.stdout.flush()

    def _post_sync(
        self,
        body_bytes: bytes,
        headers: dict[str, str],
        on_sse_payload: Any,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.request_timeout_s)
        try:
            conn.request("POST", self.path, body=body_bytes, headers=headers)
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            content_type = resp_headers.get("content-type", "").lower()
            if resp.status == 200 and "text/event-stream" in content_type:
                data_lines: list[str] = []
                while True:
                    raw = resp.readline()
                    if not raw:
                        if data_lines:
                            on_sse_payload("\n".join(data_lines))
                            data_lines.clear()
                        break
                    text = raw.rstrip(b"\r\n").decode("utf-8", errors="replace")
                    if text == "":
                        if data_lines:
                            on_sse_payload("\n".join(data_lines))
                            data_lines.clear()
                    elif text.startswith(":"):
                        continue
                    elif text.startswith("data:"):
                        data_lines.append(text[5:].lstrip(" "))
                return resp.status, resp_headers, b""
            raw_body = resp.read()
            return resp.status, resp_headers, raw_body
        finally:
            conn.close()

    def _delete_sync(self, headers: dict[str, str]) -> None:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=2.0)
        try:
            conn.request("DELETE", self.path, headers=headers)
            resp = conn.getresponse()
            resp.read()
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()

    async def _recover_hub(self, method: str) -> bool:
        """Re-read hub runtime / restart hub once, then replay the handshake.

        Returns True when a retry is worth attempting. Bounded by the caller:
        at most one recovery per forwarded message.
        """
        if self._recover_runtime is not None:
            try:
                info = await asyncio.to_thread(self._recover_runtime)
            except Exception:
                return False
            if not info:
                return False
            try:
                self._apply_runtime(info)
            except (KeyError, TypeError, ValueError):
                return False
        # Whatever session we held belonged to the old hub (or expired).
        self.mcp_session_id = None
        if method != "initialize" and self._last_initialize is not None:
            await self._forward_message(
                self._last_initialize, _suppress_response=True, _allow_recovery=False
            )
            await self._forward_message(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                _suppress_response=True,
                _allow_recovery=False,
            )
        return True

    async def _forward_message(
        self,
        payload: dict[str, Any],
        *,
        _suppress_response: bool = False,
        _allow_recovery: bool = True,
    ) -> None:
        loop = asyncio.get_running_loop()
        req_id = payload.get("id")
        is_request = "id" in payload and payload.get("id") is not None
        method = str(payload.get("method") or "")
        if method == "initialize":
            # A new initialize starts a new MCP session; drop any stale
            # session id (e.g. idle-expired by the hub) instead of sending
            # it back and getting a permanent 404 "Session not found".
            self.mcp_session_id = None
            if not _suppress_response:
                self._last_initialize = payload
            params = payload.get("params") or {}
            if isinstance(params, dict) and isinstance(params.get("protocolVersion"), str):
                self.protocol_version = params["protocolVersion"]

        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        for attempt in range(2):
            headers = self._base_headers()
            headers["Content-Type"] = "application/json"
            sse_queue: asyncio.Queue[str | None] = asyncio.Queue()

            def on_sse_payload(raw_data: str) -> None:
                loop.call_soon_threadsafe(sse_queue.put_nowait, raw_data)

            async def drain_sse() -> None:
                while True:
                    item = await sse_queue.get()
                    if item is None:
                        break
                    stripped = item.strip()
                    if not stripped:
                        continue
                    try:
                        parsed = json.loads(stripped)
                    except ValueError:
                        continue
                    if method == "initialize" and isinstance(parsed, dict):
                        result = parsed.get("result") or {}
                        if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
                            self.protocol_version = result["protocolVersion"]
                    if not _suppress_response:
                        await self._emit_json(parsed)

            drain_task = asyncio.create_task(drain_sse())
            try:
                status, resp_headers, raw_body = await asyncio.to_thread(
                    self._post_sync,
                    body_bytes,
                    headers,
                    on_sse_payload,
                )
            except Exception as exc:
                await sse_queue.put(None)
                await drain_task
                # Connection refused means the hub died (e.g. killed with a
                # sibling bridge's process tree); the request never reached
                # it, so one recovery + retry is safe.
                if (
                    attempt == 0
                    and _allow_recovery
                    and isinstance(exc, ConnectionRefusedError)
                    and await self._recover_hub(method)
                ):
                    continue
                if is_request and not _suppress_response:
                    await self._emit_json({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": f"Hub daemon bridge error: {exc}"},
                    })
                return

            await sse_queue.put(None)
            await drain_task

            session_id = resp_headers.get("mcp-session-id")
            if session_id:
                self.mcp_session_id = session_id

            # 401: hub restarted and rotated its local_token; this bridge
            # still holds the old one. 404 Session not found: session was
            # idle-expired. Both were rejected before execution, so recover
            # (re-read runtime, replay handshake) and retry exactly once.
            session_gone = status == 404 and b"Session not found" in raw_body
            if attempt == 0 and _allow_recovery and (status == 401 or session_gone):
                if await self._recover_hub(method):
                    continue

            content_type = resp_headers.get("content-type", "").lower()
            if status == 200 and "text/event-stream" in content_type:
                return
            if status in (202, 204):
                return
            if status == 200 and raw_body:
                try:
                    parsed = json.loads(raw_body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    if is_request and not _suppress_response:
                        await self._emit_json({
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32000, "message": f"Invalid JSON from hub daemon: {exc}"},
                        })
                    return
                if method == "initialize" and isinstance(parsed, dict):
                    result = parsed.get("result") or {}
                    if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
                        self.protocol_version = result["protocolVersion"]
                if not _suppress_response:
                    await self._emit_json(parsed)
                return

            if is_request and not _suppress_response:
                detail = raw_body.decode("utf-8", errors="replace").strip() if raw_body else f"HTTP {status}"
                await self._emit_json({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"Hub daemon returned HTTP {status}: {detail}"},
                })
            return

    async def run(self) -> int:
        self._write_lock = asyncio.Lock()
        loop = asyncio.get_running_loop()
        line_queue: asyncio.Queue[bytes | None] = asyncio.Queue()

        def read_stdin_lines() -> None:
            try:
                while True:
                    raw = self.stdin.readline()
                    if not raw:
                        break
                    loop.call_soon_threadsafe(line_queue.put_nowait, raw)
            except (OSError, ValueError):
                pass
            finally:
                loop.call_soon_threadsafe(line_queue.put_nowait, None)

        reader_future = loop.run_in_executor(None, read_stdin_lines)
        try:
            while True:
                raw = await line_queue.get()
                if raw is None:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError as exc:
                    await self._emit_json({
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    })
                    continue
                if not isinstance(msg, dict):
                    continue
                method = str(msg.get("method") or "")
                if method in {"initialize", "notifications/initialized"}:
                    await self._forward_message(msg)
                else:
                    task = asyncio.create_task(self._forward_message(msg))
                    self._pending.add(task)
                    task.add_done_callback(self._pending.discard)
        finally:
            if self._pending:
                done, pending = await asyncio.wait(self._pending, timeout=2.0)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            if self.mcp_session_id:
                await asyncio.to_thread(self._delete_sync, self._base_headers())
            await asyncio.wrap_future(reader_future) if False else None
        return 0


def run_stdio_bridge(
    runtime_info: dict[str, Any],
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    bridge_id: str | None = None,
    request_timeout_s: float = 120.0,
    recover_runtime: Callable[[], dict[str, Any] | None] | None = None,
) -> int:
    bridge = StdioHttpBridge(
        runtime_info,
        stdin=stdin,
        stdout=stdout,
        bridge_id=bridge_id,
        request_timeout_s=request_timeout_s,
        recover_runtime=recover_runtime,
    )
    return asyncio.run(bridge.run())
