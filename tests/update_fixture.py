"""Isolated install endpoints for production updater worker integration tests."""
import json
import socket
from pathlib import Path


def reserve_stopped_endpoint(install: Path) -> socket.socket:
    """Reserve an ephemeral localhost port without listening.

    The real PowerShell stop probe still enumerates actual TCP listeners and
    CIM processes. A fake installation must not use the user's default OCU
    port or race another test for an unreserved free port.
    """
    reservation = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        endpoint = dict(bind_host="127.0.0.1", bind_port=port,
                        tunnel_host="127.0.0.1", tunnel_port=18001 if port != 18001 else 18002,
                        path="/mcp")
        (install / "mcp-endpoint.json").write_text(json.dumps(endpoint), encoding="ascii")
        return reservation
    except BaseException:
        reservation.close()
        raise
