"""WP-59: verify the actual emitted repair, not an earlier simulation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_v041_stabilization import _single_page_report
from vqs.pbir import source_digest
from vqs.repair import spacing_repair as repair
from vqs.visual.spacing_audit import audit_spacing


def _visual(name, x, y, w, h, **extra):
    return {"name": name, "position": {"x": x, "y": y, "width": w, "height": h, "z": 10},
            "visual": {"visualType": "card"}, **extra}


def _policy(sha):
    return {"schema": "vqs.spacing-policy/1", "source_sha256": sha,
            "rules": {"min_page_margin": 20, "max_page_margin_skew": 10}}


def test_policy_margin_repair_translates_page_without_resizing(tmp_path: Path):
    report = _single_page_report(tmp_path, (500, 300), {
        "a": _visual("a", 10, 5, 190, 100),
        "b": _visual("b", 220, 5, 190, 100),
    })
    sha = source_digest(report)
    result = repair.build_spacing_plan(report, policy=_policy(sha))
    assert result["verification"]["net_improvement_verified"]
    assert result["verification"]["policy_mandated_edit_count"] == 4
    edits = {(e["visual"], e["path"][-1]): e["new"] - e["old"] for e in result["edits"]}
    assert edits == {("a", "x"): 35, ("b", "x"): 35, ("a", "y"): 15, ("b", "y"): 15}
    assert source_digest(report) == sha
    # Exercise the actual candidate-only repair engine, not manual JSON mutation.
    from vqs.repair.execute import apply_plan

    candidate = tmp_path / "Candidate.Report"
    applied = apply_plan(result["plan"], str(report), str(candidate))
    assert applied["verdict"] == "applied", applied
    for op in result["plan"]["operations"]:
        doc = json.loads((candidate / op["writes"][0]).read_text(encoding="utf-8"))
        assert doc["position"][op["path"][-1]] == op["value"]
    from vqs.visual.spacing_audit import audit_report_spacing

    after = audit_report_spacing(candidate, policy=_policy(source_digest(candidate)))
    assert not any(f["subtype"].startswith("page_margin") for f in after["findings"])
    assert source_digest(report) == sha


def test_impossible_minimum_margin_is_held_without_unsafe_shrink(tmp_path):
    report = _single_page_report(tmp_path, (200, 200), {
        "a": _visual("a", 5, 5, 190, 100),
    })
    result = repair.build_spacing_plan(report, policy=_policy(source_digest(report)))
    assert result["edits"] == []
    assert result["plan"]["operations"] == []
    assert not result["verification"]["net_improvement_verified"]
    assert result["held"]


def test_group_pruning_must_not_emit_colliding_partial_batch(tmp_path, monkeypatch):
    report = _single_page_report(tmp_path, (500, 300), {
        "g": {"name": "g", "position": {"x": 100, "y": 10, "width": 180, "height": 200, "z": 1},
              "visualGroup": {"displayName": "Group", "groupMode": "ScaleMode"}},
        "a": _visual("a", 20, 20, 50, 50, parentGroupName="g"),
        "b": _visual("b", 90, 20, 50, 50, parentGroupName="g"),
    })

    def batch(*_args, **_kwargs):
        return [
            {"page": "P1", "visual": "a", "op": "spacing.adjust",
             "path": ["position", "x"], "old": 120, "new": 170, "basis": "advisory", "reason": "test"},
            {"page": "P1", "visual": "b", "op": "spacing.adjust",
             "path": ["position", "x"], "old": 190, "new": 250, "basis": "advisory", "reason": "test"},
        ], []

    monkeypatch.setattr(repair, "solve_spacing_repairs", batch)
    result = repair.build_spacing_plan(report)
    assert result["edits"] == []
    assert result["plan"]["operations"] == []
    assert not result["verification"]["net_improvement_verified"]
    assert any("overlap" in h.get("reason", "") for h in result["held"])


def test_same_id_tight_gutter_magnitude_cannot_worsen():
    page = {"page": "p1", "width": 500, "height": 300, "visuals": [
        {"visual": "a", "type": "card", "position": {"x": 20, "y": 20, "width": 100, "height": 100}},
        {"visual": "b", "type": "card", "position": {"x": 124, "y": 20, "width": 100, "height": 100}},
    ]}
    before = {v["visual"]: dict(v["position"]) for v in page["visuals"]}
    after = {k: dict(v) for k, v in before.items()}
    after["b"]["x"] = 121
    assert any(f["subtype"] == "tight_visual_gutter" for f in audit_spacing([page])["findings"])
    ok, reason = repair._layout_improves(page, before, after)
    assert not ok
    assert "worsened discrepancy" in reason


@pytest.mark.parametrize("kind", ["shape", "visualGroup"])
def test_policy_translation_holds_anchored_decorative_or_group_geometry(kind):
    page = {"page": "p1", "width": 500, "height": 300, "visuals": [
        {"visual": "a", "type": "card", "position": {"x": 5, "y": 5, "width": 100, "height": 100}},
        {"visual": "anchor", "type": kind, "position": {"x": 0, "y": 0, "width": 500, "height": 300}},
    ]}
    sha = "a" * 64
    policy = _policy(sha)
    edits, held = repair.solve_spacing_repairs(
        [page], audit_spacing([page], policy=policy, source_sha256=sha),
        policy=policy, source_sha256=sha)
    assert edits == []
    assert held


def test_fractional_translation_preserves_relative_positions():
    from fractions import Fraction

    page = {"page": "p1", "width": 500, "height": 300, "visuals": [
        {"visual": "a", "type": "card", "position": {"x": 10.001, "y": 5.003, "width": 190, "height": 100}},
        {"visual": "b", "type": "card", "position": {"x": 220.007, "y": 5.003, "width": 190, "height": 100}},
    ]}
    original = {v["visual"]: dict(v["position"]) for v in page["visuals"]}
    trial, why = repair._margin_translation(page, original, _policy("a"*64), 500, 300)
    assert why is None
    assert trial is not None
    def delta(v, axis):
        return Fraction(str(trial[v][axis])) - Fraction(str(original[v][axis]))
    assert delta("a", "x") == delta("b", "x")
    assert delta("a", "y") == delta("b", "y")
    assert trial["a"]["width"] == original["a"]["width"]
    assert trial["b"]["height"] == original["b"]["height"]
