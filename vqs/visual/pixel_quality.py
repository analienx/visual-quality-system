"""Conservative pixel-content QA over verified PBIR visual-region evidence.

Measures the *rendered target* inside the PBIR rectangle, excluding the context
gutter. In a single pass over the already-decoded pixel buffer, computes:
- Content occupancy, blank bands, and header-vs-plot-body margin profiles
- Visual-type-aware padding/margin skew review signals (without false-failing
  centered KPIs or intentional layouts)
- Edge-clipping perimeter detection ("ink touching the boundary")
- Composed local foreground-vs-halo WCAG luminance contrast (works over
  transparent backgrounds, gradients, inside-bar labels, and conditional cells)
- Broken-visual / error-banner / placeholder signature detection
- Table/matrix scrollbar track and trailing dead-column detection
- Intersection-only occlusion vs. benign decorative layering checks

Hard failures require a credible flat background and actual target pixels (or
an explicit source/bundle-bound design budget). Ambiguous signals emit
``severity="review"`` to drive targeted specialist crops rather than auto-failing.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import tempfile
from collections import Counter, OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from threading import Lock
from typing import Any

from ..evidence import _PNG_FILE_CAP, _decode_png, _unfilter_scanlines
from .canvas import verify_canvas_scale
from .composition import _extract_padding
from .regions import RegionError, _region_pixels, verify_regions

PIXEL_SCHEMA = "vqs.pixel-content-audit/1"
POLICY_SCHEMA = "vqs.pixel-content-policy/1"
INTERSECTION_SCHEMA = "vqs.intersection-occlusion-audit/1"
DATA_TYPES = frozenset({
    "card", "cardvisual", "multirowcard", "kpi", "newcard", "slicer",
    "pivottable", "tableex", "table", "matrix", "shapemap", "azuremap",
    "map", "filledmap", "decompositiontreevisual", "decompositiontree",
    "donutchart", "piechart", "scatterchart", "treemap", "waterfallchart",
})
CARD_TYPES = frozenset({"card", "cardvisual", "multirowcard", "kpi", "newcard"})
TABLE_TYPES = frozenset({"pivottable", "tableex", "table", "matrix"})
DECORATIVE_TYPES = frozenset({
    "shape", "basicshape", "line", "textbox", "image", "actionbutton",
    "button", "rectangle", "ellipse",
})
MAP_TYPES = frozenset({"shapemap", "azuremap", "map", "filledmap"})
THRESHOLD_NAMES = frozenset({
    "min_content_width", "min_content_height", "min_foreground_fraction", "max_blank_band",
    "min_interior_foreground_fraction", "max_margin_skew_x", "max_margin_skew_y",
})


def _is_data_visual(kind: str) -> bool:
    return kind in DATA_TYPES or any(
        token in kind for token in ("barchart", "columnchart", "linechart", "areachart"))


def _is_cartesian_or_table(kind: str) -> bool:
    return kind in TABLE_TYPES or any(
        token in kind for token in ("barchart", "columnchart", "linechart", "areachart", "scatterchart", "waterfallchart")
    )


def _pixel(raw: bytes, at: int, channels: int) -> tuple[int, int, int]:
    if channels == 1:
        v = raw[at]
        return v, v, v
    return raw[at], raw[at + 1], raw[at + 2]


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    lin = []
    for c in rgb:
        s = c / 255.0
        lin.append(s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _rel_luminance(a), _rel_luminance(b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


def _background(raw: bytes, width: int, height: int, channels: int,
                inset: int = 3) -> tuple[tuple[int, int, int], float]:
    """Modal quantized perimeter color; report its actual sample support."""
    edge: list[tuple[int, int, int]] = []
    stride = width * channels
    inset = min(inset, (width - 1) // 2, (height - 1) // 2)
    for x in range(inset, width - inset, max(1, width // 64)):
        for y in (inset, height - 1 - inset):
            edge.append(_pixel(raw, y * stride + x * channels, channels))
    for y in range(inset, height - inset, max(1, height // 64)):
        for x in (inset, width - 1 - inset):
            edge.append(_pixel(raw, y * stride + x * channels, channels))
    if not edge:
        raise RegionError("cannot inspect an empty target edge")
    bins = [tuple(channel // 16 for channel in rgb) for rgb in edge]
    mode, support = Counter(bins).most_common(1)[0]
    matching = [v for v, bucket in zip(edge, bins, strict=True) if bucket == mode]
    background = tuple(round(sum(v[i] for v in matching) / len(matching)) for i in range(3))
    return background, support / len(edge)


def _chrome_depths(raw: bytes, width: int, height: int, channels: int,
                   background: tuple[int, int, int], band: int) -> dict[str, int]:
    """Per side, how deep a container border reaches within ``band`` px of the edge.

    Desktop places a visual's border up to a few px from the exact crop
    edge, and may cut it off on the far sides. A line counts as border only
    if >=90% of its central span is non-background and uniform; content
    (text, marks) is neither, so it is never stripped.
    """
    stride = width * channels

    def is_border(points: list[tuple[int, int]]) -> bool:
        pixels = [_pixel(raw, y * stride + x * channels, channels) for x, y in points]
        ink = [p for p in pixels if max(abs(p[k] - background[k]) for k in range(3)) >= 32]
        return (len(ink) >= 0.9 * len(pixels)
                and all(max(ink, key=lambda p: p[k])[k] - min(ink, key=lambda p: p[k])[k] <= 24
                        for k in range(3)))

    xs = range(width // 10, width - width // 10, max(1, width // 64))
    ys = range(height // 10, height - height // 10, max(1, height // 64))
    lines = {"top": lambda i: [(x, i) for x in xs], "bottom": lambda i: [(x, height - 1 - i) for x in xs],
             "left": lambda i: [(i, y) for y in ys], "right": lambda i: [(width - 1 - i, y) for y in ys]}
    depths = {}
    colour, contrast = None, 0
    for side, line in lines.items():
        limit = min(band, (width if side in ("left", "right") else height) // 6)
        found = [i for i in range(limit) if is_border(line(i))]
        depths[side] = max(found, default=-1) + 1
        for i in found:   # the most saturated line is the border's own colour
            ink = sorted(_pixel(raw, y * stride + x * channels, channels) for x, y in line(i))
            median = ink[len(ink) // 2]
            diff = max(abs(median[k] - background[k]) for k in range(3))
            if diff > contrast:
                colour, contrast = median, diff
    return {**depths, "colour": colour}


def _chrome_mask(raw: bytes, width: int, height: int, channels: int,
                 background: tuple[int, int, int], band: int,
                 radius: int = 0) -> tuple[dict[str, int], bytearray, list[str]]:
    """Border pixels to leave out of the content mask, and per-side border depth.

    Seeds are pixels of the measured border colour in the ``band`` px
    perimeter; the fill follows that colour and its anti-aliased blends
    only where a frame can be: within ``band`` of an edge, or inside a
    corner square of side ``band + radius + 2`` (rounded-corner arcs, which
    Desktop draws darker than the faint far-side lines).

    A stripped corner pixel beyond the band that does not lie on that
    corner's (largest possible) arc could be content of the border colour: its two sides are
    returned as uncertain rather than confidently measured.
    """
    found = _chrome_depths(raw, width, height, channels, background, band)
    colour = found.pop("colour")
    mask = bytearray(width * height)
    if colour is None or colour == background:
        return found, mask, []
    stride = width * channels
    corner = band + radius + 2
    axis = [colour[k] - background[k] for k in range(3)]
    norm = sum(a * a for a in axis)

    def chrome_like(x: int, y: int) -> bool:
        # The border colour or an anti-aliased blend of it over the background.
        rgb = _pixel(raw, y * stride + x * channels, channels)
        d = [rgb[k] - background[k] for k in range(3)]
        t = sum(d[k] * axis[k] for k in range(3)) / norm
        return 0.2 <= t <= 1.15 and max(abs(d[k] - t * axis[k]) for k in range(3)) <= 16

    def in_frame(x: int, y: int) -> bool:
        return (min(x, y, width - 1 - x, height - 1 - y) < band
                or (min(x, width - 1 - x) < corner and min(y, height - 1 - y) < corner))

    rows = [y for y in range(height) if min(y, height - 1 - y) < band]
    cols = [x for x in range(width) if min(x, width - 1 - x) < band]
    perimeter = {(x, y) for y in rows for x in range(width)} | {(x, y) for x in cols for y in range(height)}
    stack = [(x, y) for x, y in perimeter if chrome_like(x, y)]
    for x, y in stack:
        mask[y * width + x] = 1
    while stack:
        x, y = stack.pop()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1),
                       (x + 1, y + 1), (x - 1, y - 1), (x + 1, y - 1), (x - 1, y + 1)):
            if (0 <= nx < width and 0 <= ny < height and not mask[ny * width + nx]
                    and in_frame(nx, ny) and chrome_like(nx, ny)):
                mask[ny * width + nx] = 1
                stack.append((nx, ny))
    uncertain: set[str] = set()
    if radius > 0:
        centre, tol = band // 2 + radius, band // 2 + 3
        for y in [*range(min(corner, height)), *range(max(0, height - corner), height)]:
            for x in [*range(min(corner, width)), *range(max(0, width - corner), width)]:
                if not mask[y * width + x] or min(x, y, width - 1 - x, height - 1 - y) < band:
                    continue
                left, top = x < width // 2, y < height // 2
                u, v = (x if left else width - 1 - x), (y if top else height - 1 - y)
                # The declared radius bounds the drawn arc (Desktop draws a
                # tighter one): any arc lies between the corner and this circle.
                if not (u <= centre + 1 and v <= centre + 1
                        and math.hypot(centre - u, centre - v) >= radius - tol):
                    uncertain |= {"left" if left else "right", "top" if top else "bottom"}
    return found, mask, sorted(uncertain)


def _thin_uniform_frame(
    raw: bytes, width: int, height: int, channels: int,
    background: tuple[int, int, int],
) -> int:
    """Identify only a continuous, uniform 1–3 px four-sided frame.

    A contrasting, fully closed ring is evidence of likely chrome, not
    of readable content. Partial edges and wide filled panels are not
    removed. No additional image decoding or capture is needed.
    """
    color = _pixel(raw, 0, channels)
    if max(abs(a - b) for a, b in zip(color, background, strict=True)) < 32:
        return 0
    stride = width * channels
    def matches(x: int, y: int) -> bool:
        rgb = _pixel(raw, y * stride + x * channels, channels)
        return all(abs(a - b) <= 8 for a, b in zip(rgb, color, strict=True))

    for inset in range(4):
        x1, y1 = width - 1 - inset, height - 1 - inset
        if not (all(matches(x, inset) and matches(x, y1)
                    for x in range(inset, x1 + 1))
                and all(matches(inset, y) and matches(x1, y)
                        for y in range(inset, y1 + 1))):
            return inset
    return 0  # too thick to identify conservatively


def _measure_local_contrast(
    raw: bytes,
    width: int,
    height: int,
    channels: int,
    fg_coords: list[tuple[int, int]],
    background: tuple[int, int, int],
) -> tuple[float | None, float | None, float]:
    """Estimate rendered WCAG contrast of sampled foreground pixels vs. local 4px halo."""
    if not fg_coords:
        return None, None, 0.0
    stride = width * channels
    step = max(1, len(fg_coords) // 400)
    ratios: list[float] = []
    offsets = ((-4, 0), (4, 0), (0, -4), (0, 4), (-3, -3), (3, -3), (-3, 3), (3, 3))
    for idx in range(0, len(fg_coords), step):
        x, y = fg_coords[idx]
        fg_rgb = _pixel(raw, y * stride + x * channels, channels)
        # Prefer local halo pixels that differ from fg_rgb (handles text on colored bars!).
        best_local: float | None = None
        for dx, dy in offsets:
            nx, ny = x + dx, y + dy
            if 0 <= nx < width and 0 <= ny < height:
                nb = _pixel(raw, ny * stride + nx * channels, channels)
                if max(abs(nb[k] - fg_rgb[k]) for k in range(3)) >= 12:
                    r = _contrast_ratio(fg_rgb, nb)
                    if best_local is None or r > best_local:
                        best_local = r
        if best_local is None:
            best_local = _contrast_ratio(fg_rgb, background)
        ratios.append(best_local)
    if not ratios:
        return None, None, 0.0
    ratios.sort()
    median = ratios[len(ratios) // 2]
    low_frac = sum(1 for r in ratios if r < 3.0) / len(ratios)
    return round(ratios[0], 3), round(median, 3), round(low_frac, 4)


def _detect_edge_clipping(
    fg_mask: bytearray,
    width: int,
    height: int,
    *,
    border_inset: int = 0,
    side_insets: dict[str, int] | None = None,
) -> tuple[list[str], dict[str, float]]:
    """Detect foreground strokes touching the inner boundary (ignoring uniform 4-sided borders).

    ``side_insets`` (per side) replaces ``border_inset`` where a measured
    container border sits at a different depth on each side.
    """
    cap = min(width, height) // 6
    sides = side_insets or dict.fromkeys(("top", "right", "bottom", "left"), border_inset)
    top_i, right_i, bottom_i, left_i = (max(0, min(sides[k], cap)) for k in ("top", "right", "bottom", "left"))
    band = 2
    x_lo, x_hi = left_i, width - 1 - right_i
    y_lo, y_hi = top_i, height - 1 - bottom_i
    if x_hi - x_lo < 12 or y_hi - y_lo < 12:
        return [], {"top": 0.0, "right": 0.0, "bottom": 0.0, "left": 0.0}

    span_x = x_hi - x_lo + 1
    span_y = y_hi - y_lo + 1
    top_hits = sum(
        1 for x in range(x_lo, x_hi + 1)
        if any(fg_mask[(y_lo + d) * width + x] for d in range(band) if y_lo + d <= y_hi)
    )
    bottom_hits = sum(
        1 for x in range(x_lo, x_hi + 1)
        if any(fg_mask[(y_hi - d) * width + x] for d in range(band) if y_hi - d >= y_lo)
    )
    left_hits = sum(
        1 for y in range(y_lo, y_hi + 1)
        if any(fg_mask[y * width + (x_lo + d)] for d in range(band) if x_lo + d <= x_hi)
    )
    right_hits = sum(
        1 for y in range(y_lo, y_hi + 1)
        if any(fg_mask[y * width + (x_hi - d)] for d in range(band) if x_hi - d >= x_lo)
    )
    fractions = {
        "top": round(top_hits / span_x, 4),
        "right": round(right_hits / span_y, 4),
        "bottom": round(bottom_hits / span_x, 4),
        "left": round(left_hits / span_y, 4),
    }
    # A full 4-sided frame around the entire visual has >80% coverage on every side:
    # treat that as container chrome, not clipped text/data.
    if all(v >= 0.80 for v in fractions.values()):
        return [], fractions
    clipped = [side for side, frac in fractions.items() if 0.02 <= frac < 0.85]
    return clipped, fractions


def _detect_header_and_body(
    row_counts: list[int],
    fg_mask: bytearray,
    width: int,
    height: int,
) -> dict[str, float | None]:
    """Split a top title/header band from the main plot/table body via row projections."""
    unknown = {
        "title_to_body_gap_fraction": None,
        "body_top_margin_fraction": None,
        "body_bottom_margin_fraction": None,
        "body_left_margin_fraction": None,
        "body_right_margin_fraction": None,
    }
    top_limit = max(1, int(height * 0.28))
    first_fg = next((y for y in range(top_limit) if row_counts[y] > 0), None)
    if first_fg is None:
        return unknown
    # Require a short, completed top band; never label a continuous plot
    # as a title merely because a scan reached an arbitrary cutoff.
    gap_start = first_fg
    while gap_start < height and row_counts[gap_start] > 0:
        gap_start += 1
    if gap_start > top_limit or gap_start - first_fg > max(2, int(height * 0.16)):
        return unknown
    body_start = next((y for y in range(gap_start, height) if row_counts[y] > 0), None)
    if body_start is None or body_start - gap_start < 2:
        return unknown
    gap_px = body_start - gap_start
    min_x, max_x, min_y, max_y = width, -1, height, -1
    for r in range(body_start, height):
        if row_counts[r] == 0:
            continue
        min_y = min(min_y, r)
        max_y = max(max_y, r)
        base = r * width
        for c in range(width):
            if fg_mask[base + c]:
                min_x = min(min_x, c)
                max_x = max(max_x, c)
    if max_x < min_x:
        return {
            "title_to_body_gap_fraction": round(gap_px / height, 4),
            "body_top_margin_fraction": None,
            "body_bottom_margin_fraction": None,
            "body_left_margin_fraction": None,
            "body_right_margin_fraction": None,
        }
    return {
        "title_to_body_gap_fraction": round(gap_px / height, 4),
        "body_top_margin_fraction": round(min_y / height, 4),
        "body_bottom_margin_fraction": round((height - 1 - max_y) / height, 4),
        "body_left_margin_fraction": round(min_x / width, 4),
        "body_right_margin_fraction": round((width - 1 - max_x) / width, 4),
    }


def _detect_table_scrollbars(fg_mask: bytearray, width: int, height: int) -> tuple[bool, bool]:
    """Detect Power BI vertical/horizontal scrollbar strips near right/bottom table edges."""
    vert = False
    if width >= 48 and height >= 48:
        # Look for a narrow vertical band in the rightmost 14px with >=35% contiguous vertical run
        # separated from body content by at least 1px of background.
        strip_x0 = max(0, width - 14)
        for x in range(strip_x0, width - 1):
            run = best = 0
            for y in range(int(height * 0.12), int(height * 0.92)):
                if fg_mask[y * width + x]:
                    run += 1
                    best = max(best, run)
                else:
                    run = 0
            if best >= int(height * 0.25):
                # Ensure it's a thin track (<= 10px wide), not a wide filled bar.
                col_span = sum(
                    1 for cx in range(max(0, x - 12), width)
                    if sum(fg_mask[ry * width + cx] for ry in range(int(height * 0.15), int(height * 0.85)))
                    >= int(height * 0.20)
                )
                if 2 <= col_span <= 10:
                    vert = True
                    break

    horiz = False
    if width >= 48 and height >= 48:
        strip_y0 = max(0, height - 14)
        for y in range(strip_y0, height - 1):
            run = best = 0
            for x in range(int(width * 0.08), int(width * 0.92)):
                if fg_mask[y * width + x]:
                    run += 1
                    best = max(best, run)
                else:
                    run = 0
            if best >= int(width * 0.25):
                row_span = sum(
                    1 for ry in range(max(0, y - 12), height)
                    if sum(fg_mask[ry * width + cx] for cx in range(int(width * 0.10), int(width * 0.90)))
                    >= int(width * 0.20)
                )
                if 2 <= row_span <= 10:
                    horiz = True
                    break
    return vert, horiz


def _vertical_scroll_thumb(fg_mask: bytearray, width: int, height: int,
                          scale: float) -> dict[str, Any] | None:
    """Measure a table's vertical scroll thumb at a known screenshot scale.

    Desktop draws the thumb ~8 report px wide, inset from the frame, from the
    top of the header when unscrolled; the track is estimated to end at the
    grid's last ink row. Returns the thumb/track ratio: an estimate, not a
    count of visible rows (variable row heights, subtotals and wrapped text
    differ). None unless exactly one solid bar, separated from body content,
    starts at the header row's top (unscrolled: at most a title above it)
    with all its columns aligned; anything else is not measured.
    """
    if not (math.isfinite(scale) and 0.5 <= scale <= 8) or min(width, height) < 48:
        return None
    x_from = max(0, width - round(24 * scale))
    runs = []
    for x in range(x_from, width):
        run = best = top = 0
        for y in range(height):
            if fg_mask[y * width + x]:
                run += 1
                if run > best:
                    best, top = run, y - run + 1
            else:
                run = 0
        runs.append((best, top) if best >= height * 0.25 else None)
    groups, start = [], None
    for i, item in enumerate(runs + [None]):
        if item is not None and start is None:
            start = i
        elif item is None and start is not None:
            groups.append((start, i - 1))
            start = None
    thumbs = [(a, b) for a, b in groups if round(4 * scale) <= b - a + 1 <= round(12 * scale)]
    if len(thumbs) != 1:
        return None
    a, b = thumbs[0]
    left = x_from + a
    if left == 0 or any(fg_mask[y * width + left - 1] for y in range(height)
                        if runs[a] and runs[a][1] <= y < runs[a][1] + runs[a][0]):
        return None  # touches body content: not a separable thumb
    length, top = max(runs[a:b + 1])
    bottom = top + length - 1
    slack = max(1, round(2 * scale))
    # A solid bar: every column spans the same rows, except rounded caps
    # (radius up to half the bar width).
    cap = max(slack, (b - a + 2) // 2)
    if any(abs(t - top) > cap or abs((t + n - 1) - bottom) > cap for n, t in runs[a:b + 1]):
        return None
    edge = max(0, left - round(2 * scale))
    ink = [y for y in range(height) if any(fg_mask[y * width + x] for x in range(edge))]
    if not ink or top > height * 0.3:
        return None
    blocks = []  # runs of rows with ink left of the thumb: title, header, rows
    for y in ink:
        if blocks and y == blocks[-1][1] + 1:
            blocks[-1][1] = y
        else:
            blocks.append([y, y])
    # Unscrolled: the thumb starts at the header row's top, just above the
    # grid's first ink block; at most a title block lies above it, and no
    # block straddles its top (a bar starting mid-grid is not measured).
    above = [blk for blk in blocks if blk[1] < top - slack]
    below = [blk for blk in blocks if blk[0] >= top - slack]
    if (len(above) > 1 or len(above) + len(below) != len(blocks) or not below
            or below[0][0] - top > round(6 * scale)):
        return None
    track_bottom = ink[-1]
    if bottom >= track_bottom - round(2 * scale):
        return None  # thumb fills the track: nothing hidden
    fraction = length / (track_bottom - top + 1)
    return {"top": top, "bottom": bottom, "left": left, "width": b - a + 1,
            "track_bottom": track_bottom, "thumb_track_ratio": round(fraction, 4)}


def inspect_pixels(
    raw: bytes,
    width: int,
    height: int,
    channels: int,
    *,
    visual_type: str | None,
    requirements: Mapping[str, float] | None = None,
    declared_border_px: int = 0,
    background_inset: int = 3,
    chrome_band_px: int = 0,
    chrome_radius_px: int = 0,
    declared_padding: Mapping[str, float | None] | None = None,
    px_scale: float | None = None,
) -> dict[str, Any]:
    """Measure one EXACT target crop; no resize, OCR or inferred report intent.

    Hard failures require a credible flat background and actual target pixels.
    Sparse visuals, padding skew, edge clipping, local contrast, and error-box
    patterns without explicit budgets remain review candidates only.
    """
    if (channels not in (1, 3, 4) or type(width) is not int
            or type(height) is not int or min(width, height) < 1
            or len(raw) != width * height * channels):
        raise RegionError("invalid/review-unreadable target pixel buffer")
    budgets = dict(requirements or {})
    if set(budgets) - THRESHOLD_NAMES or any(
            type(value) not in (float, int) or not 0 <= value <= 1
            for value in budgets.values()):
        raise RegionError("unsupported or invalid content-occupancy policy")
    kind = visual_type.casefold() if isinstance(visual_type, str) else ""
    if min(width, height) < 24:
        return {
            "status": "not_applicable" if kind in DECORATIVE_TYPES else "unknown",
            "reason": ("thin/small decorative surface has no plot occupancy"
                       if kind in DECORATIVE_TYPES
                       else "data or unknown visual too small for reliable pixel measurement"),
            "metrics": {"pixel_dimensions": [width, height]}, "findings": [],
        }
    if channels == 4 and any(raw[i] != 255 for i in range(3, len(raw), 4)):
        return {
            "status": "unknown", "reason": "uncomposited RGBA transparency",
            "metrics": {"pixel_dimensions": [width, height]}, "findings": [],
        }
    if type(background_inset) is not int or background_inset < 0:
        raise RegionError("background_inset must be a non-negative integer")
    if type(chrome_band_px) is not int or chrome_band_px < 0:
        raise RegionError("chrome_band_px must be a non-negative integer")
    if type(chrome_radius_px) is not int or chrome_radius_px < 0:
        raise RegionError("chrome_radius_px must be a non-negative integer")
    background, support = _background(raw, width, height, channels, inset=background_inset)
    reliable = support >= 0.58
    frame_px = (_thin_uniform_frame(raw, width, height, channels, background)
                if reliable and _is_data_visual(kind) else 0)
    chrome, chrome_px, uncertain_sides = (
        _chrome_mask(raw, width, height, channels, background, chrome_band_px, chrome_radius_px)
        if reliable and chrome_band_px
        else ({"top": 0, "bottom": 0, "left": 0, "right": 0}, None, []))
    x_lo, x_hi = max(frame_px, chrome["left"]), width - max(frame_px, chrome["right"])
    y_lo, y_hi = max(frame_px, chrome["top"]), height - max(frame_px, chrome["bottom"])
    count = 0
    interior_count = 0
    plot_x0, plot_x1 = width * 12 // 100, width * 88 // 100
    plot_y0, plot_y1 = height * 22 // 100, height * 88 // 100
    map_plot_area = (plot_x1 - plot_x0) * (plot_y1 - plot_y0)
    map_plot_foreground = 0
    inset_x, inset_y = max(1, width * 8 // 100), max(1, height * 8 // 100)
    interior_area = (width - 2 * inset_x) * (height - 2 * inset_y)
    min_x, max_x, min_y, max_y = width, -1, height, -1
    row_counts = [0] * height
    fg_mask = bytearray(width * height)
    fg_coords: list[tuple[int, int]] = []
    stride = width * channels
    if reliable:
        for y in range(y_lo, y_hi):
            base = y * stride
            row_offset = y * width
            for x in range(x_lo, x_hi):
                rgb = _pixel(raw, base + x * channels, channels)
                if max(abs(rgb[k] - background[k]) for k in range(3)) < 32:
                    continue
                if chrome_px is not None and chrome_px[row_offset + x]:
                    continue
                count += 1
                fg_mask[row_offset + x] = 1
                row_counts[y] += 1
                if count <= 50000 and ((x + y) % 2 == 0):
                    fg_coords.append((x, y))
                if plot_x0 <= x < plot_x1 and plot_y0 <= y < plot_y1:
                    map_plot_foreground += 1
                if inset_x <= x < width - inset_x and inset_y <= y < height - inset_y:
                    interior_count += 1
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, y)
                max_y = max(max_y, y)
    density = count / (width * height)
    interior_density = interior_count / interior_area
    if count:
        content_width = (max_x + 1 - min_x) / width
        content_height = (max_y + 1 - min_y) / height
        left, right = min_x / width, (width - 1 - max_x) / width
        top, bottom = min_y / height, (height - 1 - max_y) / height
    else:
        content_width = content_height = 0.0
        left = right = top = bottom = 1.0
    longest = run = 0
    for y, rc in enumerate(row_counts):
        if height // 10 <= y < height * 9 // 10 and rc == 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    blank_band = longest / height

    header_body = _detect_header_and_body(row_counts, fg_mask, width, height) if reliable and count else {
        "title_to_body_gap_fraction": None,
        "body_top_margin_fraction": None,
        "body_bottom_margin_fraction": None,
        "body_left_margin_fraction": None,
        "body_right_margin_fraction": None,
    }
    clipped_sides, edge_touch = (
        _detect_edge_clipping(fg_mask, width, height, border_inset=max(declared_border_px, frame_px),
                              side_insets=({k: max(declared_border_px, frame_px, v) for k, v in chrome.items()}
                                           if chrome_band_px else None))
        if reliable and count else ([], {"top": 0.0, "right": 0.0, "bottom": 0.0, "left": 0.0})
    )
    min_contrast, med_contrast, low_contrast_frac = (
        _measure_local_contrast(raw, width, height, channels, fg_coords, background)
        if reliable and count else (None, None, 0.0)
    )
    v_scroll, h_scroll = (
        _detect_table_scrollbars(fg_mask, width, height)
        if reliable and count and kind in TABLE_TYPES else (False, False)
    )
    thumb = (_vertical_scroll_thumb(fg_mask, width, height, float(px_scale))
             if px_scale is not None and reliable and count and kind in TABLE_TYPES else None)
    v_scroll = v_scroll or thumb is not None

    metric: dict[str, Any] = {
        "background_support": round(support, 4),
        "foreground_fraction": round(density, 5),
        "interior_foreground_fraction": round(interior_density, 5),
        "content_width_fraction": round(content_width, 4),
        "content_height_fraction": round(content_height, 4),
        "longest_central_blank_band": round(blank_band, 4),
        "left_margin_fraction": round(left, 4),
        "right_margin_fraction": round(right, 4),
        "top_margin_fraction": round(top, 4),
        "bottom_margin_fraction": round(bottom, 4),
        **header_body,
        "edge_clipping_sides": clipped_sides,
        "table_scroll_thumb": thumb,
        "edge_touch_fractions": edge_touch,
        "min_local_contrast_ratio": min_contrast,
        "median_local_contrast_ratio": med_contrast,
        "low_contrast_fraction": low_contrast_frac,
    }
    if kind in TABLE_TYPES:
        metric["scrollbar_detected_vertical"] = v_scroll
        metric["scrollbar_detected_horizontal"] = h_scroll
    if kind in MAP_TYPES and min(width, height) >= 80:
        metric["map_plot_foreground_pixels"] = map_plot_foreground
        metric["map_plot_foreground_fraction"] = round(
            map_plot_foreground / map_plot_area, 5)
    if reliable and count:
        rendered_px = {
            "top": min_y,
            "right": width - 1 - max_x,
            "bottom": height - 1 - max_y,
            "left": min_x,
        }
        metric["frame_inset_px"] = frame_px
        metric["content_bbox_px"] = [min_x, min_y, max_x + 1, max_y + 1]
        # A side whose corner held border-coloured pixels off the arc is
        # unknown, never a confident inset (planner and deltas skip it).
        metric["rendered_insets_px"] = {k: v for k, v in rendered_px.items() if k not in uncertain_sides}
        if uncertain_sides:
            metric["chrome_uncertain_sides"] = uncertain_sides
        if isinstance(declared_padding, Mapping):
            deltas = {
                side: round(rendered_px[side] - float(declared_padding[side]), 2)
                for side in ("top", "right", "bottom", "left")
                if type(declared_padding.get(side)) in (int, float) and side not in uncertain_sides
            }
            if deltas:
                # This is foreground distance minus scaled declaration, not a
                # measurement of the renderer's actual padding property.
                metric["declared_vs_rendered_padding_px"] = deltas
                metric["declared_padding_px"] = {side: declared_padding[side] for side in deltas}

    findings: list[dict[str, Any]] = []
    if not reliable:
        return {"status": "unknown", "reason": "no dominant stable background",
                "metrics": metric, "findings": []}
    if uncertain_sides:
        # Ambiguous border/content pixels feed every mask-derived signal
        # (density, edge touch, balance, contrast): none is proven either
        # way, so no defect can be reported, or reported cleared, from it.
        return {"status": "unknown", "reason": "border/content pixels ambiguous at a corner",
                "metrics": metric, "findings": []}

    hard_blank = False
    if _is_data_visual(kind) and density <= 0.0007:
        hard_blank = True
        findings.append({"kind": "rendered_data_visual_blank", "severity": "fail",
                         "remedy": "Inspect data readiness/bindings and host errors; repair a candidate and recapture"})
    elif (kind in MAP_TYPES and min(width, height) >= 80
          and map_plot_foreground == 0):
        hard_blank = True
        findings.append({
            "kind": "rendered_map_plot_blank", "severity": "fail",
            "remedy": "Map title/frame rendered but plot has no visible geography; verify model, visual errors and native populated state before any repair",
        })
    if budgets:
        measured = {
            "min_content_width": content_width,
            "min_content_height": content_height,
            "min_foreground_fraction": density,
            "min_interior_foreground_fraction": interior_density,
            "max_blank_band": blank_band,
            "max_margin_skew_x": abs(left - right),
            "max_margin_skew_y": abs(top - bottom),
        }
        for name, limit in sorted(budgets.items()):
            actual = measured[name]
            violates = actual < limit if name.startswith("min_") else actual > limit
            if violates:
                findings.append({
                    "kind": "content_budget_violation", "budget": name,
                    "measured": round(actual, 4), "limit": limit,
                    "severity": "fail",
                    "remedy": "Adjust ONLY a disposable PBIR candidate's visual/plot sizing or formatting; validate, reload and recapture",
                })
    if not hard_blank and density > 0.0007 and _is_data_visual(kind):
        if ((content_width < 0.42 and content_height < 0.48)
                or blank_band > 0.53 or density < 0.035
                or interior_density < 0.02):
            findings.append({"kind": "sparse_visual_needs_review", "severity": "review",
                             "remedy": "Confirm expected plot occupancy from report design before an auto-fail or resize"})
        # Visual-type-aware padding skew thresholds: tighter on charts/tables,
        # forgiving for intentionally centered cards/KPIs.
        skew_limit = 0.22 if _is_cartesian_or_table(kind) else 0.40
        body_left = header_body["body_left_margin_fraction"]
        body_right = header_body["body_right_margin_fraction"]
        title_gap = header_body["title_to_body_gap_fraction"]
        body_skew = (_is_cartesian_or_table(kind)
                     and body_left is not None and body_right is not None
                     and abs(body_left - body_right) > skew_limit)
        excessive_gap = (_is_cartesian_or_table(kind)
                         and title_gap is not None and title_gap > skew_limit)
        if (abs(left - right) > skew_limit or abs(top - bottom) > skew_limit
                or body_skew or excessive_gap):
            findings.append({"kind": "unbalanced_visual_padding_review", "severity": "review",
                             "remedy": "Compare plot-body margins, title gap, axes and legend with neighboring panels"})
        # Edge clipping ("ink touching boundary").
        if clipped_sides:
            findings.append({
                "kind": "edge_clipping_review",
                "severity": "review",
                "sides": clipped_sides,
                "remedy": "Inspect visual crop edges for clipped labels, bars, titles, or text truncation",
            })
        # Low composed local contrast (works over transparent/gradient/colored bars).
        if med_contrast is not None and med_contrast < 3.0 and low_contrast_frac >= 0.35:
            findings.append({
                "kind": "low_rendered_contrast_review",
                "severity": "review",
                "median_contrast": med_contrast,
                "remedy": "Inspect foreground text/mark legibility against its composed local background",
            })
        # Broken-visual / centered error-banner / placeholder signature on non-card data visuals.
        if (kind not in CARD_TYPES and kind not in MAP_TYPES
                and 0.0007 < density <= 0.08
                and content_width < 0.45 and content_height < 0.28
                and abs(left - right) <= 0.15 and abs(top - bottom) <= 0.15):
            findings.append({
                "kind": "broken_or_placeholder_visual_review",
                "severity": "review",
                "remedy": "Check whether visual rendered an error banner, 'See details', or (Blank) placeholder",
            })
        # Table/matrix scrollbar or large trailing right dead column.
        if kind in TABLE_TYPES and (v_scroll or h_scroll):
            findings.append({
                "kind": "table_scrollbar_detected_review",
                "severity": "review",
                "vertical": v_scroll,
                "horizontal": h_scroll,
                "remedy": "Run table/matrix overflow specialist to verify header/last-row/total visibility",
            })
        if kind in TABLE_TYPES and right > 0.28 and left < 0.12:
            findings.append({
                "kind": "table_trailing_dead_space_review",
                "severity": "review",
                "right_margin_fraction": round(right, 4),
                "remedy": "Resize table columns or container width to eliminate unused trailing column space",
            })
    status = ("fail" if any(f["severity"] == "fail" for f in findings)
              else "review_required" if findings else "no_pixel_issue_proven")
    return {"status": status, "metrics": metric, "findings": findings}


def _bbox_contains(outer: Any, inner: Any) -> bool:
    if (not isinstance(outer, (list, tuple)) or len(outer) != 4
            or not isinstance(inner, (list, tuple)) or len(inner) != 4):
        return False
    if any(type(v) not in (int, float) for v in (*outer, *inner)):
        return False
    return (
        outer[0] <= inner[0] and outer[1] <= inner[1]
        and outer[2] >= inner[2] and outer[3] >= inner[3]
    )


def _decorative_is_above(item: Mapping[str, Any], *, from_dec: bool, to_dec: bool) -> bool | None:
    """Return True if the decorative visual is above the data visual, False if behind, None if unknown/tied."""
    layering = item.get("layering")
    fz = item.get("from_z_order")
    tz = item.get("to_z_order")
    first_above: bool | None = None
    if layering == "first_above_second":
        first_above = True
    elif layering == "second_above_first":
        first_above = False
    elif (type(fz) in (int, float) and type(tz) in (int, float)
          and fz != tz):
        first_above = float(fz) > float(tz)
    if first_above is None:
        return None
    if from_dec and not to_dec:
        return first_above
    if to_dec and not from_dec:
        return not first_above
    return None


def audit_intersections(
    canvas_raw: bytes,
    canvas_width: int,
    canvas_height: int,
    channels: int,
    *,
    intersections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Classify layout_graph bounding-box intersections using z-order, roles, containment, and pixels.

    Low pixel transition density alone NEVER proves an overlap is harmless (an
    opaque foreground shape covering a chart has transition_rate == 0.0).
    A decorative shape is classified ``decorative_layering_benign`` ONLY when
    strictly behind the data visual (proven z-order) AND either containing the
    data visual or showing low overlap-box stroke conflict.
    """
    if (channels not in (1, 3, 4) or type(canvas_width) is not int
            or type(canvas_height) is not int or min(canvas_width, canvas_height) < 1
            or len(canvas_raw) != canvas_width * canvas_height * channels):
        raise RegionError("invalid canvas pixel buffer for intersection audit")
    if isinstance(intersections, (str, bytes)) or not isinstance(intersections, Sequence):
        raise TypeError("intersections must be a sequence of intersection descriptors")

    records: list[dict[str, Any]] = []
    stride = canvas_width * channels
    for item in intersections:
        if not isinstance(item, Mapping):
            raise TypeError("intersection descriptor must be an object")
        bbox = item.get("intersection_bbox_px")
        if (not isinstance(bbox, (list, tuple)) or len(bbox) != 4
                or any(type(v) is not int for v in bbox)):
            raise RegionError("intersection_bbox_px must be four integer pixel coordinates")
        x0, y0, x1, y1 = bbox
        x0 = max(0, min(x0, canvas_width))
        x1 = max(0, min(x1, canvas_width))
        y0 = max(0, min(y0, canvas_height))
        y1 = max(0, min(y1, canvas_height))
        w, h = x1 - x0, y1 - y0
        if w < 2 or h < 2:
            records.append({
                "page_id": item.get("page_id"),
                "from_visual_id": item.get("from_visual_id"),
                "to_visual_id": item.get("to_visual_id"),
                "classification": "unknown",
                "severity": "blocked",
                "reason": "intersection box too small for pixel classification",
            })
            continue
        transitions = 0
        samples = 0
        for y in range(y0, y1):
            base = y * stride
            prev = _pixel(canvas_raw, base + x0 * channels, channels)
            for x in range(x0 + 1, x1):
                cur = _pixel(canvas_raw, base + x * channels, channels)
                samples += 1
                if max(abs(cur[k] - prev[k]) for k in range(3)) >= 36:
                    transitions += 1
                prev = cur
        transition_rate = transitions / max(1, samples)
        from_kind = str(item.get("from_visual_type") or "").casefold()
        to_kind = str(item.get("to_visual_type") or "").casefold()
        from_dec = from_kind in DECORATIVE_TYPES
        to_dec = to_kind in DECORATIVE_TYPES
        one_decorative = from_dec != to_dec
        both_decorative = from_dec and to_dec

        reason: str
        if both_decorative:
            classification = "decorative_layering_benign"
            severity = "pass"
            reason = "both_visuals_decorative"
        elif one_decorative:
            dec_above = _decorative_is_above(item, from_dec=from_dec, to_dec=to_dec)
            dec_bbox = item.get("from_bbox_px") if from_dec else item.get("to_bbox_px")
            data_bbox = item.get("to_bbox_px") if from_dec else item.get("from_bbox_px")
            dec_contains = _bbox_contains(dec_bbox, data_bbox)
            dec_transp = item.get("from_transparency") if from_dec else item.get("to_transparency")
            if dec_above is False and (dec_contains or transition_rate < 0.06):
                classification = "decorative_layering_benign"
                severity = "pass"
                reason = "decorative_strictly_behind_data_visual"
            elif dec_above is True:
                classification = "rendered_occlusion_suspect"
                severity = "review"
                reason = (
                    "transparent_foreground_overlay_requires_verification"
                    if type(dec_transp) in (int, float) and float(dec_transp) >= 100.0
                    else "foreground_decorative_covers_data_visual"
                )
            elif dec_above is None:
                classification = "rendered_occlusion_suspect"
                severity = "review"
                reason = "z_order_unknown_or_tied"
            else:
                classification = "rendered_occlusion_suspect"
                severity = "review"
                reason = "high_stroke_conflict_in_overlap"
        else:
            classification = "rendered_occlusion_suspect"
            severity = "review"
            reason = "overlapping_content_visuals"

        records.append({
            "page_id": item.get("page_id"),
            "from_visual_id": item.get("from_visual_id"),
            "to_visual_id": item.get("to_visual_id"),
            "from_visual_type": item.get("from_visual_type"),
            "to_visual_type": item.get("to_visual_type"),
            "layering": item.get("layering"),
            "intersection_bbox_px": [x0, y0, x1, y1],
            "transition_rate": round(transition_rate, 4),
            "classification": classification,
            "severity": severity,
            "reason": reason,
        })
    status = (
        "review_required" if any(r.get("severity") == "review" for r in records)
        else "unknown" if any(r.get("classification") == "unknown" for r in records)
        else "no_occlusion_suspect"
    )
    return {"schema": INTERSECTION_SCHEMA, "status": status, "intersections": records}


def _policy(policy: Mapping[str, Any] | None, *, source: str, bundle: str
            ) -> dict[tuple[str, str], dict[str, float]]:
    if policy is None:
        return {}
    if (not isinstance(policy, Mapping) or set(policy) != {
            "schema", "source_sha256", "bundle_sha256", "targets"}
            or policy.get("schema") != POLICY_SCHEMA
            or policy.get("source_sha256") != source
            or policy.get("bundle_sha256") != bundle
            or not isinstance(policy.get("targets"), list)
            or not policy["targets"]):
        raise RegionError("pixel policy not bound to exact source and review bundle")
    targets: dict[tuple[str, str], dict[str, float]] = {}
    for item in policy["targets"]:
        if (not isinstance(item, dict) or set(item) != {
                "page_id", "visual_id", "requirements"}
                or not isinstance(item["page_id"], str) or not item["page_id"]
                or not isinstance(item["visual_id"], str) or not item["visual_id"]
                or not isinstance(item["requirements"], dict)
                or not item["requirements"]):
            raise RegionError("invalid pixel-policy target")
        key = item["page_id"], item["visual_id"]
        if key in targets:
            raise RegionError("duplicate pixel-policy selector")
        limits = item["requirements"]
        if set(limits) - THRESHOLD_NAMES or any(
                type(value) not in (int, float) or not 0 <= value <= 1
                for value in limits.values()):
            raise RegionError("invalid pixel-policy threshold")
        targets[key] = limits
    return targets


# Only pure measurement results, never source/bundle identities, screenshots,
# model observations or acceptance receipts. Process-local bounded LRU: a
# long-lived MCP host can reuse identical verified measurements across edits.
_MAX_MEASUREMENT_CACHE = 128
_measurement_lock = Lock()
_measurement_cache: OrderedDict[tuple, dict[str, Any]] = OrderedDict()


def _measure_verified_crop(frozen: bytes, *, crop_sha256: str,
                           relative: list[int], visual_type: str | None,
                           requirements: Mapping[str, float] | None,
                           work: dict[str, int],
                           declared_padding: Mapping[str, float] | None = None) -> dict[str, Any]:
    # The caller has already checked the exact frozen bytes and verified the
    # source-bound crop. A full input key is required; same crop digest alone
    # is insufficient because target bounds and policy can differ.
    key = (inspect_pixels, crop_sha256, tuple(relative), visual_type,
           json.dumps(dict(requirements or {}), sort_keys=True, allow_nan=False),
           json.dumps(dict(declared_padding or {}), sort_keys=True, allow_nan=False))
    with _measurement_lock:
        cached = _measurement_cache.get(key)
        if cached is not None:
            _measurement_cache.move_to_end(key)
            work["reused_measurements"] += 1
            return copy.deepcopy(cached)
    with tempfile.TemporaryDirectory(prefix="vqs-pixel-frozen-") as scratch:
        image = Path(scratch) / "verified.png"
        image.write_bytes(frozen)
        width, _height, channels, png = _decode_png(image)
    raw = _unfilter_scanlines(width, channels, png)
    pixels = _region_pixels(raw, width, channels, relative)
    finding = inspect_pixels(pixels, relative[2] - relative[0],
                             relative[3] - relative[1], channels,
                             visual_type=visual_type, requirements=requirements,
                             declared_padding=declared_padding)
    work["fresh_measurements"] += 1
    with _measurement_lock:
        _measurement_cache[key] = copy.deepcopy(finding)
        _measurement_cache.move_to_end(key)
        while len(_measurement_cache) > _MAX_MEASUREMENT_CACHE:
            _measurement_cache.popitem(last=False)
    return finding


def _read_padding_source(report: str | Path, page_id: str, visual_id: str) -> dict:
    """Read only the expected, contained source visual; normalize read failures."""
    try:
        root = Path(report).resolve(strict=True)
        path = root / "definition/pages" / page_id / "visuals" / visual_id / "visual.json"
        resolved = path.resolve(strict=True)
        if (resolved != path or not resolved.is_relative_to(root)
                or path.is_symlink() or not path.is_file()):
            raise RegionError("verified padding source visual escaped the report")
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict):
            raise RegionError("verified padding source visual is not an object")
        if path.resolve(strict=True) != resolved:
            raise RegionError("verified padding source path changed during read")
        return doc
    except RegionError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        raise RegionError("verified padding source visual unavailable or malformed") from exc


def audit_regions(bundle_dir: str, regions_dir: str, *,
                  report: str | None = None,
                  policy: Mapping[str, Any] | None = None,
                  _measurement_work: dict[str, int] | None = None) -> dict[str, Any]:
    """Reverify the real canvas/crops, then issue exact source-bound metrics.

    Results contain no image pixels. A clean metric report is NOT G2/G6 human
    acceptance; only a high-confidence defect or a declared budget can fail.
    """
    if _measurement_work is not None:
        _measurement_work.clear()
    verified_manifest: dict[str, bytes] = {}
    authority = verify_regions(bundle_dir, regions_dir, report=report,
                               _verified_manifest=verified_manifest)
    root = Path(regions_dir).resolve()
    manifest_bytes = verified_manifest["bytes"]
    if (root / "regions.json").read_bytes() != manifest_bytes:
        raise RegionError("region manifest drifted during initial verification")
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    budgets = _policy(policy, source=authority["source_sha256"],
                      bundle=authority["bundle_sha256"])
    available = {(v["page_id"], v["visual_id"]) for v in manifest["regions"]}
    if set(budgets) - available:
        raise RegionError("pixel policy selects visual absent from verified crops")
    # The bundle contains verified geometry but its flattened property inventory
    # cannot prove selector/default semantics. Read current source only when
    # explicitly supplied, bound by both region verifications.
    declared: dict[tuple[str, str], dict] = {}
    if report is not None:
        from ..pbir import source_digest

        if source_digest(Path(report)) != authority["source_sha256"]:
            raise RegionError("padding source drifted before measurement")
        # Only read the visual documents selected by the verified region
        # manifest, not the entire report (which may include large .pbi caches).
        for item in manifest["regions"]:
            key = (item["page_id"], item["visual_id"])
            doc = _read_padding_source(report, *key)
            visual = doc.get("visual") if isinstance(doc, dict) else None
            if isinstance(visual, dict):
                pad = _extract_padding(visual.get("visualContainerObjects"))
                if any(value is not None for value in pad.values()):
                    declared[key] = pad
        if source_digest(Path(report)) != authority["source_sha256"]:
            raise RegionError("padding source drifted during measurement")
    work = {"fresh_measurements": 0, "reused_measurements": 0}
    records = []
    for item in manifest["regions"]:
        page_id, visual_id = item["page_id"], item["visual_id"]
        path = root / item["crop_image"]
        if path.is_symlink() or path.resolve().parent != root:
            raise RegionError("pixel audit crop path escaped verified region sidecar")
        with path.open("rb") as handle:
            frozen = handle.read(_PNG_FILE_CAP + 1)
        if (len(frozen) > _PNG_FILE_CAP
                or hashlib.sha256(frozen).hexdigest() != item["crop_sha256"]):
            raise RegionError("region crop drifted before pixel measurement")
        target = item["target_bbox_px"]
        context = item["context_bbox_px"]
        relative = [target[0] - context[0], target[1] - context[1],
                    target[2] - context[0], target[3] - context[1]]
        pixel_width, pixel_height = relative[2] - relative[0], relative[3] - relative[1]
        padding = declared.get((page_id, visual_id))
        scaled_padding = None
        if padding:
            sx, sy, _ = verify_canvas_scale(*item["source_canvas_pixels"], *item["canvas_pbir"])
            scaled_padding = {
                side: float(value) * float(sx if side in ("left", "right") else sy)
                for side, value in padding.items() if value is not None
            }
        finding = _measure_verified_crop(
            frozen, crop_sha256=item["crop_sha256"], relative=relative,
            visual_type=item.get("visual_type"),
            requirements=budgets.get((page_id, visual_id)), work=work,
            declared_padding=scaled_padding)
        records.append({"page_id": page_id, "visual_id": visual_id,
                        "visual_type": item.get("visual_type"),
                        "crop_sha256": item["crop_sha256"],
                        "target_bbox_px": list(target),
                        "target_pixels": [pixel_width, pixel_height], **finding})
    fail = any(r["status"] == "fail" for r in records)
    unknown = any(r["status"] == "unknown" for r in records)
    review = any(r["status"] == "review_required" for r in records)
    if (root / "regions.json").read_bytes() != manifest_bytes:
        raise RegionError("region manifest drifted during pixel audit")
    final_authority = verify_regions(bundle_dir, regions_dir, report=report,
                                     _verified_manifest=verified_manifest)
    if (final_authority != authority or verified_manifest["bytes"] != manifest_bytes
            or (root / "regions.json").read_bytes() != manifest_bytes):
        raise RegionError("pixel audit evidence changed during final verification")
    if _measurement_work is not None:
        _measurement_work.update(work)
    return {
        "schema": PIXEL_SCHEMA, "source_sha256": authority["source_sha256"],
        "bundle_sha256": authority["bundle_sha256"],
        "regions_index_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "status": ("fail" if fail else "unknown" if unknown
                   else "review_required" if review else "no_pixel_issue_proven"),
        "visual_acceptance": "not_run", "regions": records,
        "policy_targets": len(budgets),
    }
