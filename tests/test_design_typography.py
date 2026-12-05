"""Native title style repair within the installed design route."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_design_padding import _fixture, _pad
from vqs import design
from vqs.pbir import report_context, source_digest
from vqs.premium import contract_template
from vqs.repair.padding_repair import build_design_plan


def _literal(value):
    return {"expr": {"Literal": {"Value": value}}}


def _titles(report, *, outlier="10D", keep_padding=False, change=None):
    for path in (report/"definition/pages/P1/visuals").glob("*/visual.json"):
        doc=json.loads(path.read_bytes())
        vco=doc["visual"]["visualContainerObjects"]
        if not keep_padding:
            vco["padding"]=_pad((12,12,12,12))
        vco["title"]=[{"properties":{
            "show":_literal("true"),"text":_literal("'Sales'"),
            "fontFamily":_literal("'Segoe UI'"),
            "fontSize":_literal(outlier if path.parent.name=="a" else "12D"),
        }}]
        if path.parent.name=="a" and change:
            change(doc)
        path.write_text(json.dumps(doc),encoding="utf-8")
    return report


def _ops(plan):
    return [op for op in plan["plan"]["operations"] if op["type"]=="typography.size"]


def test_title_only_repair_materializes_actual_candidate(tmp_path):
    report=_titles(_fixture(tmp_path))
    sha=source_digest(report)
    built=build_design_plan(report)
    assert len(_ops(built))==1
    assert _ops(built)[0]["old"]=="10D" and _ops(built)[0]["value"]=="12D"
    assert not built["verification"]["net_improvement_verified"]
    assert built["verification"]["title_improvement_verified"]
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct")
    assert result["outcome"]=="source_verified_candidate",result
    assert result["spacing"]["operations"][0]["property"]=="title.fontSize"
    detail=json.loads((out/"details.json").read_bytes())
    assert detail["spacing_repair"]["actual_title_after"]==0
    assert detail["spacing_repair"]["title_guard"]=="pass"
    assert result["quality"]["raw_spacing_findings"]==result["quality"]["raw_spacing_findings_before"]-1
    assert {f["subtype"] for f in detail["spacing_repair"]["after"]["findings"]}=={"page_margin_asymmetry"}
    assert result["coverage"]["acceptance"]=="not_established"
    assert source_digest(report)==sha
    assert len(design._bytes(result))+1<=design.BUDGET


def test_padding_and_title_share_atomic_page_batch(tmp_path):
    report=_titles(_fixture(tmp_path),keep_padding=True)
    built=build_design_plan(report)
    assert {op["type"] for op in built["plan"]["operations"]}=={"typography.size","container.padding.set"}
    result=design.probe(report,tmp_path/"private",repair=True,backend="direct")
    # Direct test backend is deliberately not allowed to perform native
    # container padding in the public pipeline. Check the combined plan
    # separately through the actual typed executor.
    assert result["outcome"]=="repair_blocked"
    from vqs.repair.execute import apply_plan
    from vqs.visual.spacing_audit import audit_report_spacing
    candidate=tmp_path/"candidate"
    assert apply_plan(built["plan"],str(report),str(candidate))["verdict"]=="applied"
    assert {f["subtype"] for f in audit_report_spacing(candidate)["findings"]}=={"page_margin_asymmetry"}


@pytest.mark.parametrize("kind",["hidden","conditional","selector","different_font","large_callout","long_title","unknown_padding","large_delta","custom"])
def test_uncertain_or_intentional_title_is_not_normalized(tmp_path,kind):
    def change(doc):
        props=doc["visual"]["visualContainerObjects"]["title"][0]["properties"]
        if kind=="hidden":
            props["show"]=_literal("false")
        elif kind=="conditional":
            props["fontSize"]={"expr":{"Conditional":{}}}
        elif kind=="selector":
            doc["visual"]["visualContainerObjects"]["title"][0]["selector"]={"id":"x"}
        elif kind=="different_font":
            props["fontFamily"]=_literal("'Other Font'")
        elif kind=="large_callout":
            doc["position"]["height"]=160
        elif kind=="long_title":
            props["text"]=_literal("'A very long title with uncertain wrapping'")
        elif kind=="unknown_padding":
            del doc["visual"]["visualContainerObjects"]["padding"]
        elif kind=="large_delta":
            props["fontSize"]=_literal("22D")
        elif kind=="custom":
            doc["visual"]["visualType"]="customChart"
    report=_titles(_fixture(tmp_path),change=change)
    assert not _ops(build_design_plan(report))


@pytest.mark.parametrize("exception", [False,True])
def test_owner_focal_or_title_exception_is_respected(tmp_path,exception):
    report=_titles(_fixture(tmp_path))
    contract=contract_template(report_context(report))
    entry=contract["pages"][0]
    if exception:
        entry["exceptions"]=["typography.explicit_title_scale"]
    else:
        entry["focal_visual_id"]="a"
    result=design.probe(report,tmp_path/"private",intent_contract=contract)
    assert result["spacing"]["proposed_operations"]==0


def test_title_metadata_refusal_preserves_other_page(tmp_path,monkeypatch):
    from tests.test_design_partial_padding import _two_pages
    from vqs.repair.execute import apply_plan

    report=_titles(_two_pages(tmp_path))
    # Duplicate title-only fixture after setting the first page's styles.
    for path in (report/"definition/pages/P2/visuals").glob("*/visual.json"):
        doc=json.loads(path.read_bytes())
        original=report/"definition/pages/P1/visuals"/path.parent.name/"visual.json"
        doc["visual"]=json.loads(original.read_bytes())["visual"]
        path.write_text(json.dumps(doc),encoding="utf-8")
    sha=source_digest(report)
    calls=[]

    def refuse_first(plan_path,original,candidate,**kwargs):
        plan=json.loads(Path(plan_path).read_bytes())
        calls.append(plan)
        if len(calls)==1:
            assert {op["selector"]["page"] for op in _ops({"plan":plan})}=={"P1","P2"}
            index=next(i for i,op in enumerate(plan["operations"]) if op["selector"]["page"]=="P1")
            return {"verdict":"blocked","run_id":None,
                    "metadata_gate":{"status":"blocked","operation_index":index}}
        assert all(op["selector"]["page"]=="P2" for op in plan["operations"])
        applied=apply_plan(plan,original,candidate)
        assert applied["verdict"]=="applied",applied
        return {"verdict":"pass"}

    monkeypatch.setattr(design,"repair_candidate",refuse_first)
    monkeypatch.setattr(design,"verify_candidate",lambda **kwargs: {"verdict":"pass"})
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct")
    assert len(calls)==2
    assert result["outcome"]=="source_verified_candidate",result
    assert result["details"]["plan"]=="partial-formatting-plan.json"
    detail=json.loads((out/"details.json").read_bytes())
    proof=detail["visual_qa"]["spacing_repair_plan"]["verification"]
    assert not proof["net_improvement_verified"]
    assert proof["title_improvement_verified"]
    assert proof["title_finding_before"]==2
    assert proof["title_finding_after"]==1
    assert detail["spacing_repair"]["actual_title_after"]==1
    assert detail["spacing_repair"]["title_guard"]=="pass"
    assert result["spacing"]["affected_pages"]==["P2"]
    assert source_digest(report)==sha
    assert "refused_padding" not in detail["spacing_repair"]


def test_title_regression_guard_rejects_unproven_candidate(tmp_path,monkeypatch):
    from vqs.visual.spacing_audit import audit_report_spacing
    report=_titles(_fixture(tmp_path))
    original=audit_report_spacing(report)
    real=design.audit_report_spacing

    def unresolved(path):
        result=real(path)
        # Simulate a materialized title that did not actually fix the defect.
        result["findings"].extend(f for f in original["findings"]
                                  if f["subtype"]=="inconsistent_title_font_size")
        return result

    monkeypatch.setattr(design,"audit_report_spacing",unresolved)
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct")
    assert result["outcome"]=="repair_blocked"
    assert result["details"]["candidate"] is None
    detail=json.loads((out/"details.json").read_bytes())
    assert detail["spacing_repair"]["title_guard"]=="fail"


@pytest.mark.parametrize("source,field_type,allowed",[
    ("visualContainerObjects","formatting",True),
    ("visualContainerObjects","numeric",True),
    ("visualObjects","formatting",False),
    ("visualContainerObjects","text",False),
    (None,"formatting",False),
])
def test_title_metadata_requires_proven_container_size(tmp_path,source,field_type,allowed):
    from vqs.powerbi.author import compile as gate
    report=_titles(_fixture(tmp_path))
    op=_ops(build_design_plan(report))[0]

    def lookup(capability,*args):
        if capability=="catalog.describe":
            return {"status":"pass","sha256":"a"*64,"data":{"deprecated":False}}
        return {"status":"pass","sha256":"b"*64,
                "data":{"_source":source,"property":{"type":field_type}}}

    record,error=gate._evaluate_operation(0,op,report,lookup)
    assert (error is None)==allowed,(record,error)


@pytest.mark.parametrize("change",["selector","no_old","hidden","unsupported_kind","wrong_path"])
def test_title_gate_does_not_generalize_to_arbitrary_leaf_sizes(tmp_path,change):
    from vqs.powerbi.author import compile as gate
    report=_titles(_fixture(tmp_path))
    op=_ops(build_design_plan(report))[0]
    path=report/op["writes"][0]
    doc=json.loads(path.read_bytes())
    title=doc["visual"]["visualContainerObjects"]["title"][0]
    if change=="selector":
        title["selector"]={"id":"x"}
    elif change=="no_old":
        op.pop("old")
    elif change=="hidden":
        title["properties"]["show"]=_literal("false")
    elif change=="unsupported_kind":
        doc["visual"]["visualType"]="customChart"
    else:
        doc["visual"]["objects"]={"labels":[{"properties":{"fontSize":_literal("10D")}}]}
        op["path"]=["visual","objects","labels",0,"properties","fontSize","expr","Literal","Value"]
    path.write_text(json.dumps(doc),encoding="utf-8")

    def lookup(capability,*args):
        if capability=="catalog.describe":
            return {"status":"pass","sha256":"a"*64,"data":{"deprecated":False}}
        return {"status":"pass","sha256":"b"*64,
                "data":{"_source":"visualContainerObjects","property":{"type":"formatting"}}}

    record,error=gate._evaluate_operation(0,op,report,lookup)
    assert record is None and error


def test_small_title_reduction_does_not_change_other_properties(tmp_path):
    from vqs.repair.execute import apply_plan
    report=_titles(_fixture(tmp_path),outlier="14D")
    plan=build_design_plan(report)
    op=_ops(plan)[0]
    candidate=tmp_path/"candidate"
    assert apply_plan(plan["plan"],str(report),str(candidate))["verdict"]=="applied"
    expected=json.loads((report/op["writes"][0]).read_bytes())
    expected["visual"]["visualContainerObjects"]["title"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"]="12D"
    assert json.loads((candidate/op["writes"][0]).read_bytes())==expected
