"""Textbox inspector: geometry signals from one crop, no OCR; negative controls."""
from __future__ import annotations

import json

import pytest

from vqs.visual.compare import _observed_quality_delta, _signal_changes, _textbox_font_px
from vqs.visual.text_quality import contrast_ratio, inspect_text, translation_match

BG, INK = (28, 38, 31), (244, 246, 248)


def _crop(lines=((20, 34),), *, w=200, h=60, x0=6, x1=150, ink=INK, bg=BG, noise=0):
    px = [[bg] * w for _ in range(h)]
    for top, bottom in lines:
        for y in range(top, bottom):
            for x in range(x0, x1):
                if (x // 3 + y - top) % 2 == 0:    # glyph-like strokes that move with the line
                    px[y][x] = ink
    for k in range(noise):                         # scattered non-background pixels
        px[(k * 7) % h][(k * 13) % w] = (200, 30, 30)
    return bytes(v for row in px for p in row for v in p), w, h


def _inspect(raw, w, h, **kw):
    return inspect_text(raw, w, h, 3, font_px=kw.pop("font_px", 16.0), **kw)


def test_single_line_is_measured():
    raw, w, h = _crop()
    result = _inspect(raw, w, h)
    assert result["status"] == "measured"
    m = result["metrics"]
    assert m["line_bands"] == [[20, 33]] and m["alignment"] == "left"
    assert m["rendered_insets_px"]["left"] == 6 and m["contrast_ratio"] == contrast_ratio(INK, BG) > 4.5
    assert result["findings"] == []


def test_clipped_ink_is_a_new_signal():
    before, after = _crop(), _crop(x0=0)
    changes = _signal_changes(_inspect(*before), _inspect(*after), visual_type="textbox")
    assert [(c["kind"], c["scope"], c["change"]) for c in changes] == [("edge_clipping_review", "left", "new")]


def test_line_count_is_metadata_never_a_selector_signal():
    # Re-review F3b: 1 -> 2 lines with ample whitespace is wrapping, not a
    # regression, and 2 -> 1 is not a quality win; bands stay as metrics.
    one, two = _inspect(*_crop()), _inspect(*_crop(((10, 24), (32, 46))))
    assert len(two["metrics"]["line_bands"]) == 2
    assert _signal_changes(one, two, visual_type="textbox") == []
    assert _signal_changes(two, one, visual_type="textbox") == []


@pytest.mark.parametrize("offset", [0, 1, 2])
def test_bordered_textbox_is_unknown_never_four_sided_clipping(offset):
    # Re-review F3a: a 2 px grey frame (at or just inside the crop edge)
    # around two centred lines is not text touching every edge.
    raw, w, h = _crop(((14, 24), (34, 44)), x0=40, x1=160)
    px = bytearray(raw)
    for y in range(h):
        for x in range(w):
            if (offset <= x < offset + 2 or w - offset - 2 <= x < w - offset
                    or offset <= y < offset + 2 or h - offset - 2 <= y < h - offset):
                px[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes((150, 150, 150))
    result = _inspect(bytes(px), w, h)
    assert result["status"] == "unknown" and result["findings"] == []
    assert _signal_changes(result, _inspect(raw, w, h), visual_type="textbox") is None


def test_a_gap_shorter_than_the_line_gap_does_not_split_a_line():
    """Descender/ascender gaps under 0.3 em stay one band (font 16 px -> 5 px gap)."""
    result = _inspect(*_crop(((20, 28), (31, 36))))
    assert result["metrics"]["line_bands"] == [[20, 35]]


def test_contrast_drop_is_a_new_signal():
    dim = (70, 80, 72)                             # ~2:1 against BG
    changes = _signal_changes(_inspect(*_crop()), _inspect(*_crop(ink=dim)), visual_type="textbox")
    assert [(c["kind"], c["change"]) for c in changes] == [("text_low_contrast_review", "new")]


def test_unreliable_background_is_unknown():
    raw, w, h = _crop(noise=0)
    half = bytearray(raw)
    for y in range(h):                             # left half a different colour
        for x in range(w // 2):
            half[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes((120, 90, 200))
    result = _inspect(bytes(half), w, h)
    assert result["status"] == "unknown" and _signal_changes(result, _inspect(raw, w, h)) is None


def test_no_ink_is_unknown():
    assert _inspect(*_crop(lines=()))["status"] == "unknown"


def test_translation_match_finds_the_offset_and_never_claims_identity():
    one, w, h = _crop()
    two, _, _ = _crop(((21, 35),))
    assert translation_match(one, two, w, h, 3, reach=3, level=2) == {
        "offset": [0, 1], "pixels_beyond_level": 0, "level": 2, "reach": 3}
    far, _, _ = _crop(((28, 42),))
    assert translation_match(one, far, w, h, 3, reach=3, level=2)["pixels_beyond_level"] > 0
    assert translation_match(one, one[:-3], w, h, 3, reach=3, level=2) is None


@pytest.mark.parametrize("size,expected", [("12px", 12.0), ("9pt", 12.0), (14, 14.0),
                                           ("x", None), ("-3px", None), (None, None)])
def test_textbox_font_px(size, expected):
    doc = {"visual": {"objects": {"general": [{"properties": {"paragraphs": [
        {"textRuns": [{"value": "a", "textStyle": {"fontSize": size}}]}]}}]}}}
    assert _textbox_font_px(doc) == expected
    assert _textbox_font_px({"visual": "nope"}) is None


def _report(root, y, text="Revenue"):
    path = root / "definition/pages/p/visuals/t/visual.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"name": "t", "position": {"x": 0, "y": y, "width": 200, "height": 60},
                                "visual": {"visualType": "textbox", "objects": {"general": [{"properties": {
                                    "paragraphs": [{"textRuns": [{"value": text}]}]}}]}}}), encoding="utf-8")
    return root


def _frame(raw, w, h):
    return ({"crop": [0, 0, w, h]}, w, h, 3, raw)


def _observe(tmp_path, after_text="Revenue"):
    before, w, h = _crop()
    after, _, _ = _crop(x0=0)                       # the edit clipped the text
    rects = {("p", "t"): {"x": 0, "y": 0, "width": 200, "height": 60}}
    entry = {"pixels_changed": 5, "pixels_unexplained": 0, "canvas_pixels": [w, h],
             "changed_box": [0, 20, 5, 33], "edited_visuals": ["t"], "attributed_rects": [[0, 0, w, h]]}
    observations = []
    _observed_quality_delta("p", _frame(before, w, h), _frame(after, w, h), entry, rects, rects,
                            _report(tmp_path / "a", 0), _report(tmp_path / "b", 0, after_text), 1, 1,
                            {"pairs": 2, "pixels": float("inf")}, observations,
                            {"max_level": 2, "max_fraction": 0.005})
    [obs] = observations
    return obs


def test_edited_textbox_is_measured_by_the_observer(tmp_path):
    obs = _observe(tmp_path)
    assert obs["status"] == "measured" and obs["new"] == 1
    assert obs["text"]["after"]["rendered_insets_px"]["left"] == 0


def test_textbox_content_edit_is_never_measured_as_geometry(tmp_path):
    obs = _observe(tmp_path, after_text="Revenue (EUR)")
    assert (obs["status"], obs["reason"]) == ("unmeasured", "textbox_non_geometry_edit")
