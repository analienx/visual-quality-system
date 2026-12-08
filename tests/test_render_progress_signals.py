"""Bounded before/after signal comparison on already decoded pixel buffers."""
from __future__ import annotations

import json
from fractions import Fraction

from vqs.visual.compare import _compare_page, _observed_quality_delta, _signal_delta
from vqs.visual.pixel_quality import inspect_pixels


def _frame(clipped, *, blank=False):
    width,height=120,100
    raw=bytearray(b"\xff"*(width*height*3))
    if not blank:
        # Dense content that ends either at the right boundary or at an
        # interior point. Both have a credible flat background.
        for x0,y0,x1,y1 in ((15,18,70,30),(25,48,120 if clipped else 108,64)):
            for y in range(y0,y1):
                start=(y*width+x0)*3
                raw[start:start+(x1-x0)*3]=bytes((20,65,140))*(x1-x0)
    return ({"crop":[0,0,width,height],"source_sha256":"a"*64,"effective_scale":"1"},
            width,height,3,bytes(raw))


def test_real_pixels_detect_signal_reduction_and_content_loss():
    before,after,blank=_frame(True),_frame(False),_frame(False,blank=True)
    results=[inspect_pixels(f[4],f[1],f[2],f[3],visual_type="card")
             for f in (before,after,blank)]
    assert "right" in results[0]["metrics"]["edge_clipping_sides"]
    assert not results[1]["metrics"]["edge_clipping_sides"]
    assert _signal_delta(results[0],results[1])["cleared"]>=1
    assert _signal_delta(results[0],results[2])["new"]>=1


def test_comparison_reuses_buffers_and_counts_unknown_budget(tmp_path):
    base,cand=_frame(True),_frame(False)
    rect={"x":0,"y":0,"width":120,"height":100}
    rects={("p","v"):rect}
    roots=[tmp_path/"base",tmp_path/"candidate"]
    for root in roots:
        path=root/"definition/pages/p/visuals/v/visual.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"name":"v","position":rect,
                                    "visual":{"visualType":"card"}}),encoding="utf-8")
    entry=_compare_page("p",base,cand,[(0,0,120,100)])
    entry["edited_visuals"]=["v"]
    budget={"pairs":1,"pixels":24000}
    observations=[]
    note=_observed_quality_delta("p",base,cand,entry,rects,rects,*roots,Fraction(1),Fraction(1),budget,observations)
    assert "1 measured" in note and "1 cleared" in note and "state parity unproven" in note,note
    assert observations[0]["insets_px_before"] == {"top": 18, "right": 0, "bottom": 36, "left": 15}
    assert observations[0]["insets_px_after"] == {"top": 18, "right": 12, "bottom": 36, "left": 15}
    assert observations[0]["insets_delta_px"] == {"top": 0, "right": 12, "bottom": 0, "left": 0}
    assert budget=={"pairs":0,"pixels":0}
    note=_observed_quality_delta("p",base,cand,entry,rects,rects,*roots,Fraction(1),Fraction(1),budget)
    assert "1 unmeasured" in note and "0 cleared" in note,note
    assert entry["status"]=="pass"  # attribution, not visual acceptance


def test_unknown_does_not_count_as_defect_resolution():
    good=inspect_pixels(_frame(True)[4],120,100,3,visual_type="card")
    assert _signal_delta(good,{"status":"unknown"}) is None
