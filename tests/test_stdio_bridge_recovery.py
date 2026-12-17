"""Regression tests for stdio bridge session/hub recovery (issue #3)."""

from __future__ import annotations

import asyncio
import io
import json
from typing import Any

from gemini_computer_use.stdio_bridge import StdioHttpBridge


def _runtime(token: str = "old-token", port: int = 8001) -> dict[str, Any]:
    return {"url": f"http://127.0.0.1:{port}/mcp", "local_token": token}


def _ok(req_id: Any, session: str | None = None) -> tuple[int, dict[str, str], bytes]:
    headers = {"content-type": "application/json"}
    if session:
        headers["mcp-session-id"] = session
    body = json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2025-03-26"}}
    ).encode()
    return 200, headers, body


class FakeHub:
    """Scripted _post_sync: each entry is a response tuple or an exception."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[tuple[dict[str, Any], dict[str, str]]] = []

    def __call__(self, body: bytes, headers: dict[str, str], on_sse: Any):
        payload = json.loads(body.decode())
        self.calls.append((payload, dict(headers)))
        action = self.script.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


def _bridge(hub: FakeHub, recover=None) -> tuple[StdioHttpBridge, io.BytesIO]:
    out = io.BytesIO()
    bridge = StdioHttpBridge(_runtime(), stdout=out, recover_runtime=recover)
    bridge._post_sync = hub  # type: ignore[method-assign]
    return bridge, out


def _run(bridge: StdioHttpBridge, messages: list[dict[str, Any]]) -> None:
    async def main() -> None:
        bridge._write_lock = asyncio.Lock()
        for msg in messages:
            await bridge._forward_message(msg)

    asyncio.run(main())


def _init(req_id: int) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    }


def test_second_initialize_drops_stale_session_id() -> None:
    hub = FakeHub([_ok(1, "session-1"), _ok(2, "session-2")])
    bridge, out = _bridge(hub)
    _run(bridge, [_init(1), _init(2)])
    assert "Mcp-Session-Id" not in hub.calls[0][1]
    # The bug: the expired session-1 was sent back, hub answered 404 forever.
    assert "Mcp-Session-Id" not in hub.calls[1][1]
    assert bridge.mcp_session_id == "session-2"
    assert len(out.getvalue().strip().splitlines()) == 2


def test_connection_refused_recovers_and_retries_once() -> None:
    hub = FakeHub([ConnectionRefusedError(10061, "refused"), _ok(1, "session-new")])
    recover_calls: list[int] = []

    def recover() -> dict[str, Any]:
        recover_calls.append(1)
        return _runtime(token="new-token", port=8002)

    bridge, out = _bridge(hub, recover=recover)
    _run(bridge, [_init(1)])
    assert recover_calls == [1]
    assert bridge.port == 8002
    assert hub.calls[1][1]["Authorization"] == "Bearer new-token"
    assert bridge.mcp_session_id == "session-new"
    assert b'"error"' not in out.getvalue()


def test_401_token_rotation_recovers() -> None:
    hub = FakeHub([(401, {}, b"unauthorized"), _ok(1, "session-new")])
    bridge, out = _bridge(hub, recover=lambda: _runtime(token="rotated"))
    _run(bridge, [_init(1)])
    assert hub.calls[0][1]["Authorization"] == "Bearer old-token"
    assert hub.calls[1][1]["Authorization"] == "Bearer rotated"
    assert b'"error"' not in out.getvalue()


def test_tool_call_after_hub_restart_replays_handshake() -> None:
    hub = FakeHub(
        [
            _ok(1, "session-1"),  # initial initialize
            ConnectionRefusedError(10061, "refused"),  # hub killed mid-session
            _ok(1, "session-2"),  # replayed initialize (suppressed)
            (202, {}, b""),  # replayed notifications/initialized
            _ok(2),  # retried tool call
        ]
    )
    bridge, out = _bridge(hub, recover=lambda: _runtime(token="new-token"))
    _run(
        bridge,
        [
            _init(1),
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "x"}},
        ],
    )
    methods = [payload["method"] for payload, _ in hub.calls]
    assert methods == [
        "initialize",
        "tools/call",
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]
    # Retried call rides the fresh session; replayed handshake stays invisible.
    assert hub.calls[4][1]["Mcp-Session-Id"] == "session-2"
    lines = out.getvalue().strip().splitlines()
    assert [json.loads(line)["id"] for line in lines] == [1, 2]


def test_session_not_found_recovers_without_restart() -> None:
    hub = FakeHub(
        [
            _ok(1, "session-1"),
            (404, {}, b'{"error":{"message":"Session not found"}}'),
            _ok(1, "session-2"),
            (202, {}, b""),
            _ok(2),
        ]
    )
    bridge, out = _bridge(hub)  # no recover callback: same hub, new session
    _run(
        bridge,
        [
            _init(1),
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "x"}},
        ],
    )
    assert hub.calls[4][1]["Mcp-Session-Id"] == "session-2"
    assert b'"error"' not in out.getvalue()


def test_recovery_is_bounded() -> None:
    hub = FakeHub(
        [ConnectionRefusedError(10061, "refused"), ConnectionRefusedError(10061, "refused")]
    )
    recover_calls: list[int] = []

    def recover() -> dict[str, Any]:
        recover_calls.append(1)
        return _runtime()

    bridge, out = _bridge(hub, recover=recover)
    _run(bridge, [_init(1)])
    assert recover_calls == [1]
    assert len(hub.calls) == 2
    assert out.getvalue().count(b'"error"') == 1
