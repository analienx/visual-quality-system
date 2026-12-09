"""Reload witness counts distinct changed pixels (review R2 on #215)."""
from __future__ import annotations

from fractions import Fraction

import pytest

from vqs.visual import compare


def _frames(changed):
    size = 100
    before = bytearray(size * size * 3)
    after = bytearray(before)
    for x, y in changed:
        after[(y * size + x) * 3] = 200
    loc = {"crop": [0, 0, size, size]}
    return [(loc, size, size, 3, bytes(before)), (loc, size, size, 3, bytes(after))]


@pytest.mark.parametrize("rects,expected", [
    # Old and new box of one edited visual overlap (the reviewer's probe).
    ({"before": {"v": (20, 20, 40, 40)}, "after": {"v": (20, 20, 45, 40)}}, 5),
    # Two edited visuals overlapping each other.
    ({"before": {"v": (20, 20, 40, 40), "u": (22, 22, 40, 40)},
      "after": {"v": (20, 20, 40, 40), "u": (22, 22, 40, 40)}}, 5),
])
def test_overlapping_edited_boxes_never_count_a_pixel_twice(monkeypatch, rects, expected):
    frames = iter(_frames([(x, 30) for x in range(25, 30)]))
    monkeypatch.setattr(compare, "_canvas_window", lambda *a, **k: next(frames))
    monkeypatch.setattr(compare, "verify_canvas_scale", lambda *a: (Fraction(1), Fraction(1), "u"))
    monkeypatch.setattr(compare, "_changed_visuals", lambda *a: {"p": set(rects["before"])})
    reports = {"before": rects["before"], "after": rects["after"]}

    def fake_rects(report):
        return {("p", v): {"x": x, "y": y, "width": w, "height": h}
                for v, (x, y, w, h) in reports[str(report)].items()}
    monkeypatch.setattr(compare, "_rects", fake_rects)
    count = compare.edit_attributed_pixels(
        ("a.png", "a", None), ("b.png", "b", None), (100, 100),
        "before", "after", "p", level=2, margin=0, enough=9)
    assert count == expected
