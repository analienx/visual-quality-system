"""Page-level optimizer: actual gaps, hierarchy and bounded search."""
from __future__ import annotations

import copy
import json
from itertools import pairwise

import pytest

from tests.test_v041_stabilization import _single_page_report
from tests.test_wp59_spacing_repair import _visual
from vqs.pbir import source_digest
from vqs.repair import spacing_repair as repair
from vqs.repair.execute import apply_plan
from vqs.visual.spacing_audit import audit_report_spacing, audit_spacing


def _page(xs, *, width=350, heights=None, kind="card"):
    heights = heights or [100] * len(xs)
    return {"page": "P1", "width": width, "height": 300, "visuals": [
        {"visual": chr(97+i), "type": kind, "position":
         {"x": x, "y": 20, "width": 100, "height": heights[i]}}
        for i, x in enumerate(xs)]}


def _solve(page, **kw):
    before = copy.deepcopy(page)
    edits, held = repair.solve_spacing_repairs([page], audit_spacing([page], **kw), **kw)
    assert page == before
    for edit in edits:
        v = next(v for v in before["visuals"] if v["visual"] == edit["visual"])
        assert v["position"][edit["path"][-1]] == edit["old"]
        v["position"][edit["path"][-1]] = edit["new"]
    return edits, held, before


def _gaps(page):
    rects = sorted((v["position"] for v in page["visuals"]), key=lambda r: r["x"])
    return [b["x"]-a["x"]-a["width"] for a,b in pairwise(rects)]


@pytest.mark.parametrize("xs,width", [([20,124],250), ([20,124,228],348), ([20,124,228,332],452)])
def test_tight_gutter_chain_fixed_in_one_batch(xs, width):
    edits, _, after = _solve(_page(xs, width=width))
    assert edits
    assert min(_gaps(after)) >= 6
    assert all(e["path"] == ["position", "x"] for e in edits)
    assert not audit_spacing([after])["findings"]


def test_chain_plan_applies_exactly_to_disposable_report(tmp_path):
    report = _single_page_report(tmp_path, (348, 300), {
        chr(97+i): _visual(chr(97+i), x, 20, 100, 100)
        for i,x in enumerate((20,124,228))})
    sha = source_digest(report)
    built = repair.build_spacing_plan(report)
    assert built["verification"]["net_improvement_verified"]
    candidate = tmp_path / "Candidate.Report"
    assert apply_plan(built["plan"], str(report), str(candidate))["verdict"] == "applied"
    assert not audit_report_spacing(candidate)["findings"]
    assert source_digest(report) == sha
    for op in built["plan"]["operations"]:
        assert json.loads((candidate/op["writes"][0]).read_text(encoding="utf-8"))["position"]["x"] == op["value"]


def test_no_space_for_chain_does_not_shrink_or_overlap():
    page = _page([0,104,208], width=308)
    edits, _, after = _solve(page)
    assert not edits
    assert after == page


def test_large_chart_prominence_is_not_sacrificed_to_uniform_height():
    page = _page([20,144], width=264, heights=[200,150], kind="clusteredBarChart")
    edits, held, after = _solve(page)
    assert after["visuals"][0]["position"]["height"] == 200
    assert after["visuals"][1]["position"]["height"] == 150
    assert held
    assert not edits


def test_min_padding_does_not_mandate_equal_peer_padding():
    page = _page([20,144], width=264)
    for v,n in zip(page["visuals"], (8,12), strict=True):
        v["padding"] = dict.fromkeys(("top","right","bottom","left"), n)
    sha = "a"*64
    policy = {"schema": "vqs.spacing-policy/1", "source_sha256": sha,
              "rules": {"min_container_padding": 6}}
    audit = audit_spacing([page], policy=policy, source_sha256=sha)
    findings = [f for f in audit["findings"] if f["subtype"] == "peer_padding_inconsistency"]
    assert findings and all(f["severity"] == "review" for f in findings)
    assert all(f["evidence_basis"] == "measured_source_signal" for f in findings)


def test_optimizer_is_deterministic_for_permuted_input():
    page = _page([20,124,228], width=348)
    a, _, _ = _solve(page)
    page["visuals"].reverse()
    b, _, _ = _solve(page)
    assert a and a == b


def test_explicit_gap_policy_is_repaired_without_authority_escalation():
    sha = "b"*64
    policy = {"schema": "vqs.spacing-policy/1", "source_sha256": sha,
              "rules": {"min_gutter": 12}}
    page = _page([20,124,228], width=348)
    edits, _, after = _solve(page, policy=policy, source_sha256=sha)
    assert min(_gaps(after)) >= 12
    assert all(e["basis"] == "advisory" for e in edits)
    assert not audit_spacing([after], policy=policy, source_sha256=sha)["findings"]


def test_vertical_tight_chain_fixed_without_resizing():
    page = _page([20,124,228], width=348)
    page["width"], page["height"] = 300, 348
    for v in page["visuals"]:
        pos = v["position"]
        pos["x"], pos["y"] = pos["y"], pos["x"]
    edits, _, after = _solve(page)
    assert edits and all(e["path"] == ["position", "y"] for e in edits)
    assert not audit_spacing([after])["findings"]


def test_fractional_chain_policy_respects_exact_minimum():
    sha = "a"*64
    policy = {"schema": "vqs.spacing-policy/1", "source_sha256": sha,
              "rules": {"min_gutter": 6.25}}
    page = _page([20.125,124.25,228.375], width=348)
    edits, _, after = _solve(page, policy=policy, source_sha256=sha)
    assert edits
    assert min(_gaps(after)) >= 6.25
    assert not audit_spacing([after], policy=policy, source_sha256=sha)["findings"]


def test_search_budget_returns_safe_baseline(monkeypatch):
    page = _page([20,124,228], width=348)
    monkeypatch.setattr(repair, "_MAX_OPTIMIZER_TRIALS", 0)
    edits, _, after = _solve(page)
    assert not edits
    assert after == page


def test_large_page_search_budget_does_not_attempt_trials(monkeypatch):
    page = _page([20,124,228], width=348)
    monkeypatch.setattr(repair, "_MAX_OPTIMIZER_VISUALS", 2)
    def unexpected(*_args):
        raise AssertionError("bounded optimizer must not generate trials")
    monkeypatch.setattr(repair, "_tight_chain_trials", unexpected)
    edits, _, after = _solve(page)
    assert not edits
    assert after == page


def test_navigation_is_not_repositioned_by_new_optimizer():
    page = _page([20,124], width=250)
    page["visuals"][0]["type"] = "button"
    edits, _, after = _solve(page)
    assert after["visuals"][0] == page["visuals"][0]
    assert edits and min(_gaps(after)) >= 6


def test_missing_geometry_holds_whole_page():
    page = _page([20,124], width=250)
    page["visuals"].append({"visual":"unmeasured","type":"card","position":None})
    edits, held = repair.solve_spacing_repairs([page], audit_spacing([page]))
    assert not edits
    assert any(h.get("subtype") == "incomplete_geometry" for h in held)


def test_duplicate_finding_map_retains_worst_magnitude_even_if_rank_differs():
    a = {"page_id":"p", "visual_id":"v", "subtype":"edge_alignment_drift",
         "severity":"fail","measured_discrepancy":{"edge":"left","delta_px":3}}
    b = {**a,"severity":"review","measured_discrepancy":{"edge":"left","delta_px":7}}
    assert list(repair._finding_map([a,b]).values()) == [(0,7)]
    assert repair._finding_map([a,b]) == repair._finding_map([b,a])


def test_padding_discrepancy_uses_actual_side_spreads():
    a = {"subtype":"peer_padding_inconsistency","measured_discrepancy":{
        "declared_by_visual":{"a":[8,12,None,8],"b":[12,12,80,10]}}}
    assert repair._finding_magnitude(a) == 6
    b = {"subtype":"zero_framed_padding","measured_discrepancy":{"zero_sides":["left","top"]}}
    assert repair._finding_magnitude(b) == 2


@pytest.mark.parametrize("rows", [2,3,4])
def test_synchronized_rows_require_joint_batch(rows):
    # A single moved row introduces new 1..8px column edge drift.
    # All rows must move together to keep the grid aligned.
    page = {"page":"P1","width":250,"height":40+rows*124,
            "visuals":[
                {"visual":f"r{r}c{c}","type":"card",
                 "position":{"x":x,"y":20+r*124,"width":100,"height":100}}
                for r in range(rows) for c,x in enumerate((20,124))
            ]}
    edits, _, after = _solve(page)
    assert edits
    assert all(e["path"] == ["position","x"] for e in edits)
    assert not audit_spacing([after])["findings"]
    for column in range(2):
        assert len({v["position"]["x"] for v in after["visuals"]
                    if v["visual"].endswith(f"c{column}")}) == 1


def test_mixed_advisory_snap_and_policy_translation_remain_advisory():
    sha = "a"*64
    policy = {"schema":"vqs.spacing-policy/1","source_sha256":sha,
              "rules":{"min_page_margin":20,"max_page_margin_skew":10}}
    page = {"page":"P1","width":500,"height":300,"visuals":[
        {"visual":vid,"type":"card","position":{"x":x,"y":y,"width":100,"height":80}}
        for vid,x,y in [("a",10,20),("b",14,124),("c",300,20)]]}
    edits, _, after = _solve(page, policy=policy, source_sha256=sha)
    by_target = {(e["visual"],e["path"][-1]):e for e in edits}
    assert by_target[("b","x")]["basis"] == "advisory"
    assert by_target[("a","x")]["basis"] == "policy_mandated"
    assert after["visuals"][0]["position"]["x"] == after["visuals"][1]["position"]["x"]
    assert not audit_spacing([after], policy=policy, source_sha256=sha)["findings"]


@pytest.mark.parametrize("rows,remaining", [(8,0),(9,63)])
def test_large_grid_search_boundary(rows, remaining):
    cols = 8
    page = {"page":"P1","width":40+cols*100+(cols-1)*4,
            "height":40+rows*100+(rows-1)*24,
            "visuals":[{"visual":f"r{r}c{c}","type":"card",
            "position":{"x":20+c*104,"y":20+r*124,"width":100,"height":100}}
            for r in range(rows) for c in range(cols)]}
    _, _, after = _solve(page)
    assert len(audit_spacing([after])["findings"]) == remaining
