"""Measured, optional Desktop screenshot-to-report canvas extraction.

Supports observed Power BI Desktop page boundaries with a separately proved
Filters-pane divider:
1. Horizontal dotted page boundaries (1x 3-row or 2x 6-row) on light outspace
   (``desktop-dotted-page-boundary-v1``).
2. Vertical pillarboxed dotted page boundaries on tall/narrow pages
   (``desktop-pillarboxed-dotted-boundary-v1``).
3. Framed colored/dark-theme page boundaries with symmetric outspace margins
   and a full-height Filters-pane hairline divider
   (``desktop-framed-canvas-boundary-v1``).

This is a pixel-evidence parser, not a heuristic rectangle guess: top
notification banners, clipped canvases, missing dividers, or ambiguous images
always fail closed with an explicit refusal. All original screenshot bytes are
preserved.
"""
from __future__ import annotations

import hashlib
import json
import struct
import zlib
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..evidence import _decode_png, _unfilter_scanlines, png_size

_SIGNATURE = 48
_PERIOD = 6
_SCALED_PERIOD = 12  # Desktop Bridge's 2x screenshot uses 6px dashes / 6px spaces

SUPPORTED_CANVAS_METHODS = frozenset({
    "desktop-dotted-page-boundary-v1",
    "desktop-pillarboxed-dotted-boundary-v1",
    "desktop-framed-canvas-boundary-v1",
    "desktop-measured-canvas-boundary-v1",
})


class CanvasUnproven(ValueError):
    """A full-report-only crop cannot be established from this screenshot."""


def format_effective_scale(scale_x: Fraction, scale_y: Fraction) -> str:
    """Canonical scale token: single Fraction when exact, 'sx x sy' when rounded."""
    return str(scale_x) if scale_x == scale_y else f"{scale_x}x{scale_y}"


def verify_canvas_scale(
    pixel_w: int, pixel_h: int, pbir_w: int, pbir_h: int,
) -> tuple[Fraction, Fraction, str]:
    """Verify exact or 1px-integer-rounded uniform canvas-to-PBIR scaling.

    Shared by canvas extraction and downstream visual-region extraction so
    the two stages enforce the exact same bounded rasterization contract.
    """
    if min(pixel_w, pixel_h, pbir_w, pbir_h) <= 0:
        raise CanvasUnproven("non-positive canvas dimensions")
    scale_x = Fraction(pixel_w, pbir_w)
    scale_y = Fraction(pixel_h, pbir_h)
    if (not Fraction(1, 2) <= scale_x <= 3
            or not Fraction(1, 2) <= scale_y <= 3):
        raise CanvasUnproven(
            f"canvas scale out of range: {pixel_w}x{pixel_h} vs {pbir_w}x{pbir_h}")
    if scale_x == scale_y:
        return scale_x, scale_y, "exact_uniform"
    # Bounded integer-pixel rasterization rounding: real Desktop rounds
    # round(scale * height) to an integer pixel (e.g. 1000 * 2/3 = 666.67 -> 667,
    # or 1000 * 3314/1440 = 2301.39 -> 2301). Require <= 1px on BOTH axes so
    # genuine aspect mismatches still fail closed.
    err_h = abs(pixel_h - scale_x * pbir_h)
    err_w = abs(pixel_w - scale_y * pbir_w)
    if err_h <= 1 and err_w <= 1:
        return scale_x, scale_y, "integer_pixel_rounded_uniform"
    raise CanvasUnproven(
        f"canvas aspect/scale mismatch: {pixel_w}x{pixel_h} "
        f"cannot uniformly map to {pbir_w}x{pbir_h}")


def verify_direct_canvas(calibration: object, canvas: tuple[int, int],
                         pixels: tuple[int, int]) -> str | None:
    """Recognize the Bridge's measured full-page PNG, not a guessed crop."""
    if not isinstance(calibration, dict) or calibration.get("method") != "bridge-viewport-measured":
        return None
    from ..capture import _parse_viewport
    from ..evidence import check_calibration

    viewport = _parse_viewport(calibration.get("viewport"))
    if (calibration.get("geometry_calibration", "proven") != "proven"
            or (calibration.get("canvas_width"), calibration.get("canvas_height")) != canvas
            or calibration.get("viewport_device_pixels") != list(pixels)
            or viewport is None or viewport[:2] != pixels
            or check_calibration(calibration, pixels)):
        raise CanvasUnproven("inconsistent Bridge full-canvas calibration")
    sx, sy, _ = verify_canvas_scale(*pixels, *canvas)
    if (sx != sy or sx != viewport[2]
            or calibration.get("viewport_dpr") != str(sx)
            or calibration.get("effective_scale") != str(sx)):
        raise CanvasUnproven("Bridge canvas DPR does not match decoded pixels")
    return str(sx)


def _pixel(raw: bytes, offset: int, channels: int) -> tuple[int, int, int]:
    if channels == 1:
        return (raw[offset],) * 3
    return tuple(raw[offset:offset + 3])  # type: ignore[return-value]


def _rgb_at(raw: bytes, width: int, channels: int,
            x: int, y: int) -> tuple[int, int, int]:
    return _pixel(raw, (y * width + x) * channels, channels)


def _bright(rgb: tuple[int, int, int]) -> bool:
    return min(rgb) >= 245


def _dot(rgb: tuple[int, int, int]) -> bool:
    return max(rgb) <= 150


def _color_diff(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _rgb_spread(samples: list[tuple[int, int, int]]) -> int:
    if not samples:
        return 255
    return max(
        max(p[c] for p in samples) - min(p[c] for p in samples)
        for c in range(3)
    )


def _median_rgb(samples: list[tuple[int, int, int]]) -> tuple[int, int, int]:
    n = len(samples)
    mid = n // 2
    return (
        sorted(p[0] for p in samples)[mid],
        sorted(p[1] for p in samples)[mid],
        sorted(p[2] for p in samples)[mid],
    )


def _dotted_width(raw: bytes, row: int, width: int,
                  channels: int, period: int = _PERIOD) -> int | None:
    """Measure exact repeated page-border pixels at legacy or doubled DPI."""
    stride = width * channels
    start = row * stride

    def matches(x: int) -> bool:
        rgb = _pixel(raw, start + x * channels, channels)
        phase = x % period
        if (phase in (2, 3, 4) if period == _PERIOD else 4 <= phase <= 9):
            return _dot(rgb)
        return _bright(rgb)

    if width < 320 or not all(matches(x) for x in range(max(_SIGNATURE, period * 8))):
        return None
    # Reject a plain black separator or arbitrary content stroke:
    # the long *periodic* pattern must extend to the actual page edge.
    x = _SIGNATURE
    while x < width and matches(x):
        x += 1
    candidate = x - (x % period)
    if candidate < 320 or width - candidate < 40:
        return None
    return candidate


def _dotted_height(raw: bytes, col: int, width: int, height: int,
                   channels: int, period: int = _PERIOD) -> int | None:
    """Measure exact repeated vertical dotted page-border pixels."""
    def matches(y: int) -> bool:
        rgb = _rgb_at(raw, width, channels, col, y)
        phase = y % period
        if (phase in (2, 3, 4) if period == _PERIOD else 4 <= phase <= 9):
            return _dot(rgb)
        return _bright(rgb)

    if height < 320 or not all(matches(y) for y in range(max(_SIGNATURE, period * 8))):
        return None
    y = _SIGNATURE
    while y < height and matches(y):
        y += 1
    candidate = y - (y % period)
    if candidate < 300:
        return None
    return candidate


def _find_host_divider(
    raw: bytes, width: int, height: int, channels: int,
) -> tuple[int, tuple[int, int, int], bool]:
    """Locate a full-height vertical Desktop Filters-pane hairline seam.

    Returns ``(seam_x, seam_color, top_occluded)``. ``top_occluded`` is True
    when a genuine vertical divider exists across the lower 75% of the frame
    but is interrupted at the top (e.g. a full-width Desktop notification
    banner occluding the top of the viewport).
    """
    x_min = max(320, int(width * 0.55))
    x_max = width - 40
    if x_min >= x_max or height < 320:
        return -1, (0, 0, 0), False
    # Full-height samples (including top margin y=8 and bottom margin y=height-8)
    top_ys = [6, 12, 24]
    body_ys = [
        int(height * 0.25), int(height * 0.40), int(height * 0.55),
        int(height * 0.70), int(height * 0.85), height - 16, height - 8,
    ]
    all_ys = top_ys + body_ys
    best_full: tuple[int, int, tuple[int, int, int]] | None = None
    occluded_hit = False
    for x in range(x_min, x_max):
        body_col = [_rgb_at(raw, width, channels, x, y) for y in body_ys]
        if _rgb_spread(body_col) > 8:
            continue
        seam_rgb = _median_rgb(body_col)
        # Check contrast against the column 4px left and 4px right
        left_rgb = _median_rgb([_rgb_at(raw, width, channels, max(0, x - 4), y) for y in body_ys])
        right_rgb = _median_rgb([_rgb_at(raw, width, channels, min(width - 1, x + 4), y) for y in body_ys])
        contrast_l = _color_diff(seam_rgb, left_rgb)
        contrast_r = _color_diff(seam_rgb, right_rgb)
        if contrast_l < 16 or contrast_r < 16:
            continue
        # Ensure it's a thin hairline (1-4px wide), not a broad filled panel
        if x + 5 < width and _color_diff(seam_rgb, _rgb_at(raw, width, channels, x + 5, body_ys[2])) < 10:
            continue
        def continues(y: int, x: int = x, seam_rgb: tuple[int, int, int] = seam_rgb) -> bool:
            # Desktop shades the top rows under its ribbon (a few levels darker
            # across the whole width); the hairline still stands out there. A
            # banner covers it, so it no longer contrasts with its neighbours.
            px = _rgb_at(raw, width, channels, x, y)
            return (_color_diff(px, seam_rgb) <= 16
                    and _color_diff(px, _rgb_at(raw, width, channels, max(0, x - 4), y)) >= 16
                    and _color_diff(px, _rgb_at(raw, width, channels, min(width - 1, x + 4), y)) >= 16)

        if all(continues(y) for y in top_ys):
            # Verify dense continuity across all_ys
            if all(_color_diff(_rgb_at(raw, width, channels, x, y), seam_rgb) <= 8 for y in body_ys):
                score = contrast_l + contrast_r
                # Prefer the leftmost pixel of the hairline with strongest contrast
                if best_full is None or score > best_full[0]:
                    best_full = (score, x, seam_rgb)
        else:
            occluded_hit = True
    if best_full is not None:
        # Snap to the leftmost column of this hairline
        _, seam_x, seam_rgb = best_full
        while seam_x > x_min:
            prev_col = [_rgb_at(raw, width, channels, seam_x - 1, y) for y in all_ys]
            if _rgb_spread(prev_col) <= 8 and _color_diff(_median_rgb(prev_col), seam_rgb) <= 8:
                seam_x -= 1
            else:
                break
        return seam_x, seam_rgb, False
    return -1, (0, 0, 0), occluded_hit


def _uniform_scale_ok(
    page_w: int, page_h: int, canvas: tuple[int, int],
) -> tuple[bool, Fraction, Fraction, str]:
    """Check uniform aspect/scale using the shared bounded rasterization model."""
    try:
        sx, sy, model = verify_canvas_scale(page_w, page_h, canvas[0], canvas[1])
        return True, sx, sy, model
    except CanvasUnproven:
        sx = Fraction(page_w, canvas[0]) if canvas[0] > 0 else Fraction(0, 1)
        sy = Fraction(page_h, canvas[1]) if canvas[1] > 0 else Fraction(0, 1)
        return False, sx, sy, "mismatch"


def _locate_pillarboxed_dotted(
    raw: bytes, width: int, height: int, channels: int,
    canvas: tuple[int, int], source_sha: str,
) -> dict[str, Any] | None:
    """Detect tall/pillarboxed pages with two vertical dotted borders."""
    edges: list[tuple[int, int, int]] = []
    for x in range(width - 40):
        for period in (_PERIOD, _SCALED_PERIOD):
            h = _dotted_height(raw, x, width, height, channels, period)
            if h is not None:
                edges.append((x, h, period))
                break
    if not edges:
        return None
    groups: list[list[tuple[int, int, int]]] = []
    for x, h, period in edges:
        if (groups and groups[-1][-1][0] == x - 1
                and groups[-1][-1][1:] == (h, period)):
            groups[-1].append((x, h, period))
        else:
            groups.append([(x, h, period)])
    strong = [g for g in groups if len(g) == (3 if g[0][2] == _PERIOD else 6)]
    if len(strong) != 2 or len(strong[0]) != len(strong[1]):
        raise CanvasUnproven(
            "expected exactly two distinct vertical dotted page boundaries")
    left_g, right_g = strong
    page_height = left_g[0][1]
    if any(h != page_height or p != left_g[0][2]
           for g in strong for _, h, p in g):
        raise CanvasUnproven("vertical boundaries have different heights")
    page_left = left_g[-1][0] + 1
    page_right = right_g[0][0]
    page_width = page_right - page_left
    if page_left < 12 or page_width < 300:
        raise CanvasUnproven("missing pillarbox margin or implausible page width")
    seam_x, seam_color, top_occluded = _find_host_divider(raw, width, height, channels)
    if top_occluded:
        raise CanvasUnproven("top notification banner occludes Desktop viewport")
    if seam_x < 0 or seam_x - right_g[-1][0] < 12:
        raise CanvasUnproven("Desktop sidebar divider not independently proved")
    if abs(page_left - (seam_x - (right_g[-1][0] + 1))) > 8:
        raise CanvasUnproven("pillarboxed page margins are asymmetric")
    ok, scale_x, scale_y, scale_model = _uniform_scale_ok(
        page_width, page_height, canvas)
    if not ok:
        raise CanvasUnproven(
            f"canvas aspect/scale mismatch: {page_width}x{page_height} "
            f"cannot uniformly map to {canvas[0]}x{canvas[1]}")
    return {
        "method": "desktop-pillarboxed-dotted-boundary-v1",
        "status": "measured",
        "raw_pixels": [width, height],
        "source_sha256": source_sha,
        "crop": [page_left, 0, page_width, page_height],
        "source_canvas": list(canvas),
        "effective_scale": format_effective_scale(scale_x, scale_y),
        "scale_model": scale_model,
        "border_left_cols": [v[0] for v in left_g],
        "border_right_cols": [v[0] for v in right_g],
        "host_divider_x": seam_x,
        "host_divider_color": list(seam_color),
        "host_ui_excluded": True,
    }


def _locate_framed_canvas(
    raw: bytes, width: int, height: int, channels: int,
    canvas: tuple[int, int], source_sha: str,
) -> dict[str, Any] | None:
    """Detect colored/dark-theme Desktop canvases bounded by outspace + Filters seam.

    Power BI Desktop omits dotted boundaries when a page has a non-white or
    dark canvas background, rendering instead a crisp framed page rectangle
    (with optional subtle drop-shadow) centered inside uniform outspace beside
    the full-height Filters-pane divider. Top notification banners interrupt
    both outspace symmetry and the Filters divider and always fail closed.
    """
    seam_x, seam_color, top_occluded = _find_host_divider(raw, width, height, channels)
    if top_occluded:
        raise CanvasUnproven("top notification banner occludes Desktop viewport")
    if seam_x < 320:
        return None
    # Sample across interior columns of the viewport (left of Filters divider)
    x_samples = [
        int(seam_x * frac)
        for frac in (0.12, 0.22, 0.32, 0.42, 0.52, 0.62, 0.72, 0.82, 0.88)
    ]
    bot_out_px = [_rgb_at(raw, width, channels, x, height - 5) for x in x_samples]
    # Desktop shades the first rows under its ribbon (white outspace reads
    # ~237 at y=4): sample the top outspace at the first uniform row there
    # that matches the bottom outspace, else at y=4 as before.
    top_y = 4
    for y in range(4, 24):
        row = [_rgb_at(raw, width, channels, x, y) for x in x_samples]
        if _rgb_spread(row) <= 8 and _color_diff(_median_rgb(row), _median_rgb(bot_out_px)) <= 10:
            top_y = y
            break
    top_out_px = [_rgb_at(raw, width, channels, x, top_y) for x in x_samples]
    # Try letterboxed framed canvas first (top & bottom outspace margins)
    if _rgb_spread(top_out_px) <= 8 and _rgb_spread(bot_out_px) <= 8:
        top_out = _median_rgb(top_out_px)
        bot_out = _median_rgb(bot_out_px)
        if _color_diff(top_out, bot_out) <= 10:
            # Scan down from top to find crisp entry into the page frame
            # (skipping smooth outspace drop-shadow gradient rows)
            def _row_delta(y: int, out_rgb: tuple[int, int, int]) -> tuple[int, int]:
                px = [_rgb_at(raw, width, channels, x, y) for x in x_samples]
                diffs = [_color_diff(p, out_rgb) for p in px]
                return sorted(diffs)[len(diffs) // 2], sum(d >= 8 for d in diffs)

            def _find_edge_down() -> list[int]:
                # Find first row that differs from outspace, then advance past
                # any monotonic drop-shadow ramp to the sharpest step into the page.
                first_non_out = None
                for y in range(max(10, top_y + 1), height // 2):
                    med_d, hits = _row_delta(y, top_out)
                    if hits >= len(x_samples) - 1 and med_d >= 8:
                        first_non_out = y
                        break
                if first_non_out is None:
                    return []
                # If a soft shadow precedes the page edge (e.g. 255->250->...->228->page),
                # pick the crisp step within [first_non_out, first_non_out + 45].
                best_y = first_non_out
                best_step = 0
                crisp = []
                limit = min(height // 2, first_non_out + 48)
                for y in range(first_non_out, limit):
                    step_diffs = [
                        _color_diff(
                            _rgb_at(raw, width, channels, x, y),
                            _rgb_at(raw, width, channels, x, y - 1),
                        )
                        for x in x_samples
                    ]
                    med_step = sorted(step_diffs)[len(step_diffs) // 2]
                    if med_step >= 10:
                        crisp.append(y)
                    if med_step > best_step:
                        best_step = med_step
                        best_y = y
                return [best_y] + [y for y in crisp if y != best_y] if best_step >= 10 else []

            def _find_edge_up() -> list[int]:
                first_non_out = None
                for y in range(height - 11, height // 2, -1):
                    med_d, hits = _row_delta(y, bot_out)
                    if hits >= len(x_samples) - 1 and med_d >= 8:
                        first_non_out = y
                        break
                if first_non_out is None:
                    return []
                best_y = first_non_out + 1
                best_step = 0
                crisp = []
                limit = max(height // 2, first_non_out - 48)
                for y in range(first_non_out, limit, -1):
                    step_diffs = [
                        _color_diff(
                            _rgb_at(raw, width, channels, x, y),
                            _rgb_at(raw, width, channels, x, y + 1),
                        )
                        for x in x_samples
                    ]
                    med_step = sorted(step_diffs)[len(step_diffs) // 2]
                    if med_step >= 10:
                        crisp.append(y + 1)
                    if med_step > best_step:
                        best_step = med_step
                        best_y = y + 1
                return [best_y] + [y for y in crisp if y != best_y] if best_step >= 10 else []

            def _framed_fit(page_top: int, page_bottom: int) -> dict[str, Any] | None:
                page_h = page_bottom - page_top
                # Allow 1-2px gap immediately before the Filters hairline
                for gap in (0, 1, 2):
                    cand_w = seam_x - gap
                    ok, scale_x, scale_y, scale_model = _uniform_scale_ok(
                        cand_w, page_h, canvas)
                    if (ok and page_top >= 12 and height - page_bottom >= 12
                            and page_h >= 300
                            and abs(page_top - (height - page_bottom)) <= 8):
                        return {
                            "method": "desktop-framed-canvas-boundary-v1",
                            "status": "measured",
                            "raw_pixels": [width, height],
                            "source_sha256": source_sha,
                            "crop": [0, page_top, cand_w, page_h],
                            "source_canvas": list(canvas),
                            "effective_scale": format_effective_scale(scale_x, scale_y),
                            "scale_model": scale_model,
                            "frame_orientation": "letterboxed",
                            "host_divider_x": seam_x,
                            "host_divider_color": list(seam_color),
                            "host_ui_excluded": True,
                        }
                return None

            tops, bottoms = _find_edge_down(), _find_edge_up()
            if tops and bottoms:
                # Every admissible crisp-step pair is evaluated, also when the
                # strongest pair fits: page content near an edge (a slicer 8 px
                # under the top on hosted 2.160) can out-step the frame edge,
                # and a second fitting pair means the frame is not proven.
                fits = {}
                for top in tops:
                    for bottom in bottoms:
                        fit = _framed_fit(top, bottom)
                        if fit is not None:
                            fits[tuple(fit["crop"])] = fit
                if len(fits) > 1:
                    raise CanvasUnproven("ambiguous framed page edges: "
                                         f"{sorted(fits)} all fit the canvas")
                if fits:
                    [fit] = fits.values()
                    if fit["crop"][1] == tops[0] and fit["crop"][1] + fit["crop"][3] == bottoms[0]:
                        return fit
                    return {**fit, "edge_selection": "unique_crisp_step_pair"}
    # Try pillarboxed framed canvas (left & right outspace margins beside Filters seam)
    y_samples = [
        int(height * frac)
        for frac in (0.12, 0.22, 0.32, 0.42, 0.52, 0.62, 0.72, 0.82, 0.88)
    ]
    left_out_px = [_rgb_at(raw, width, channels, 4, y) for y in y_samples]
    right_out_px = [_rgb_at(raw, width, channels, seam_x - 5, y) for y in y_samples]
    if _rgb_spread(left_out_px) <= 8 and _rgb_spread(right_out_px) <= 8:
        left_out = _median_rgb(left_out_px)
        right_out = _median_rgb(right_out_px)
        if _color_diff(left_out, right_out) <= 10:
            def _col_delta(x: int, out_rgb: tuple[int, int, int]) -> tuple[int, int]:
                px = [_rgb_at(raw, width, channels, x, y) for y in y_samples]
                diffs = [_color_diff(p, out_rgb) for p in px]
                return sorted(diffs)[len(diffs) // 2], sum(d >= 8 for d in diffs)

            first_l = None
            for x in range(10, seam_x // 2):
                med_d, hits = _col_delta(x, left_out)
                if hits >= len(y_samples) - 1 and med_d >= 8:
                    first_l = x
                    break
            first_r = None
            for x in range(seam_x - 11, seam_x // 2, -1):
                med_d, hits = _col_delta(x, right_out)
                if hits >= len(y_samples) - 1 and med_d >= 8:
                    first_r = x
                    break
            if first_l is not None and first_r is not None:
                # Every crisp step (strongest first) is a candidate edge, as
                # in the letterboxed branch; a second fitting pair blocks.
                def _crisp(xs, neighbour):
                    steps = []
                    for x in xs:
                        sd = [_color_diff(_rgb_at(raw, width, channels, x, y),
                                          _rgb_at(raw, width, channels, x + neighbour, y))
                              for y in y_samples]
                        steps.append((sorted(sd)[len(sd) // 2], x))
                    best = max(steps, default=(0, None))
                    if best[0] < 10:
                        return []
                    return [best[1]] + [x for step, x in steps if step >= 10 and x != best[1]]

                lefts = _crisp(range(first_l, min(seam_x // 2, first_l + 48)), -1)
                rights = [x + 1 for x in _crisp(range(first_r, max(seam_x // 2, first_r - 48), -1), 1)]
                fits = {}
                for best_l in lefts:
                    for best_r in rights:
                        page_w, page_h = best_r - best_l, height
                        ok, scale_x, scale_y, scale_model = _uniform_scale_ok(page_w, page_h, canvas)
                        if (ok and best_l >= 12 and seam_x - best_r >= 12
                                and page_w >= 300
                                and abs(best_l - (seam_x - best_r)) <= 8):
                            fits[(best_l, 0, page_w, page_h)] = {
                                "method": "desktop-framed-canvas-boundary-v1",
                                "status": "measured",
                                "raw_pixels": [width, height],
                                "source_sha256": source_sha,
                                "crop": [best_l, 0, page_w, page_h],
                                "source_canvas": list(canvas),
                                "effective_scale": format_effective_scale(scale_x, scale_y),
                                "scale_model": scale_model,
                                "frame_orientation": "pillarboxed",
                                "host_divider_x": seam_x,
                                "host_divider_color": list(seam_color),
                                "host_ui_excluded": True,
                            }
                if len(fits) > 1:
                    raise CanvasUnproven("ambiguous framed page edges: "
                                         f"{sorted(fits)} all fit the canvas")
                if fits:
                    [fit] = fits.values()
                    if lefts and rights and fit["crop"][0] == lefts[0] and fit["crop"][0] + fit["crop"][2] == rights[0]:
                        return fit
                    return {**fit, "edge_selection": "unique_crisp_step_pair"}
    return None


def locate_desktop_canvas(source: Path,
                          canvas: tuple[int, int]) -> dict[str, Any]:
    """Locate an observed report canvas from genuine raw PNG pixels.

    A credible region requires proven page edges (horizontal dotted, vertical
    pillarboxed dotted, or symmetric framed colored/dark canvas boundaries),
    uniform fit to the known PBIR canvas, unoccluded outside margins, and an
    independent full-height vertical host/sidebar divider. Top notification
    banners, missing dividers, or ambiguous crops fail closed.
    """
    width, height, channels, png = _decode_png(source)
    raw = _unfilter_scanlines(width, channels, png)
    if channels not in (1, 3, 4):
        raise CanvasUnproven("unsupported screenshot color channels")
    if len(canvas) != 2 or any(
            isinstance(v, bool) or not isinstance(v, int) or v <= 0
            for v in canvas):
        raise CanvasUnproven("invalid PBIR canvas dimensions")
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    edges = []
    for y in range(height):
        for period in (_PERIOD, _SCALED_PERIOD):
            w = _dotted_width(raw, y, width, channels, period)
            if w is not None:
                edges.append((y, w, period))
                break
    groups: list[list[tuple[int, int, int]]] = []
    for y, w, period in edges:
        if (groups and groups[-1][-1][0] == y - 1
                and groups[-1][-1][1:] == (w, period)):
            groups[-1].append((y, w, period))
        else:
            groups.append([(y, w, period)])
    strong = [g for g in groups if len(g) == (3 if g[0][2] == _PERIOD else 6)]
    if not strong:
        # No horizontal dotted page borders detected; try vertical pillarboxed
        # dotted borders and framed colored/dark-theme canvas boundaries.
        pillarboxed = _locate_pillarboxed_dotted(
            raw, width, height, channels, canvas, source_sha)
        if pillarboxed is not None:
            return pillarboxed
        framed = _locate_framed_canvas(
            raw, width, height, channels, canvas, source_sha)
        if framed is not None:
            return framed
        raise CanvasUnproven(
            "expected exactly two distinct three-row page boundaries (or six-row doubled-DPI)")
    if len(strong) != 2 or any(len(g) != len(strong[0]) for g in strong):
        raise CanvasUnproven(
            "expected exactly two distinct three-row page boundaries (or six-row doubled-DPI)")
    top, bottom = strong
    assert top and bottom
    page_width = top[0][1]
    if any(w != page_width or p != top[0][2]
           for group in strong for _, w, p in group):
        raise CanvasUnproven("horizontal boundaries have different widths")
    page_top = top[-1][0] + 1
    page_bottom = bottom[0][0]
    page_height = page_bottom - page_top
    if page_top < 12 or height - page_bottom < 12 or page_height < 300:
        raise CanvasUnproven("missing page margin or implausible page height")
    scale_x = Fraction(page_width, canvas[0])
    scale_y = Fraction(page_height, canvas[1])
    if scale_x != scale_y or not Fraction(1, 2) <= scale_x <= 3:
        raise CanvasUnproven(
            f"canvas aspect/scale mismatch: {page_width}x{page_height} "
            f"cannot uniformly map to {canvas[0]}x{canvas[1]}")
    # Verify the page/page-chrome split at multiple vertical positions.
    # The observed Desktop Filters-pane boundary is a single, stable,
    # non-white vertical hairline immediately after the page.
    if width - page_width < 40 or page_width + 2 >= width:
        raise CanvasUnproven("no right-side Desktop region to distinguish")
    samples = [
        page_top // 2, page_top + page_height // 4,
        page_top + page_height // 2, page_top + page_height * 3 // 4,
        page_bottom + (height - page_bottom) // 2,
    ]
    seam_x = None
    seam_color = None
    for offset in (1, 2, 3):
        candidate_x = page_width + offset
        seam = [_pixel(raw, (y * width + candidate_x) * channels, channels)
                for y in samples]
        if (len(set(seam)) == 1
                and all(165 <= v <= 235 for v in seam[0])
                and all(_bright(_pixel(raw, (y * width + x) * channels, channels))
                        for y in samples for x in range(page_width, candidate_x))):
            seam_x, seam_color = candidate_x, seam[0]
            break
    if seam_x is None or seam_color is None:
        raise CanvasUnproven("Desktop sidebar divider not independently proved")
    # Across the three dotted rows, the canvas must end *before* the seam;
    # this prevents accepting a crop that keeps the host Filters pane.
    for row in top + bottom:
        y = row[0]
        if not _bright(_pixel(raw, (y * width + page_width) * channels,
                              channels)):
            raise CanvasUnproven("page boundary extends into host pane")
    return {
        "method": "desktop-dotted-page-boundary-v1",
        "status": "measured",
        "raw_pixels": [width, height],
        "source_sha256": source_sha,
        "crop": [0, page_top, page_width, page_height],
        "source_canvas": list(canvas),
        "effective_scale": str(scale_x),
        "border_top_rows": [v[0] for v in top],
        "border_bottom_rows": [v[0] for v in bottom],
        "host_divider_x": seam_x,
        "host_divider_color": list(seam_color),
        "host_ui_excluded": True,
    }


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))


def crop_canvas(source: Path, target: Path,
                evidence: dict[str, Any]) -> dict[str, Any]:
    """Encode a lossless cropped PNG with provenance, never modify raw."""
    if source.resolve() == target.resolve():
        raise CanvasUnproven("source and output crop must differ")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if evidence.get("source_sha256") != digest:
        raise CanvasUnproven("raw screenshot changed after frame measurement")
    width, height, channels, png = _decode_png(source)
    raw = _unfilter_scanlines(width, channels, png)
    x, y, crop_w, crop_h = evidence["crop"]
    if (not all(isinstance(n, int) for n in (x, y, crop_w, crop_h))
            or min(x, y) < 0 or min(crop_w, crop_h) <= 0
            or x + crop_w > width or y + crop_h > height
            or [width, height] != evidence["raw_pixels"]):
        raise CanvasUnproven("invalid or stale measured crop coordinates")
    row_stride = width * channels
    rows = bytearray()
    for row in range(y, y + crop_h):
        start = row * row_stride + x * channels
        rows.append(0)  # Unfiltered PNG row; no invented resampling.
        rows.extend(raw[start:start + crop_w * channels])
    color = {1: 0, 3: 2, 4: 6}[channels]
    header = struct.pack(">IIBBBBB", crop_w, crop_h, 8, color, 0, 0, 0)
    encoded = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
               + _chunk(b"IDAT", zlib.compress(bytes(rows), 6))
               + _chunk(b"IEND", b""))
    # Write atomically within output directory, avoiding stale/partial output.
    if target.exists() or target.is_symlink():
        raise CanvasUnproven("refusing overwrite of existing canvas image")
    tmp = target.with_suffix(".pending")
    if tmp.exists() or tmp.is_symlink():
        raise CanvasUnproven("stale pending canvas file")
    try:
        tmp.write_bytes(encoded)
        if png_size(tmp) != (crop_w, crop_h):
            raise CanvasUnproven("encoded canvas dimensions differ")
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        **evidence,
        "canvas_image": target.name,
        "canvas_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "canvas_pixels": [crop_w, crop_h],
        "pixel_processing": "lossless-PNG-unfiltered-sample-crop",
    }


def extract_report_canvases(renders: Path, pages: list[str],
                           canvas: tuple[int, int] | dict[str, tuple[int, int]]) -> dict[str, Any]:
    """Build private clean page images; partial proofs never become a PASS."""
    results: dict[str, Any] = {}
    for page in pages:
        if (not page or page.startswith(".")
                or any(char in page for char in ("/", "\\", ":"))):
            raise CanvasUnproven("unsafe page filename")
        source = renders / f"{page}.png"
        target = renders / f"canvas-{page}.png"
        try:
            page_canvas = canvas[page] if isinstance(canvas, dict) else canvas
            results[page] = crop_canvas(
                source, target, locate_desktop_canvas(source, page_canvas))
        except (CanvasUnproven, OSError, ValueError, KeyError) as exc:
            results[page] = {
                "status": "blocked", "reason": str(exc),
            }
    status = ("complete" if all(
        v.get("status") == "measured" for v in results.values())
              and len(results) == len(pages) and bool(pages)
              else "blocked")
    proof = {"status": status, "page_count": len(pages), "pages": results}
    (renders / "canvas-evidence.json").write_text(
        json.dumps(proof, indent=2), encoding="utf-8")
    return proof
