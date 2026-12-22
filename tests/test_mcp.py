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

EXPECTED_TOOLS = {"vqs_inspect", "vqs_review", "vqs_propose", "vqs_repair",
                  "vqs_verify", "vqs_verify_runtime", "vqs_promote", "vqs_run_status", "vqs_run", "vqs_theme",
                  "vqs_visual_qa", "vqs_design", "vqs_xray",
                  "vqs_set", "vqs_restyle", "vqs_gate",
        "vqs_fleet", "vqs_look", "vqs_reader"}


def _open() -> list[str]:
    """R23 session open: initialize + initialized notification.

    R23 contract migration: tools/list and tools/call need a live
    session, so every session below opens one first; tool-shape,
    error-code, and engine-parity assertions are unchanged.
    """
    from vqs.mcp.server import PROTOCOL_VERSION

    return [json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                        "params": {"protocolVersion": PROTOCOL_VERSION,
                                   "capabilities": {},
                                   "clientInfo": {"name": "vqs-mcp-test",
                                                  "version": "0"}}}),
            json.dumps({"jsonrpc": "2.0",
                        "method": "notifications/initialized"})]


def _session(lines: list[str]) -> list[dict]:
    from vqs.mcp.server import serve

    reader = io.StringIO("".join(line + "\n" for line in lines))
    writer = io.StringIO()
    assert serve(reader, writer) == 0
    return [json.loads(line) for line in writer.getvalue().splitlines()
            if line.strip()]


def test_agents_see_only_the_main_tools_by_default(monkeypatch) -> None:
    monkeypatch.delenv("VQS_MCP_TOOLS", raising=False)
    listed = _session(_open() + [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})])[1]["result"]["tools"]
    assert {t["name"] for t in listed} == {"vqs_xray", "vqs_set", "vqs_restyle", "vqs_fleet", "vqs_gate", "vqs_look"}


def test_tools_list_matches_declared_contract(monkeypatch) -> None:
    monkeypatch.setenv("VQS_MCP_TOOLS", "all")
    responses = _session(_open() + [json.dumps({"jsonrpc": "2.0", "id": 1,
                                      "method": "tools/list"})])
    assert len(responses) == 2
    names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert names == EXPECTED_TOOLS
    assert not (names & {"shell", "exec", "run", "run_shell", "bash"})
    for tool in responses[1]["result"]["tools"]:
        assert tool["inputSchema"]["additionalProperties"] is False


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
    assert validate_call("vqs_inspect", [])[1] is not None
    assert validate_call("vqs_inspect", {})[1] is not None  # missing arg
    assert validate_call("vqs_inspect", {"report_dir": "r",
                                         "bogus": 1})[1] is not None
    assert validate_call("vqs_inspect", {"report_dir": 7})[1] is not None
    assert validate_call("vqs_review", {"scope": "nope"})[1] is not None
    spec, error = validate_call("vqs_inspect", {"report_dir": "r"})
    assert error is None and spec["tool"] == "vqs.inspect"


def test_transport_errors_and_notification_silence() -> None:
    responses = _session(_open() + [
        "{oops",
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "nope/method"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "vqs_inspect", "arguments": {}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    ])
    assert [r.get("error", {}).get("code") for r in responses] == [
        None, -32700, -32601, -32602]
    assert len(responses) == 4  # init ok; the notification answered nothing


def test_inspect_call_matches_engine() -> None:
    from vqs.pipeline import inspect_report

    responses = _session(_open() + [json.dumps(
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
         "params": {"name": "vqs_inspect",
                    "arguments": {"report_dir": REPORT}}})])
    assert "error" not in responses[1]
    text = responses[1]["result"]["content"][0]["text"]
    assert json.loads(text) == inspect_report(REPORT)


def test_blocked_verdict_is_a_result_not_an_error(tmp_path: Path) -> None:
    responses = _session(_open() + [json.dumps(
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
         "params": {"name": "vqs_run_status",
                    "arguments": {"run_root": str(tmp_path),
                                  "run_id": "nope"}}})])
    assert "error" not in responses[1]
    assert "isError" not in responses[1]["result"]
    envelope = json.loads(responses[1]["result"]["content"][0]["text"])
    assert envelope["verdict"] == "blocked"
    assert envelope["tool"] == "vqs.run_status"


def test_review_call_parity_with_cli(tmp_path: Path, capsys) -> None:
    from vqs.cli import main as vqs_main

    run_root = str(tmp_path / "runs")
    responses = _session(_open() + [json.dumps(
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
         "params": {"name": "vqs_review",
                    "arguments": {"report_dir": REPORT,
                                  "run_root": run_root,
                                  "run_id": "mcp1"}}})])
    mcp = json.loads(responses[1]["result"]["content"][0]["text"])
    code = vqs_main(["review", REPORT, "--run-root", run_root,
                     "--run-id", "cli1"])
    cli = json.loads(capsys.readouterr().out)
    assert mcp["verdict"] == cli["verdict"]
    assert mcp["findings"] == cli["findings"]
    assert mcp["coverage"] == cli["coverage"]
    assert code == {"pass": 0, "fail": 1, "blocked": 2}[cli["verdict"]]


def test_server_main_rejects_argv(capsys) -> None:
    from vqs.mcp.server import main

    assert main(["--shell"]) == 2
    assert "no arguments" in capsys.readouterr().err


def test_visual_qa_mcp_compact_strips_duplicate_repair_plan_audit() -> None:
    modern_open = [
        json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18",
                               "capabilities": {},
                               "clientInfo": {"name": "test", "version": "1"}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    ]
    responses = _session(modern_open + [json.dumps(
        {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
         "params": {"name": "vqs_visual_qa",
                    "arguments": {"report_dir": REPORT}}})])
    assert "error" not in responses[1]
    payload = json.loads(responses[1]["result"]["content"][0]["text"])
    assert isinstance(payload.get("spacing_audit"), dict)
    plan = payload.get("spacing_repair_plan")
    assert isinstance(plan, dict)
    assert plan["audit"] is None
    assert plan["audit_ref"] == "spacing_audit"
