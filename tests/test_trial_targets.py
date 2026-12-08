"""Render-guided trials are judged on their own target (review R6 on #215)."""
from __future__ import annotations

import pytest

from vqs.visual.candidate import trial_target_outcomes

EDGE = {"page": "p", "visual": "v", "target": {"kind": "edge_contact", "side": "right"}}
CAP = {"page": "p", "visual": "v", "target": {"kind": "table_capacity", "axis": "vertical"}}


def _obs(**extra):
    return {"page": "p", "visual": "v", "status": "measured", **extra}


def _thumb(ratio):
    return {"top": 10, "track_bottom": 200, "thumb_track_ratio": ratio}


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


@pytest.mark.parametrize("obs,improved", [
    (_obs(table_scroll_thumb_before=_thumb(0.75), table_scroll_thumb_after=_thumb(0.9)), True),
    (_obs(table_scroll_thumb_before=_thumb(0.75), table_scroll_thumb_after=_thumb(0.76)), False),
    # Thumb gone and the rows now end above the border: positive evidence.
    (_obs(table_scroll_thumb_before=_thumb(0.8), insets_px_before={"bottom": 3},
          insets_px_after={"bottom": 11}), True),
    # Thumb merely not detected: absence is never an improvement.
    (_obs(table_scroll_thumb_before=_thumb(0.8), insets_px_before={"bottom": 3},
          insets_px_after={"bottom": 3}), False),
    (_obs(table_scroll_thumb_before=_thumb(0.8), insets_px_before={"bottom": 3},
          insets_px_after={"bottom": 5}), False),
    (_obs(table_scroll_thumb_before=_thumb(0.8)), False),
    (_obs(table_scroll_thumb_after=_thumb(0.9)), False),  # no before measurement
    (_obs(table_scroll_thumb_before=_thumb(0.8), table_scroll_thumb_after={"thumb_track_ratio": "x"}), False),
])
def test_capacity_needs_positive_evidence_of_more_capacity(obs, improved):
    assert trial_target_outcomes([CAP], [obs])[0]["improved"] is improved


@pytest.mark.parametrize("trial", [
    {}, {"page": "p", "visual": "v"}, {**EDGE, "target": {"kind": "other"}}, "x",
    {**EDGE, "target": {"kind": "edge_contact", "side": ["right"]}},  # unhashable side
    {**EDGE, "page": ["p"]}, {**EDGE, "target": {"kind": "edge_contact", "side": "middle"}},
])
def test_malformed_or_unknown_targets_are_unproven(trial):
    obs = _obs(insets_px_before={"right": 1}, insets_px_after={"right": 9})
    assert trial_target_outcomes([trial], [obs])[0]["improved"] is False


def test_wrong_shaped_observations_block_without_crashing():
    bad = [{"page": ["p"], "visual": "v", "status": "measured"}, "x", None,
           _obs(insets_px_before=[1], insets_px_after={"right": 9})]
    assert [o["improved"] for o in trial_target_outcomes([EDGE, CAP], bad)] == [False, False]
