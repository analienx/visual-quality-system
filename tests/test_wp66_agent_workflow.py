"""End-to-end default agent workflow controls, not native acceptance."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_v041_stabilization import _single_page_report
from tests.test_wp59_spacing_repair import _visual
from vqs.cli import main
from vqs.coordinator import run_workflow
from vqs.pbir import source_digest
from vqs.visual.spacing_audit import audit_report_spacing


def _report(root, delta=6):
    return _single_page_report(root, (280, 300), {
        "a": _visual("a", 20, 20, 100, 100),
        "b": _visual("b", 144, 20, 100, 100 + delta),
    })


def _stages(result):
    return {entry["stage"]: entry for entry in result["stages"]}


def test_static_propose_uses_verified_spacing_solver(tmp_path):
    report = _report(tmp_path)
    sha = source_digest(report)
    result = run_workflow(report_dir=str(report), mode="propose", scope="static",
                          authoring_backend="direct", run_root=str(tmp_path/"runs"))
    assert result["verdict"] == "pass"
    assert result["outcome"] == "proposal_ready"
    assert result["plan"]["operations"][0]["value"] == 106
    assert _stages(result)["repair"]["status"] == "not_run"
    assert source_digest(report) == sha


def test_default_fix_produces_verified_spacing_candidate_and_compact_receipt(tmp_path, capsys):
    report = _report(tmp_path)
    sha = source_digest(report)
    root = tmp_path/"runs"
    out = tmp_path/"full.json"
    code = main(["fix", str(report), "--authoring-backend", "direct",
                 "--run-root", str(root), "--run-id", "agent-fix", "--report-out", str(out)])
    compact = json.loads(capsys.readouterr().out)
    result = json.loads(out.read_text(encoding="utf-8"))
    assert code == 0, result
    assert compact["status"] == "verified" and compact["counts"]["changes"] == 1
    assert compact["result_ref"] == result["result_ref"]
    assert result["summary"]["visual_qa"]["geometry_guard"]["status"] == "pass"
    assert result["summary"]["visual_acceptance"]["status"] == "not_run"
    assert _stages(result)["baseline_capture"]["status"] == "not_run"
    candidate = Path(result["summary"]["candidate"])
    assert audit_report_spacing(candidate)["finding_count"] == 0
    assert source_digest(report) == sha
    assert audit_report_spacing(report)["status"] != "clean"
    assert len(compact["changes"]["files"]) == 1


def test_clean_static_fix_is_idempotent_no_candidate(tmp_path):
    report = _report(tmp_path, delta=0)
    sha = source_digest(report)
    result = run_workflow(report_dir=str(report), mode="repair", scope="static",
                          authoring_backend="direct", run_root=str(tmp_path/"runs"))
    assert result["verdict"] == "pass", result
    assert result["summary"]["candidate"] is None
    assert _stages(result)["repair"]["status"] == "not_run"
    assert result["summary"]["visual_acceptance"]["status"] == "not_run"
    assert source_digest(report) == sha


def test_static_actual_candidate_regression_is_not_accepted(tmp_path):
    report = _report(tmp_path, delta=0)
    sha = source_digest(report)
    rel = "definition/pages/P1/visuals/b/visual.json"
    plan = {"schema": "vqs.repair-plan/1", "operations": [{
        "type": "chart.resize", "selector": {"page":"P1","visual":"b"},
        "path": ["position","height"], "old":100, "value":106,
        "writes":[rel], "reason":"synthetic new edge drift"}],
        "write_targets":[rel], "rollback":{"strategy":"discard_disposable_candidate","original_unchanged":True}}
    path=tmp_path/"plan.json"
    path.write_text(json.dumps(plan),encoding="utf-8")
    result=run_workflow(report_dir=str(report),mode="repair",scope="static",
                        authoring_backend="direct",plan_path=str(path),run_root=str(tmp_path/"runs"))
    assert _stages(result)["verify"]["status"] == "pass"
    assert result["summary"]["visual_qa"]["geometry_guard"]["status"] == "fail"
    assert result["summary"]["acceptance"] is False
    assert result["verdict"] == "fail"
    assert source_digest(report) == sha


def test_preflight_report_out_preserves_exact_private_reason(tmp_path,capsys):
    bad=tmp_path/"bad.json"
    bad.write_text("{",encoding="utf-8")
    report=_report(tmp_path)
    out=tmp_path/"private.json"
    rc=main(["fix",str(report),"--config",str(bad),"--run-root",str(tmp_path/"runs"),
             "--report-out",str(out)])
    compact=json.loads(capsys.readouterr().out)
    assert rc == 2 and compact["reason_code"]=="preflight_blocked"
    full=json.loads(out.read_text(encoding="utf-8"))
    assert full["blocked_reasons"]
    assert full["verdict"]=="blocked"
    assert compact["result_ref"] is None


@pytest.mark.parametrize("where", ["existing","inside-source","missing-parent"])
def test_report_out_refuses_overwrite_or_source_write_before_run(tmp_path,capsys,where):
    report=_report(tmp_path)
    before=source_digest(report)
    if where=="existing":
        target=tmp_path/"existing.json"
        target.write_text("KEEP",encoding="utf-8")
    elif where=="inside-source":
        target=report/"new-private-evidence.json"
    else:
        target=tmp_path/"missing"/"result.json"
    root=tmp_path/"runs"
    rc=main(["fix",str(report),"--authoring-backend","direct","--run-root",str(root),
             "--run-id","must-not-run","--report-out",str(target)])
    assert rc==2
    assert not (root/"must-not-run").exists()
    assert source_digest(report)==before
    assert target.read_text(encoding="utf-8")=="KEEP" if where=="existing" else not target.exists()
    assert json.loads(capsys.readouterr().out)["verdict"]=="blocked"


def test_export_race_preserves_completed_receipt(tmp_path, capsys, monkeypatch):
    from vqs import coordinator
    report = _report(tmp_path)
    out = tmp_path / "private.json"
    actual = coordinator.run_workflow

    def race(**kwargs):
        result = actual(**kwargs)
        out.write_text("KEEP", encoding="utf-8")
        return result

    monkeypatch.setattr(coordinator, "run_workflow", race)
    rc = main(["fix", str(report), "--authoring-backend", "direct",
               "--run-root", str(tmp_path / "runs"), "--run-id", "race",
               "--report-out", str(out)])
    captured = capsys.readouterr()
    compact = json.loads(captured.out)
    assert rc == 2
    assert compact["status"] == "verified" and compact["verdict"] == "pass"
    assert compact["result_ref"] is not None
    assert out.read_text(encoding="utf-8") == "KEEP"
    assert "private report export failed" in captured.err
