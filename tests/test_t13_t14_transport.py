"""T13/T14: strict response frames and whole-trip deadlines.

Routes: StdioModelingClient against the scripted fake subprocess
(frame validity, kept notifications, stop-reading write deadline)
and vqs-mcp serve (typed initialize, no invalid-init effects).
"""
import io
import json
from pathlib import Path

import pytest

from vqs.mcp.server import handle_message, serve

FAKE = (Path(__file__).resolve().parent / "helpers" /
        "fake_modeling_mcp.py")
ONE_INSTANCE = [{"server": "localhost:52383",
                 "database": "AdventureWorks"}]




def _connected(responses: dict | None = None) -> dict:
    scripted = {"connection_operations/ListLocalInstances": ONE_INSTANCE,
                "connection_operations/Connect": {"connection": "ok"}}
    scripted.update(responses or {})
    return scripted


MALFORMED = {
    "missing-version": '{"id": {RID}, "result": {"ok": true}}',
    "version-1.0": ('{"jsonrpc": "1.0", "id": {RID}, '
                    '"result": {"ok": true}}'),
    "request-shaped": ('{"jsonrpc": "2.0", "id": {RID}, '
                       '"method": "tools/call", "params": {}}'),
    "dual-result-error": ('{"jsonrpc": "2.0", "id": {RID}, '
                          '"result": {"ok": true}, '
                          '"error": {"code": -1}}'),
    "neither": '{"jsonrpc": "2.0", "id": {RID}}',
    "non-dict": '[{"jsonrpc": "2.0", "id": {RID}}]',
}






@pytest.mark.parametrize("client_info", [
    {"name": {"nested": True}, "version": "0"},
    {"name": "typed", "version": ["0"]},
    {"name": "  ", "version": "0"},
    "not-a-dict",
])
def test_untyped_client_info_rejected(client_info) -> None:
    """T13: initialize needs typed nonempty clientInfo name/version."""
    message = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2024-11-05",
                          "capabilities": {},
                          "clientInfo": client_info}}
    response = handle_message(message, {})
    assert response["error"]["code"] == -32602


def test_invalid_init_has_no_tool_effects(tmp_path: Path,
                                          monkeypatch) -> None:
    """T13 installed serve: invalid init buys no session and writes nothing."""
    monkeypatch.chdir(tmp_path)
    bad_init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05",
                           "capabilities": {},
                           "clientInfo": {"name": {"x": 1},
                                          "version": "0"}}}
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "connection_operations",
                       "arguments": {"request": {"operation": "List"}}}}
    reader = io.StringIO(json.dumps(bad_init) + "\n" +
                         json.dumps(call) + "\n")
    writer = io.StringIO()
    assert serve(reader, writer) == 0
    lines = [json.loads(line) for line in writer.getvalue().splitlines()]
    assert [row.get("error", {}).get("code") for row in lines] == [
        -32602, -32002]
    assert list(tmp_path.iterdir()) == []


