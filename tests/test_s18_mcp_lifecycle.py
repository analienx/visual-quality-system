"""S18: strict MCP lifecycle on the server, tolerant reads on the client.

Server: notifications/initialized before initialize is ignored,
initialize requires protocolVersion/capabilities/clientInfo, every
message needs jsonrpc 2.0, and response/error frames are never
answered. Client: legal interleaved logging/progress frames are
consumed before the matching response under one finite deadline.
"""
from pathlib import Path

from vqs.mcp.server import handle_message

FAKE = (Path(__file__).resolve().parent / "helpers"
        / "fake_modeling_mcp.py")
ONE_INSTANCE = [{"server": "localhost:52383",
                 "database": "AdventureWorks"}]




def _initialized() -> dict:
    return {"jsonrpc": "2.0", "method": "notifications/initialized"}






def test_invalid_envelope_rejected() -> None:
    """S18: jsonrpc 2.0 is required; bad notifications stay silent."""
    assert handle_message({"id": 1, "method": "tools/list"},
                          {})["error"]["code"] == -32600
    assert handle_message({"jsonrpc": "1.0", "id": 1,
                           "method": "tools/list"},
                          {})["error"]["code"] == -32600
    odd = handle_message(["not", "a", "dict"], {})
    assert odd["error"]["code"] == -32600
    assert handle_message({"method": "tools/list"}, {}) is None


def test_response_and_error_frames_ignored() -> None:
    """S18: frames without a method are never answered."""
    session: dict = {}
    assert handle_message({"jsonrpc": "2.0", "id": 5,
                           "result": {"ok": True}}, session) is None
    assert handle_message({"jsonrpc": "2.0", "id": 6, "error": {
        "code": -32603, "message": "boom"}}, session) is None
    assert session == {}




def _connected(**extra: object) -> dict:
    base = {"connection_operations/ListLocalInstances": ONE_INSTANCE,
            "connection_operations/Connect": {"connection": "ok"},
            "dax_query_operations/Execute": {"rows": [{"Revenue": 7}]}}
    base.update(extra)
    return base




