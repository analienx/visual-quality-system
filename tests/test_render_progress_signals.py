"""Bounded before/after signal comparison on already decoded pixel buffers."""
from __future__ import annotations

import json
from fractions import Fraction

import pytest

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


def test_identical_crop_keeps_its_defects_as_residual_never_as_change(tmp_path):
    # Two side-by-side 120x100 visuals: v changes (clipping cleared); u is
    # pixel-identical and still clipped. Identity proves preservation only.
    def page(v_clipped):
        left, right = _frame(v_clipped)[4], _frame(True)[4]
        raw = b"".join(left[y*360:(y+1)*360] + right[y*360:(y+1)*360] for y in range(100))
        return ({"crop":[0,0,240,100],"source_sha256":"a"*64,"effective_scale":"1"},240,100,3,raw)
    base, cand = page(True), page(False)
    rects = {("p","v"):{"x":0,"y":0,"width":120,"height":100},
             ("p","u"):{"x":120,"y":0,"width":120,"height":100}}
    roots = [tmp_path/"base", tmp_path/"candidate"]
    for root in roots:
        for (_, vid), rect in rects.items():
            path = root/f"definition/pages/p/visuals/{vid}/visual.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"name":vid,"position":rect,"visual":{"visualType":"card"}}),
                            encoding="utf-8")
    entry = _compare_page("p", base, cand, [(0,0,120,100)])
    entry["edited_visuals"] = ["u", "v"]
    observations = []
    budget = {"pairs":4,"pixels":10**6}
    note = _observed_quality_delta("p",base,cand,entry,rects,rects,*roots,Fraction(1),Fraction(1),
                                   budget,observations)
    assert "0 new" in note and "0 worsened" in note, note
    unchanged = next(o for o in observations if o["visual"] == "u")
    assert unchanged["status"] == "unchanged"
    assert not any(k in unchanged for k in ("new", "cleared", "worsened", "reduced", "signals"))
    residual = unchanged["residual"]
    assert residual["basis"] == "single_frame_candidate" and residual["status"] == "measured"
    assert {"kind": "edge_clipping_review", "scope": "right", "value": residual["signals"][0]["value"]} in residual["signals"]
    assert residual["insets_px"]["right"] == 0
    # Bounded: no residual inspections left means no residual, not an error.
    observations = []
    _observed_quality_delta("p",base,cand,entry,rects,rects,*roots,Fraction(1),Fraction(1),
                            {"pairs":4,"pixels":10**6,"residual":0},observations)
    assert "residual" not in next(o for o in observations if o["visual"] == "u")


def test_moved_only_visual_with_identical_pixels_still_gets_its_residual(tmp_path):
    # u moves 120 px right with identical pixels: preserved, and its existing
    # clipping is still measured once from the candidate frame.
    clipped = _frame(True)[4]
    blank = bytes(len(clipped))
    def page(u_left):
        left, right = (clipped, blank) if u_left else (blank, clipped)
        raw = b"".join(left[y*360:(y+1)*360] + right[y*360:(y+1)*360] for y in range(100))
        return ({"crop":[0,0,240,100],"source_sha256":"a"*64,"effective_scale":"1"},240,100,3,raw)
    base, cand = page(True), page(False)
    before = {("p","u"):{"x":0,"y":0,"width":120,"height":100}}
    after = {("p","u"):{"x":120,"y":0,"width":120,"height":100}}
    roots = [tmp_path/"base", tmp_path/"candidate"]
    for root, rects in zip(roots, (before, after), strict=True):
        path = root/"definition/pages/p/visuals/u/visual.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"name":"u","position":rects[("p","u")],"visual":{"visualType":"card"}}),
                        encoding="utf-8")
    entry = _compare_page("p", base, cand, [(0,0,240,100)])
    entry["edited_visuals"] = ["u"]
    observations = []
    _observed_quality_delta("p",base,cand,entry,before,after,*roots,Fraction(1),Fraction(1),
                            {"pairs":4,"pixels":10**6},observations)
    (moved,) = observations
    assert moved["status"] == "unchanged" and moved["residual"]["status"] == "measured"
    assert moved["residual"]["insets_px"]["right"] == 0


@pytest.mark.parametrize("kind,inspected", [("tableEx", True), ("card", False), (None, False)])
def test_unedited_table_outside_the_change_still_gets_its_residual(tmp_path, kind, inspected):
    # v changes on the left; u never changes. Only a table u is inspected
    # (capacity); a card or an unreadable source is skipped, never an error.
    def page(v_clipped):
        left, right = _frame(v_clipped)[4], _frame(True)[4]
        raw = b"".join(left[y*360:(y+1)*360] + right[y*360:(y+1)*360] for y in range(100))
        return ({"crop":[0,0,240,100],"source_sha256":"a"*64,"effective_scale":"1"},240,100,3,raw)
    base, cand = page(True), page(False)
    rects = {("p","v"):{"x":0,"y":0,"width":120,"height":100},
             ("p","u"):{"x":120,"y":0,"width":120,"height":100}}
    roots = [tmp_path/"base", tmp_path/"candidate"]
    for root in roots:
        for (_, vid), rect in rects.items():
            path = root/f"definition/pages/p/visuals/{vid}/visual.json"
            path.parent.mkdir(parents=True)
            visual_type = "card" if vid == "v" else kind
            text = "{" if visual_type is None else json.dumps(
                {"name":vid,"position":rect,"visual":{"visualType":visual_type}})
            path.write_text(text, encoding="utf-8")
    entry = _compare_page("p", base, cand, [(0,0,120,100)])
    entry["edited_visuals"] = ["v"]
    observations = []
    _observed_quality_delta("p",base,cand,entry,rects,rects,*roots,Fraction(1),Fraction(1),
                            {"pairs":4,"pixels":10**6},observations)
    u = [o for o in observations if o["visual"] == "u"]
    if inspected:
        assert u[0]["status"] == "unchanged" and u[0]["residual"]["basis"] == "single_frame_candidate"
    else:
        assert u == []
