"""CLI and modern MCP expose only verified, path-free compact receipts."""
import json
import shutil
from pathlib import Path

import pytest

from vqs import coordinator
from vqs.cli import main
from vqs.compact_result import SCHEMA, _hash, _project, summarize_verified
from vqs.mcp import server
from vqs.result_store import canonical, read_result

FIXTURE = Path(__file__).parent / "powerbi/fixtures/mini_report"


def _facts_run(root):
    facts = {"rules": {"layout.no_visual_overlap": {"visuals": []}}}
    run = coordinator.run_workflow(facts=facts, run_root=str(root), run_id="facts")
    return facts, run


def _call(root):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "vqs_run", "arguments": {"run_root": str(root), "run_id": "facts",
                                          "facts": {"rules": {}}}}}


def test_cli_and_modern_mcp_project_same_sealed_receipt(tmp_path, monkeypatch, capsys):
    facts, envelope = _facts_run(tmp_path)
    source = tmp_path / "facts.json"
    source.write_text(json.dumps(facts), encoding="utf-8")
    monkeypatch.setattr(coordinator, "run_workflow", lambda **_: envelope)
    argv = ["run", "--facts", str(source), "--run-root", str(tmp_path)]
    assert main([*argv, "--summary"]) == {"pass": 0, "fail": 1, "blocked": 2}[envelope["verdict"]]
    projected = json.loads(capsys.readouterr().out)
    assert projected["schema"] == SCHEMA and projected["status"] == "verified"
    assert projected["result_ref"] == envelope["result_ref"]
    assert "run_dir" not in projected and "provenance" not in projected
    legacy = {"initialized": True, "notified": True, "protocolVersion": "2024-11-05"}
    request = _call(tmp_path)
    request["params"]["_meta"] = {server.VERSION_META: server.MODERN_VERSION,
        server.CAPABILITIES_META: {}, "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"}}
    result = server.handle_message(request)["result"]
    assert result["structuredContent"] == projected
    assert json.loads(result["content"][0]["text"]) == projected
    original = server.handle_message(_call(tmp_path), legacy)["result"]
    assert json.loads(original["content"][0]["text"]) == envelope


def test_missing_and_mismatched_receipts_fail_closed(tmp_path):
    _, envelope = _facts_run(tmp_path)
    old = {key: value for key, value in envelope.items() if key != "result_ref"}
    assert summarize_verified(old, tmp_path)["reason_code"] == "receipt_missing"
    claim = {**envelope, "result_ref": {**envelope["result_ref"], "sha256": "a" * 64}}
    assert summarize_verified(claim, tmp_path)["reason_code"] == "receipt_unverifiable"
    receipt = tmp_path / "facts/result.json"
    receipt.write_bytes(receipt.read_bytes() + b"\n")
    result = summarize_verified(envelope, tmp_path)
    assert result["verdict"] == "blocked" and result["result_ref"] is None
    assert result["changes"]["files"] == [] and result["adopt"] is None


@pytest.mark.parametrize(("label", "status"), [
    ("Choose the declared size", "verified"),
    ("Open C:\\Private\\plan.json", "private_details_required"),
    ("Open /var/private/plan.json", "private_details_required"),
    ("Option \u202e disguised", "private_details_required"),
    ("A" * 6500, "compact_overflow"),
])
def test_question_is_complete_or_private_receipt_is_referenced(tmp_path, label, status):
    _, envelope = _facts_run(tmp_path)
    payload = read_result(tmp_path / "facts")
    question = {"status": "needs_owner_decision", "decision_id": "dec-test", "check": "check",
                "question": "Which setting should apply?",
                "options": [{"id": "size:10D", "label": label, "effect": "apply"}]}
    payload["envelope"]["summary"]["repair_triage"]["decisions"] = [question]
    result = _project(payload, envelope["result_ref"])
    assert result["status"] == status
    assert result["result_ref"] == envelope["result_ref"]
    assert result["counts"]["needs_review"] == 1
    assert result["digests"]["needs_review"] == _hash([{key: value for key, value in question.items()
                                                        if key != "status"}])
    if status == "verified":
        assert result["needs_review"][0]["options"][0]["label"] == label
    else:
        assert result["verdict"] == "blocked" and result["needs_review"] == [] and result["adopt"] is None
        assert label not in json.dumps(result, ensure_ascii=False)


def test_verified_opaque_changes_and_drift_refusal(tmp_path):
    report = tmp_path / "Overlap.Report"
    shutil.copytree(FIXTURE, report)
    rel = Path("definition/pages/P1/visuals/slicerb/visual.json")
    source = report / rel
    doc = json.loads(source.read_bytes())
    doc["position"]["x"] = 900
    source.write_bytes(canonical(doc))
    root = tmp_path / "runs"
    envelope = coordinator.run_workflow(report_dir=str(report), mode="repair", authoring_backend="direct",
                                        run_root=str(root), run_id="overlap")
    projected = summarize_verified(envelope, root)
    assert projected["status"] == "verified"
    (change,) = projected["changes"]["files"]
    assert set(change) == {"change_id", "kind", "before_sha256", "after_sha256", "json_change_count"}
    assert change["json_change_count"] == 1 and change["kind"] == "modify"
    (edit,) = projected["changes"]["edits"]
    assert projected["changes"]["edits_omitted"] == 0
    assert (edit["page"], edit["visual"], edit["property"]) == ("P1", "slicerb", "position.x")
    assert edit["from"] != edit["to"] and edit["from"] != "(not shown)"
    assert rel.as_posix() not in json.dumps(projected)
    assert projected["source_sha256"]
    payload = read_result(root / "overlap", current=True)
    payload["envelope"]["scope"] = "desktop"
    assert _project(payload, envelope["result_ref"])["adopt"] is None
    candidate = Path(envelope["summary"]["candidate"]) / rel
    candidate.write_bytes(candidate.read_bytes() + b"\n")
    blocked = summarize_verified(envelope, root)
    assert blocked["reason_code"] == "receipt_unverifiable" and blocked["adopt"] is None


def test_edit_rows_hide_path_like_values_and_cap_per_file():
    from vqs.compact_result import _edits

    item = {"path": "definition/pages/P1/visuals/v1/visual.json", "json_changes": [
        {"pointer": f"/visual/objects/title/0/properties/text{i}/expr/Literal/Value",
         "before": {"present": True, "value": "'C:/private/data.csv'"},
         "after": {"present": False}} for i in range(20)]}
    rows = _edits(item)
    assert len(rows) == 20
    assert rows[0] == {"page": "P1", "visual": "v1", "property": "objects.title.text0",
                       "from": "(not shown)", "to": "(removed)"}
    # A non-visual file keeps its property rows but names no page or visual.
    assert _edits({"path": "definition/report.json", "json_changes": item["json_changes"][:1]})[0]["page"] is None


def test_many_edits_are_trimmed_to_budget_not_overflowed(tmp_path):
    from vqs.agent_summary import COMPACT_BUDGET_BYTES, _compact_bytes

    report = tmp_path / "Overlap.Report"
    shutil.copytree(FIXTURE, report)
    rel = Path("definition/pages/P1/visuals/slicerb/visual.json")
    doc = json.loads((report / rel).read_bytes())
    doc["position"]["x"] = 900
    (report / rel).write_bytes(canonical(doc))
    root = tmp_path / "runs"
    envelope = coordinator.run_workflow(report_dir=str(report), mode="repair", authoring_backend="direct",
                                        run_root=str(root), run_id="overlap")
    payload = read_result(root / "overlap", current=True)
    payload["changes"]["files"] = [
        dict(payload["changes"]["files"][0], path=f"definition/pages/P{n}/visuals/v{n}/visual.json",
             json_changes=[{"pointer": f"/position/k{i:02d}", "before": {"present": True, "value": i},
                            "after": {"present": True, "value": i + 1}} for i in range(12)])
        for n in range(5)]
    projected = _project(payload, envelope["result_ref"])
    assert projected["status"] == "verified"
    assert _compact_bytes(projected) <= COMPACT_BUDGET_BYTES
    assert projected["changes"]["edits_omitted"] > 0
    assert len(projected["changes"]["edits"]) + projected["changes"]["edits_omitted"] == 60


def test_consistency_counts_whole_report_findings_and_fails_soft(tmp_path, monkeypatch):
    from vqs import coordinator, xray

    assert coordinator._consistency({}) is None  # facts-only run: nothing measured
    report = tmp_path / "r.Report"
    report.mkdir()
    monkeypatch.setattr(xray, "xray_report", lambda path: {"status": "ok", "findings": [
        {"severity": "review"}, {"severity": "review"}, {"severity": "advisory"}]})
    assert coordinator._consistency({"report_dir": str(report)}) == {
        "subject": "original", "status": "measured", "review": 2, "advisory": 1}
    assert coordinator._consistency({"candidate": str(report), "report_dir": "x"})["subject"] == "candidate"

    def boom(path):
        raise ValueError("unreadable")
    monkeypatch.setattr(xray, "xray_report", boom)
    # An unmeasurable report is unknown, never a clean zero.
    assert coordinator._consistency({"report_dir": str(report)})["status"] == "unknown"

