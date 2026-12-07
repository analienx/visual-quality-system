"""One invocation, one source composition, no stale plan or fidelity promotion."""
from __future__ import annotations

import json

import pytest

from tests.test_visual_qa_benchmark import _make_defective_spacing_report
from vqs import pbir
from vqs.repair import spacing_repair as repair
from vqs.visual import qa_orchestrator as qa
from vqs.visual.spacing_audit import audit_report_spacing


def _count_reads(monkeypatch):
    calls = []
    real = pbir.read_report_files

    def counted(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(pbir, "read_report_files", counted)
    # Older orchestrator imports the reader by name.
    if hasattr(qa, "read_report_files"):
        monkeypatch.setattr(qa, "read_report_files", counted)
    return calls


def test_standalone_planner_reads_composition_once(tmp_path, monkeypatch):
    report = _make_defective_spacing_report(tmp_path)
    calls = _count_reads(monkeypatch)
    plan = repair.build_spacing_plan(report)
    assert plan["verification"]["net_improvement_verified"]
    assert len(calls) == 1


@pytest.mark.parametrize("overrides", [False, True])
def test_qa_reuses_composition_preserving_source_only_plan(tmp_path, monkeypatch, overrides):
    report = _make_defective_spacing_report(tmp_path)
    kwargs = ({"data_bounds": {("p1", "ch1"): {"min": 0, "max": 80}},
               "measure_formats": {"Sales.Revenue": "0.0%"}}
              if overrides else {})
    expected_audit = audit_report_spacing(report, **kwargs)
    expected_plan = repair.build_spacing_plan(report)
    calls = _count_reads(monkeypatch)
    result = qa.run_visual_qa(report, **kwargs)
    assert result["spacing_audit"] == expected_audit
    assert result["spacing_repair_plan"] == expected_plan
    assert result["spacing_repair_plan"]["audit"] is not result["spacing_audit"]
    assert result["spacing_repair_plan"]["audit"]["fidelity_coverage"]["measure_formats_source"] == "tmdl_local_model"
    if overrides:
        assert result["spacing_audit"]["fidelity_coverage"]["measure_formats_source"] == "explicit"
    # One capture-plan inventory plus one spacing/composition read.
    assert len(calls) == 2


def _move(report):
    path = report / "definition/pages/p1/visuals/c1/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["position"]["x"] += 1
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_standalone_plan_rejects_source_change_during_read(tmp_path, monkeypatch):
    report = _make_defective_spacing_report(tmp_path)
    real = pbir.read_report_files

    def mutate(path):
        found = real(path)
        _move(report)
        return found

    monkeypatch.setattr(pbir, "read_report_files", mutate)
    with pytest.raises(ValueError, match="source changed"):
        repair.build_spacing_plan(report)


def test_qa_rejects_source_change_during_analysis(tmp_path, monkeypatch):
    report = _make_defective_spacing_report(tmp_path)
    real = qa.unify_findings

    def mutate(**kwargs):
        result = real(**kwargs)
        _move(report)
        return result

    monkeypatch.setattr(qa, "unify_findings", mutate)
    with pytest.raises(ValueError, match="source changed"):
        qa.run_visual_qa(report)


def test_qa_source_revision_not_reused_across_calls(tmp_path):
    report = _make_defective_spacing_report(tmp_path)
    one = qa.run_visual_qa(report)
    _move(report)
    two = qa.run_visual_qa(report)
    assert one["source_sha256"] != two["source_sha256"]
    assert two["spacing_repair_plan"] == repair.build_spacing_plan(report)


def test_rendered_intersection_uses_same_composition(tmp_path, monkeypatch):
    from tests.test_visual_regions import _scene_bundle
    from vqs.visual import composition

    report, bundle = _scene_bundle(tmp_path, extra={
        "v2": {"x": 40, "y": 30, "width": 80, "height": 60, "z": 6},
    })
    real = composition.composition_facts
    calls = []

    def spy(found):
        calls.append(found)
        return real(found)

    monkeypatch.setattr(composition, "composition_facts", spy)
    result = qa.run_visual_qa(report, bundle_dir=bundle)
    assert len(calls) == 1
    assert result["intersection_audit"]["intersections"]
    assert result["coverage"]["bundle_evidence_mode"] == "historical_bundle_only"
    assert result["coverage"]["visual_acceptance"] == "blocked"


def test_changed_source_is_refused_before_any_review(tmp_path, monkeypatch):
    from tests.test_visual_regions import _scene_bundle

    report, bundle = _scene_bundle(tmp_path)
    real = qa._read_composition
    calls = []

    class Reviewer:
        def review(self, *_args, **_kwargs):
            calls.append(True)
            raise AssertionError("source changed; reviewer must not be called")

    def mutate(path):
        result = real(path)
        doc_path = report / "definition/pages/p1/visuals/v1/visual.json"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["position"]["x"] += 1
        doc_path.write_text(json.dumps(doc), encoding="utf-8")
        return result

    monkeypatch.setattr(qa, "_read_composition", mutate)
    with pytest.raises(ValueError, match="source changed"):
        qa.run_visual_qa(report, bundle_dir=bundle, page_reviewer=Reviewer())
    assert not calls


def test_audit_report_spacing_refuses_mid_audit_source_change(tmp_path, monkeypatch):
    from vqs.visual import spacing_audit as sa

    report = _make_defective_spacing_report(tmp_path)
    doc_path = next(report.rglob("visual.json"))
    real = sa._read_composition

    def mutate(path):
        pages = real(path)
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["position"]["x"] += 1
        doc_path.write_text(json.dumps(doc), encoding="utf-8")
        return pages

    monkeypatch.setattr(sa, "_read_composition", mutate)
    with pytest.raises(ValueError, match="report changed during spacing audit"):
        sa.audit_report_spacing(report)
