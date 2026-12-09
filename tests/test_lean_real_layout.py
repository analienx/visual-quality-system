"""Controls for real dashboard gutter/anchor defects; source geometry only."""
from __future__ import annotations

import copy

import pytest

from vqs.repair.spacing_repair import solve_spacing_repairs
from vqs.visual.spacing_audit import audit_spacing


def _page(rects):
    return {"page": "p", "width": 1000, "height": 800,
            "visuals": [{"visual": f"v{i}", "type": "card",
                         "position": dict(zip(("x", "y", "width", "height"), rect, strict=True))}
                        for i, rect in enumerate(rects)]}


def _solve(page):
    audit = audit_spacing([page])
    edits, held = solve_spacing_repairs([page], audit)
    after = copy.deepcopy(page)
    for edit in edits:
        v = next(v for v in after["visuals"] if v["visual"] == edit["visual"])
        v["position"][edit["path"][1]] = edit["new"]
    return audit, edits, held, after


@pytest.mark.parametrize("transpose", [False, True])
def test_gutters_do_not_bridge_skipped_overlapping_pair(transpose):
    rects = [(20,20,180,80),(20,110,180,80),(20,150,180,80),(20,280,180,80)]
    if transpose:
        rects = [(y,x,h,w) for x,y,w,h in rects]
    audit = audit_spacing([_page(rects)])
    axis = "horizontal" if transpose else "vertical"
    assert not any(f["subtype"] == "gutter_inconsistency"
                   and f["measured_discrepancy"].get("axis") == axis
                   for f in audit["findings"])


@pytest.mark.parametrize("transpose", [False, True])
def test_valid_stack_subchain_retained_after_overlap(transpose):
    rects = [(20,20,180,80),(20,110,180,80),(20,150,180,80),
             (20,250,180,80),(20,380,180,80)]
    if transpose:
        rects = [(y,x,h,w) for x,y,w,h in rects]
    audit = audit_spacing([_page(rects)])
    axis = "horizontal" if transpose else "vertical"
    findings = [f for f in audit["findings"] if f["subtype"] == "gutter_inconsistency"
                and f["measured_discrepancy"].get("axis") == axis]
    assert len(findings) == 1
    assert {findings[0]["visual_id"], *findings[0]["related_visuals"]} == {"v2","v3","v4"}


@pytest.mark.parametrize("transpose", [False, True])
def test_fractional_anchor_never_pulls_integral_peer_off_grid(transpose):
    rects = [(20,469.7,100,100),(144,468,100,100)]
    if transpose:
        rects = [(y,x,h,w) for x,y,w,h in rects]
    _, edits, _, after = _solve(_page(rects))
    axis = "x" if transpose else "y"
    assert edits
    assert after["visuals"][0]["position"][axis] == 468
    assert after["visuals"][1]["position"][axis] == 468


def test_coupled_aligned_row_normalizes_to_existing_integer_anchor():
    page = _page([(20,20.5,100,100),(144,22,100,100),(268,20.5,100,100)])
    _, edits, _, after = _solve(page)
    assert edits
    assert len({v["position"]["y"] for v in after["visuals"]}) == 1
    assert all(v["position"]["y"] == 22 for v in after["visuals"])
