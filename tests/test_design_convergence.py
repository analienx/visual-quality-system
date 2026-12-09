"""Actual multi-pass source design repair and preservation of the best candidate."""
from __future__ import annotations

import json

import pytest

from tests.test_v041_stabilization import _single_page_report
from tests.test_wp59_spacing_repair import _visual
from vqs import design
from vqs.pbir import source_digest
from vqs.repair.rounds import compose_scalar_plans


def _fixture(tmp_path):
    rects=[(19,18,180,145),(229,24,186,145),(431,30,180,139),
           (19,191,180,139),(223,197,174,139),(423,197,180,139)]
    return _single_page_report(tmp_path,(650,450),
        {f"v{i}":_visual(f"v{i}",*r) for i,r in enumerate(rects)})


@pytest.mark.parametrize("reject_second",[False,True])
def test_actual_two_pass_geometry_keeps_best_original_bound_plan(tmp_path,monkeypatch,reject_second):
    report=_fixture(tmp_path)
    sha=source_digest(report)
    actual=design.repair_candidate

    def execute(*args,**kwargs):
        if reject_second and kwargs["run_id"]=="spacing-2":
            return {"verdict":"blocked","run_id":None}
        return actual(*args,**kwargs)

    monkeypatch.setattr(design,"repair_candidate",execute)
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct")
    assert result["outcome"]=="source_verified_candidate",result
    full=json.loads((out/"details.json").read_bytes())
    proof=full["spacing_repair"]
    accepted=proof["convergence"]["accepted_rounds"]
    assert accepted==(1 if reject_second else 2),proof["convergence"]
    assert proof["actual_layout_after"]==(7 if reject_second else 6)
    assert source_digest(report)==sha
    assert len(design._bytes(result))+1<=design.BUDGET
    from vqs.repair.execute import apply_plan
    plan=json.loads((out/result["details"]["plan"]).read_bytes())
    assert len(plan["operations"])==(2 if reject_second else 3)
    assert apply_plan(plan,str(report),str(tmp_path/"replay"))["verdict"]=="applied"
    assert source_digest(tmp_path/"replay")==result["details"]["candidate_sha256"]


def _op(old,new):
    return {"type":"spacing.adjust","selector":{"page":"p","visual":"v"},
            "path":["position","x"],"old":old,"value":new,"writes":["visual.json"],
            "reason":"fixture","basis":"advisory"}


def test_compose_uses_original_precondition_and_rejects_stale_chain():
    first={"operations":[_op(10,12)]}
    result=compose_scalar_plans(first,{"operations":[_op(12,14)]})
    assert result["operations"]==[_op(10,14)]
    assert first["operations"]==[_op(10,12)]
    assert not compose_scalar_plans(first,{"operations":[_op(12,10)]})["operations"]
    with pytest.raises(ValueError,match="conflicting"):
        compose_scalar_plans(first,{"operations":[_op(11,14)]})


def test_progress_rejects_equal_or_worsened_defects_even_if_count_drops():
    def audit(gaps):
        return {"fidelity_coverage":{},"status":"review_required","pages":[],
                "findings":[{"page_id":"p","visual_id":str(i),"category":"outer_layout",
                    "subtype":"tight_visual_gutter","severity":"review",
                    "measured_discrepancy":{"gap_px":gap,"min_gutter_px":12}}
                    for i,gap in enumerate(gaps)]}
    before=audit([8,10])
    assert design._source_progress(before,audit([8,10]))==(False,"no_measured_progress")
    assert design._source_progress(before,audit([2]))==(False,"source_regression")
    assert design._source_progress(before,audit([10]))==(True,None)
