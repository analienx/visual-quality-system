"""Coupled leading/trailing edge alignment on non-overlapping native peers."""
from __future__ import annotations

import copy

import pytest

from vqs.repair.spacing_repair import solve_spacing_repairs
from vqs.visual.spacing_audit import audit_spacing


def _page(transpose=False, *, obstacle=False):
    rects = [(20,20,120,96),(152,24,120,96),(284,22,120,100)]
    visuals = [{"visual": f"v{i}", "type": "card", "position": {
        "x": y if transpose else x, "y": x if transpose else y,
        "width": h if transpose else w, "height": w if transpose else h,
    }} for i,(x,y,w,h) in enumerate(rects)]
    if obstacle:
        # The enlarged first card would cover a fixed decorative object.
        visuals.append({"visual": "shape", "type": "shape", "position": (
            {"x":116,"y":20,"width":6,"height":120} if transpose
            else {"x":20,"y":116,"width":120,"height":6})})
    return {"page":"p", "width":200 if transpose else 450,
            "height":450 if transpose else 200, "visuals": visuals}


def _solve(page):
    audit = audit_spacing([page])
    edits,held = solve_spacing_repairs([page],audit)
    after = copy.deepcopy(page)
    by_id = {v["visual"]:v for v in after["visuals"]}
    for e in edits:
        by_id[e["visual"]]["position"][e["path"][-1]] = e["new"]
    return edits, held, after


@pytest.mark.parametrize("transpose",[False,True])
def test_joint_two_edge_alignment_repairs_coupled_drift_without_shrinking(transpose):
    page = _page(transpose)
    edits,held,after = _solve(page)
    axis,dim = ("x","width") if transpose else ("y","height")
    assert edits
    assert len({v["position"][axis] for v in after["visuals"]}) == 1
    assert len({v["position"][axis]+v["position"][dim] for v in after["visuals"]}) == 1
    assert all(v["position"][dim]>=old["position"][dim]
               for v,old in zip(after["visuals"],page["visuals"],strict=True))
    assert not [f for f in audit_spacing([after])["findings"]
                if f["subtype"] in ("edge_alignment_drift","peer_size_inconsistency")]
    assert not [h for h in held if h.get("subtype")=="edge_alignment_drift"]


@pytest.mark.parametrize("transpose",[False,True])
def test_joint_alignment_does_not_expand_into_decorative_obstacle(transpose):
    page = _page(transpose,obstacle=True)
    _,_,after = _solve(page)
    a,shape = after["visuals"][0]["position"],after["visuals"][-1]["position"]
    assert a["x"]+a["width"]<=shape["x"] or a["y"]+a["height"]<=shape["y"]
    assert shape == page["visuals"][-1]["position"]
