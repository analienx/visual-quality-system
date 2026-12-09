"""Padding-aware measurements and repairs without expanding the write allowlist."""
from __future__ import annotations

import json

import pytest

from tests.test_premium_preflight import _report, _write_cards
from tests.test_v041_stabilization import _single_page_report
from tests.test_visual_regions import _scene_bundle
from tests.test_wp59_spacing_repair import _visual
from tests.test_wp62_page_optimizer import _page, _solve
from vqs.pbir import report_context, source_digest
from vqs.premium import audit, contract_template
from vqs.repair import spacing_repair as repair
from vqs.repair.execute import apply_plan
from vqs.review.bundle import pack
from vqs.visual import pixel_quality as pixel
from vqs.visual.composition import _extract_padding
from vqs.visual.regions import build_regions
from vqs.visual.spacing_audit import audit_report_spacing, audit_spacing


def _slot(value):
    return {"expr": {"Literal": {"Value": value}}}


def _padding(**values):
    return {"padding": [{"properties": {k: _slot(v) for k,v in values.items()}}]}


@pytest.mark.parametrize("kind", ["scoped","multiple","conditional","quoted","negative","boolean"])
def test_padding_is_not_claimed_for_ambiguous_or_invalid_declarations(kind):
    vco = _padding(left="8D")
    entry = vco["padding"][0]
    if kind == "scoped":
        entry["selector"] = {"metadata":"Sales.Revenue"}
    elif kind == "multiple":
        vco["padding"].append({"properties":{"left":_slot("12D")}})
    elif kind == "conditional":
        entry["properties"]["left"]["expr"]["Conditional"] = {}
    elif kind == "quoted":
        entry["properties"]["left"] = _slot("'8'")
    elif kind == "negative":
        entry["properties"]["left"] = _slot("-8D")
    else:
        entry["properties"]["left"] = _slot(True)
    assert all(v is None for v in _extract_padding(vco).values())


def test_single_default_explicit_padding_preserves_zero_and_unknown():
    assert _extract_padding(_padding(left="0D", right="8.5D")) == {
        "top":None,"right":8.5,"bottom":None,"left":0.0}


def test_peer_repair_expands_smaller_card_instead_of_shrinking_larger():
    page = _page([20,144], width=280, heights=[100,112])
    edits, _, after = _solve(page)
    assert [v["position"]["height"] for v in after["visuals"]] == [112,112]
    assert edits and all(e["new"] >= e["old"] for e in edits)
    assert not audit_spacing([after])["findings"]


def test_resize_does_not_consume_declared_content_space():
    page = _page([20,144], width=280, heights=[100,112])
    for v in page["visuals"]:
        v["padding"] = {"top":40,"bottom":40,"left":8,"right":8}
    before = {v["visual"]:dict(v["position"]) for v in page["visuals"]}
    after = {vid:dict(rect) for vid,rect in before.items()}
    after["b"]["height"] = 100
    ok, reason = repair._layout_improves(page,before,after,require_strict=True)
    assert not ok and "content" in reason


def test_candidate_actual_guard_protects_padded_content_and_prominence(tmp_path):
    a = _visual("a",20,20,100,100)
    b = _visual("b",144,20,100,112)
    for v in (a,b):
        v["visual"]["visualContainerObjects"] = _padding(top="40D",bottom="40D")
    report = _single_page_report(tmp_path,(280,300),{"a":a,"b":b})
    sha = source_digest(report)
    rel = "definition/pages/P1/visuals/b/visual.json"
    plan = {"schema":"vqs.repair-plan/1","operations":[{
        "type":"chart.resize","selector":{"page":"P1","visual":"b"},
        "path":["position","height"],"old":112,"value":100,
        "writes":[rel],"reason":"synthetic cramped candidate"}],
        "write_targets":[rel],"rollback":{"strategy":"discard_disposable_candidate","original_unchanged":True}}
    candidate = tmp_path/"Candidate.Report"
    assert apply_plan(plan,str(report),str(candidate))["verdict"] == "applied"
    proof = repair.compare_candidate_layout(report,candidate,baseline_sha256=sha,
                candidate_sha256=source_digest(candidate),touched_pages={"P1"})
    assert proof["status"] == "fail"
    assert any(r["kind"] == "minimum_inner_height" for r in proof["regressions"])
    assert source_digest(report) == sha


def test_expansion_actual_candidate_preserves_all_non_geometry_properties(tmp_path):
    a = _visual("a",20,20,100,100)
    b = _visual("b",144,20,100,112)
    for v in (a,b):
        v["visual"]["visualContainerObjects"] = _padding(top="40D",bottom="40D")
    report = _single_page_report(tmp_path,(280,300),{"a":a,"b":b})
    sha = source_digest(report)
    built = repair.build_spacing_plan(report)
    assert built["verification"]["net_improvement_verified"]
    candidate = tmp_path/"Candidate.Report"
    assert apply_plan(built["plan"],str(report),str(candidate))["verdict"] == "applied"
    for vid in ("a","b"):
        rel = f"definition/pages/P1/visuals/{vid}/visual.json"
        old = json.loads((report/rel).read_text(encoding="utf-8"))
        new = json.loads((candidate/rel).read_text(encoding="utf-8"))
        assert new["position"]["height"] == 112
        assert old["visual"] == new["visual"]
    assert not audit_report_spacing(candidate)["findings"]
    assert source_digest(report) == sha


def test_declared_focal_title_is_not_treated_as_peer_typography_drift(tmp_path):
    report = _report(tmp_path)
    _write_cards(report, off_grid=False)
    for vid,size in (("cardx",20),("peer1",12),("peer2",12)):
        path = report/f"definition/pages/P1/visuals/{vid}/visual.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["visual"].setdefault("visualContainerObjects",{})["title"] = [
            {"properties":{"fontSize":_slot(f"{size}D")}}]
        path.write_text(json.dumps(data),encoding="utf-8")
    contract = contract_template(report_context(report))
    contract["pages"][0]["focal_visual_id"] = "cardx"
    assert any(f["rule"]=="typography.explicit_title_scale" for f in audit(str(report))["findings"])
    assert not any(f["rule"]=="typography.explicit_title_scale" for f in audit(str(report),contract=contract)["findings"])


def test_pixel_audit_compares_declared_padding_in_measured_canvas_units(tmp_path, monkeypatch):
    report,bundle = _scene_bundle(tmp_path)
    path = report/"definition/pages/p1/visuals/v1/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["visualContainerObjects"] = _padding(left="10D",top="5D")
    path.write_text(json.dumps(doc),encoding="utf-8")
    renders = tmp_path/"renders"
    manifest_path = renders/"capture-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["source_sha256"] = source_digest(report)
    manifest_path.write_text(json.dumps(manifest),encoding="utf-8")
    bundle = tmp_path/"rebound-bundle"
    pack(str(report),str(renders),str(bundle),"fixture-owner")
    regions = tmp_path/"regions"
    build_regions(str(bundle),str(regions),report=str(report))
    original = pixel.inspect_pixels
    seen = []
    def spy(*args,**kwargs):
        seen.append(kwargs.get("declared_padding"))
        return original(*args,**kwargs)
    monkeypatch.setattr(pixel,"inspect_pixels",spy)
    pixel.audit_regions(str(bundle),str(regions),report=str(report))
    assert seen == [{"left":12.0,"top":6.0}]


def test_unknown_padding_on_other_side_is_not_measured_peer_drift():
    page = _page([20,144], width=280)
    page["visuals"][0]["padding"] = {"left":8}
    page["visuals"][1]["padding"] = {"right":8}
    assert not any(f["subtype"]=="peer_padding_inconsistency" for f in audit_spacing([page])["findings"])
    page["visuals"][1]["padding"]["left"] = 12
    hit = next(f for f in audit_spacing([page])["findings"] if f["subtype"]=="peer_padding_inconsistency")
    assert hit["measured_discrepancy"]["differing_sides"] == ["left"]


@pytest.mark.parametrize("kind", ["scoped","hidden","multiple","conditional"])
def test_scoped_or_hidden_title_is_not_default_peer_size(kind,tmp_path):
    report = _report(tmp_path)
    _write_cards(report, off_grid=False)
    for vid,size in (("cardx",20),("peer1",12),("peer2",12)):
        path = report/f"definition/pages/P1/visuals/{vid}/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        entries = [{"properties":{"fontSize":_slot(f"{size}D")}}]
        if vid == "cardx":
            if kind == "scoped":
                entries[0]["selector"] = {"metadata":"Sales.Revenue"}
            elif kind == "hidden":
                entries[0]["properties"]["show"] = _slot("false")
            elif kind == "multiple":
                entries.append({"properties":{"fontSize":_slot("12D")}})
            else:
                entries[0]["properties"]["fontSize"]["expr"]["Conditional"] = {}
        doc["visual"].setdefault("visualContainerObjects",{})["title"] = entries
        path.write_text(json.dumps(doc),encoding="utf-8")
    assert not any(f["rule"]=="typography.explicit_title_scale" for f in audit(str(report))["findings"])


def test_declared_padding_change_invalidates_identical_crop_measurement(tmp_path,monkeypatch):
    from tests.test_wp65_pixel_reuse import _audit, _revision, _scene, _track

    scene = _scene(tmp_path/"a")
    calls = _track(monkeypatch)
    first = _audit(scene)
    visual = scene[0]/"definition/pages/p1/visuals/v1/visual.json"
    doc = json.loads(visual.read_text(encoding="utf-8"))
    doc["visual"]["visualContainerObjects"] = _padding(left="10D")
    visual.write_text(json.dumps(doc),encoding="utf-8")
    target = tmp_path/"b"
    target.mkdir()
    second_scene = _revision(scene,target)
    second = _audit(second_scene)
    _audit(second_scene)
    assert first["source_sha256"] != second["source_sha256"]
    assert first["regions"][0]["crop_sha256"] == second["regions"][0]["crop_sha256"]
    assert len(calls) == 2


def test_expansion_falls_back_to_safe_resize_when_growth_would_overlap():
    page = _page([20,144], width=280, heights=[100,112])
    # Decorative obstacle directly under the small card. Shrinking the
    # larger unpadded card is the only safe peer-size correction.
    page["visuals"].append({"visual":"shape","type":"shape",
                            "position":{"x":20,"y":122,"width":100,"height":10}})
    edits, _, after = _solve(page)
    assert [v["position"]["height"] for v in after["visuals"][:2]] == [100,100]
    assert edits


def test_actual_candidate_guard_rejects_flattened_strong_prominence(tmp_path):
    a = _visual("a",20,20,100,150)
    b = _visual("b",144,20,100,200)
    report = _single_page_report(tmp_path,(280,300),{"a":a,"b":b})
    sha = source_digest(report)
    rel = "definition/pages/P1/visuals/b/visual.json"
    plan = {"schema":"vqs.repair-plan/1","operations":[{
        "type":"chart.resize","selector":{"page":"P1","visual":"b"},
        "path":["position","height"],"old":200,"value":150,
        "writes":[rel],"reason":"synthetic hierarchy loss"}],
        "write_targets":[rel],"rollback":{"strategy":"discard_disposable_candidate","original_unchanged":True}}
    candidate = tmp_path/"Candidate.Report"
    assert apply_plan(plan,str(report),str(candidate))["verdict"] == "applied"
    proof = repair.compare_candidate_layout(report,candidate,baseline_sha256=sha,
                candidate_sha256=source_digest(candidate),touched_pages={"P1"})
    assert proof["status"] == "fail"
    assert any(r["kind"] == "data_visual_prominence" for r in proof["regressions"])


@pytest.mark.parametrize("show", [
    {"expr":{"Conditional":{"Cases":[]}}},
    {"expr":{"Literal":{"Value":"maybe"}}},
    None,
])
def test_conditional_or_malformed_title_show_does_not_prove_typography(tmp_path, show):
    from vqs.pbir import read_report_files
    from vqs.visual.composition import composition_facts

    report = _report(tmp_path)
    _write_cards(report, off_grid=False)
    for vid,size in (("cardx",20),("peer1",12),("peer2",12)):
        path = report/f"definition/pages/P1/visuals/{vid}/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        props = {"fontSize":_slot(f"{size}D"),"fontFamily":_slot("'Arial'")}
        if vid == "cardx":
            props["show"] = show
        doc["visual"].setdefault("visualContainerObjects",{})["title"] = [{"properties":props}]
        path.write_text(json.dumps(doc),encoding="utf-8")
    assert not any(f["rule"]=="typography.explicit_title_scale" for f in audit(str(report))["findings"])
    page = next(p for p in composition_facts(read_report_files(report)) if p["page"]=="P1")
    card = next(v for v in page["visuals"] if v["visual"]=="cardx")
    assert card["title_shown"] is None
    assert card["title_font_size"] is card["title_font_family"] is None


def test_scoped_hidden_title_composition_does_not_claim_default_style(tmp_path):
    from vqs.pbir import read_report_files
    from vqs.visual.composition import composition_facts

    report = _report(tmp_path)
    path = report/"definition/pages/P1/visuals/cardx/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["visualContainerObjects"] = {"title":[{"selector":{"metadata":"Sales.Revenue"},
        "properties":{"show":_slot("false"),"fontSize":_slot("20D"),"fontFamily":_slot("'Arial'")}}]}
    path.write_text(json.dumps(doc),encoding="utf-8")
    page = next(p for p in composition_facts(read_report_files(report)) if p["page"]=="P1")
    card = next(v for v in page["visuals"] if v["visual"]=="cardx")
    assert card["title_shown"] is card["title_font_size"] is card["title_font_family"] is None


@pytest.mark.parametrize("delta", [1,6,8])
@pytest.mark.parametrize("pad", [20,40])
@pytest.mark.parametrize("axis", ["height","width"])
def test_small_peer_edge_drift_prefers_expansion(delta,pad,axis):
    page = _page([20,144],width=280,heights=[100,100+delta])
    if axis == "width":
        page["width"],page["height"]=page["height"],page["width"]
        for v in page["visuals"]:
            r=v["position"]
            r["x"],r["y"],r["width"],r["height"]=r["y"],r["x"],r["height"],r["width"]
    for v in page["visuals"]:
        v["padding"] = dict.fromkeys(("top","bottom","left","right"),pad)
    edits,held,after = _solve(page)
    assert [v["position"][axis] for v in after["visuals"]] == [100+delta]*2
    assert edits and not held
    assert not audit_spacing([after])["findings"]


def test_padded_slicer_inner_space_is_protected():
    page = _page([20,144],width=280,heights=[100,112],kind="slicer")
    for v in page["visuals"]:
        v["padding"]={"top":40,"bottom":40}
    before={v["visual"]:dict(v["position"]) for v in page["visuals"]}
    after={vid:dict(rect) for vid,rect in before.items()}
    after["b"]["height"]=100
    assert repair._inner_space_regressions(page,page,before,after)==[("b","height")]


def test_optimizer_rejects_unsafe_greedy_seed(monkeypatch):
    page = _page([20,124],width=280,heights=[100,112])
    for v in page["visuals"]:
        v["padding"]={"top":40,"bottom":40}
    original={v["visual"]:dict(v["position"]) for v in page["visuals"]}
    seed={vid:dict(rect) for vid,rect in original.items()}
    seed["b"]["height"]=100
    monkeypatch.setattr(repair,"_MAX_OPTIMIZER_TRIALS",0)
    result=repair._optimize_tight_gutters(page,original,seed,policy=None,source_sha256=None)
    assert result==original


@pytest.mark.parametrize("failure", ["json","io"])
def test_padding_source_read_failure_is_region_error(tmp_path,monkeypatch,failure):
    from pathlib import Path

    from tests.test_wp65_pixel_reuse import _audit, _scene
    from vqs.visual.regions import RegionError

    scene=_scene(tmp_path/"a")
    source=scene[0]/"definition/pages/p1/visuals/v1/visual.json"
    original_verify=pixel.verify_regions
    original_read=Path.read_text
    def read(self,*args,**kwargs):
        if self==source:
            if failure=="io":
                raise OSError("synthetic read failure")
            return "{"
        return original_read(self,*args,**kwargs)
    def verify(*args,**kwargs):
        out=original_verify(*args,**kwargs)
        monkeypatch.setattr(Path,"read_text",read)
        return out
    monkeypatch.setattr(pixel,"verify_regions",verify)
    with pytest.raises(RegionError):
        _audit(scene)


def test_padding_source_symlinked_parent_refused(tmp_path):
    from vqs.visual.regions import RegionError

    report=tmp_path/"report"
    parent=report/"definition/pages/p1/visuals"
    parent.mkdir(parents=True)
    external=tmp_path/"external"
    external.mkdir()
    (external/"visual.json").write_text(json.dumps({"visual":{"visualContainerObjects":_padding(left="8D")}}))
    try:
        (parent/"v1").symlink_to(external,target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink unavailable: {exc}")
    with pytest.raises(RegionError):
        pixel._read_padding_source(report,"p1","v1")


@pytest.mark.parametrize("delta", [6,8])
@pytest.mark.parametrize("heights", [[100,106,100],[106,100,100],[100,100,106]])
def test_near_miss_multi_peer_growth_is_atomic(delta,heights):
    heights = [100+delta if h>100 else 100 for h in heights]
    page = _page([20,144,268],width=388,heights=heights)
    for v in page["visuals"]:
        v["padding"] = dict.fromkeys(("top","bottom","left","right"),20)
    edits,held,after = _solve(page)
    assert [v["position"]["height"] for v in after["visuals"]] == [100+delta]*3
    assert edits and not held
    assert not audit_spacing([after])["findings"]


def test_resolved_edge_hold_removed_after_later_peer_batch(monkeypatch):
    page = _page([20,144],width=280,heights=[100,108])
    for v in page["visuals"]:
        v["padding"] = {"top":40,"bottom":40}
    real = repair._layout_improves
    # Simulate the first attempt being refused by a conservative trial gate.
    # The later peer-size pass may still prove the exact same safe batch.
    refused = False
    def gate(*args,**kwargs):
        nonlocal refused
        if not refused and kwargs.get("require_strict") is True:
            refused = True
            return False, "synthetic first trial refused"
        return real(*args,**kwargs)
    monkeypatch.setattr(repair,"_layout_improves",gate)
    edits,held,after = _solve(page)
    assert refused and edits and not held
    assert [v["position"]["height"] for v in after["visuals"]] == [108,108]


def test_unresolved_edge_hold_is_not_removed():
    page = _page([20,144],width=280,heights=[100,106])
    for v in page["visuals"]:
        v["padding"] = {"top":40,"bottom":40}
    page["visuals"].append({"visual":"shape","type":"shape",
                            "position":{"x":20,"y":122,"width":100,"height":10}})
    edits,held,after = _solve(page)
    assert not edits
    assert any(h["subtype"]=="edge_alignment_drift" for h in held)
    assert after==page


def test_edge_growth_does_not_inflate_policy_authority():
    page = _page([20,144],width=280,heights=[100,106])
    sha = "a"*64
    policy = {"schema":"vqs.spacing-policy/1","source_sha256":sha,
              "rules":{"max_alignment_drift":2}}
    edits,held,after = _solve(page,policy=policy,source_sha256=sha)
    assert edits and not held
    assert all(e["basis"]=="advisory" for e in edits)
    assert all(v["position"]["height"]==106 for v in after["visuals"])
