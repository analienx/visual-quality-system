"""Pixel-measured insets explain rendered spacing and drive bounded trials."""
from __future__ import annotations

import json

import pytest

from tests.test_capture_plan import _make_pbip
from vqs import design
from vqs.pbir import source_digest
from vqs.repair.padding_repair import build_design_plan, classify_rendered_spacing


def _doc(kind="card", padding=None):
    vco = {}
    if padding is not None:
        vco["padding"] = [{"properties": {side: {"expr": {"Literal": {"Value": f"{value}D"}}}
                                          for side, value in padding.items()}}]
    return {"name": "v1", "position": {"x": 20, "y": 20, "width": 200, "height": 120},
            "visual": {"visualType": kind, "visualContainerObjects": vco}}


def _obs(after, **extra):
    return {"page": "p1", "visual": "v1", "status": "measured", "insets_px_after": after, **extra}


PAD = {"top": 4, "right": 4, "bottom": 4, "left": 4}


def _classes(items):
    return {i["side"]: i["cls"] for i in items}


def test_sides_are_classified_by_declared_padding_and_type():
    docs = {("p1", "v1"): _doc(padding=PAD)}
    items = classify_rendered_spacing(
        [_obs({"top": 9, "right": 1, "bottom": 40, "left": 14}, title_body_gap_px_after=6)], docs, 2)
    # left: 14-8=6px excess is ordinary; not reported.
    assert _classes(items) == {"top": "padding_tight", "right": "edge_contact",
                               "bottom": "renderer_or_content_margin", "title": "title_body_gap"}
    assert {i["action"] for i in items if i["side"] == "right"} == {"bounded_enlargement_trial"}
    chart = classify_rendered_spacing(
        [_obs({"top": 9, "right": 9, "bottom": 40, "left": 9})],
        {("p1", "v1"): _doc("linechart", PAD)}, 2)
    assert _classes(chart)["bottom"] == "plot_area_margin"
    assert {i["action"] for i in chart if i["side"] == "bottom"} == {"hold_not_settable_in_pbir"}


def test_undeclared_padding_reports_only_edge_contact():
    items = classify_rendered_spacing([_obs({"top": 0, "right": 30, "bottom": 30, "left": 30})],
                                      {("p1", "v1"): _doc()}, 2)
    assert _classes(items) == {"top": "edge_contact"}


def test_padding_op_with_missed_prediction_is_not_effective():
    op = {"type": "container.padding.set", "selector": {"page": "p1", "visual": "v1"},
          "path": ["visual", "visualContainerObjects", "padding", 0, "properties", "left"],
          "old": 4, "value": 12}
    obs = _obs({"top": 30, "right": 30, "bottom": 30, "left": 0},
               insets_delta_px={"left": 0})
    items = classify_rendered_spacing([obs], {("p1", "v1"): _doc(padding=PAD)}, 2, [op])
    assert _classes(items)["left"] == "renderer_padding_not_effective"
    hit = next(i for i in items if i["side"] == "left")
    assert hit["predicted_px"] == 16 and hit["observed_delta_px"] == 0
    met = classify_rendered_spacing([{**obs, "insets_delta_px": {"left": 15}}],
                                    {("p1", "v1"): _doc(padding=PAD)}, 2, [op])
    assert _classes(met).get("left") == "edge_contact"


def test_declared_padding_uses_the_crop_scale_not_the_nominal_one():
    """Desktop 2.159 crops at 2.30 px per report px while capture asks for 2."""
    docs = {("p1", "v1"): _doc(padding={"top": 12, "right": 12, "bottom": 12, "left": 12})}
    after = {"top": 29, "right": 29, "bottom": 29, "left": 29}
    nominal = classify_rendered_spacing([_obs(after)], docs, 2)       # 29 - 24 = 5: ordinary
    assert _classes(nominal) == {}
    actual = classify_rendered_spacing([_obs(after, crop_scale=[2.3, 2.3])], docs, 2)
    assert _classes(actual) == dict.fromkeys(("top", "right", "bottom", "left"), "padding_tight")
    assert {i["declared_px"] for i in actual} == {27.6}
    tall = classify_rendered_spacing([_obs(after, crop_scale=[2.0, 2.3])], docs, 2)
    assert _classes(tall) == {"top": "padding_tight", "bottom": "padding_tight"}


@pytest.mark.parametrize("crop", [[0, 2], [2], "2.3", [2, True], [2, 9], [None, 2]])
def test_malformed_crop_scale_yields_no_class(crop):
    assert classify_rendered_spacing([_obs({"top": 0}, crop_scale=crop)],
                                     {("p1", "v1"): _doc()}, 2) == []


@pytest.mark.parametrize("observations,scale", [
    ("nope", 2), ([None, 3, "x"], 2), ([_obs("not-a-dict")], 2),
    ([_obs({"top": -1, "right": True, "bottom": 1.5, "left": "0"})], 2),
    ([{"page": 1, "visual": "v1", "status": "measured", "insets_px_after": {"top": 0}}], 2),
    ([_obs({"top": 0}, status="unmeasured")], 2),
    ([_obs({"top": 0})], 0), ([_obs({"top": 0})], True), ([_obs({"top": 0})], float("nan")),
])
def test_malformed_input_yields_no_class(observations, scale):
    assert classify_rendered_spacing(observations, {("p1", "v1"): _doc()}, scale) == []


def _report(tmp_path, *, neighbour=None):
    report = _make_pbip(tmp_path / "r", pages=("p1",))
    if neighbour:
        path = report / "definition/pages/p1/visuals/v9/visual.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"name": "v9", "position": {**neighbour, "z": 2},
                                    "visual": {"visualType": "shape"}}), encoding="utf-8")
    return report


def _spacing(report, after, **extra):
    return {"source_sha256": source_digest(report), "scale": 2, "observation_sha256": "a" * 64,
            "observations": [_obs(after)], **extra}


def test_observed_edge_contact_on_selected_candidate_drives_one_trial(tmp_path):
    report = _report(tmp_path)
    plan = build_design_plan(report, _rendered_spacing=_spacing(
        report, {"top": 30, "right": 0, "bottom": 30, "left": 30}))
    assert plan["render_guided_trials"] == [{
        "page": "p1", "visual": "v1", "side": "right", "target": {"kind": "edge_contact", "side": "right"}, "growth_pbir": 8,
        "observation_sha256": "a" * 64, "status": "render_required"}]
    assert plan["verification"]["render_guided_trial_count"] == 1
    assert not plan["verification"]["net_improvement_verified"]
    op = plan["plan"]["operations"][-1]
    assert op["path"] == ["position", "width"] and (op["old"], op["value"]) == (200, 208)
    assert [i["cls"] for i in plan["rendered_spacing"]] == ["edge_contact"]


@pytest.mark.parametrize("case", ["stale", "two_sides", "not_effective", "overlap", "no_contact"])
def test_observed_trial_negative_controls(tmp_path, case):
    report = _report(tmp_path, neighbour={"x": 210, "y": 30, "width": 60, "height": 40} if case == "overlap" else None)
    after = {"top": 30, "right": 0, "bottom": 30, "left": 30}
    extra = {}
    if case == "stale":
        extra["source_sha256"] = "0" * 64
    elif case == "two_sides":
        after["top"] = 1
    elif case == "no_contact":
        after["right"] = 6
    elif case == "not_effective":
        extra["operations"] = [{"type": "container.padding.set",
                                "selector": {"page": "p1", "visual": "v1"},
                                "path": ["visual", "visualContainerObjects", "padding", 0, "properties", "top"],
                                "old": 4, "value": 12}]
        extra["observations"] = [_obs(after, insets_delta_px={"top": 0})]
    spacing = {**_spacing(report, after), **extra}
    plan = build_design_plan(report, _rendered_spacing=spacing)
    assert not plan.get("render_guided_trials")
    assert plan["verification"].get("render_guided_trial_count") is None


def test_compact_brief_keeps_three_most_actionable_spacing_items():
    sha = "a" * 64
    items = [{"page": "p1", "visual": f"v{n}", "side": "top", "px": 40, "cls": "plot_area_margin",
              "action": "hold_not_settable_in_pbir"} for n in range(6)]
    items += [{"page": "p1", "visual": "v9", "side": "right", "px": 0, "cls": "edge_contact",
               "action": "bounded_enlargement_trial"}, "garbage"]
    evidence = {
        "visual_qa": {"source_sha256": sha,
                      "spacing_audit": {"source_sha256": sha, "status": "pass", "finding_count": 0, "pages": []},
                      "spacing_repair_plan": {"plan": {"operations": []}, "held": [], "verification": {
                          "before_layout_finding_count": 0, "after_layout_finding_count": 0,
                          "affected_pages": []}},
                      "unified_findings": {"findings": []}, "coverage": {"mandatory_missing": []}},
        "story_triage": {"status": "diagnosed", "findings": []},
        "spacing_repair": {"status": "held", "render_loop": {
            "status": "blocked", "stop_reason": "render_budget", "attempts": [],
            "rendered_spacing": items}},
    }
    brief = design.compact_feedback(evidence, "b" * 64)
    spacing = brief["rendered"]["spacing"]
    assert [i["class"] for i in spacing] == ["edge_contact", "plot_area_margin", "plot_area_margin"]
    assert brief["rendered"]["spacing_omitted"] == 4
    assert len(json.dumps(brief["rendered"]["spacing"])) < 1024
    # Re-review F2: advisory-only table capacity is the point of surfacing;
    # it outranks margin holds instead of being cut off behind them.
    evidence["spacing_repair"]["render_loop"]["rendered_spacing"] = items[:6] + [
        {"page": "p1", "visual": "t1", "side": "bottom", "px": 50, "cls": "table_capacity_overflow",
         "action": "advisory_review"}]
    brief = design.compact_feedback(evidence, "b" * 64)
    assert brief["rendered"]["spacing"][0]["class"] == "table_capacity_overflow"


def _table_report(tmp_path, *, neighbour=None):
    report = _report(tmp_path, neighbour=neighbour)
    path = report / "definition/pages/p1/visuals/v1/visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["visualType"] = "tableEx"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return report


def _thumb(fraction, track=200):
    return {"top": 20, "bottom": 20 + round(track * fraction) - 1, "left": 380, "width": 16,
            "track_bottom": 20 + track - 1, "thumb_track_ratio": fraction}


def _residual_obs(thumb=None, signals=(), status="unchanged"):
    return {"page": "p1", "visual": "v1", "status": status, "residual": {
        "basis": "single_frame_candidate", "status": "measured", "insets_px": {
            "top": 30, "right": 30, "bottom": 30, "left": 30},
        "signals": list(signals), "crop_scale": [2.0, 2.0],
        **({"table_scroll_thumb": thumb} if thumb else {})}}


def test_near_fitting_table_is_advisory_only_with_its_measured_need(tmp_path):
    # #215 re-review R6b: the thumb detector cannot prove a thumb or its
    # disappearance, so table capacity never drives an automatic resize.
    report = _table_report(tmp_path)
    spacing = {**_spacing(report, {}), "observations": [_residual_obs(_thumb(0.8))]}
    plan = build_design_plan(report, _rendered_spacing=spacing)
    assert not plan.get("render_guided_trials")
    assert not any(op["path"] == ["position", "height"] for op in plan["plan"]["operations"])
    (item,) = plan["rendered_spacing"]
    # 200 px track at an estimated 80% hides ~50 screenshot px.
    assert (item["cls"], item["action"], item["px"]) == ("table_capacity_overflow", "advisory_review", 50)


@pytest.mark.parametrize("case", ["intentional", "horizontal_only", "no_room", "card", "unknown_residual",
                                  "malformed_thumb", "stale"])
def test_capacity_trial_negative_controls(tmp_path, case):
    report = (_report(tmp_path) if case == "card" else _table_report(
        tmp_path, neighbour={"x": 20, "y": 145, "width": 200, "height": 40} if case == "no_room" else None))
    obs = _residual_obs(_thumb(0.8))
    if case == "intentional":
        obs = _residual_obs(_thumb(0.6))
    elif case == "horizontal_only":
        obs = _residual_obs(None, [{"kind": "table_scrollbar_detected_review", "scope": "horizontal", "value": 1.0}])
    elif case == "unknown_residual":
        obs["residual"] = {"basis": "single_frame_candidate", "status": "unknown"}
    elif case == "malformed_thumb":
        obs["residual"]["table_scroll_thumb"] = {"top": "0", "thumb_track_ratio": 2}
    spacing = {**_spacing(report, {}), "observations": [obs]}
    if case == "stale":
        spacing["source_sha256"] = "0" * 64
    plan = build_design_plan(report, _rendered_spacing=spacing)
    assert not plan.get("render_guided_trials")
    classes = [i["cls"] for i in plan.get("rendered_spacing") or ()]
    expected = {"intentional": ["table_capacity_advisory"],
                "horizontal_only": ["table_horizontal_overflow"],
                "no_room": ["table_capacity_overflow"]}.get(case, [])
    assert classes == expected


def test_preserved_crop_residual_insets_are_classified_once():
    obs = _residual_obs()
    obs["residual"]["insets_px"] = {"top": 30, "right": 0, "bottom": 30, "left": 30}
    items = classify_rendered_spacing([obs], {("p1", "v1"): _doc()}, 2)
    assert [(i["cls"], i["side"], i.get("basis")) for i in items] == [
        ("edge_contact", "right", "single_frame_residual")]
    assert classify_rendered_spacing([{**obs, "residual": {"status": "unknown"}}],
                                     {("p1", "v1"): _doc()}, 2) == []
