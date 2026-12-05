"""Render-guided disposable trials; historical pixels never prove improvement."""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.test_review_canvas_bundle import _ready_bundle
from tests.test_visual_regions import SCHEMA
from vqs import design
from vqs.evidence import _decode_png, _unfilter_scanlines
from vqs.pbir import source_digest
from vqs.repair.padding_repair import build_design_plan
from vqs.review.bundle import pack
from vqs.visual.canvas import extract_report_canvases
from vqs.visual.regions import _encode_crop


def _fixture(tmp_path, *, obstacle=False, kind="card", sparse=False, side="right"):
    report, renders, bundle = _ready_bundle(tmp_path)
    # Paint two dense interior marks and a right-edge stroke on the
    # synthetic host. Retain the real canvas extraction/pack proof.
    raw = renders/"p1.png"
    w,h,c,data = _decode_png(raw)
    pixels = bytearray(_unfilter_scanlines(w,c,data))
    marks = (((20,170,75,179),(24,190,125,201)) if side=="right"
             else ((134,170,194,179),(120,190,218,201)))
    for x0,y0,x1,y1 in (() if sparse else marks):
        for y in range(y0,y1):
            start=(y*w+x0)*c
            pixels[start:start+(x1-x0)*c]=bytes((12,75,170))*(x1-x0)
    raw.write_bytes(_encode_crop(bytes(pixels),w,h,c))
    (renders/"canvas-p1.png").unlink()
    (renders/"canvas-evidence.json").unlink()
    proof = extract_report_canvases(renders,["p1"],(640,360))
    assert proof["status"]=="complete"

    visuals = report/"definition/pages/p1/visuals"
    visuals.mkdir()
    rects = {"v1": {"x": 4 if side=="right" else 100, "y": 85, "width": 100, "height": 36, "z": 1}}
    if obstacle:
        rects["v2"] = {"x": 105, "y": 85, "width": 100, "height": 36, "z": 2}
    for vid, pos in rects.items():
        path = visuals/vid/"visual.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"$schema":SCHEMA,"name":vid,"position":pos,
                    "visual":{"visualType":kind if vid=="v1" else "shape"}}),encoding="utf-8")
    manifest = renders/"capture-manifest.json"
    d = json.loads(manifest.read_text(encoding="utf-8"))
    d["source_sha256"] = source_digest(report)
    d["files"]["p1.png"]=hashlib.sha256(raw.read_bytes()).hexdigest()
    d["canvas_review"]["files"]["canvas-p1.png"]=proof["pages"]["p1"]["canvas_sha256"]
    manifest.write_text(json.dumps(d),encoding="utf-8")
    pack(str(report),str(renders),str(bundle),"fixture-owner")
    return report,bundle


def test_verified_historical_crop_drives_candidate_trial(tmp_path):
    report,bundle=_fixture(tmp_path)
    sha=source_digest(report)
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct",bundle_dir=bundle)
    detail=json.loads((out/"details.json").read_bytes())
    region=detail["rendered_qa"]["pixel_audit"]["regions"][0]
    assert "right" in region["metrics"]["edge_clipping_sides"],region
    assert result["outcome"]=="source_verified_candidate",result
    plan=detail["visual_qa"]["spacing_repair_plan"]
    assert plan["verification"]["render_guided_trial_count"]==1
    assert not plan["verification"]["net_improvement_verified"]
    assert result["spacing"]["actual_layout_after"]==result["spacing"]["layout_findings_before"]
    assert result["coverage"]["acceptance"]=="not_established"
    assert not result["rendered"]["current_candidate_rendered"]
    assert "trial" in result["next"].lower()
    assert result["details"]["sha256"]==hashlib.sha256((out/"details.json").read_bytes()).hexdigest()
    candidate=out/result["details"]["candidate"]
    pos=json.loads((candidate/"definition/pages/p1/visuals/v1/visual.json").read_bytes())["position"]
    assert pos["width"]>100 and pos["width"]<=108 and pos["x"]==4
    assert source_digest(report)==sha
    assert len(design._bytes(result))+1<=design.BUDGET


def test_render_guided_growth_cannot_overlap_neighbor(tmp_path):
    report,bundle=_fixture(tmp_path,obstacle=True)
    result=design.probe(report,tmp_path/"private",bundle_dir=bundle)
    assert result["spacing"]["proposed_operations"]==0
    assert result["outcome"]=="held"
    assert result["rendered"]["finding_count"]>0


def test_stale_evidence_does_not_authorize_trial(tmp_path):
    report,bundle=_fixture(tmp_path)
    path=report/"definition/pages/p1/visuals/v1/visual.json"
    doc=json.loads(path.read_bytes())
    doc["position"]["y"]+=1
    path.write_text(json.dumps(doc),encoding="utf-8")
    result=design.probe(report,tmp_path/"private",bundle_dir=bundle)
    assert result["rendered"]["status"]=="blocked"
    assert result["spacing"]["proposed_operations"]==0


@pytest.mark.parametrize("kind",["customChart","slicer"])
def test_unsupported_visual_stays_advisory(tmp_path,kind):
    report,bundle=_fixture(tmp_path,kind=kind)
    result=design.probe(report,tmp_path/"private",bundle_dir=bundle)
    assert result["spacing"]["proposed_operations"]==0


def test_source_only_plan_never_invents_render_trial(tmp_path):
    report,_=_fixture(tmp_path)
    assert not build_design_plan(report)["plan"]["operations"]


def test_sparse_edge_contact_is_not_a_resize_authority(tmp_path):
    report,bundle=_fixture(tmp_path,sparse=True)
    out=tmp_path/"private"
    result=design.probe(report,out,bundle_dir=bundle)
    detail=json.loads((out/"details.json").read_bytes())
    region=detail["rendered_qa"]["pixel_audit"]["regions"][0]
    assert "edge_clipping_review" in {f["kind"] for f in region["findings"]}
    assert "sparse_visual_needs_review" in {f["kind"] for f in region["findings"]}
    assert result["spacing"]["proposed_operations"]==0


def test_leading_edge_trial_keeps_opposite_edge_fixed(tmp_path):
    report,bundle=_fixture(tmp_path,side="left")
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct",bundle_dir=bundle)
    assert result["outcome"]=="source_verified_candidate",result
    candidate=out/result["details"]["candidate"]
    pos=json.loads((candidate/"definition/pages/p1/visuals/v1/visual.json").read_bytes())["position"]
    assert pos["x"]==92 and pos["width"]==108
    assert pos["x"]+pos["width"]==200
    assert result["spacing"]["proposed_operations"]==2
