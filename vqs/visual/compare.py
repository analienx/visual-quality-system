"""Deterministic rendered before/after regression review.

Compares two source-bound page captures at pixel level. The page results
describe where pixels differ; the overall result remains blocked until
equivalent report data and interaction scope have independent evidence.
The current readiness probe only counts one table and cannot prove that.

Pixel differences are observations, not necessarily regressions. Data,
rendering nondeterminism, and interaction state can also change pixels.

What blocks, and never passes (AGENTS.md: missing data, stale captures
and unproven evidence are `blocked`, never a pass):

* either capture manifest is missing, wrong-shaped or not bound to the
  report revision it is being compared as;
* either capture declares ``data_population: unproven`` - a cache-less
  candidate renders ``(Blank)`` everywhere and still captures, so an
  "identical" comparison of two blank reports proves nothing;
* the population probe hashes differ or one capture was not populated;
* the page sets, PBIR canvas or capture scale differ;
* the report canvas cannot be located in a capture, or the two located
  canvases differ in size.

No raw screenshot is modified and no pixels are written anywhere: the
result carries counts, rectangles and digests only.
"""
from __future__ import annotations

import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..evidence import _decode_png, _unfilter_scanlines, digest, safe_render_name
from .canvas import (
    CanvasUnproven,
    format_effective_scale,
    locate_desktop_canvas,
    verify_canvas_scale,
    verify_direct_canvas,
)

SCHEMA = "vqs.render-comparison/1"
MANIFEST = "capture-manifest.json"
_VISUAL_REL = "definition/pages/{page}/visuals/{visual}/visual.json"


class ComparisonBlocked(ValueError):
    """The comparison cannot be trusted, so it refuses to produce a verdict."""


def _load_manifest(renders: Path, label: str, *, observation=False) -> dict[str, Any]:
    path = Path(renders) / ("design-observation.json" if observation else MANIFEST)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ComparisonBlocked(f"{label}: unreadable {MANIFEST}: {exc}") from exc
    except ValueError as exc:
        raise ComparisonBlocked(f"{label}: malformed {MANIFEST}: {exc}") from exc
    if not isinstance(data, dict):
        raise ComparisonBlocked(f"{label}: {MANIFEST} is not an object")
    digest = data.get("source_sha256")
    images = data.get("page_images")
    canvas = data.get("canvas")
    if (not isinstance(digest, str) or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
            or not isinstance(images, dict) or not images
            or not all(isinstance(k, str) and isinstance(v, str)
                       for k, v in images.items())
            or ("canvas" in data and (not isinstance(canvas, list) or len(canvas) != 2
                or any(type(v) is not int or v <= 0 for v in canvas)))):
        raise ComparisonBlocked(
            f"{label}: {MANIFEST} lacks a usable source digest, page images "
            "or PBIR canvas")
    return data


def _require_bound(manifest: dict[str, Any], report: Path, label: str) -> None:
    """The capture must be of the revision it is being compared as."""
    from ..pbir import source_digest

    try:
        actual = source_digest(report)
    except (OSError, ValueError) as exc:
        raise ComparisonBlocked(
            f"{label}: cannot digest {report}: {exc}") from exc
    if actual != manifest["source_sha256"]:
        raise ComparisonBlocked(
            f"{label}: capture is bound to source {manifest['source_sha256'][:12]} "
            f"but {report} is {actual[:12]}; a capture of another revision is "
            "stale evidence, not a before/after pair")


def _require_data(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict:
    """Check populatedness probes without claiming report data parity.

    The current producer hashes COUNTROWS on one table, not the query
    definitions, answers, filters, roles, or other relevant tables.
    Matching hashes are insufficient to prove data equality.
    """
    proofs = {}
    for label, manifest in (("baseline", baseline), ("candidate", candidate)):
        modeling = manifest.get("modeling")
        modeling = modeling if isinstance(modeling, dict) else {}
        if modeling.get("data_population") == "unproven":
            raise ComparisonBlocked(
                f"{label}: capture declares data_population: unproven. A "
                "cache-less report renders (Blank) everywhere and still "
                "captures, so comparing these pixels proves nothing. "
                "Re-capture with --live-data.")
        readiness = manifest.get("data_readiness")
        if not isinstance(readiness, dict):
            raise ComparisonBlocked(
                f"{label}: capture carries no data_readiness evidence, so "
                "the rendered values are unproven")
        if readiness.get("populated") is not True:
            raise ComparisonBlocked(
                f"{label}: data_readiness says the report was not populated")
        query_hash = readiness.get("query_hash")
        if (not isinstance(query_hash, str) or len(query_hash) != 64
                or any(c not in "0123456789abcdef" for c in query_hash)):
            raise ComparisonBlocked(
                f"{label}: data_readiness carries no query_hash, so the two "
                "readiness probes cannot be compared")
        proofs[label] = query_hash
    if proofs["baseline"] != proofs["candidate"]:
        raise ComparisonBlocked(
            "the two captures have different readiness probe results "
            "(data_readiness.query_hash "
            f"{proofs['baseline'][:12]} vs {proofs['candidate'][:12]}); a "
            "pixel difference cannot be attributed to the source change")
    return {"query_hash": proofs["baseline"], "populated": True}


def _page_inventory(report: Path, label: str) -> dict[str, tuple[int, int]]:
    """Require the same complete source inventory as capture itself."""
    from ..pbir import report_context

    try:
        context = report_context(report, allow_unresolved_model=True)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ComparisonBlocked(f"{label}: report page inventory invalid: {exc}") from exc
    pages = context.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ComparisonBlocked(f"{label}: report page inventory is empty")
    ids = [page.get("id") if isinstance(page, dict) else None for page in pages]
    if (any(not isinstance(page, str) or not page for page in ids)
            or len(set(ids)) != len(ids)):
        raise ComparisonBlocked(f"{label}: report page inventory is malformed")
    inventory = {}
    for page in pages:
        canvas = page.get("canvas")
        if (not isinstance(canvas, list) or len(canvas) != 2
                or any(type(value) is not int or value <= 0 for value in canvas)):
            raise ComparisonBlocked(f"{label}/{page['id']}: source canvas is malformed")
        inventory[page["id"]] = (canvas[0], canvas[1])
    return inventory


def _manifest_geometry(manifest: dict[str, Any], inventory: dict[str, tuple[int, int]],
                       label: str) -> int:
    """Validate actual capture calibration against every source page."""
    calibration = manifest.get("calibration")
    desktop = manifest.get("desktop")
    if calibration is None:
        calibration = {}
    if desktop is None:
        desktop = {}
    if not isinstance(calibration, dict) or not isinstance(desktop, dict):
        raise ComparisonBlocked(f"{label}: capture geometry metadata is malformed")

    scales = [container["scale"] for container in (manifest, calibration, desktop)
              if "scale" in container]
    if (not scales or any(type(value) is not int or value not in (1, 2) for value in scales)
            or len(set(scales)) != 1):
        raise ComparisonBlocked(f"{label}: capture scale differs or is missing/malformed")

    canvases = []
    if "canvas" in manifest:
        canvases.append(manifest["canvas"])
    if "canvas_width" in calibration or "canvas_height" in calibration:
        canvases.append([calibration.get("canvas_width"), calibration.get("canvas_height")])
    if (not canvases or any(not isinstance(value, list) or len(value) != 2
                            or any(type(x) is not int or x <= 0 for x in value)
                            for value in canvases)):
        raise ComparisonBlocked(f"{label}: PBIR canvas missing or malformed")
    if any(value != canvases[0] for value in canvases[1:]):
        raise ComparisonBlocked(f"{label}: PBIR canvas differs between manifest declarations")
    primary = tuple(canvases[0])
    if primary != next(iter(inventory.values())):
        raise ComparisonBlocked(f"{label}: capture canvas differs from source page inventory")

    declared = calibration.get("page_canvases")
    if "page_canvases" not in calibration:
        if any(size != primary for size in inventory.values()):
            raise ComparisonBlocked(f"{label}: mixed source page inventory needs per-page canvases")
    elif not isinstance(declared, dict) or set(declared) != set(inventory):
        raise ComparisonBlocked(f"{label}: per-page canvas inventory is missing or malformed")
    else:
        for page, size in inventory.items():
            value = declared[page]
            if (not isinstance(value, list) or len(value) != 2
                    or any(type(x) is not int or x <= 0 for x in value)
                    or tuple(value) != size):
                raise ComparisonBlocked(f"{label}/{page}: capture canvas differs from source page inventory")
    return scales[0]


def _capture_files(renders: Path, manifest: dict[str, Any], pages: set[str],
                   label: str) -> dict[str, tuple[Path, str]]:
    """Verify every page is mapped to one contained, hash-bound PNG."""
    mapping = manifest["page_images"]
    if set(mapping) != pages:
        raise ComparisonBlocked(
            f"{label}: capture differs from report page inventory; "
            f"missing pages: {sorted(pages - set(mapping))}; "
            f"unexpected pages: {sorted(set(mapping) - pages)}")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ComparisonBlocked(f"{label}: capture file hashes are missing or malformed")
    root = renders.resolve()
    out: dict[str, tuple[Path, str]] = {}
    names: set[str] = set()
    for page in sorted(pages):
        name = mapping[page]
        if safe_render_name(name) is None or not name.lower().endswith(".png"):
            raise ComparisonBlocked(f"{label}/{page}: unsafe capture filename")
        if name.casefold() in names:
            raise ComparisonBlocked(f"{label}/{page}: duplicate capture filename")
        names.add(name.casefold())
        expected = files.get(name)
        if (not isinstance(expected, str) or len(expected) != 64
                or any(c not in "0123456789abcdef" for c in expected)):
            raise ComparisonBlocked(f"{label}/{page}: missing or malformed capture hash")
        image = renders / name
        try:
            if image.is_symlink() or not image.is_file() or image.resolve().parent != root:
                raise ComparisonBlocked(f"{label}/{page}: missing or unsafe capture file")
            if any(image.samefile(previous[0]) for previous in out.values()):
                raise ComparisonBlocked(f"{label}/{page}: duplicate capture file")
            if digest(image) != expected:
                raise ComparisonBlocked(f"{label}/{page}: capture hash mismatch")
        except (OSError, ValueError) as exc:
            if isinstance(exc, ComparisonBlocked):
                raise
            raise ComparisonBlocked(f"{label}/{page}: unreadable capture file: {exc}") from exc
        out[page] = (image, expected)
    return out


def _canvas_window(image: Path, canvas: tuple[int, int], label: str, expected: str,
                   calibration: object = None
                   ) -> tuple[dict[str, Any], int, int, int, bytes]:
    """Located canvas plus decoded scanlines; no crop for calibrated full pages."""
    try:
        width, height, channels, png = _decode_png(image)
        scale = verify_direct_canvas(calibration, canvas, (width, height))
        if scale is not None:
            located = {"crop": [0, 0, width, height], "effective_scale": scale,
                       "source_sha256": expected}
        else:
            located = locate_desktop_canvas(image, canvas)
        raw = _unfilter_scanlines(width, channels, png)
    except (CanvasUnproven, OSError, ValueError) as exc:
        raise ComparisonBlocked(
            f"{label}: report canvas not measurable in {image.name}: {exc}; "
            "a changed page is blocked, never passed") from exc
    if located.get("source_sha256") != expected or digest(image) != expected:
        raise ComparisonBlocked(f"{label}: capture hash changed during comparison")
    return located, width, height, channels, raw


def _changed_visuals(baseline_report: Path, candidate_report: Path,
                     pages: list[str]) -> dict[str, set[str]]:
    """Visuals whose PBIR bytes differ, per page.

    Byte identity is the honest test: any edit the candidate made to a
    visual shows up here, and a visual nobody touched cannot be used to
    excuse a rendered difference.
    """
    changed: dict[str, set[str]] = {page: set() for page in pages}
    for page in pages:
        base_dir = Path(baseline_report) / f"definition/pages/{page}/visuals"
        cand_dir = Path(candidate_report) / f"definition/pages/{page}/visuals"
        names = set()
        for directory in (base_dir, cand_dir):
            if directory.is_dir():
                names |= {child.name for child in directory.iterdir()
                          if child.is_dir()}
        for name in names:
            rel = _VISUAL_REL.format(page=page, visual=name)
            before = Path(baseline_report) / rel
            after = Path(candidate_report) / rel
            one = before.read_bytes() if before.is_file() else None
            two = after.read_bytes() if after.is_file() else None
            if one != two:
                changed[page].add(name)
    return changed


def _rects(report: Path) -> dict[tuple[str, str], dict[str, float]]:
    """Measured absolute page rectangles for every visual."""
    from ..powerbi.measure import measure_report

    facts = measure_report(str(report))
    rules = facts.get("rules")
    rules = rules if isinstance(rules, dict) else {}
    entry = rules.get("layout.no_visual_overlap")
    entry = entry if isinstance(entry, dict) else {}
    out: dict[tuple[str, str], dict[str, float]] = {}
    for item in entry.get("visuals") or []:
        if not (isinstance(item, dict) and isinstance(item.get("page"), str)
                and isinstance(item.get("visual"), str)):
            continue
        box = {key: item.get(key) for key in ("x", "y", "width", "height")}
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               for v in box.values()):
            continue
        if box["width"] <= 0 or box["height"] <= 0:
            continue
        out[(item["page"], item["visual"])] = box
    return out


def _floor(value: Fraction) -> int:
    return value.numerator // value.denominator


def _ceil(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def _scaled_box(
    box: dict[str, float],
    scale_x: Fraction,
    margin: int,
    limit: tuple[int, int],
    scale_y: Fraction | None = None,
) -> tuple[int, int, int, int]:
    """A PBIR rect in canvas pixels, outward-rasterized and clamped to canvas."""
    sy = scale_x if scale_y is None else scale_y
    x = Fraction(str(box["x"]))
    y = Fraction(str(box["y"]))
    w = Fraction(str(box["width"]))
    h = Fraction(str(box["height"]))
    left = _floor(x * scale_x) - margin
    top = _floor(y * sy) - margin
    right = _ceil((x + w) * scale_x) + margin
    bottom = _ceil((y + h) * sy) + margin
    return (max(0, left), max(0, top),
            min(limit[0], max(0, right)), min(limit[1], max(0, bottom)))


def edit_attributed_pixels(before: tuple, after: tuple, canvas: tuple[int, int],
                           before_report: Path, after_report: Path, page: str, *,
                           level: int, margin: int, enough: int) -> int:
    """Pixels changing by more than ``level`` inside the visuals edited between
    two revisions (old and new boxes plus ``margin``), counted up to ``enough``.

    ``before``/``after`` are (image, sha256, calibration) of the same page in
    the same window. Raises ComparisonBlocked when either canvas is not
    measurable or the two scales differ: an unproven witness, never a pass.
    """
    frames = [_canvas_window(Path(img), canvas, f"{label}/{page}", sha, cal)
              for label, (img, sha, cal) in (("previous", before), ("reloaded", after))]
    try:
        scales = [verify_canvas_scale(f[0]["crop"][2], f[0]["crop"][3], *canvas)[:2] for f in frames]
    except CanvasUnproven as exc:
        raise ComparisonBlocked(f"{page}: {exc}") from exc
    if scales[0] != scales[1] or frames[0][0]["crop"][2:] != frames[1][0]["crop"][2:]:
        raise ComparisonBlocked(f"{page}: witness frames differ in canvas scale")
    sx, sy = scales[0]
    limit = tuple(frames[0][0]["crop"][2:])
    edited = _changed_visuals(Path(before_report), Path(after_report), [page])[page]
    rects = [r[(page, v)] for r in (_rects(Path(before_report)), _rects(Path(after_report)))
             for v in sorted(edited) if (page, v) in r]
    count = 0
    (b_loc, b_w, _, b_ch, b_raw), (a_loc, a_w, _, a_ch, a_raw) = frames
    boxes = [_scaled_box(r, sx, margin, limit, scale_y=sy) for r in rects]
    for row in range(min((b[1] for b in boxes), default=0), max((b[3] for b in boxes), default=0)):
        # Union of the boxes on this row: overlapping old/new or edited
        # boxes never count one pixel twice.
        spans = []
        for left, right in sorted((b[0], b[2]) for b in boxes if b[1] <= row < b[3]):
            if spans and left <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], right)
            else:
                spans.append([left, right])
        for left, right in spans:
            for col in range(left, right):
                b_off = ((b_loc["crop"][1] + row) * b_w + b_loc["crop"][0] + col) * b_ch
                a_off = ((a_loc["crop"][1] + row) * a_w + a_loc["crop"][0] + col) * a_ch
                one = b_raw[b_off:b_off + min(3, b_ch)] * (3 if b_ch == 1 else 1)
                two = a_raw[a_off:a_off + min(3, a_ch)] * (3 if a_ch == 1 else 1)
                if max(abs(x - y) for x, y in zip(one, two)) > level:
                    count += 1
                    if count >= enough:
                        return count
    return count


def _compare_page(page: str, base: tuple, cand: tuple,
                  allowed: list[tuple[int, int, int, int]],
                  unedited: list[tuple[str, tuple[int, int, int, int]]] = (),
                  tolerance: dict[str, Any] | None = None,
                  ) -> dict[str, Any]:
    """Per-pixel difference of one page, attributed to allowed rectangles.

    With a declared ``tolerance`` a pixel outside every allowed rectangle is
    *tolerated* (never "explained") only when it differs by at most
    ``max_level`` per channel and lies inside an unedited visual's box, and
    only while that visual's tolerated count stays within ``max_fraction`` of
    its area; otherwise the whole tally becomes unexplained.
    """
    (b_loc, b_w, _b_h, b_ch, b_raw) = base
    (c_loc, c_w, _c_h, c_ch, c_raw) = cand
    bx, by, cw, chh = b_loc["crop"]
    cx, cy, cw2, chh2 = c_loc["crop"]
    if (cw, chh) != (cw2, chh2):
        raise ComparisonBlocked(
            f"{page}: located canvases differ in size ({cw}x{chh} vs "
            f"{cw2}x{chh2}); these captures are not comparable")
    changed = 0
    min_x, min_y, max_x, max_y = cw, chh, -1, -1
    unexplained = 0
    u_min_x, u_min_y, u_max_x, u_max_y = cw, chh, -1, -1
    level = tolerance["max_level"] if tolerance else -1
    # Smallest box first: a pixel belongs to the innermost unedited visual.
    boxes = sorted(unedited, key=lambda v: (v[1][2] - v[1][0]) * (v[1][3] - v[1][1]))
    tally: dict[str, list[int]] = {}
    for row in range(chh):
        b_off = ((by + row) * b_w + bx) * b_ch
        c_off = ((cy + row) * c_w + cx) * c_ch
        b_line = b_raw[b_off:b_off + cw * b_ch]
        c_line = c_raw[c_off:c_off + cw * c_ch]
        if b_line == c_line and b_ch == c_ch:
            continue
        for col in range(cw):
            b_px = b_line[col * b_ch:(col + 1) * b_ch]
            c_px = c_line[col * c_ch:(col + 1) * c_ch]
            b_px, c_px = _rgba(b_px), _rgba(c_px)
            if b_px == c_px:
                continue
            changed += 1
            min_x, min_y = min(min_x, col), min(min_y, row)
            max_x, max_y = max(max_x, col), max(max_y, row)
            if not any(left <= col < right and top <= row < bottom
                       for left, top, right, bottom in allowed):
                diff = max(abs(a - b) for a, b in zip(b_px, c_px))
                owner = next((name for name, (left, top, right, bottom) in boxes
                              if left <= col < right and top <= row < bottom),
                             None) if diff <= level else None
                if owner is not None:
                    t = tally.setdefault(owner, [0, 0, cw, chh, -1, -1])
                    t[0] += 1
                    t[1] = max(t[1], diff)
                    t[2:] = [min(t[2], col), min(t[3], row), max(t[4], col), max(t[5], row)]
                    continue
                unexplained += 1
                u_min_x, u_min_y = min(u_min_x, col), min(u_min_y, row)
                u_max_x, u_max_y = max(u_max_x, col), max(u_max_y, row)
    tolerated = []
    areas = dict(boxes)
    for name, (count, worst, x0, y0, x1, y1) in sorted(tally.items()):
        left, top, right, bottom = areas[name]
        fraction = count / ((right - left) * (bottom - top))
        item = {"visual": name, "pixels": count, "max_level": worst,
                "fraction": round(fraction, 6), "box": [x0, y0, x1, y1]}
        if fraction <= tolerance["max_fraction"]:
            tolerated.append(item)
            continue
        unexplained += count
        u_min_x, u_min_y = min(u_min_x, x0), min(u_min_y, y0)
        u_max_x, u_max_y = max(u_max_x, x1), max(u_max_y, y1)
    total = cw * chh
    result: dict[str, Any] = {
        "page": page,
        "canvas_pixels": [cw, chh],
        "pixels_changed": changed,
        "changed_fraction": round(changed / total, 8) if total else 0.0,
        "pixels_unexplained": unexplained,
        "baseline_capture_sha256": b_loc["source_sha256"],
        "candidate_capture_sha256": c_loc["source_sha256"],
        "effective_scale": b_loc["effective_scale"],
    }
    if changed:
        result["changed_box"] = [min_x, min_y, max_x, max_y]
    if unexplained:
        result["unexplained_box"] = [u_min_x, u_min_y, u_max_x, u_max_y]
    if tolerance is not None:
        result["pixels_tolerated"] = sum(t["pixels"] for t in tolerated)
        result["tolerated"] = tolerated
    if unexplained:
        result["status"] = "fail"
        result["reason"] = (
            f"{unexplained} pixel(s) changed outside every visual the "
            "candidate edited: an unexplained pixel difference")
    elif changed:
        result["status"] = "pass"
        result["reason"] = (
            f"{changed} changed pixel(s), all inside the edited visual(s)")
        if result.get("pixels_tolerated"):
            result["reason"] = (
                f"{changed} changed pixel(s): inside the edited visual(s) except "
                f"{result['pixels_tolerated']} tolerated in unedited visual(s) "
                f"(at most {level} level(s), declared tolerance)")
    else:
        result["status"] = "pass"
        result["reason"] = "rendered identically"
    return result


def _pixel_signal_vector(result: dict[str, Any], visual_type: str | None = None) -> dict[tuple[str, str], float] | None:
    """Compare like-for-like measured signals, never substitute a beauty score."""
    if result["status"] in ("unknown", "not_applicable"):
        return None
    metrics = result["metrics"]
    signals: dict[tuple[str, str], float] = {}
    for f in result["findings"]:
        kind = f["kind"]
        if kind == "edge_clipping_review":
            for side in f["sides"]:
                signals[kind, side] = float(metrics["edge_touch_fractions"][side])
        elif kind == "table_scrollbar_detected_review":
            for axis in ("vertical", "horizontal"):
                if f.get(axis):
                    signals[kind, axis] = 1.0
        elif kind == "unbalanced_visual_padding_review":
            skew = {"horizontal":abs(metrics["left_margin_fraction"]-metrics["right_margin_fraction"]),
                    "vertical":abs(metrics["top_margin_fraction"]-metrics["bottom_margin_fraction"])}
            left,right = metrics.get("body_left_margin_fraction"),metrics.get("body_right_margin_fraction")
            if left is not None and right is not None:
                skew["body_horizontal"] = abs(left-right)
            if metrics.get("title_to_body_gap_fraction") is not None:
                skew["title_body_gap"] = metrics["title_to_body_gap_fraction"]
            # Keep material components under the detector's own native
            # visual-type threshold, not an arbitrary global maximum.
            from .pixel_quality import _is_cartesian_or_table
            limit = .22 if visual_type and _is_cartesian_or_table(visual_type.casefold()) else .40
            for axis, value in skew.items():
                if axis in ("body_horizontal", "title_body_gap") and limit != .22:
                    continue
                if value>limit:
                    signals[kind,axis] = value
        elif kind in ("text_line_bands", "text_low_contrast_review"):
            signals[kind, ""] = float(f["value"])
        elif kind == "low_rendered_contrast_review":
            signals[kind, ""] = float(metrics["low_contrast_fraction"])
        elif kind == "table_trailing_dead_space_review":
            signals[kind, ""] = float(metrics["right_margin_fraction"])
        elif kind == "content_budget_violation":
            signals[kind,str(f["budget"])] = abs(float(f["measured"])-float(f["limit"]))
        else:
            signals[kind, ""] = 1.0
    return signals


# Desktop places a visual's rendered edge up to ~3 canvas px from its exact
# scaled PBIR box (Desktop 2.159: Manufacturing +-2.05 px at scale 2.30, with no
# positional trend; Contoso up to 2.8 px at 1657/640). Sampling only, not a gate.
DESKTOP_PLACEMENT_PX = 3


def _border_band_px(doc: dict, scale) -> int:
    """Canvas pixels of a visual's declared container border plus placement slack."""
    from .composition import _bool_literal, _num_literal, _property_slot

    vco = doc.get("visual", {}).get("visualContainerObjects") if isinstance(doc.get("visual"), dict) else None
    width = _num_literal(_property_slot(vco, "border", "width"))
    shown = _bool_literal(_property_slot(vco, "border", "show")) is True
    if shown and _property_slot(vco, "border", "width") is None:
        width = 1.0   # Power BI's default container border width
    band = math.ceil(width * scale) if shown and width is not None and 0 <= width <= 20 else 0
    return band + DESKTOP_PLACEMENT_PX


def _border_radius_px(doc: dict, scale) -> int:
    """Canvas pixels of a shown container border's declared corner radius."""
    from .composition import _bool_literal, _num_literal, _property_slot

    vco = doc.get("visual", {}).get("visualContainerObjects") if isinstance(doc.get("visual"), dict) else None
    radius = _num_literal(_property_slot(vco, "border", "radius"))
    shown = _bool_literal(_property_slot(vco, "border", "show")) is True
    return math.ceil(radius * scale) if shown and radius is not None and 0 <= radius <= 100 else 0


def _signal_changes(before: dict, after: dict, visual_type: str | None = None) -> list[dict] | None:
    a,b = _pixel_signal_vector(before,visual_type),_pixel_signal_vector(after,visual_type)
    if a is None or b is None:
        return None
    changes = []
    for key in sorted(a.keys() | b.keys()):
        old,new = a.get(key),b.get(key)
        direction = ("new" if old is None else "cleared" if new is None else
                     "worsened" if new>old+.02 else "reduced" if old>new+.02 else None)
        if direction:
            changes.append({"kind":key[0],"scope":key[1],"before":old,"after":new,"change":direction})
    return changes


def _signal_delta(before: dict, after: dict) -> dict[str, int] | None:
    changes = _signal_changes(before,after)
    if changes is None:
        return None
    return {k:sum(c["change"]==k for c in changes)
            for k in ("new","cleared","worsened","reduced")}


def _crop_from_canvas(frame: tuple, rect: tuple[int,int,int,int]) -> bytes:
    located,width,_height,channels,raw = frame
    bx,by,_,_ = located["crop"]
    x0,y0,x1,y1 = rect
    return b"".join(raw[((by+y)*width+bx+x0)*channels:((by+y)*width+bx+x1)*channels]
                    for y in range(y0,y1))


def _equal_crop_rows(base, cand, boxes):
    """Compare equal-sized crops without allocating two full crop buffers."""
    a,b=boxes
    if ((a[2]-a[0],a[3]-a[1])!=(b[2]-b[0],b[3]-b[1])
            or base[3]!=cand[3]):
        return False
    channels=base[3]
    rows=a[3]-a[1]
    width=(a[2]-a[0])*channels
    views=[memoryview(frame[4]) for frame in (base,cand)]
    offsets=[]
    strides=[]
    for frame,box in zip((base,cand),boxes,strict=True):
        x,y,_,_=frame[0]["crop"]
        strides.append(frame[1]*channels)
        offsets.append(((y+box[1])*frame[1]+x+box[0])*channels)
    for row in range(rows):
        one,two=(offset+row*stride for offset,stride in zip(offsets,strides,strict=True))
        if views[0][one:one+width]!=views[1][two:two+width]:
            return False
    return True


def _textbox_font_px(doc: dict) -> float | None:
    """Largest declared run font size of a textbox, in report px (pt x 4/3)."""
    sizes = []
    try:
        for general in doc["visual"]["objects"]["general"]:
            for paragraph in general["properties"]["paragraphs"]:
                for run in paragraph.get("textRuns", []):
                    raw = str(run.get("textStyle", {}).get("fontSize", "")).strip().casefold()
                    factor = 4 / 3 if raw.endswith("pt") else 1
                    value = float(raw.removesuffix("pt").removesuffix("px"))
                    if math.isfinite(value) and 0 < value <= 400:
                        sizes.append(value * factor)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return max(sizes) if sizes else None


def _preservation_tolerance(base_manifest, cand_manifest, tolerance, data_proof, snapshot):
    """The tolerance plus its verified runtime binding, or None to grant no preservation.

    Both captures must come from one Desktop PID; the data match (readiness
    query hash, exact snapshot when present) is already required upstream.
    """
    pids = [m.get("desktop", {}).get("pid") if isinstance(m.get("desktop"), dict) else None
            for m in (base_manifest, cand_manifest)]
    if not tolerance or type(pids[0]) is not int or pids[0] != pids[1]:
        return None
    return {**tolerance, "context": {"desktop_pid": pids[0], "query_hash": data_proof["query_hash"],
                                     "snapshot_sha256": snapshot}}


def _rgba(px: bytes) -> bytes:
    """Grey/RGB/RGBA pixel as RGBA, missing alpha opaque (as the page diff)."""
    return px * 3 + b"\xff" if len(px) == 1 else px + b"\xff" if len(px) == 3 else px


def _preserved_within_tolerance(base, cand, boxes, same_rect, edited_boxes, tolerance):
    """Bounded preservation evidence for one UNEDITED visual of any type.

    Holds only if its absolute rect is unchanged, its box keeps clear of
    every edited box (already margin-dilated) by Desktop's placement slack,
    every pixel of its crop differs by at most ``max_level`` and the
    differing pixels are at most ``max_fraction`` of its area. Returns the
    record to report, or None (the caller then measures or holds it).
    """
    box = boxes[1]
    if not same_rect or boxes[0] != box:
        return None
    pad = DESKTOP_PLACEMENT_PX
    if any(box[0] < r + pad and l - pad < box[2] and box[1] < b + pad and t - pad < box[3]
           for l, t, r, b in edited_boxes):
        return None
    one, two = _crop_from_canvas(base, box), _crop_from_canvas(cand, box)
    ch_one, ch_two = base[3], cand[3]
    area = (box[2] - box[0]) * (box[3] - box[1])
    count = worst = 0
    for i in range(area if ch_one != ch_two or one != two else 0):  # identical crops: nothing to count
        a, b = _rgba(one[i * ch_one:(i + 1) * ch_one]), _rgba(two[i * ch_two:(i + 1) * ch_two])
        if a != b:
            diff = max(abs(x - y) for x, y in zip(a, b))
            if diff > tolerance["max_level"]:
                return None
            count += 1
            worst = max(worst, diff)
    if count > tolerance["max_fraction"] * area:
        return None
    return {"tolerated_pixels": count, "max_level": worst, "fraction": round(count / area, 6),
            "box": list(box)}


# Single-frame residual inspections per page comparison (bounded CPU).
RESIDUAL_INSPECTIONS = 12


def _observed_quality_delta(page, base, cand, entry, base_rects, cand_rects,
                            base_report, cand_report, sx, sy, budget, observations=None,
                            tolerance=None):
    """Reuse decoded captures. Compare changed native crops within a hard budget.

    This is diagnostic only: row-count equality is not answer/interaction
    parity. It cannot change the legacy pixel-attribution status or release
    verdict. Unknown crops are counted, not treated as cleared defects.
    """
    from ..repair.recipes import PADDING_NATIVE_TYPES
    from .pixel_quality import TABLE_TYPES, _read_padding_source, inspect_pixels

    if not entry["pixels_changed"] or entry["pixels_unexplained"]:
        return None
    observations = [] if observations is None else observations

    def record(vid, status, delta=None):
        observations.append({"page":page,"visual":vid,"status":status,**(delta or {})})
    limit = tuple(entry["canvas_pixels"])
    x0,y0,x1,y1 = entry["changed_box"]
    edited = set(entry["edited_visuals"])
    ids = {v for p,v in base_rects.keys() | cand_rects.keys() if p==page}
    counts = {"new":0,"cleared":0,"worsened":0,"reduced":0}
    measured = skipped = unchanged = 0

    def residual(vid, box, dim):
        """Pre-existing defects of an identical or preserved crop.

        Identical pixels prove preservation, not quality. One frame is
        inspected (both are the same), and the result is kept apart from
        the change signals: it never counts as new, cleared or worsened.
        """
        try:
            return inspect_residual(vid, box, dim)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, ArithmeticError):
            # Never lets a residual failure change the preservation record.
            return {"residual": {"basis": "single_frame_candidate", "status": "unknown"}}

    def inspect_residual(vid, box, dim):
        if budget.get("residual", RESIDUAL_INSPECTIONS) <= 0 or dim[0]*dim[1] > 32*1024*1024:
            return {}
        doc = _read_padding_source(cand_report, page, vid)
        kind = doc.get("visual", {}).get("visualType")
        # Only what the continuation planner can act on: an edited (moved)
        # padding-native visual, or any table (capacity). Unedited charts
        # and cards would cost CPU for no possible repair.
        if (not isinstance(kind, str) or kind.casefold() not in PADDING_NATIVE_TYPES
                or kind.casefold() == "slicer" or doc.get("parentGroupName") or doc.get("isHidden")
                or (vid not in edited and kind.casefold() not in TABLE_TYPES)):
            return {}
        budget["residual"] = budget.get("residual", RESIDUAL_INSPECTIONS) - 1
        band = _border_band_px(doc, sx)
        found = inspect_pixels(_crop_from_canvas(cand, box), *dim, cand[3], visual_type=kind,
                               background_inset=3 + band, chrome_band_px=band,
                               chrome_radius_px=_border_radius_px(doc, sx), px_scale=float(sy))
        vector = _pixel_signal_vector(found, kind)
        if vector is None:
            return {"residual": {"basis": "single_frame_candidate", "status": "unknown"}}
        metrics = found.get("metrics", {})
        out = {"basis": "single_frame_candidate", "status": "measured",
               "signals": [{"kind": k, "scope": sc, "value": v} for (k, sc), v in sorted(vector.items())],
               "crop_px": list(dim), "crop_scale": [round(float(sx), 6), round(float(sy), 6)]}
        if isinstance(metrics.get("rendered_insets_px"), dict):
            out["insets_px"] = dict(metrics["rendered_insets_px"])
        if metrics.get("table_scroll_thumb") is not None:
            out["table_scroll_thumb"] = metrics["table_scroll_thumb"]
        return {"residual": out}

    for vid in sorted(ids,key=lambda v:(v not in edited,v)):
        old,new = base_rects.get((page,vid)),cand_rects.get((page,vid))
        if old is None or new is None:
            if vid in edited:
                skipped += 1
                record(vid, "unmeasured",{"reason":"missing_rect"})
            continue
        boxes = [_scaled_box(box,sx,0,limit,scale_y=sy) for box in (old,new)]
        if vid not in edited and not any(a<=x1 and b<=y1 and c>x0 and d>y0 for a,b,c,d in boxes):
            # Outside the changed box pixels are identical; only a table's
            # residual (capacity) is worth one candidate-frame inspection.
            try:
                kind = _read_padding_source(cand_report, page, vid).get("visual", {}).get("visualType")
            except (OSError, ValueError, AttributeError):
                kind = None  # unreadable: not inspected, never an error here
            if not (isinstance(kind, str) and kind.casefold() in TABLE_TYPES):
                continue
        # Clamped/partially off-canvas targets are not comparable crops.
        if any(box["x"]<0 or box["y"]<0 or (box["x"]+box["width"])*sx>limit[0]
               or (box["y"]+box["height"])*sy>limit[1] for box in (old,new)):
            skipped += 1
            record(vid, "unmeasured",{"reason":"off_canvas"})
            continue
        dims = [(c-a,d-b) for a,b,c,d in boxes]
        if any(min(w,h)<24 for w,h in dims):
            skipped += 1
            record(vid, "unmeasured",{"reason":"too_small"})
            continue
        cost = sum(w*h for w,h in dims)
        if "scan_pixels" in budget and cost>budget["scan_pixels"]:
            skipped += 1
            record(vid, "unmeasured",{"reason":"scan_budget"})
            continue
        try:
            if "scan_pixels" in budget:
                budget["scan_pixels"] -= cost
            if _equal_crop_rows(base,cand,boxes):
                unchanged += 1
                record(vid,"unchanged",residual(vid,boxes[1],dims[1]))
                continue
            # One changed crop pair at a time; accommodates two complete
            # 4K canvases at native resolution. Never downsample clipping.
            if cost>32*1024*1024:
                skipped += 1
                record(vid,"unmeasured",{"reason":"crop_too_large"})
                continue
            if tolerance and vid not in edited:
                kept = _preserved_within_tolerance(base, cand, boxes, old == new,
                                                   entry["attributed_rects"], tolerance)
                if kept is not None:
                    unchanged += 1
                    record(vid, "unchanged_within_tolerance", {**kept, "context": tolerance.get("context"),
                                                               **residual(vid, boxes[1], dims[1])})
                    continue
            docs = [_read_padding_source(report,page,vid) for report in (base_report,cand_report)]
            kinds = [doc.get("visual",{}).get("visualType") for doc in docs]
            if (kinds[0]==kinds[1]=="textbox"
                    and not any(doc.get("parentGroupName") or doc.get("isHidden") for doc in docs)):
                # Geometry-only: text content and formatting must be untouched,
                # else "no signal change" could pass a content edit.
                if ({k:v for k,v in docs[0].items() if k!="position"}
                        != {k:v for k,v in docs[1].items() if k!="position"}):
                    skipped += 1
                    record(vid,"unmeasured",{"reason":"textbox_non_geometry_edit"})
                    continue
                if budget["pairs"]<=0 or cost>budget["pixels"]:
                    skipped += 1
                    record(vid,"unmeasured",{"reason":"pair_budget"})
                    continue
                budget["pairs"] -= 1
                budget["pixels"] -= cost
                from .text_quality import inspect_text, translation_match
                one,two = [_crop_from_canvas(frame,box) for frame,box in zip((base,cand),boxes,strict=True)]
                inset = 3 + max(_border_band_px(doc, sx) for doc in docs)
                fonts = [_textbox_font_px(doc) for doc in docs]
                results = [inspect_text(raw,w,h,frame[3],font_px=None if f is None else f*float(sy),
                                        background_inset=inset)
                           for raw,(w,h),frame,f in zip((one,two),dims,(base,cand),fonts,strict=True)]
                changes = _signal_changes(*results,visual_type="textbox")
                if changes is None:
                    skipped += 1
                    record(vid,"unmeasured",{"reason":"signals_unavailable"})
                    continue
                measured += 1
                delta = {k:sum(c["change"]==k for c in changes) for k in counts}
                metric_keys = ("rendered_insets_px","line_bands","alignment","contrast_ratio","ink_bbox")
                text = {"before":{k:results[0]["metrics"][k] for k in metric_keys},
                        "after":{k:results[1]["metrics"][k] for k in metric_keys}}
                # Supporting evidence only: same text pixels at the moved box.
                if (dims[0]==dims[1] and base[3]==cand[3] and max(abs(a-b) for a,b in zip(
                        results[0]["metrics"]["background"],results[1]["metrics"]["background"]))<=8):
                    text["translation"] = translation_match(
                        one,two,*dims[0],base[3],reach=DESKTOP_PLACEMENT_PX,
                        level=tolerance["max_level"] if tolerance else 0)
                record(vid,"measured",{**delta,"signals":changes,"text":text,
                                       "insets_px_before":results[0]["metrics"]["rendered_insets_px"],
                                       "insets_px_after":results[1]["metrics"]["rendered_insets_px"],
                                       "crop_scale":[round(float(sx),6),round(float(sy),6)]})
                for key,val in delta.items():
                    counts[key] += val
                continue
            if (not isinstance(kinds[0],str) or kinds[0]!=kinds[1]
                    or kinds[0].casefold() not in PADDING_NATIVE_TYPES
                    or any(doc.get("parentGroupName") or doc.get("isHidden") for doc in docs)):
                skipped += 1
                record(vid, "unmeasured",{"reason":"type_unsupported"})
                continue
            if budget["pairs"]<=0 or cost>budget["pixels"]:
                skipped += 1
                record(vid,"unmeasured",{"reason":"pair_budget"})
                continue
            budget["pairs"] -= 1
            budget["pixels"] -= cost
            one,two = [_crop_from_canvas(frame,box) for frame,box in zip((base,cand),boxes,strict=True)]
            # Sample the background just inside the declared border band, and
            # measure content inside the border Desktop actually drew there.
            band = max(_border_band_px(doc, sx) for doc in docs)
            radius = max(_border_radius_px(doc, sx) for doc in docs)
            results = [inspect_pixels(raw,w,h,frame[3],visual_type=kinds[0],
                                      background_inset=3 + band,chrome_band_px=band,
                                      chrome_radius_px=radius,px_scale=float(sy))
                       for raw,(w,h),frame in zip((one,two),dims,(base,cand),strict=True)]
            changes = _signal_changes(*results,visual_type=kinds[0])
            if changes is None:
                skipped += 1
                record(vid, "unmeasured",{"reason":"signals_unavailable"})
                continue
            measured += 1
            delta = {k:sum(c["change"]==k for c in changes) for k in counts}
            extra: dict[str, Any] = {**delta, "signals": changes,
                                     # Screenshot px per report px of these crops.
                                     "crop_scale": [round(float(sx), 6), round(float(sy), 6)]}
            before_insets = results[0].get("metrics", {}).get("rendered_insets_px")
            after_insets = results[1].get("metrics", {}).get("rendered_insets_px")
            if isinstance(before_insets, dict) and isinstance(after_insets, dict):
                extra["insets_px_before"] = dict(before_insets)
                extra["insets_px_after"] = dict(after_insets)
                extra["insets_delta_px"] = {
                    side: after_insets[side] - before_insets[side]
                    for side in ("top", "right", "bottom", "left")
                    if side in before_insets and side in after_insets
                }
            thumb = results[1].get("metrics", {}).get("table_scroll_thumb")
            if thumb is not None:
                extra["table_scroll_thumb_after"] = thumb
            gap = results[1].get("metrics", {}).get("title_to_body_gap_fraction")
            if type(gap) in (int, float) and math.isfinite(gap) and gap >= 0:
                extra["title_body_gap_px_after"] = round(gap * dims[1][1])
            record(vid,"measured",extra)
            for key,val in delta.items():
                counts[key] += val
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,ArithmeticError) as exc:
            skipped += 1
            record(vid,"unmeasured",{"reason":"error:"+type(exc).__name__})
    if not (measured or skipped or unchanged):
        return None
    return (f"observed native-crop signals (state parity unproven): {measured} measured, "
            f"{unchanged} unchanged, {skipped} unmeasured; "
            f"{counts['new']} new, {counts['worsened']} worsened, "
            f"{counts['cleared']} cleared, {counts['reduced']} reduced")


def _compare_renders(baseline_renders: str | Path, candidate_renders: str | Path,
                    *, baseline_report: str | Path,
                    candidate_report: str | Path,
                    margin: int = 0, owned_candidate=False, owned_baseline=False,
                    source_improved=False, parent_bundle_dirs=None,
                    _observed_pages=None, tolerance=None, targets=None) -> tuple[dict,dict]:
    """Locate pixel differences in two source-bound captures.

    ``margin`` dilates each edited visual's rectangle by that many canvas
    pixels before attribution. It is a **declared tolerance**, not a
    measurement, so it defaults to 0: a non-zero value must be justified
    by real render evidence that Desktop draws a visual's border or
    shadow outside its declared rectangle, and it is recorded in the
    result so a reviewer can see what was allowed. Overall data-bound
    regression acceptance remains blocked until answer parity is proven.
    """
    baseline_renders = Path(baseline_renders)
    candidate_renders = Path(candidate_renders)
    baseline_report = Path(baseline_report)
    candidate_report = Path(candidate_report)
    if isinstance(margin, bool) or not isinstance(margin, int) or margin < 0:
        raise ComparisonBlocked("margin must be a non-negative integer")
    if tolerance is not None and not (
            isinstance(tolerance, dict) and set(tolerance) == {"max_level", "max_fraction"}
            and type(tolerance["max_level"]) is int and 0 <= tolerance["max_level"] <= 255
            and type(tolerance["max_fraction"]) is float and 0 <= tolerance["max_fraction"] < 1):
        raise ComparisonBlocked("tolerance must declare an int max_level and a float max_fraction")

    base_subset=_observed_pages is not None and (baseline_renders/"design-observation.json").is_file()
    cand_subset=_observed_pages is not None and (candidate_renders/"design-observation.json").is_file()
    base_manifest = _load_manifest(baseline_renders, "baseline",observation=base_subset)
    cand_manifest = _load_manifest(candidate_renders, "candidate",observation=cand_subset)
    _require_bound(base_manifest, baseline_report, "baseline")
    _require_bound(cand_manifest, candidate_report, "candidate")
    if base_manifest["source_sha256"] == cand_manifest["source_sha256"]:
        raise ComparisonBlocked(
            "baseline and candidate are the same source revision; there is "
            "no before/after to review")
    data_proof = _require_data(base_manifest, cand_manifest)

    base_pages = set(base_manifest["page_images"])
    cand_pages = set(cand_manifest["page_images"])
    if _observed_pages is None and base_pages != cand_pages:
        raise ComparisonBlocked(
            "captured page sets differ; added or removed pages must be "
            f"reviewed, not diffed (only in baseline: "
            f"{sorted(base_pages - cand_pages)}; only in candidate: "
            f"{sorted(cand_pages - base_pages)})")

    baseline_inventory = _page_inventory(baseline_report, "baseline")
    candidate_inventory = _page_inventory(candidate_report, "candidate")
    if baseline_inventory != candidate_inventory:
        raise ComparisonBlocked("PBIR canvas differs between source page inventories")
    from .candidate import controlled_context, select_candidate, source_scope

    scope = source_scope(baseline_report, candidate_report,
                         base_manifest["source_sha256"],cand_manifest["source_sha256"])
    pages=sorted(base_pages)
    snapshots = []
    if _observed_pages is not None:
        from ..powerbi.design_probes import METHOD as PROBE_METHOD
        from ..powerbi.snapshot import METHOD as SNAPSHOT_METHOD

        pages=sorted(set(_observed_pages))
        if (not pages or set(pages)!=set(scope["pages"]) or scope["status"]!="presentation_only"
                or not set(pages)<=set(baseline_inventory)
                or not set(pages)<=base_pages or not set(pages)<=cand_pages):
            raise ComparisonBlocked("private observation does not cover the actual changed pages")
        modes = set()
        for manifest,is_subset,role in ((base_manifest,base_subset,"baseline"),(cand_manifest,cand_subset,"candidate")):
            is_probe = (
                manifest["data_readiness"].get("method") == PROBE_METHOD
                and manifest["page_fingerprints"].get("data_snapshot_attested") is False
            )
            att = manifest["page_fingerprints"].get("data_snapshot_attestation")
            marker = manifest.get("design_observation")
            is_snapshot = (
                is_subset
                and manifest["page_fingerprints"].get("data_snapshot_attested") is True
                and isinstance(att, dict)
                and att.get("method") == SNAPSHOT_METHOD
                and isinstance(marker, dict)
                and marker.get("observation_basis") == "exact_row_snapshot_affected_pages"
            )
            if not (is_probe or is_snapshot):
                raise ComparisonBlocked("private page observation requires scoped or exact-snapshot design data")
            modes.add("probe" if is_probe else "snapshot")
            if is_snapshot:
                snapshots.append((att.get("snapshot_sha256"), att.get("model")))
            # The candidate observes exactly the changed pages; a selected
            # earlier observation may hold more (continuation subsets).
            if is_subset and (set(manifest["page_images"])!=set(pages) if role=="candidate"
                              else not set(pages)<=set(manifest["page_images"])):
                raise ComparisonBlocked("private page observation inventory differs from changed pages")
        if len(modes) != 1:
            raise ComparisonBlocked("private page observations mix incompatible data modes")
        if snapshots and snapshots[0] != snapshots[1]:
            raise ComparisonBlocked("exact-snapshot page observations disagree on data snapshot")
    # A subset baseline is integrity-checked over everything it observed;
    # only the changed pages below are compared.
    b_inventory={p:v for p,v in baseline_inventory.items()
                 if not base_subset or p in set(base_manifest["page_images"])}
    c_inventory={p:v for p,v in candidate_inventory.items() if not cand_subset or p in pages}
    base_files = _capture_files(baseline_renders, base_manifest, set(b_inventory), "baseline")
    cand_files = _capture_files(candidate_renders, cand_manifest, set(c_inventory), "candidate")
    base_scale = _manifest_geometry(base_manifest, b_inventory, "baseline")
    cand_scale = _manifest_geometry(cand_manifest, c_inventory, "candidate")
    if base_scale != cand_scale:
        raise ComparisonBlocked(f"capture scale differs ({base_scale} vs {cand_scale})")
    controlled = (_observed_pages is None and scope["status"]=="presentation_only"
                  and controlled_context(base_manifest,cand_manifest,pages,set(scope["pages"]),
                                         reports=(baseline_report,candidate_report),
                                         allow_fresh_measured_canvas=True,
                                         owned_candidate=owned_candidate, owned_baseline=owned_baseline,
                                         parent_bundle_dirs=parent_bundle_dirs,
                                         bundle_dirs=(baseline_renders,candidate_renders)))
    changed_visuals = _changed_visuals(baseline_report, candidate_report, pages)
    base_rects = _rects(baseline_report)
    cand_rects = _rects(candidate_report)

    preservation = _preservation_tolerance(base_manifest, cand_manifest, tolerance, data_proof,
                                           snapshots[0][0] if snapshots else None)
    page_results = []
    observations = []
    # The diagnostic comparison never requires additional captures or crops
    # on disk. Stream analysis of changed regions page by page.
    for page in pages:
        base_image, base_hash = base_files[page]
        cand_image, cand_hash = cand_files[page]
        page_canvas = baseline_inventory[page]
        base_cal = base_manifest.get("calibration")
        cand_cal = cand_manifest.get("calibration")
        base = _canvas_window(base_image, page_canvas, f"baseline/{page}", base_hash, base_cal)
        # Both raw files were independently hash-verified above. Identical
        # bytes at identical source canvas size require only one decode.
        cand = (base if cand_hash == base_hash and base_cal == cand_cal else _canvas_window(
            cand_image, page_canvas, f"candidate/{page}", cand_hash, cand_cal))
        b_cw, b_ch = base[0]["crop"][2], base[0]["crop"][3]
        c_cw, c_ch = cand[0]["crop"][2], cand[0]["crop"][3]
        try:
            b_sx, b_sy, _ = verify_canvas_scale(
                b_cw, b_ch, page_canvas[0], page_canvas[1])
            c_sx, c_sy, _ = verify_canvas_scale(
                c_cw, c_ch, page_canvas[0], page_canvas[1])
        except CanvasUnproven as exc:
            raise ComparisonBlocked(f"{page}: {exc}") from exc
        if (base[0].get("effective_scale") != format_effective_scale(b_sx, b_sy)
                or cand[0].get("effective_scale") != format_effective_scale(c_sx, c_sy)):
            raise ComparisonBlocked(
                f"{page}: located effective_scale disagrees with measured "
                f"canvas dimensions ({base[0].get('effective_scale')} / "
                f"{cand[0].get('effective_scale')})")
        if (b_sx, b_sy) != (c_sx, c_sy):
            raise ComparisonBlocked(
                f"{page}: measured canvas scale differs between captures "
                f"({base[0]['effective_scale']} vs "
                f"{cand[0]['effective_scale']})")
        crop_limit = (b_cw, b_ch)
        # A visual the candidate edited may legitimately change pixels in
        # both its old and its new rectangle.
        allowed = []
        touched = sorted(changed_visuals[page])
        for visual in touched:
            for rects in (base_rects, cand_rects):
                box = rects.get((page, visual))
                if box is not None:
                    allowed.append(_scaled_box(
                        box, b_sx, margin, crop_limit, scale_y=b_sy))
        unedited = sorted({(visual, _scaled_box(box, b_sx, 0, crop_limit, scale_y=b_sy))
                           for rects in (base_rects, cand_rects)
                           for (p, visual), box in rects.items()
                           if p == page and visual not in changed_visuals[page]})
        entry = _compare_page(page, base, cand, allowed, unedited if tolerance else (), tolerance)
        entry["edited_visuals"] = touched
        entry["attributed_rects"] = [list(r) for r in allowed]
        if entry["pixels_changed"] and not touched:
            entry["status"] = "fail"
            entry["reason"] = (
                f"{entry['pixels_changed']} pixel(s) changed although no "
                "visual on this page was edited")
        # Streaming page-local comparisons: retain only the two page
        # buffers and one crop pair at a time. No arbitrary report-wide
        # pair cutoff. Explicit memory ceiling for an individual crop.
        quality_budget = {"pairs":len(base_rects)+len(cand_rects)+1,
                          "pixels":float("inf"),"scan_pixels":float("inf")}
        signal_note = _observed_quality_delta(page,base,cand,entry,base_rects,cand_rects,
                                               baseline_report,candidate_report,b_sx,b_sy,quality_budget,
                                               observations,preservation)
        if signal_note:
            entry["reason"] += "; " + signal_note
        page_results.append(entry)

    failed = [p["page"] for p in page_results if p["status"] == "fail"]
    changed_pages = [p["page"] for p in page_results if p["pixels_changed"]]
    # Matching COUNTROWS hashes do not prove equal answers, model, roles,
    # filters, or interaction state. Report pixel observations while
    # refusing an overall regression verdict until those are evidenced.
    _require_bound(base_manifest, baseline_report, "baseline")
    _require_bound(cand_manifest, candidate_report, "candidate")
    # A capture that changed after its page was measured must not leave a
    # result pointing at stale evidence. Recheck the complete inventories.
    _capture_files(baseline_renders, base_manifest, set(b_inventory), "baseline")
    _capture_files(candidate_renders, cand_manifest, set(c_inventory), "candidate")
    target_outcomes = None
    if targets is not None:
        from .candidate import trial_target_outcomes
        target_outcomes = trial_target_outcomes(list(targets), observations)
    decision = select_candidate(scope,page_results,observations,controlled,
                                source_improved=source_improved, target_outcomes=target_outcomes)
    verdict = "blocked"
    result = {
        "schema": SCHEMA,
        "verdict": verdict,
        "baseline_source_sha256": base_manifest["source_sha256"],
        "candidate_source_sha256": cand_manifest["source_sha256"],
        "pages_compared": len(page_results),
        "pages_changed": changed_pages,
        "pages_failed": failed,
        "data_proof": data_proof,
        "declared_margin_px": margin,
        "declared_tolerance": tolerance,
        "pages": page_results,
        "note": ("Data parity and interaction scope are unproven: matching "
                 "row-count probes do not prove equal report answers. Page "
                 "results describe pixel differences only, not data-bound "
                 "regression or independent G2/G4 review or owner G6. "
                 f"Design next action: {decision['action']}; {decision['reason']}. "
                 "This is candidate-review guidance, not acceptance."),
    }


    return result, {"decision": decision, "scope": scope, "controlled_context": controlled,
                    "observations": observations, "target_outcomes": target_outcomes}


def compare_renders(baseline_renders: str | Path, candidate_renders: str | Path,
                    *, baseline_report: str | Path, candidate_report: str | Path,
                    margin: int = 0) -> dict[str, Any]:
    """Stable public comparison result; no promotion or acceptance authority."""
    result,_ = _compare_renders(baseline_renders,candidate_renders,
                              baseline_report=baseline_report,candidate_report=candidate_report,
                              margin=margin)
    return result


def comparison_digest(result: dict[str, Any]) -> str:
    """Stable digest of a comparison result, for sealing in run evidence."""
    return hashlib.sha256(json.dumps(
        result, sort_keys=True, ensure_ascii=False,
        default=str).encode("utf-8")).hexdigest()
