"""Native container padding, exact source preconditions and combined design repair."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tests.test_wp66_agent_workflow import _report
from vqs.pbir import source_digest
from vqs.powerbi.author import compile as metadata_gate
from vqs.repair.allowlist import validate_plan
from vqs.repair.execute import apply_plan
from vqs.repair.padding_repair import build_design_plan
from vqs.repair.recipes import RecipeError, bind_operation
from vqs.repair.spacing_repair import compare_candidate_layout
from vqs.visual.spacing_audit import audit_report_spacing

REL = "definition/pages/P1/visuals/a/visual.json"
SIDES = ("top", "right", "bottom", "left")


def _pad(values):
    return [{"properties": {side: {"expr": {"Literal": {"Value": f"{value}D"}}}
                            for side, value in zip(SIDES, values, strict=True)}}]


def _fixture(tmp_path):
    report = _report(tmp_path, delta=0)
    # Three matching native peers with a clear 12px source style, two reference
    # containers and one explicit outlier. All edits are on disposable fixtures.
    folder = report / "definition/pages/P1"
    page_file = folder / "page.json"
    page = json.loads(page_file.read_text(encoding="utf-8-sig"))
    page["width"] = 450
    page_file.write_text(json.dumps(page), encoding="utf-8")
    a = json.loads((report/REL).read_text(encoding="utf-8-sig"))
    for name, x, padding in (("a",20,(2,12,12,30)), ("b",152,(12,12,12,12)), ("c",284,(12,12,12,12))):
        doc = copy.deepcopy(a)
        doc["name"] = name
        doc["position"].update(x=x, y=20, width=120, height=100)
        doc["visual"]["visualType"] = "card"
        doc["visual"].setdefault("visualContainerObjects", {})["padding"] = _pad(padding)
        dst = folder/"visuals"/name/"visual.json"
        dst.parent.mkdir(exist_ok=True, parents=True)
        dst.write_text(json.dumps(doc), encoding="utf-8")
    return report


def _operation(side="top", old="2D", value="12D"):
    return {"type": "container.padding.set", "selector": {"page":"P1","visual":"a"},
            "path": ["visual","visualContainerObjects","padding",0,"properties",
                     side,"expr","Literal","Value"],
            "old": old, "value": value, "writes": [REL], "basis": "advisory"}


def test_combined_design_plan_repairs_native_padding(tmp_path):
    report = _fixture(tmp_path)
    before = source_digest(report)
    built = build_design_plan(report)
    ops = built["plan"]["operations"]
    assert {op["path"][5] for op in ops if op["type"]=="container.padding.set"} == {"top","left"}, built
    assert built["verification"]["net_improvement_verified"]
    assert built["verification"]["after_layout_finding_count"] < built["verification"]["before_layout_finding_count"]
    candidate = tmp_path/"candidate"
    result = apply_plan(built["plan"],str(report),str(candidate))
    assert result["verdict"]=="applied",result
    assert source_digest(report)==before
    after = source_digest(candidate)
    guard=compare_candidate_layout(report,candidate,baseline_sha256=before,
                                   candidate_sha256=after,touched_pages={"P1"})
    assert guard["status"]=="pass",guard
    assert not any(f["subtype"]=="peer_padding_inconsistency"
                   for f in audit_report_spacing(candidate)["findings"])
    actual=json.loads((candidate/REL).read_text(encoding="utf-8-sig"))
    assert actual["visual"]["visualContainerObjects"]["padding"]==_pad((12,12,12,12))


@pytest.mark.parametrize("kind", ["selector","conditional","ambiguous","missing","custom",
                                  "wrong_path","wrong_old","bool","raw","negative","too_large","crowded"])
def test_padding_recipe_refuses_unsafe_source_or_literal(tmp_path,kind):
    report=_fixture(tmp_path)
    doc=json.loads((report/REL).read_text(encoding="utf-8-sig"))
    op=_operation()
    entries=doc["visual"]["visualContainerObjects"]["padding"]
    if kind=="selector":
        entries[0]["selector"]={"id":"x"}
    elif kind=="conditional":
        entries[0]["properties"]["top"]={"expr":{"Conditional":{}}}
    elif kind=="ambiguous":
        entries.append(copy.deepcopy(entries[0]))
    elif kind=="missing":
        del entries[0]["properties"]["right"]
    elif kind=="custom":
        doc["visual"]["visualType"]="myCustomChart"
    elif kind=="wrong_path":
        op["path"][1]="objects"
    elif kind=="wrong_old":
        op["old"]="4D"
    elif kind=="bool":
        op["value"]=True
    elif kind=="raw":
        op["value"]=12
    elif kind=="negative":
        op["value"]="-1D"
    elif kind=="too_large":
        op["value"]="65D"
    else:
        doc["position"]["height"]=35
    with pytest.raises(RecipeError):
        bind_operation(op,doc)


def test_no_majority_does_not_invent_padding(tmp_path):
    report=_fixture(tmp_path)
    file=report/"definition/pages/P1/visuals/c/visual.json"
    doc=json.loads(file.read_text(encoding="utf-8-sig"))
    doc["visual"]["visualContainerObjects"]["padding"]=_pad((16,16,16,16))
    file.write_text(json.dumps(doc),encoding="utf-8")
    built=build_design_plan(report)
    assert not any(op["type"]=="container.padding.set" for op in built["plan"]["operations"])


def test_padding_metadata_requires_container_numeric(tmp_path):
    report=_fixture(tmp_path)
    op=_operation()
    for source, field_type, allowed in (("visualContainerObjects","numeric",True),
                                         ("visualObjects","numeric",False),
                                         ("visualContainerObjects","formatting",False)):
        def lookup(capability,*_args,source=source,field_type=field_type):
            if capability=="catalog.describe":
                return {"status":"pass","sha256":"a"*64,"data":{"deprecated":False}}
            return {"status":"pass","sha256":"b"*64,
                    "data":{"_source":source,"property":{"type":field_type}}}
        record,error=metadata_gate._evaluate_operation(0,op,report,lookup)
        assert (error is None)==allowed,(record,error)
    plan={"operations":[{**op,"value":True}],"write_targets":[REL],
          "rollback":{"strategy":"discard_disposable_candidate"}}
    assert any(i["rule"]=="padding_value_invalid"
               for i in validate_plan(plan,str(report),str(tmp_path/"candidate")))


@pytest.mark.parametrize("same_slot", [True, False])
def test_cross_page_reference_requires_matching_native_template_slot(tmp_path, same_slot):
    import shutil
    report = _fixture(tmp_path)
    root = report/"definition/pages"
    for name in ("a","b","c"):
        path = root/"P1/visuals"/name/"visual.json"
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        doc["visual"]["visualType"] = "lineChart" if name == "a" else "clusteredBarChart"
        path.write_text(json.dumps(doc),encoding="utf-8")
    index = json.loads((root/"pages.json").read_text(encoding="utf-8-sig"))
    index["pageOrder"] = ["P1","P2","P3"]
    (root/"pages.json").write_text(json.dumps(index),encoding="utf-8")
    for page in ("P2","P3"):
        shutil.copytree(root/"P1",root/page)
        path = root/page/"page.json"
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        doc.update(name=page,displayName=page)
        path.write_text(json.dumps(doc),encoding="utf-8")
        path = root/page/"visuals/a/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        doc["visual"]["visualContainerObjects"]["padding"] = _pad((12,12,12,12))
        if not same_slot:
            doc["position"]["y"] += 40
        path.write_text(json.dumps(doc),encoding="utf-8")
    ops = [op for op in build_design_plan(report)["plan"]["operations"]
           if op["type"]=="container.padding.set"]
    assert bool(ops) == same_slot
    if same_slot:
        assert len(ops)==2
        assert all(op["selector"]=={"page":"P1","visual":"a"} for op in ops)


def test_metadata_refused_padding_does_not_discard_verified_geometry(tmp_path,monkeypatch):
    from vqs import design
    from vqs.pipeline import repair_candidate

    report = _fixture(tmp_path)
    path=report/"definition/pages/P1/visuals/b/visual.json"
    doc=json.loads(path.read_text(encoding="utf-8-sig"))
    doc["position"]["y"] += 6
    path.write_text(json.dumps(doc),encoding="utf-8")
    original_sha=source_digest(report)
    built=build_design_plan(report)
    ops=built["plan"]["operations"]
    assert any(op["type"]=="container.padding.set" for op in ops)
    assert any(op["type"] in ("spacing.adjust","chart.resize") for op in ops)
    calls=[]

    def refuse_first(plan_path,original,candidate,**kwargs):
        plan=json.loads(Path(plan_path).read_text(encoding="utf-8"))
        calls.append(plan)
        if len(calls)==1:
            i=next(i for i,op in enumerate(plan["operations"]) if op["type"]=="container.padding.set")
            return {"verdict":"blocked","run_id":None,
                    "metadata_gate":{"status":"blocked","operation_index":i}}
        assert all(op["type"]!="container.padding.set" for op in plan["operations"])
        return repair_candidate(plan_path,original,candidate,**kwargs)

    monkeypatch.setattr(design,"repair_candidate",refuse_first)
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct")
    assert len(calls)==2
    assert result["spacing"]["status"]=="source_verified_candidate"
    assert result["spacing"]["held"]>=1
    assert result["details"]["plan"]=="geometry-plan.json"
    assert (out/"spacing-plan.json").is_file()
    assert source_digest(report)==original_sha
