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


def test_intersection_audit_separates_benign_background_card_from_data_occlusion():
    # Page canvas 200x140: flat pastel background card under a KPI vs dense striped collision.
    canvas = _canvas(200, 140, rects=(
        (10, 10, 90, 60, (225, 232, 245)),  # flat decorative card surface
    ))
    # Paint dense alternating vertical strokes in second intersection (110..170, 20..80).
    buf = bytearray(canvas)
    for y in range(20, 80):
        for x in range(110, 170):
            color = b"\x14\x20\x40" if (x % 3 == 0) else b"\xf2\xf3\xf6"
            at = (y * 200 + x) * 3
            buf[at:at + 3] = color
    res = audit_intersections(
        bytes(buf), 200, 140, 3,
        intersections=[
            {
                "page_id": "p1",
                "from_visual_id": "bg_shape", "from_visual_type": "shape",
                "to_visual_id": "kpi1", "to_visual_type": "card",
                "intersection_bbox_px": [15, 15, 85, 55],
            },
            {
                "page_id": "p1",
                "from_visual_id": "slicer1", "from_visual_type": "slicer",
                "to_visual_id": "chart1", "to_visual_type": "clusteredColumnChart",
                "intersection_bbox_px": [110, 20, 170, 80],
            },
        ],
    )
    assert res["schema"] == INTERSECTION_SCHEMA
    assert res["status"] == "review_required"
    by_pair = {(r["from_visual_id"], r["to_visual_id"]): r["classification"] for r in res["intersections"]}
    assert by_pair[("bg_shape", "kpi1")] == "decorative_layering_benign"
    assert by_pair[("slicer1", "chart1")] == "rendered_occlusion_suspect"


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
