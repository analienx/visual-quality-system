"""WP-46 independent review negatives: real decisions, privacy and wire parity."""
import json
import shutil
from pathlib import Path

import pytest

from vqs.cli import main
from vqs.compact_result import _displayable, _project, summarize_verified
from vqs.coordinator import run_workflow
from vqs.mcp import server
from vqs.mcp.schemas import OUTPUT_SCHEMA, RUN_SUMMARY_OUTPUT_SCHEMA, TOOL_SPECS
from vqs.pipeline import blocked_envelope
from vqs.result_store import canonical, read_result

ROOT = Path(__file__).resolve().parents[1]
CONTOSO = ROOT / "examples" / "contoso-retail" / "Contoso Retail.Report"
MINI = ROOT / "tests" / "powerbi" / "fixtures" / "mini_report"


@pytest.mark.parametrize(("typography", "expected"), [(False, 1), (True, 5)])
def test_real_contoso_owner_questions_are_available(tmp_path, typography, expected):
    """Previously every real owner decision collapsed into unsafe_display_fields."""
    config = ({"design_profile": {"policies": {"peer_typography_consistency": True}}}
              if typography else None)
    root = tmp_path / "runs"
    run = run_workflow(report_dir=str(CONTOSO), mode="propose", scope="static",
                       run_root=str(root), run_id="contoso", config=config)
    compact = summarize_verified(run, root)
    assert compact["status"] == "verified", compact["reason_code"]
    assert compact["result_ref"] == run["result_ref"]
    assert len(compact["needs_review"]) == compact["counts"]["needs_review"] == expected
    assert len(compact["decision_groups"]) == int(typography)
    assert all(q["options"] for q in compact["needs_review"])
    assert "private_details_required" not in json.dumps(compact)
    if typography:
        assert "pivotTable/grid.textSize" in json.dumps(compact)
    else:
        assert "Executive_overview/364c01f845a43686f504" in json.dumps(compact)


@pytest.mark.parametrize("value", [
    "pivotTable/grid.textSize", "card/labels.fontSize",
    "card/vco.title.fontSize", "clusteredBarChart/vco.title.fontSize",
    "card/vco.title.textSize",
    "1234567890abcdef1234/0123456789abcdef0123",
    "00000000000000000000/11111111111111111111",
    "Executive_overview/364c01f845a43686f504",
    "d9bc3b8f90439bcc/what-drives-sales",
    ("Executive_overview/364c01f845a43686f504 and "
     "d9bc3b8f90439bcc/what-drives-sales repeat the same insight grain: intentional?"),
    "move:card1:x:320", "move:card1:y:120", "size:10D",
])
def test_semantic_display_values_allowed(value):
    assert _displayable(value)


@pytest.mark.parametrize("value", [
    "/var/private/plan.json", "Open /var/private/plan.json",
    r"C:\Private\plan.json", "Open C:/Private/plan.json", "Open C:private.json",
    "~/documents/private.json", "../secret.txt", r"..\secret.txt",
    "file:///var/tmp/secret", "some/relative/secret.json",
    "Open C:", "C:", "path%2fprivate", "path%5Cprivate",
    "a\u2044b", "a\u2215b", "a\u29f8b",
    "pivotTable/grid.textSize/../private", "//server/private/secret",
    "/1234567890abcdef1234/0123456789abcdef0123",
    "../1234567890abcdef1234/0123456789abcdef0123",
    "folder/1234567890abcdef1234/0123456789abcdef0123",
    "1234567890abcdef1234/0123456789abcdef0123/secret",
    "1234567890abcdef1234/0123456789abcdef0123.json",
    "1234567890abcdef1234/0123456789abcdef0123%2fprivate",
    "1234567890abcdef1234/0123456789abcdef0123\\secret",
    "folder/card/vco.title.fontSize", "card/vco.title.fontSize/secret",
    "card/vco.title.fontSize%5csecret", "card/vco.title.fontSize.json",
    "card／vco.title.fontSize",
    "Open https://example.com/private", "Text \u202e disguised", "Text \u2066hidden",
    "bad\x1b[2J", "／var／private", "Open pivotTable/grid.textSize/secret",
])
def test_path_and_controls_never_become_display_fields(value):
    assert not _displayable(value)


def test_sealed_blocked_parent_with_unavailable_run_start_keeps_reference(tmp_path):
    """Missing runtime identity must not erase a verified parent result reference."""
    root = tmp_path / "runs"
    run = run_workflow(report_dir=str(CONTOSO), mode="propose", scope="static",
                       run_root=str(root), run_id="parent")
    payload = read_result(root / "parent")
    assert payload["envelope"]["summary"]["repair_triage"]["decision_source_sha256"]
    payload["identities"]["run_start"]["status"] = "blocked"
    compact = _project(payload, run["result_ref"])
    assert compact["status"] == "verified"
    assert compact["result_ref"] == run["result_ref"]
    assert compact["source_sha256"] is None
    assert compact["model_sha256"] is None
    assert compact["decision_source_sha256"]
    # A *verified* but conflicting source identity remains a hard refusal.
    payload["identities"]["run_start"]["status"] = "verified"
    payload["identities"]["run_start"]["source_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="unsupported"):
        _project(payload, run["result_ref"])


def test_preflight_has_distinct_reason_and_never_invents_a_receipt(tmp_path, capsys):
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{", encoding="utf-8")
    rc = main(["fix", str(CONTOSO), "--config", str(invalid),
               "--run-root", str(tmp_path / "runs")])
    result = json.loads(capsys.readouterr().out)
    assert rc == 2
    assert result["reason_code"] == "preflight_blocked"
    assert result["result_ref"] is None
    assert result["run_id"] is None
    # A sealed run whose reference is stripped is not a preflight error.
    run = run_workflow(facts={"rules": {}}, run_root=str(tmp_path / "runs"), run_id="sealed")
    legacy = {key: value for key, value in run.items() if key != "result_ref"}
    assert summarize_verified(legacy, tmp_path / "runs")["reason_code"] == "receipt_missing"
    assert summarize_verified(blocked_envelope("vqs.run", ["invalid config"]), tmp_path)[
        "reason_code"] == "preflight_blocked"


def test_modern_mcp_preflight_and_schema_are_consistent(tmp_path, monkeypatch):
    monkeypatch.setenv("VQS_MCP_TOOLS", "all")
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{", encoding="utf-8")
    meta = {server.VERSION_META: server.MODERN_VERSION,
            server.CAPABILITIES_META: {},
            "io.modelcontextprotocol/clientInfo": {"name": "wp46-test", "version": "1"}}
    listed = server.handle_message({"jsonrpc": "2.0", "id": 1,
                                    "method": "tools/list", "params": {"_meta": meta}})
    specifications = {spec["name"]: spec for spec in listed["result"]["tools"]}
    spec = specifications["vqs_run"]
    assert spec["outputSchema"] == RUN_SUMMARY_OUTPUT_SCHEMA
    assert "vqs.run-summary/2" in spec["description"]
    assert "status" in spec["outputSchema"]["required"]
    assert "result_ref" in spec["outputSchema"]["required"]
    assert spec["outputSchema"]["properties"]["result_ref"]["properties"]["path"]["const"] == "result.json"
    assert specifications["vqs_repair"]["outputSchema"] == OUTPUT_SCHEMA
    request = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
               "params": {"name": "vqs_run", "_meta": meta,
                          "arguments": {"run_root": str(tmp_path / "runs"),
                                        "config_path": str(invalid)}}}
    response = server.handle_message(request)["result"]
    result = response["structuredContent"]
    assert json.loads(response["content"][0]["text"]) == result
    assert result["schema"] == RUN_SUMMARY_OUTPUT_SCHEMA["properties"]["schema"]["const"]
    assert set(result) == set(RUN_SUMMARY_OUTPUT_SCHEMA["required"])
    assert result["reason_code"] == "preflight_blocked"
    assert result["result_ref"] is None
    assert result["verdict"] == "blocked"
    # Legacy clients retain the full-envelope response and no output schema.
    legacy = {"initialized": True, "notified": True, "protocolVersion": "2024-11-05"}
    listing = server.handle_message({"jsonrpc": "2.0", "id": 3,
                                     "method": "tools/list", "params": {}}, legacy)
    assert "outputSchema" not in next(s for s in listing["result"]["tools"]
                                      if s["name"] == "vqs_run")
    assert any(s["name"] == "vqs_run" and s["outputSchema"] == RUN_SUMMARY_OUTPUT_SCHEMA
               for s in TOOL_SPECS)


def test_94_byte_parent_can_adopt_sealed_child_over_96_bytes(tmp_path):
    """Test child-ID projection independently of the OS's absolute path limit.

    The private repair is genuinely executed and sealed under a short ID.
    Swapping only the child ID in a verified in-memory receipt isolates the
    compact projection's 96-byte bug, rather than asking Windows to create
    a >260-character path in pytest's nested temporary directory.
    """
    report = tmp_path / "Overlap.Report"
    shutil.copytree(MINI, report)
    rel = Path("definition/pages/P1/visuals/slicerb/visual.json")
    source = report / rel
    doc = json.loads(source.read_text(encoding="utf-8"))
    doc["position"]["x"] = 900
    source.write_bytes(canonical(doc))
    root = tmp_path / "runs"
    run = run_workflow(report_dir=str(report), mode="repair", scope="static",
                       run_root=str(root), run_id="short", authoring_backend="direct")
    assert run["verdict"] == "pass", run.get("blocked_reasons")
    assert summarize_verified(run, root)["adopt"] is not None
    payload = read_result(root / "short")
    parent = "q" * 94
    child = next(entry for entry in payload["child_runs"] if entry["stage"] == "repair")
    child["run_id"] = parent + "-repair"
    compact = _project(payload, run["result_ref"])
    assert compact["status"] == "verified"
    assert compact["adopt"] == {"tool": "vqs_promote", "run_id": parent + "-repair",
                                "scope": "static", "owner_approval_required": True}
    assert len(compact["adopt"]["run_id"].encode("utf-8")) > 96

def test_sealed_desktop_blocked_run_keeps_real_verified_reference(tmp_path):
    """Regression from independent #177 review: scope blocked, receipt still real."""
    root = tmp_path / "runs"
    run = run_workflow(report_dir=str(CONTOSO), mode="propose", scope="desktop",
                       run_root=str(root), run_id="desktop-propose")
    assert run["verdict"] == "blocked"
    assert run["result_ref"]["path"] == "result.json"
    compact = summarize_verified(run, root)
    assert compact["status"] == "verified"
    assert compact["verdict"] == "blocked"
    assert compact["result_ref"] == run["result_ref"]
    assert compact["reason_code"] is None
    assert compact["counts"]["needs_review"] >= 1


def _pbir_semantic_decisions() -> list[dict]:
    """Real PBIR grammar, with the two identifier forms missed by WP-46 review."""
    return [
        {"status": "needs_owner_decision", "decision_id": "dec-vco-title",
         "check": "typography.format_declaration_consistency",
         "cohort": "card/vco.title.fontSize",
         "question": "Which size should every visual in cohort card/vco.title.fontSize use?",
         "options": [
             {"id": "size:12D",
              "label": "Use 12 for all 2 visuals in card/vco.title.fontSize",
              "effect": "apply"}]},
        {"status": "needs_owner_decision", "decision_id": "dec-hex-pair",
         "check": "insight.no_cross_page_duplicate_grain",
         "question": ("1234567890abcdef1234/0123456789abcdef0123 and "
                      "00000000000000000000/11111111111111111111 duplicate the grain?"),
         "options": [{"id": "defer", "label": "Keep these visuals for later review",
                      "effect": "defer"}]},
    ]


def test_pbir_vco_and_hex_pairs_survive_complete_compact_projection(tmp_path):
    """Both genuine PBIR formats must remain readable in a sealed-result projection."""
    root = tmp_path / "runs"
    run = run_workflow(facts={"rules": {}}, run_root=str(root), run_id="pbir")
    payload = read_result(root / "pbir")
    payload["envelope"]["summary"]["repair_triage"]["decisions"] = _pbir_semantic_decisions()
    compact = _project(payload, run["result_ref"])
    assert compact["status"] == "verified", compact["reason_code"]
    assert compact["result_ref"] == run["result_ref"]
    assert compact["counts"]["needs_review"] == 2
    assert compact["counts"]["decision_groups"] == 0
    assert compact["needs_review"][0]["question"].endswith("card/vco.title.fontSize use?")
    assert "1234567890abcdef1234/0123456789abcdef0123" in compact[
        "needs_review"][1]["question"]


@pytest.mark.parametrize("private_path", [
    "card/vco.title.fontSize/../private.json",
    "1234567890abcdef1234/0123456789abcdef0123/private.json",
    "C:/private/1234567890abcdef1234/0123456789abcdef0123",
    "card／vco.title.fontSize",
])
def test_pbir_semantic_tokens_do_not_whitelist_embedded_paths(tmp_path, private_path):
    root = tmp_path / "runs"
    run = run_workflow(facts={"rules": {}}, run_root=str(root), run_id="pbir")
    payload = read_result(root / "pbir")
    payload["envelope"]["summary"]["repair_triage"]["decisions"] = _pbir_semantic_decisions()
    payload["envelope"]["summary"]["repair_triage"]["decisions"][1]["question"] = private_path
    compact = _project(payload, run["result_ref"])
    assert compact["status"] == "private_details_required"
    assert compact["reason_code"] == "unsafe_display_fields"
    assert compact["result_ref"] == run["result_ref"]
    assert compact["counts"]["needs_review"] == 2
    assert compact["needs_review"] == []
    assert compact["decision_groups"] == []
    assert compact["adopt"] is None
    assert private_path not in json.dumps(compact, ensure_ascii=False)
