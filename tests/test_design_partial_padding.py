"""One refused page-local padding batch must not discard other proven batches."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from tests.test_design_padding import _fixture
from vqs import design
from vqs.pbir import source_digest
from vqs.repair.execute import apply_plan


def _two_pages(tmp_path):
    report = _fixture(tmp_path)
    root = report / "definition/pages"
    shutil.copytree(root/"P1",root/"P2")
    path = root/"P2/page.json"
    page = json.loads(path.read_text(encoding="utf-8-sig"))
    page.update(name="P2",displayName="P2")
    path.write_text(json.dumps(page),encoding="utf-8")
    for path in (root/"P2/visuals").glob("*/visual.json"):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        doc["position"]["y"] += 40
        path.write_text(json.dumps(doc),encoding="utf-8")
    index = root/"pages.json"
    doc = json.loads(index.read_text(encoding="utf-8-sig"))
    doc["pageOrder"] = ["P1","P2"]
    index.write_text(json.dumps(doc),encoding="utf-8")
    return report


def test_padding_only_metadata_refusal_preserves_other_page(tmp_path,monkeypatch):
    report = _two_pages(tmp_path)
    sha = source_digest(report)
    calls = []

    def refuse_first(plan_path,original,candidate,**kwargs):
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        calls.append(plan)
        if len(calls)==1:
            assert {op["selector"]["page"] for op in plan["operations"]} == {"P1","P2"}
            idx = next(i for i,op in enumerate(plan["operations"]) if op["selector"]["page"]=="P1")
            return {"verdict":"blocked","run_id":None,
                    "metadata_gate":{"status":"blocked","operation_index":idx}}
        assert all(op["selector"]["page"]=="P2" for op in plan["operations"])
        # Isolate the pre-candidate Microsoft metadata refusal in this
        # routing test; use the actual typed executor for the retained batch.
        # The installed Microsoft pipeline has separate authoring tests.
        applied = apply_plan(plan,original,candidate)
        assert applied["verdict"]=="applied", applied
        return {"verdict":"pass"}

    monkeypatch.setattr(design,"repair_candidate",refuse_first)
    monkeypatch.setattr(design,"verify_candidate",lambda **kwargs: {"verdict":"pass"})
    out = tmp_path/"private"
    result = design.probe(report,out,repair=True,backend="direct")
    assert len(calls)==2
    assert result["outcome"]=="source_verified_candidate"
    assert result["spacing"]["actual_layout_after"]==result["spacing"]["predicted_after"]
    assert result["spacing"]["actual_layout_after"] < result["spacing"]["layout_findings_before"]
    assert result["spacing"]["affected_pages"]==["P2"]
    assert result["spacing"]["held"]>=1
    assert result["details"]["plan"]=="partial-padding-plan.json"
    assert source_digest(report)==sha
    candidate=out/result["details"]["candidate"]
    rel="definition/pages/P1/visuals/a/visual.json"
    assert (candidate/rel).read_bytes()==(report/rel).read_bytes()
    rel="definition/pages/P2/visuals/a/visual.json"
    assert (candidate/rel).read_bytes()!=(report/rel).read_bytes()
    from vqs.visual.spacing_audit import audit_report_spacing
    residual = [f for f in audit_report_spacing(candidate)["findings"]
                if f["subtype"]=="peer_padding_inconsistency"]
    assert {f["page_id"] for f in residual}=={"P1"}


def test_local_peer_majority_not_cancelled_by_duplicate_template_outlier(tmp_path):
    from vqs.repair.padding_repair import build_design_plan

    report = _two_pages(tmp_path)
    for path in (report/"definition/pages/P2/visuals").glob("*/visual.json"):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        doc["position"]["y"] -= 40
        path.write_text(json.dumps(doc),encoding="utf-8")
    ops = build_design_plan(report)["plan"]["operations"]
    assert {op["selector"]["page"] for op in ops} == {"P1","P2"}
    assert len(ops)==4
    assert all(op["type"]=="container.padding.set" for op in ops)
