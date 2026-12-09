"""Render-guided trials are judged on their own target (review R6 on #215)."""
from __future__ import annotations

import pytest

from vqs.visual.candidate import trial_target_outcomes

EDGE = {"page": "p", "visual": "v", "target": {"kind": "edge_contact", "side": "right"}}
CAP = {"page": "p", "visual": "v", "target": {"kind": "table_capacity", "axis": "vertical"}}
SCOPE = {"status": "presentation_only", "visuals": [["p", "v"]]}
PAGES = [{"page": "p", "pixels_changed": 40, "pixels_unexplained": 0}]


def _obs(**extra):
    return {"page": "p", "visual": "v", "status": "measured", **extra}


@pytest.mark.parametrize("obs,improved", [
    (_obs(insets_px_before={"right": 1}, insets_px_after={"right": 9}), True),
    (_obs(insets_px_before={"right": 1}, insets_px_after={"right": 1}), False),
    # Within Desktop's 3 px placement slack: jitter, not repair.
    (_obs(insets_px_before={"right": 1}, insets_px_after={"right": 4}), False),
    (_obs(insets_px_before={"right": 1}, insets_px_after={"left": 9}), False),  # side not measured
    ({**_obs(insets_px_before={"right": 1}, insets_px_after={"right": 9}), "status": "unmeasured"}, False),
    # The reviewer's probe: an unrelated signal cleared, target unmeasured.
    (_obs(cleared=1, signals=[{"kind": "unbalanced_visual_padding_review", "change": "cleared"}]), False),
])
def test_edge_contact_needs_its_own_inset_to_grow(obs, improved):
    assert trial_target_outcomes([EDGE], [obs])[0]["improved"] is improved


@pytest.mark.parametrize("trial", [
    {}, {"page": "p", "visual": "v"}, {**EDGE, "target": {"kind": "other"}}, "x",
    {**EDGE, "target": {"kind": "edge_contact", "side": ["right"]}},  # unhashable side
    {**EDGE, "page": ["p"]}, {**EDGE, "target": {"kind": "edge_contact", "side": "middle"}},
    CAP,  # table capacity is advisory only: never a trial target
])
def test_malformed_or_unknown_targets_are_unproven(trial):
    obs = _obs(insets_px_before={"right": 1}, insets_px_after={"right": 9})
    assert trial_target_outcomes([trial], [obs])[0]["improved"] is False


def test_wrong_shaped_observations_block_without_crashing():
    bad = [{"page": ["p"], "visual": "v", "status": "measured"}, "x", None,
           _obs(insets_px_before=[1], insets_px_after={"right": 9})]
    assert [o["improved"] for o in trial_target_outcomes([EDGE, CAP], bad)] == [False, False]


def _select(obs, *, targets=(EDGE,), source_improved=False):
    from vqs.visual.candidate import select_observed_candidate

    outcomes = None if targets is None else trial_target_outcomes(list(targets), [obs])
    return select_observed_candidate(SCOPE, PAGES, [obs], source_improved=source_improved,
                                     target_outcomes=outcomes)


def test_a_measured_target_gain_alone_prefers_the_candidate():
    # Re-review R6a: source-neutral, nothing else cleared; the trial's own
    # measured gain is the positive evidence.
    obs = _obs(insets_px_before={"right": 0}, insets_px_after={"right": 12})
    assert _select(obs)["action"] == "prefer_candidate_for_review"
    # Without targets the same pixels prove nothing.
    assert _select(obs, targets=None)["action"] == "hold_candidate"


@pytest.mark.parametrize("source_improved", [False, True])
def test_unrelated_improvement_never_stands_in_for_the_target(source_improved):
    obs = _obs(insets_px_before={"right": 0}, insets_px_after={"right": 1}, cleared=1,
               signals=[{"kind": "unbalanced_visual_padding_review", "change": "cleared"}])
    assert _select(obs, source_improved=source_improved)["action"] == "hold_candidate"


def test_guards_still_run_before_a_target_gain():
    obs = _obs(insets_px_before={"right": 0}, insets_px_after={"right": 12}, new=1,
               signals=[{"kind": "edge_clipping_review", "change": "new"}])
    assert _select(obs)["action"] == "retain_baseline"
    assert _select({**obs, "new": 0, "status": "unmeasured"})["action"] == "hold_candidate"
