"""Geometry-level inspection of a rendered textbox crop (no OCR, no model).

Measures, from one lossless crop: ink bounding box and insets, ink touching
the crop edge (clipping), rendered line bands (wrapping), horizontal
alignment and the ink/background contrast ratio. The result has the same
shape as ``inspect_pixels`` (status, metrics, findings) so the design loop's
before/after signal comparison applies unchanged. Diagnostic only.
"""
from __future__ import annotations

from .pixel_quality import _background, _pixel

INK_DIFF = 32            # same foreground threshold as inspect_pixels
MIN_SUPPORT = 0.58       # same background reliability bar as inspect_pixels
MIN_CONTRAST = 4.5       # WCAG AA for body text


def _luminance(rgb):
    def channel(v):
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(one, two) -> float:
    hi, lo = sorted((_luminance(one), _luminance(two)), reverse=True)
    return round((hi + 0.05) / (lo + 0.05), 3)


def inspect_text(raw: bytes, width: int, height: int, channels: int, *,
                 font_px: float | None = None, background_inset: int = 3) -> dict:
    """Text measurements of one crop; ``unknown`` when they cannot be trusted."""
    if width < 8 or height < 8:
        return {"status": "unknown", "reason": "crop too small", "metrics": {}, "findings": []}
    background, support = _background(raw, width, height, channels, background_inset)
    if support < MIN_SUPPORT:
        return {"status": "unknown", "reason": "no dominant stable background",
                "metrics": {"background_support": round(support, 3)}, "findings": []}
    stride = width * channels
    rows, cols = [0] * height, [0] * width
    min_x, min_y, max_x, max_y = width, height, -1, -1
    edge = {"top": 0, "right": 0, "bottom": 0, "left": 0}
    ink, strongest = [], 0
    for y in range(height):
        for x in range(width):
            rgb = _pixel(raw, y * stride + x * channels, channels)
            diff = max(abs(rgb[k] - background[k]) for k in range(3))
            if diff < INK_DIFF:
                continue
            rows[y] += 1
            cols[x] += 1
            min_x, min_y, max_x, max_y = min(min_x, x), min(min_y, y), max(max_x, x), max(max_y, y)
            edge["top"] += y == 0
            edge["bottom"] += y == height - 1
            edge["left"] += x == 0
            edge["right"] += x == width - 1
            ink.append((diff, rgb))
            strongest = max(strongest, diff)
    if max_x < 0:
        return {"status": "unknown", "reason": "no rendered text ink",
                "metrics": {"background_support": round(support, 3)}, "findings": []}
    # Text never runs the full length of a crop edge; a border or frame does
    # (within 3 px of it), and would read as four-sided clipping and fuse
    # every line band.
    near = (*range(min(3, height)), *range(max(0, height - 3), height))
    near_x = (*range(min(3, width)), *range(max(0, width - 3), width))
    if any(rows[y] >= 0.9 * width for y in near) or any(cols[x] >= 0.9 * height for x in near_x):
        return {"status": "unknown", "reason": "border or frame line at the crop edge",
                "metrics": {"background_support": round(support, 3)}, "findings": []}
    # Line bands: ink rows, a gap shorter than ~0.3 em does not split a line.
    gap = max(2, round(0.3 * font_px)) if font_px and font_px > 0 else 2
    bands, start, last = [], None, None
    for y, count in enumerate(rows):
        if not count:
            continue
        if start is None or y - last > gap:
            if start is not None:
                bands.append([start, last])
            start = y
        last = y
    bands.append([start, last])
    insets = {"top": min_y, "right": width - 1 - max_x, "bottom": height - 1 - max_y, "left": min_x}
    slack = max(4, round(0.05 * width))
    alignment = ("center" if abs(insets["left"] - insets["right"]) <= slack
                 else "left" if insets["left"] < insets["right"] else "right")
    core = sorted(rgb for diff, rgb in ink if diff >= 0.6 * strongest)
    colour = core[len(core) // 2]
    ratio = contrast_ratio(colour, background)
    edge_fraction = {side: round(n / (width if side in ("top", "bottom") else height), 4)
                     for side, n in edge.items()}
    findings = []
    clipped = sorted(side for side, n in edge.items() if n)
    if clipped:
        findings.append({"kind": "edge_clipping_review", "sides": clipped})
    if ratio < MIN_CONTRAST:
        findings.append({"kind": "text_low_contrast_review", "value": round(MIN_CONTRAST - ratio, 3)})
    return {"status": "measured",
            "metrics": {"background": list(background), "background_support": round(support, 3),
                        "ink_bbox": [min_x, min_y, max_x + 1, max_y + 1],
                        "rendered_insets_px": insets, "edge_touch_fractions": edge_fraction,
                        "line_bands": bands, "line_band_gap_px": gap, "alignment": alignment,
                        "ink_colour": list(colour), "contrast_ratio": ratio},
            "findings": findings}


def translation_match(one: bytes, two: bytes, width: int, height: int, channels: int, *,
                      reach: int, level: int) -> dict | None:
    """Supporting evidence for a geometry-only move: the best whole-pixel offset
    within ``reach`` px and how many pixels still differ beyond ``level`` there.

    Compares the overlap of two same-size crops; None when sizes differ.
    Never 'identical': Desktop's placement varies with position.
    """
    if len(one) != len(two) or len(one) != width * height * channels:
        return None
    stride = width * channels
    best = None
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            beyond = 0
            for y in range(max(0, -dy), min(height, height - dy)):
                for x in range(max(0, -dx), min(width, width - dx)):
                    a = _pixel(one, y * stride + x * channels, channels)
                    b = _pixel(two, (y + dy) * stride + (x + dx) * channels, channels)
                    if max(abs(a[k] - b[k]) for k in range(3)) > level:
                        beyond += 1
                        if best is not None and beyond >= best["pixels_beyond_level"]:
                            break
                if best is not None and beyond >= best["pixels_beyond_level"]:
                    break
            if best is None or beyond < best["pixels_beyond_level"]:
                best = {"offset": [dx, dy], "pixels_beyond_level": beyond}
    return {**best, "level": level, "reach": reach}
