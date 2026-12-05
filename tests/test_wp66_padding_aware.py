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
