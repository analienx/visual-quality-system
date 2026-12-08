"""Scale-aware table scroll thumb: an estimated thumb/track ratio, or nothing."""
from __future__ import annotations

import pytest

from vqs.visual.pixel_quality import inspect_pixels

W, H = 400, 240


def _crop(*, thumb=(30, 169), thumb_x=(368, 384), touch=False, rows_to=220):
    px = bytearray(b"\xff" * (W * H * 3))

    def fill(x0, x1, y0, y1, rgb):
        for y in range(y0, y1):
            for x in range(x0, x1):
                px[(y * W + x) * 3:(y * W + x) * 3 + 3] = rgb
    for top in range(30, rows_to, 20):  # text rows, 12 px tall
        fill(20, 300, top, top + 12, b"\x30\x30\x30")
    if touch:
        fill(300, thumb_x[0], 60, 64, b"\x30\x30\x30")
    if thumb:
        fill(*thumb_x, *thumb, b"\xaf\xae\xad")
    return bytes(px)


def _thumb(raw, scale=2.0):
    found = inspect_pixels(raw, W, H, 3, visual_type="tableEx", px_scale=scale)
    return found, found["metrics"].get("table_scroll_thumb")


def test_unscrolled_thumb_yields_thumb_track_ratio():
    found, thumb = _thumb(_crop())
    assert thumb["top"] == 30 and thumb["bottom"] == 168 and thumb["track_bottom"] == 221
    assert thumb["thumb_track_ratio"] == pytest.approx(139 / 192, abs=1e-3)
    assert any(f["kind"] == "table_scrollbar_detected_review" and f["vertical"] for f in found["findings"])


@pytest.mark.parametrize("case", ["no_scale", "no_thumb", "scrolled", "touches_content",
                                  "too_wide", "fills_track", "not_table", "offset_from_grid",
                                  "ragged_bar"])
def test_uncertain_bars_never_yield_a_size(case):
    kwargs = {}
    if case == "no_thumb":
        kwargs["thumb"] = None
    elif case == "scrolled":
        kwargs["thumb"] = (100, 200)
    elif case == "touches_content":
        kwargs["touch"] = True
    elif case == "too_wide":
        kwargs["thumb_x"] = (340, 390)
    elif case == "fills_track":
        kwargs["thumb"] = (30, 221)
    elif case == "offset_from_grid":  # review R5: bar starting 30 px under the grid's ink
        kwargs["thumb"] = (60, 169)
    raw = _crop(**kwargs)
    if case == "ragged_bar":  # columns of different lengths: not one solid thumb
        px = bytearray(raw)
        for y in range(120, 169):
            for x in range(376, 384):
                px[(y * W + x) * 3:(y * W + x) * 3 + 3] = bytes((255, 255, 255))
        raw = bytes(px)
    if case == "no_scale":
        found = inspect_pixels(raw, W, H, 3, visual_type="tableEx")
        assert found["metrics"]["table_scroll_thumb"] is None
        return
    if case == "not_table":
        found = inspect_pixels(raw, W, H, 3, visual_type="card", px_scale=2.0)
        assert found["metrics"]["table_scroll_thumb"] is None
        return
    assert _thumb(raw)[1] is None


def test_a_title_above_the_header_still_measures():
    # Real Desktop matrices: a title block, then the thumb at the header
    # row's top, a few px above the header text (live seeded frames).
    px = bytearray(_crop(thumb=(26, 169)))
    for y in range(4, 14):
        for x in range(20, 200):
            px[(y * W + x) * 3:(y * W + x) * 3 + 3] = b"\x30\x30\x30"
    _, thumb = _thumb(bytes(px))
    assert thumb is not None and thumb["top"] == 26
