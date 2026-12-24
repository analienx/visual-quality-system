"""MCP lane tests (WP-02): schemas, validation, stdio transport.

The server is transport-only: every tools/call result must equal the
shared engine's envelope for the same inputs. Blocked verdicts are
normal results, never transport errors; only malformed calls and
unknown methods produce JSON-RPC errors. There is no shell tool.
"""
import io
import json
from pathlib import Path

POWERBI_FIX = Path(__file__).parent / "powerbi" / "fixtures"
REPORT = str(POWERBI_FIX / "mini_report")





def _session(lines: list[str]) -> list[dict]:
    from vqs.mcp.server import serve

    reader = io.StringIO("".join(line + "\n" for line in lines))
    writer = io.StringIO()
    assert serve(reader, writer) == 0
    return [json.loads(line) for line in writer.getvalue().splitlines()
            if line.strip()]






def test_initialize_without_params_rejected() -> None:
    # S18: a bare initialize with no params is not a lifecycle open.

    responses = _session([json.dumps({"jsonrpc": "2.0", "id": 1,
                                      "method": "initialize"})])
    assert responses[0].get("error", {}).get("code") == -32602
    assert "result" not in responses[0]
    assert "protocolVersion" in responses[0]["error"]["message"]
    assert len(responses) == 1  # rejected before any session exists


def test_call_validation_errors() -> None:
    from vqs.mcp.schemas import validate_call

    assert validate_call("nope", {})[1] is not None
    assert validate_call("vqs_xray", [])[1] is not None
    assert validate_call("vqs_xray", {})[1] is not None  # missing arg
    assert validate_call("vqs_xray", {"report_dir": "r",
                                      "bogus": 1})[1] is not None
    assert validate_call("vqs_xray", {"report_dir": 7})[1] is not None
    assert validate_call("vqs_restyle", {"report_dir": "r", "mode": "nope"})[1] is not None
    spec, error = validate_call("vqs_xray", {"report_dir": "r"})
    assert error is None and spec["tool"] == "vqs.xray"










def test_server_main_rejects_argv(capsys) -> None:
    from vqs.mcp.server import main

    assert main(["--shell"]) == 2
    assert "no arguments" in capsys.readouterr().err


