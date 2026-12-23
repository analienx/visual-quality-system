"""Controls for real dashboard gutter/anchor defects; source geometry only."""
from __future__ import annotations

import pytest

from vqs.visual.spacing_audit import audit_spacing


def _page(rects):
    return {"page": "p", "width": 1000, "height": 800,
            "visuals": [{"visual": f"v{i}", "type": "card",
                         "position": dict(zip(("x", "y", "width", "height"), rect, strict=True))}
                        for i, rect in enumerate(rects)]}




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




