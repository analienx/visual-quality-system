from __future__ import annotations

import copy
import json
import shutil

from tests.test_capture_plan import _make_pbip
from vqs.pbir import source_digest
from vqs.visual.candidate import _presentation_only, select_candidate, source_scope


def _visual():
    return {"name":"v","position":{"x":20,"y":20,"width":200,"height":120},
            "visual":{"visualType":"card","query":{"queryState":{}},
                      "visualContainerObjects":{"title":[{"properties":{
                          "fontSize":{"expr":{"Literal":{"Value":"12D"}}},
                          "text":{"expr":{"Literal":{"Value":"'Sales'"}}}}}]}}}


def test_presentation_scope_is_not_general_semantic_permission():
    before=_visual()
    after=copy.deepcopy(before)
    after["position"]["x"]=24
    after["visual"]["visualContainerObjects"]["title"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"]="14D"
    assert _presentation_only(before,after)
    props=after["visual"]["visualContainerObjects"]["title"][0]["properties"]
    props["fontColor"]={"solid":{"color":{"expr":{"Literal":{"Value":"'#ABCDEF'"}}}}}
    assert _presentation_only(before,after)
    del props["fontSize"]
    assert _presentation_only(before,after)
    after["visual"]["query"]["queryState"]["Values"]={"projections":[]}
    assert not _presentation_only(before,after)
    after=copy.deepcopy(before)
    after["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"]="'Profit'"
    assert not _presentation_only(before,after)
    after=copy.deepcopy(before)
    after["isHidden"]=True
    assert not _presentation_only(before,after)


def test_real_source_inventory_scope_and_protected_model(tmp_path):
    base=_make_pbip(tmp_path/"base",pages=("p1",))
    other=tmp_path/"candidate"
    shutil.copytree(base.parent,other)
    cand=other/base.name
    rel="definition/pages/p1/visuals/v1/visual.json"
    d=json.loads((cand/rel).read_bytes())
    # Change an explicit title formatting literal, without changing geometry.
    for root in (base,cand):
        doc=copy.deepcopy(d)
        doc["visual"]["visualType"]="card"
        doc["visual"]["visualContainerObjects"]=_visual()["visual"]["visualContainerObjects"]
        if root==cand:
            doc["visual"]["visualContainerObjects"]["title"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"]="14D"
        (root/rel).write_text(json.dumps(doc),encoding="utf-8")
    scope=source_scope(base,cand,source_digest(base),source_digest(cand))
    assert scope["status"]=="presentation_only",scope
    assert scope["visuals"]==[("p1","v1")]
    model=next((other/"Sample.SemanticModel").rglob("*.tmdl"))
    model.write_bytes(model.read_bytes()+b"\n")
    assert source_scope(base,cand,source_digest(base),source_digest(cand))["status"]=="protected_change"


def test_selection_rejects_regressions_and_never_uses_incomplete_evidence():
    scope={"status":"presentation_only","visuals":[("p","v")]}
    pages=[{"page":"p","pixels_changed":20,"pixels_unexplained":0}]
    good={"page":"p","visual":"v","status":"measured","cleared":1,"new":0,"worsened":0}
    assert select_candidate(scope,pages,[good],True)["action"]=="prefer_candidate_for_review"
    assert select_candidate(scope,pages,[good],False)["action"]=="hold_candidate"
    assert select_candidate(scope,pages,[{**good,"new":1}],True)["action"]=="retain_baseline"
    assert select_candidate(scope,pages,[good,{"page":"p","visual":"neighbor","status":"unmeasured"}],True)["action"]=="hold_candidate"
    assert select_candidate(scope,[{**pages[0],"pixels_changed":0}],[],True)["action"]=="stop_no_visible_effect"
    assert select_candidate(scope,[{**pages[0],"pixels_unexplained":1}],[good],True)["action"]=="retain_baseline"


def test_installed_comparison_prefers_only_source_bound_measured_candidate(tmp_path):
    """Synthetic capture receipts exercise the complete production decision route."""
    from tests.test_capture_plan import _make_attestation
    from tests.test_render_comparison import _capture
    from vqs.capture_plan import compute_page_fingerprints
    from vqs.visual.compare import compare_renders

    base=_make_pbip(tmp_path/"base",pages=("p1",))
    other=tmp_path/"candidate"
    shutil.copytree(base.parent,other)
    cand=other/base.name
    rel="definition/pages/p1/visuals/v1/visual.json"
    for root in (base,cand):
        path=root/"definition/pages/p1/page.json"
        page=json.loads(path.read_bytes())
        page.update(width=1280,height=720)
        path.write_text(json.dumps(page),encoding="utf-8")
        doc=json.loads((root/rel).read_bytes())
        doc["visual"]["visualContainerObjects"]=_visual()["visual"]["visualContainerObjects"]
        if root==cand:
            doc["visual"]["visualContainerObjects"]["title"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"]="14D"
        (root/rel).write_text(json.dumps(doc),encoding="utf-8")

    before=((45,55,190,80),(50,115,330,145))
    after=((45,55,190,80),(50,115,310,145))
    # _capture only paints marks on the fixture's Executive_overview page;
    # call its image writer directly for our p1 page.
    from tests.test_render_comparison import _scene
    from vqs.evidence import digest

    dirs=[]
    for i,(root,marks) in enumerate(((base,before),(cand,after))):
        renders=_capture(tmp_path/f"renders{i}",root,pages=("p1",))
        _scene(renders/"p1.png",marks=marks)
        path=renders/"capture-manifest.json"
        manifest=json.loads(path.read_bytes())
        manifest["files"]["p1.png"]=digest(renders/"p1.png")
        sha=source_digest(root)
        readiness={"populated":True,"rowcount":42,"data_rows":42,
                   "query_hash":"a"*64,"method":"modeling-mcp:repeat-query",
                   "probe_table":"Sales","scope_echo":{
                       "model":"Sample.SemanticModel","roles":[],"filters":{},"period":None}}
        pid=4242+i
        att=_make_attestation(sha,desktop_pid=pid)
        fp=compute_page_fingerprints(root,scale=1,readiness=readiness,
             data_snapshot_attestation=att,desktop_version="2.159",
             bridge_version=[1,0,0],viewport="FitToPage",_trusted_live_modeling=True)
        manifest.update(state="default",interactions_applied=[],page_fingerprints=fp,
            page_provenance={"p1":{"origin":"fresh_capture","page_fingerprint":fp["pages"]["p1"],
                                   "sha256":manifest["files"]["p1.png"]}})
        manifest["desktop"].update(pid=pid,scale=1,bridge_version=[1,0,0],
                                   save_state={"reported_unsaved":False})
        manifest["data_readiness"]={**readiness,"scope":readiness["scope_echo"]}
        manifest["data_readiness"].pop("scope_echo")
        path.write_text(json.dumps(manifest),encoding="utf-8")
        dirs.append(renders)

    result=compare_renders(*dirs,baseline_report=base,candidate_report=cand)
    assert result["verdict"]=="blocked"  # not independent answer/interaction acceptance
    assert "prefer_candidate_for_review" in result["note"],result
    path=dirs[1]/"capture-manifest.json"
    manifest=json.loads(path.read_bytes())
    manifest["interactions_applied"]=["unknown selection"]
    path.write_text(json.dumps(manifest),encoding="utf-8")
    result=compare_renders(*dirs,baseline_report=base,candidate_report=cand)
    assert "hold_candidate" in result["note"],result


def _textbox():
    return {"name":"t","position":{"x":24,"y":16,"width":760,"height":56,"z":1000,"tabOrder":1000},
            "visual":{"visualType":"textbox","objects":{"general":[{"properties":{"paragraphs":[
                {"textRuns":[{"value":"Executive overview"}]}]}}]}}}


def test_data_free_visual_geometry_move_is_presentation_only():
    before=_textbox()
    after=copy.deepcopy(before)
    after["position"]["y"]=8
    assert _presentation_only(before,after)
    controls={
        "text": lambda d: d["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]
                         .update(value="Overview"),
        "z": lambda d: d["position"].update(z=1),
        "tab_order": lambda d: d["position"].update(tabOrder=1),
        "grouped": lambda d: d.update(parentGroupName="g"),
        "hidden": lambda d: d.update(isHidden=True),
        "type": lambda d: d["visual"].update(visualType="shape"),
        "query_bound": lambda d: d["visual"].update(query={"queryState":{}}),
        "filtered": lambda d: d.update(filterConfig={"filters":[]}),
        "zero_width": lambda d: d["position"].update(width=0),
        "no_position": lambda d: d.pop("position"),
    }
    for name,mutate in controls.items():
        changed=copy.deepcopy(after)
        mutate(changed)
        if name in ("query_bound","filtered","grouped","hidden"):
            mutate(before_copy:=copy.deepcopy(before))
            assert not _presentation_only(before_copy,changed),name
        assert not _presentation_only(before,changed),name
