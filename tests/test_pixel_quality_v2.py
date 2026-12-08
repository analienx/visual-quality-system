"""Tests for WP-53 Pixel QA v2: padding profiles, edge clipping, local contrast,
broken visuals, table scrollbars, intersection occlusion, and state diffing.
"""
from __future__ import annotations

import pytest

from vqs.visual.pixel_quality import (
    INTERSECTION_SCHEMA,
    audit_intersections,
    inspect_pixels,
)
from vqs.visual.state_diff import SCHEMA as STATE_DIFF_SCHEMA
from vqs.visual.state_diff import diff_visual_states


def _canvas(
    width: int = 200,
    height: int = 140,
    *,
    bg: tuple[int, int, int] = (242, 243, 246),
    rects: tuple[tuple[int, int, int, int, tuple[int, int, int]], ...] = (),
) -> bytes:
    raw = bytearray(bytes(bg) * (width * height))
    for x0, y0, x1, y1, color in rects:
        c = bytes(color)
        for y in range(max(0, y0), min(height, y1)):
            for x in range(max(0, x0), min(width, x1)):
                at = (y * width + x) * 3
                raw[at:at + 3] = c
    return bytes(raw)


def test_type_aware_padding_skew_catches_28pct_chart_imbalance_without_false_failing_clean_chart():
    navy = (20, 45, 100)
    # 1. Clean balanced column chart (even left/right & top/bottom margins + title + plot body).
    clean = _canvas(200, 140, rects=(
        (20, 10, 120, 20, navy),   # title
        (22, 34, 60, 118, navy),   # bar 1
        (80, 44, 118, 118, navy),  # bar 2
        (138, 54, 176, 118, navy), # bar 3
    ))
    res_clean = inspect_pixels(clean, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res_clean["status"] == "no_pixel_issue_proven"
    assert res_clean["metrics"]["title_to_body_gap_fraction"] is not None
    assert res_clean["metrics"]["body_left_margin_fraction"] is not None
    assert res_clean["metrics"]["edge_clipping_sides"] == []

    # 2. Asymmetric chart (left margin 6%, right margin 34% -> 28% skew < old 40% limit, now caught!).
    skewed = _canvas(200, 140, rects=(
        (12, 16, 130, 26, navy),
        (12, 36, 50, 120, navy),
        (60, 46, 98, 120, navy),
        (106, 56, 132, 120, navy),
    ))
    res_skew = inspect_pixels(skewed, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res_skew["status"] == "review_required"
    assert "unbalanced_visual_padding_review" in {f["kind"] for f in res_skew["findings"]}


def test_edge_clipping_detects_text_or_bar_touching_right_boundary_but_ignores_full_border():
    navy = (20, 45, 100)
    # Bar/label running flush into right edge (x=198..200).
    clipped = _canvas(200, 140, rects=(
        (20, 20, 160, 40, navy),
        (20, 55, 200, 80, navy),  # touches right edge!
        (20, 95, 150, 115, navy),
    ))
    res = inspect_pixels(clipped, 200, 140, 3, visual_type="clusteredBarChart")
    assert res["status"] == "review_required"
    assert "right" in res["metrics"]["edge_clipping_sides"]
    assert "edge_clipping_review" in {f["kind"] for f in res["findings"]}

    # Full 4-sided container border + well-padded interior must NOT trigger edge clipping.
    framed = _canvas(200, 140, rects=(
        (0, 0, 200, 2, navy), (0, 138, 200, 140, navy),
        (0, 0, 2, 140, navy), (198, 0, 200, 140, navy),
        (24, 24, 176, 116, navy),
    ))
    res_framed = inspect_pixels(framed, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res_framed["metrics"]["edge_clipping_sides"] == []


def test_low_rendered_local_contrast_flags_faint_labels_even_without_static_color_pair():
    # Faint grey (196, 198, 202) over light background (242, 243, 246): delta > 32, contrast ~1.58 < 3.0!
    faint = (196, 198, 202)
    raw = _canvas(200, 140, rects=(
        (20, 20, 180, 45, faint),
        (20, 60, 180, 120, faint),
    ))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res["metrics"]["median_local_contrast_ratio"] < 3.0
    assert "low_rendered_contrast_review" in {f["kind"] for f in res["findings"]}


def test_broken_visual_error_box_signature_caught_even_though_not_all_white():
    # Centered small error box/X-icon on a column chart (density ~3%, centered 40x22px).
    grey = (110, 112, 118)
    raw = _canvas(200, 140, rects=((80, 59, 120, 81, grey),))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredColumnChart")
    kinds = {f["kind"] for f in res["findings"]}
    assert "broken_or_placeholder_visual_review" in kinds


def test_table_scrollbar_and_trailing_dead_column_detected():
    navy = (25, 40, 80)
    thumb = (140, 145, 155)
    # Table with content on left 60% + vertical scrollbar strip at x=191..195.
    raw = _canvas(200, 140, rects=(
        (10, 12, 115, 28, navy),   # header
        (10, 36, 115, 52, navy),   # row 1
        (10, 60, 115, 76, navy),   # row 2
        (10, 84, 115, 100, navy),  # row 3
        (10, 108, 115, 124, navy), # total
        (191, 20, 195, 100, thumb), # vertical scrollbar thumb
    ))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="pivotTable")
    assert res["metrics"]["scrollbar_detected_vertical"] is True
    assert "table_scrollbar_detected_review" in {f["kind"] for f in res["findings"]}

    # Table without scrollbar, wide right-side dead whitespace (>28% empty right band).
    dead_right = _canvas(200, 140, rects=(
        (8, 14, 110, 34, navy),
        (8, 44, 110, 64, navy),
        (8, 74, 110, 94, navy),
        (8, 104, 110, 124, navy),
    ))
    res_dead = inspect_pixels(dead_right, 200, 140, 3, visual_type="tableEx")
    assert "table_trailing_dead_space_review" in {f["kind"] for f in res_dead["findings"]}


def test_f04_intersection_audit_catches_foreground_opaque_shape_covering_chart():
    """F04 exact reproduction: an opaque decorative shape with HIGHER z-order covering a
    chart has transition_rate == 0.0 and MUST be flagged rendered_occlusion_suspect,
    while a decorative card strictly BEHIND a KPI remains decorative_layering_benign.
    """
    canvas = _canvas(200, 140, rects=(
        (10, 10, 90, 60, (225, 232, 245)),   # flat decorative background behind KPI
        (110, 20, 180, 90, (200, 210, 225)), # opaque foreground shape covering chart -> 0 transitions!
    ))
    res = audit_intersections(
        canvas, 200, 140, 3,
        intersections=[
            # 1. Legitimate background card strictly behind KPI (from_z=1 < to_z=5, contains KPI).
            {
                "page_id": "p1",
                "from_visual_id": "bg_shape", "from_visual_type": "shape",
                "to_visual_id": "kpi1", "to_visual_type": "card",
                "from_z_order": 1, "to_z_order": 5,
                "layering": "second_above_first",
                "from_bbox_px": [10, 10, 90, 60],
                "to_bbox_px": [15, 15, 85, 55],
                "intersection_bbox_px": [15, 15, 85, 55],
            },
            # 2. Opaque foreground shape ON TOP of chart (from_z=10 > to_z=1), transition_rate == 0.0!
            {
                "page_id": "p1",
                "from_visual_id": "cover_shape", "from_visual_type": "shape",
                "to_visual_id": "chart1", "to_visual_type": "clusteredColumnChart",
                "from_z_order": 10, "to_z_order": 1,
                "layering": "first_above_second",
                "from_bbox_px": [110, 20, 180, 90],
                "to_bbox_px": [110, 20, 180, 90],
                "intersection_bbox_px": [110, 20, 180, 90],
            },
            # 3. Unknown z-order overlap -> must fail closed as suspect, never benign pass!
            {
                "page_id": "p1",
                "from_visual_id": "mystery_shape", "from_visual_type": "shape",
                "to_visual_id": "chart2", "to_visual_type": "barChart",
                "layering": "z_order_unknown",
                "intersection_bbox_px": [110, 20, 180, 90],
            },
        ],
    )
    assert res["schema"] == INTERSECTION_SCHEMA
    assert res["status"] == "review_required"
    by_pair = {(r["from_visual_id"], r["to_visual_id"]): r for r in res["intersections"]}
    assert by_pair[("bg_shape", "kpi1")]["classification"] == "decorative_layering_benign"
    assert by_pair[("cover_shape", "chart1")]["transition_rate"] == 0.0
    assert by_pair[("cover_shape", "chart1")]["classification"] == "rendered_occlusion_suspect"
    assert by_pair[("cover_shape", "chart1")]["reason"] == "foreground_decorative_covers_data_visual"
    assert by_pair[("mystery_shape", "chart2")]["classification"] == "rendered_occlusion_suspect"
    assert by_pair[("mystery_shape", "chart2")]["reason"] == "z_order_unknown_or_tied"


def test_f06_empty_state_diff_and_missing_expected_targets_block_never_clean():
    """F06 exact reproduction: empty crops or missing expected targets must return blocked."""
    empty_res = diff_visual_states([], [], expected_filtered_targets=["ch1"])
    assert empty_res["status"] == "blocked"
    assert empty_res["missing_expected_targets"] == ["ch1"]

    navy = (20, 45, 100)
    clean_chart = _canvas(160, 100, rects=((20, 20, 140, 80, navy),))
    partial = [{"page_id": "p1", "visual_id": "slicer1", "visual_type": "slicer",
                "width": 160, "height": 100, "channels": 3, "pixels": clean_chart}]
    missing_res = diff_visual_states(
        partial, partial, source_visual_id="slicer1", expected_filtered_targets=["missing_chart"],
    )
    assert missing_res["status"] == "blocked"
    assert missing_res["missing_expected_targets"] == ["missing_chart"]
    assert any(f["subtype"] == "missing_expected_state_target" for f in missing_res["findings"])


def test_state_diff_detects_unexpectedly_frozen_visual_and_interaction_blank_regression():
    navy = (20, 45, 100)
    clean_chart = _canvas(160, 100, rects=((20, 20, 140, 80, navy),))
    blank_chart = _canvas(160, 100)
    before = [
        {"page_id": "p1", "visual_id": "slicer1", "visual_type": "slicer", "width": 160, "height": 100, "channels": 3, "pixels": clean_chart},
        {"page_id": "p1", "visual_id": "chart_frozen", "visual_type": "clusteredColumnChart", "width": 160, "height": 100, "channels": 3, "pixels": clean_chart},
        {"page_id": "p1", "visual_id": "chart_broken", "visual_type": "clusteredColumnChart", "width": 160, "height": 100, "channels": 3, "pixels": clean_chart},
    ]
    after = [
        {"page_id": "p1", "visual_id": "slicer1", "visual_type": "slicer", "width": 160, "height": 100, "channels": 3, "pixels": clean_chart},
        {"page_id": "p1", "visual_id": "chart_frozen", "visual_type": "clusteredColumnChart", "width": 160, "height": 100, "channels": 3, "pixels": clean_chart},
        {"page_id": "p1", "visual_id": "chart_broken", "visual_type": "clusteredColumnChart", "width": 160, "height": 100, "channels": 3, "pixels": blank_chart},
    ]
    res = diff_visual_states(
        before, after,
        source_visual_id="slicer1",
        expected_filtered_targets=["chart_frozen", "chart_broken"],
    )
    assert res["schema"] == STATE_DIFF_SCHEMA
    assert res["status"] == "fail"
    assert res["changed_count"] == 1
    assert res["changed_targets"] == [{"page_id": "p1", "visual_id": "chart_broken"}]
    subtypes = {f["subtype"] for f in res["findings"]}
    assert "unexpectedly_frozen_visual" in subtypes
    assert "interaction_introduced_rendered_data_visual_blank" in subtypes

    # Malformed diff inputs fail closed.
    with pytest.raises(ValueError, match="mismatched"):
        diff_visual_states(before[:1], after)


@pytest.mark.parametrize("frame_px", [0, 1, 2, 3])
def test_wp58_title_and_thin_frame_cannot_hide_asymmetric_plot(frame_px):
    navy = (20, 45, 100)
    frame = (
        (0, 0, 200, frame_px, navy),
        (0, 140 - frame_px, 200, 140, navy),
        (0, 0, frame_px, 140, navy),
        (200 - frame_px, 0, 200, 140, navy),
    )
    raw = _canvas(200, 140, rects=(*frame,
        (20, 10, 180, 20, navy),
        (12, 40, 52, 118, navy),
        (65, 50, 106, 118, navy),
        (112, 60, 125, 118, navy),
    ))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res["metrics"]["body_left_margin_fraction"] == pytest.approx(0.06)
    assert res["metrics"]["body_right_margin_fraction"] == pytest.approx(0.375)
    assert "unbalanced_visual_padding_review" in {f["kind"] for f in res["findings"]}
    assert res["metrics"]["edge_clipping_sides"] == []


@pytest.mark.parametrize("bg,ink", [((242,243,246),(20,45,100)), ((15,23,42),(230,233,240))])
def test_wp58_thin_frame_preserves_real_inner_edge_clipping(bg, ink):
    frame = ((0,0,200,2,ink), (0,138,200,140,ink),
             (0,0,2,140,ink), (198,0,200,140,ink))
    raw = _canvas(200, 140, bg=bg, rects=(*frame,
        (20,10,120,20,ink), (20,40,198,70,ink), (20,90,150,115,ink)))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredBarChart")
    assert "right" in res["metrics"]["edge_clipping_sides"]
    assert "edge_clipping_review" in {f["kind"] for f in res["findings"]}


def test_wp58_header_gap_measures_actual_rows_not_scan_limit():
    navy = (20, 45, 100)
    raw = _canvas(200, 140, rects=((20,10,120,20,navy), (20,88,180,118,navy)))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredBarChart")
    assert res["metrics"]["title_to_body_gap_fraction"] == pytest.approx(68/140, abs=0.0001)
    assert res["metrics"]["body_top_margin_fraction"] == pytest.approx(88/140, abs=0.0001)
    kinds = {f["kind"] for f in res["findings"]}
    assert "unbalanced_visual_padding_review" in kinds


def test_wp58_no_header_invented_for_continuous_foreground():
    raw = _canvas(200, 140, rects=((20,10,180,118,(20,45,100)),))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res["metrics"]["title_to_body_gap_fraction"] is None
    assert res["metrics"]["body_top_margin_fraction"] is None


def test_wp58_balanced_framed_body_does_not_trigger_padding_review():
    ink = (20,45,100)
    raw = _canvas(200,140,rects=(
        (0,0,200,2,ink), (0,138,200,140,ink),
        (0,0,2,140,ink), (198,0,200,140,ink),
        (20,10,180,20,ink), (20,40,180,118,ink)))
    res = inspect_pixels(raw,200,140,3,visual_type="clusteredColumnChart")
    assert "unbalanced_visual_padding_review" not in {f["kind"] for f in res["findings"]}
    assert res["metrics"]["left_margin_fraction"] == pytest.approx(0.1)


def test_wp58_unrelated_budget_does_not_hide_clipping_and_body_padding():
    ink = (20, 45, 100)
    raw = _canvas(200, 140, rects=(
        (20, 10, 180, 20, ink), (70, 40, 200, 70, ink),
        (70, 90, 150, 115, ink),
    ))
    res = inspect_pixels(raw, 200, 140, 3, visual_type="clusteredBarChart",
                         requirements={"min_content_width": 0.6})
    assert res["status"] == "review_required"
    kinds = {f["kind"] for f in res["findings"]}
    assert "edge_clipping_review" in kinds
    assert "unbalanced_visual_padding_review" in kinds
    assert "content_budget_violation" not in kinds


def test_rendered_content_bbox_and_insets_measured_in_pixels():
    ink = (20, 45, 100)
    # 2px frame + content occupying x=[20..179], y=[12..117] inside 200x140 crop.
    framed = _canvas(200, 140, rects=(
        (0, 0, 200, 2, ink), (0, 138, 200, 140, ink),
        (0, 0, 2, 140, ink), (198, 0, 200, 140, ink),
        (20, 12, 180, 118, ink),
    ))
    res = inspect_pixels(framed, 200, 140, 3, visual_type="clusteredColumnChart")
    assert res["metrics"]["frame_inset_px"] == 2
    assert res["metrics"]["content_bbox_px"] == [20, 12, 180, 118]
    assert res["metrics"]["rendered_insets_px"] == {
        "top": 12, "right": 20, "bottom": 22, "left": 20,
    }
    # Blank canvas must not fabricate pixel content boundaries.
    blank = _canvas(200, 140)
    res_blank = inspect_pixels(blank, 200, 140, 3, visual_type="clusteredColumnChart")
    assert "rendered_insets_px" not in res_blank["metrics"]
    assert "content_bbox_px" not in res_blank["metrics"]
