"""Measured, pure design rules. Never fabricate unavailable rendered/data values.

Input facts must come from a separately verified data/render/format adapter.
These are narrow building blocks, not an overall dashboard-design verdict.
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence


def _finding(rule: str, status: str, **evidence: object) -> dict:
    if status not in {"pass", "fail", "unknown"}:
        raise ValueError("Invalid rule status")
    return {"rule_id": rule, "status": status, "evidence": evidence}


def axis_display_distinctness(
    numeric_ticks: Sequence[float] | None, displayed_labels: Sequence[str] | None,
) -> dict:
    """Detect distinct numeric tick positions with identical *actually rendered* labels."""
    rule = "axis.display_values_not_distinct"
    if numeric_ticks is None or displayed_labels is None:
        return _finding(rule, "unknown", reason="Numerical tick values and rendered labels must both be measured")
    if len(numeric_ticks) != len(displayed_labels) or len(numeric_ticks) < 2:
        return _finding(rule, "unknown", reason="Insufficient paired tick observations")
    if (any(not isinstance(n, (int, float)) or not math.isfinite(n) for n in numeric_ticks) or
            any(not isinstance(s, str) or not s.strip() for s in displayed_labels)):
        return _finding(rule, "unknown", reason="Invalid or missing tick observations")
    collisions = []
    for i, (number, label) in enumerate(zip(numeric_ticks, displayed_labels, strict=True)):
        for j in range(i):
            if numeric_ticks[j] != number and displayed_labels[j].strip() == label.strip():
                collisions.append({"indices": [j, i], "numeric_ticks": [numeric_ticks[j], number],
                                   "displayed_label": label})
    return _finding(rule, "fail" if collisions else "pass",
                    tick_count=len(numeric_ticks), collisions=collisions)


def _srgb_luminance(hex_color: str) -> float:
    if not isinstance(hex_color, str) or len(hex_color) != 7 or hex_color[0] != "#":
        raise ValueError("Expected opaque #RRGGBB color")
    try:
        rgb = [int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    except ValueError as exc:
        raise ValueError("Expected opaque #RRGGBB color") from exc
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
              for value in rgb]
    return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def _contrast_pair(foreground: str, background: str, threshold: float) -> dict | None:
    """Evaluate one pair; None when the pair proves no luminance."""
    try:
        lighter, darker = sorted((_srgb_luminance(foreground), _srgb_luminance(background)), reverse=True)
    except ValueError:
        return None
    ratio = (lighter + 0.05) / (darker + 0.05)
    return {"ratio": round(ratio, 3), "passed": ratio >= threshold}


def _unresolved_entry(item: dict, marker: str) -> dict:
    """One honestly-unpaired reading for unknown contrast evidence."""
    return {"foreground": item.get("foreground"),
            "background": item.get("background"),
            "page": item.get("page"), "role": item.get("role"),
            "visual": item.get("visual"),
            "paragraph": item.get("paragraph"),
            "count": item.get("count"), "unresolved": marker}


def text_contrast(foreground: str | None = None, background: str | None = None, *,
                  large_text: bool = False, readings: list[dict] | None = None) -> dict:
    """Compare resolved opaque colors to WCAG 2.2 SC 1.4.3 thresholds.

    With ``readings`` (every honestly-paired foreground/background run),
    majority and minority colors alike are evaluated: one failing pair
    fails the rule. Without readings, the legacy single pair applies.
    Passing this local calculation does not establish broader WCAG compliance.
    """
    rule = "typography.text_contrast"
    threshold = 3.0 if large_text else 4.5
    if readings is not None:
        if not isinstance(readings, list) or not readings:
            return _finding(rule, "unknown", reason="Measured contrast readings required")
        failures = []
        unresolved = []
        evaluated = 0
        for item in readings:
            if not isinstance(item, dict):
                return _finding(rule, "unknown", reason="Invalid contrast observation")
            # F14: emitter-flagged (image/alpha) and unparsable pairs
            # are unknown evidence, never silent skips.
            marker = item.get("unresolved")
            if marker:
                unresolved.append(_unresolved_entry(item, str(marker)))
                continue
            pair = _contrast_pair(str(item.get("foreground", "")),
                                  str(item.get("background", "")), threshold)
            if pair is None:
                unresolved.append(
                    _unresolved_entry(item, "unparsable-color"))
                continue
            evaluated += 1
            if not pair["passed"]:
                failures.append({"foreground": item.get("foreground"),
                                 "background": item.get("background"),
                                 "page": item.get("page"), "role": item.get("role"),
                                 "visual": item.get("visual"),
                                 "paragraph": item.get("paragraph"),
                                 "count": item.get("count"), "ratio": pair["ratio"]})
        if unresolved:
            return _finding(rule, "unknown",
                            reason="Unresolved contrast pairs",
                            pairs=evaluated, failures=failures,
                            unresolved=unresolved,
                            required_ratio=threshold)
        if not evaluated:
            return _finding(rule, "unknown", reason="No resolvable contrast pairs")
        return _finding(rule, "fail" if failures else "pass",
                        pairs=evaluated, failures=failures,
                        required_ratio=threshold)
    if foreground is None or background is None:
        return _finding(rule, "unknown", reason="Resolved colors are not both available")
    pair = _contrast_pair(foreground, background, threshold)
    if pair is None:
        return _finding(rule, "unknown", reason="Unresolved, invalid or translucent color")
    return _finding(rule, "pass" if pair["passed"] else "fail",
                    ratio=pair["ratio"], required_ratio=threshold,
                    foreground=foreground, background=background, large_text=large_text)


def category_axis_space(label_widths_px: Sequence[float] | None,
                        available_width_px: float | None, *, gap_px: float = 8) -> dict:
    """A conservative label-space budget for a *specified* horizontal category axis.

    The caller must measure label widths at actual effective font and report zoom.
    Rotation, responsive layout or skipped ticks require a separate adapter.
    """
    rule = "axis.category_label_space"
    if label_widths_px is None or available_width_px is None or not label_widths_px:
        return _finding(rule, "unknown", reason="Measured label widths and plot width required")
    widths = list(label_widths_px)
    values = [*widths, available_width_px, gap_px]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return _finding(rule, "unknown", reason="Invalid layout measurements")
    if any(width <= 0 for width in widths) or available_width_px <= 0 or gap_px < 0:
        return _finding(rule, "unknown", reason="Invalid plot or label geometry")
    required = sum(widths) + gap_px * (len(widths) - 1)
    return _finding(rule, "pass" if required <= available_width_px else "fail",
                    labels=len(widths), required_px=round(required, 2), available_px=available_width_px,
                    assumptions="All labels visible, horizontal, nonoverlapping, measured at target zoom")


def palette_semantic_consistency(
    assignments: Sequence[dict] | None, declared_overrides: Sequence[str] | None = None,
) -> dict:
    """One state must keep one color across pages unless an override is declared.

    Each assignment needs ``state``, ``color`` (resolved opaque literal), and
    ``page``. DES-04: unexplained cross-page recoloring of the same state fails.
    """
    rule = "palette.semantic_consistency"
    overrides = set(declared_overrides or [])
    if not assignments:
        return _finding(rule, "unknown", reason="Measured state-color-page assignments required")
    by_state: dict[str, dict[str, str]] = {}
    for item in assignments:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid assignment observation")
        state, color, page = item.get("state"), item.get("color"), item.get("page")
        if not all(isinstance(v, str) and v for v in (state, color, page)):
            return _finding(rule, "unknown", reason="state, color, and page must be nonempty strings")
        by_state.setdefault(state, {})[color] = page
    conflicts = [
        {"state": state, "colors": sorted(pages), "pages": [pages[c] for c in sorted(pages)]}
        for state, pages in by_state.items()
        if len(pages) > 1 and state not in overrides
    ]
    return _finding(rule, "fail" if conflicts else "pass",
                    states=len(by_state), conflicts=conflicts,
                    overrides=sorted(overrides))


def _format_literal(value: object) -> bool:
    """A JSON literal that can be honestly compared (finite, scalar)."""
    if value is None or isinstance(value, (str, bool)):
        return True
    if isinstance(value, (int, float)):
        return not isinstance(value, float) or math.isfinite(value)
    return False


_NEEDS_RENDER_EVIDENCE = (
    "needs_render_evidence: mixed explicit/inherited declarations with "
    "an unknown effective inherited value; resolve with render evidence, "
    "never guesses")


def format_declaration_consistency(readings: Sequence[dict] | None) -> dict:
    """One cohort of visuals must render one formatting value (DES-06).

    Each reading needs ``cohort`` (visual type + property, e.g.
    ``"slicer/header.textSize"``), ``visual``, ``page``, and ``value`` —
    the declared literal, or null when the visual leaves the property
    to the theme default. An explicit declaration proves its own
    effective value; an inherited (null) reading may additionally carry
    ``effective`` — a render-adapter-proved effective literal. Nothing
    else proves an effective value here.

    Verdicts per cohort:

    - proved effective values different => fail (explicit declarations
      that disagree already prove this);
    - mixed explicit/inherited with an unknown effective value =>
      unknown (``needs_render_evidence``), never a visual-quality fail;
    - all-default => pass;
    - every effective value proved and equal => pass, with an
      optional declaration-hygiene notice kept separate from the
      verdict (removing a redundant override is hygiene, not quality).

    Hygiene notices never change the status; visual-quality correctness
    and declaration hygiene stay separate evidence keys.
    """
    rule = "typography.format_declaration_consistency"
    if not readings:
        return _finding(rule, "unknown",
                         reason="Measured cohort format readings required")
    by_cohort: dict[str, dict[str, list[str]]] = {}
    for item in readings:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid format observation")
        cohort = item.get("cohort")
        visual, page = item.get("visual"), item.get("page")
        if not all(isinstance(v, str) and v for v in (cohort, visual, page)):
            return _finding(rule, "unknown",
                             reason="cohort, visual, and page must be nonempty strings")
        if "value" not in item:
            return _finding(rule, "unknown", reason="reading needs a value key")
        value = item["value"]
        if not _format_literal(value):
            return _finding(rule, "unknown", reason="value must be a literal or null")
        effective = item.get("effective")
        if effective is not None and not _format_literal(effective):
            return _finding(rule, "unknown",
                             reason="effective must be a proven literal or omitted")
        slot = by_cohort.setdefault(
            cohort, {"declared": [], "forms": [], "visuals": [],
                     "known": [], "unknown": []})
        slot["visuals"].append(f"{page}/{visual}")
        if value is not None:
            slot["declared"].append(str(value))
            slot["forms"].append(repr(value))
            slot["known"].append(str(value))
        elif effective is not None:
            slot["known"].append(str(effective))
        else:
            slot["unknown"].append(f"{page}/{visual}")
    conflicts = []
    pending = []
    hygiene = []
    for cohort, slot in by_cohort.items():
        distinct = sorted(set(slot["known"]))
        declared = sorted(set(slot["declared"]))
        if len(distinct) > 1:
            kind = ("divergent_values" if len(declared) > 1
                    else "divergent_effective_values")
            conflicts.append({"cohort": cohort, "kind": kind,
                              "declared": declared,
                              "effective": distinct,
                              "visuals": slot["visuals"]})
        elif slot["unknown"]:
            if slot["declared"]:
                pending.append(
                    {"cohort": cohort, "kind": "mixed_declaration",
                     "declared": declared, "visuals": slot["visuals"],
                     "reason": _NEEDS_RENDER_EVIDENCE})
        elif (slot["declared"] and
              (len(slot["declared"]) != len(slot["visuals"])
               or len(set(slot["forms"])) > 1)):
            hygiene.append(
                {"cohort": cohort, "declared": declared,
                 "effective": distinct, "visuals": slot["visuals"],
                 "note": ("declarations share one proved effective value; "
                          "removing a redundant override "
                          "(format.unset_override) is optional declaration "
                          "hygiene, not a visual-quality failure")})
    evidence: dict[str, object] = {"cohorts": len(by_cohort),
                                   "conflicts": conflicts,
                                   "pending": pending, "hygiene": hygiene}
    if conflicts:
        return _finding(rule, "fail", **evidence)
    if pending:
        return _finding(rule, "unknown",
                         reason=_NEEDS_RENDER_EVIDENCE, **evidence)
    return _finding(rule, "pass", **evidence)


def cross_page_metric_units(readings: Sequence[dict] | None) -> dict:
    """One measure must keep one unit across pages (DES-05 encoding truth).

    Each reading needs ``measure``, ``unit``, and ``page``. A plausible chart
    with a changed denominator or unit is a semantic finding, never cosmetic.
    """
    rule = "encoding.metric_unit_consistency"
    if not readings:
        return _finding(rule, "unknown", reason="Measured measure-unit-page readings required")
    by_measure: dict[str, set[str]] = {}
    for item in readings:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid unit observation")
        measure, unit = item.get("measure"), item.get("unit")
        if not all(isinstance(v, str) and v for v in (measure, unit)):
            return _finding(rule, "unknown", reason="measure and unit must be nonempty strings")
        by_measure.setdefault(measure, set()).add(unit)
    conflicts = [
        {"measure": measure, "units": sorted(units)}
        for measure, units in by_measure.items() if len(units) > 1
    ]
    return _finding(rule, "fail" if conflicts else "pass",
                    measures=len(by_measure), conflicts=conflicts)


def _grain_rows(visuals: Sequence[dict]) -> tuple[list[dict], str | None]:
    """Validate grain readings; return (rows, None) or ([], reason)."""
    rows = []
    for item in visuals:
        if not isinstance(item, dict):
            return [], "Invalid grain observation"
        page, visual, vtype = (item.get("page"), item.get("visual"),
                               item.get("type"))
        measures, dimensions = item.get("measures"), item.get("dimensions")
        filtered = item.get("valued_filters", 0)
        if not all(isinstance(v, str) and v for v in (page, visual, vtype)):
            return [], "page, visual, and type must be nonempty strings"
        if (not isinstance(measures, list) or not isinstance(dimensions, list)
                or not all(isinstance(m, str) for m in measures)
                or not all(isinstance(d, str) for d in dimensions)):
            return [], "measures and dimensions must be string lists"
        if not isinstance(filtered, int) or filtered < 0:
            return [], "valued_filters must be a non-negative int"
        rows.append({"page": page, "visual": visual, "type": vtype,
                     "measures": set(measures), "dimensions": set(dimensions),
                     "filtered": filtered})
    return rows, None


def _pair_kind(first: dict, second: dict, *, cross_page: bool) -> str | None:
    """Classify a measure-sharing pair, or None when clearly distinct.

    Cross-page pairs additionally require non-empty dimensions: a bare
    card repeated on another page is the summary pattern, not a
    duplicated breakdown.
    """
    if first["measures"] != second["measures"] or not first["measures"]:
        return None
    dims_a, dims_b = first["dimensions"], second["dimensions"]
    if dims_a == dims_b:
        if cross_page and not dims_a:
            return None
        return "same_grain"
    if dims_a < dims_b or dims_b < dims_a:
        if not (dims_a and dims_b):
            return None
        return "contained_grain"
    return None


def insight_no_duplicate_grain(visuals: Sequence[dict] | None) -> dict:
    """Two visuals on one page must not tell the same insight (INS-01).

    Each visual needs ``page``, ``visual``, ``type``, ``measures`` and
    ``dimensions`` (bound ``Entity.Property`` refs), and
    ``valued_filters`` (visual-level filters that may restrict rows).
    A pair fails when it carries an equal non-empty measure set and either the
    dimension sets are equal (same grain -- including twin cards) or one
    strictly contains the other with a non-empty smaller side (a map of
    sales by region inside a tree rooted at sales by region). Pairs
    where either side carries value-bearing filters are skipped: the
    filters may differentiate the numbers, so sameness is unproven.
    """
    rule = "insight.no_duplicate_grain"
    if not visuals:
        return _finding(rule, "unknown",
                         reason="Measured page-visual grain readings required")
    rows, error = _grain_rows(visuals)
    if error is not None:
        return _finding(rule, "unknown", reason=error)
    conflicts = []
    skipped_filtered = 0
    compared = 0
    for index, first in enumerate(rows):
        for second in rows[index + 1:]:
            if first["page"] != second["page"]:
                continue
            compared += 1
            kind = _pair_kind(first, second, cross_page=False)
            if kind is None:
                continue
            if first["filtered"] or second["filtered"]:
                skipped_filtered += 1
                continue
            conflicts.append({"kind": kind, "page": first["page"],
                              "visuals": sorted([first["visual"],
                                                 second["visual"]]),
                              "types": sorted([first["type"], second["type"]]),
                              "measures": sorted(first["measures"]),
                              "dimensions": sorted(first["dimensions"]
                                                   | second["dimensions"])})
    return _finding(rule, "fail" if conflicts else "pass",
                    visuals=len(rows), pairs_compared=compared,
                    conflicts=conflicts,
                    skipped_filtered_pairs=skipped_filtered)


def decomposition_tree_dimensions(trees: Sequence[dict] | None) -> dict:
    """A decomposition tree must earn its depth (CHT-01).

    Each tree needs ``page``, ``visual``, ``analyze`` (measure refs),
    ``explain_by`` (dimension refs), and ``unrecognized_roles``. Fails
    when Analyze is empty (including trees with no bindings at all),
    when ExplainBy holds fewer than two distinct dimensions (a single
    breakdown is a bar chart's job, and one dimension cannot decompose),
    or when ExplainBy repeats a field. A tree whose non-empty query
    roles match neither Analyze nor ExplainBy is unknown -- its
    bindings cannot be proven. Proven fails win over unknowns.
    """
    rule = "chart.decomposition_tree_dimensions"
    if not trees:
        return _finding(rule, "unknown",
                         reason="Measured decomposition-tree bindings required")
    conflicts = []
    unverified = []
    for item in trees:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid tree observation")
        page, visual = item.get("page"), item.get("visual")
        analyze, explain = item.get("analyze"), item.get("explain_by")
        if not all(isinstance(v, str) and v for v in (page, visual)):
            return _finding(rule, "unknown",
                             reason="page and visual must be nonempty strings")
        if (not isinstance(analyze, list) or not isinstance(explain, list)
                or not all(isinstance(a, str) for a in analyze)
                or not all(isinstance(e, str) for e in explain)):
            return _finding(rule, "unknown",
                             reason="analyze and explain_by must be string lists")
        if item.get("unrecognized_roles"):
            unverified.append(f"{page}/{visual}")
            continue
        if not analyze:
            conflicts.append({"kind": "missing_analyze", "page": page,
                              "visual": visual})
            continue
        distinct = []
        for ref in explain:
            if ref not in distinct:
                distinct.append(ref)
        if len(distinct) < len(explain):
            conflicts.append({"kind": "duplicate_dimension", "page": page,
                              "visual": visual, "explain_by": list(explain)})
        if len(distinct) < 2:
            conflicts.append({"kind": "too_few_dimensions", "page": page,
                              "visual": visual,
                              "distinct_dimensions": len(distinct)})
    if conflicts:
        return _finding(rule, "fail", trees=len(trees), conflicts=conflicts,
                         unverified=sorted(unverified))
    if unverified:
        return _finding(rule, "unknown",
                         reason="Unrecognized tree query roles; bindings unproven",
                         trees=sorted(unverified))
    return _finding(rule, "pass", trees=len(trees))


_GEO_CATEGORIES = frozenset({
    "address", "city", "continent", "country", "county", "latitude",
    "longitude", "place", "postalcode", "stateorprovince",
})


def map_location_binding(maps: Sequence[dict] | None) -> dict:
    """A map must bind a location field, ideally a geographic one (CHT-02).

    Each map needs ``page``, ``visual``, ``type``, ``locations``
    (bound column refs), and ``categories`` (ref to TMDL dataCategory
    or null). Locations span every role's dimensions: role names vary
    across map types, so scoping to one role could miss the location.
    Fails when a map binds no column at all, or when every bound
    column carries a provably non-geographic data category. Maps with
    any geographic or uncategorized column -- or measured without a
    model -- are unknown or pass: geocoding by name may still resolve
    them.
    """
    rule = "chart.map_location_binding"
    if not maps:
        return _finding(rule, "unknown",
                         reason="Measured map location bindings required")
    conflicts = []
    unverified = []
    for item in maps:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid map observation")
        page, visual, vtype = (item.get("page"), item.get("visual"),
                               item.get("type"))
        locations, categories = item.get("locations"), item.get("categories")
        if not all(isinstance(v, str) and v for v in (page, visual, vtype)):
            return _finding(rule, "unknown",
                             reason="page, visual, and type must be nonempty strings")
        if (not isinstance(locations, list) or not isinstance(categories, dict)
                or not all(isinstance(ref, str) for ref in locations)):
            return _finding(rule, "unknown",
                             reason="locations must be a string list and "
                                    "categories an object")
        if not locations:
            conflicts.append({"kind": "no_location_field", "page": page,
                              "visual": visual, "type": vtype})
            continue
        known = [categories.get(ref) for ref in locations]
        if any(isinstance(cat, str) and cat.casefold() in _GEO_CATEGORIES
               for cat in known):
            continue
        if all(isinstance(cat, str) and cat
               and cat.casefold() not in _GEO_CATEGORIES for cat in known):
            conflicts.append({"kind": "non_geographic_binding", "page": page,
                              "visual": visual, "type": vtype,
                              "locations": list(locations),
                              "categories": {ref: categories.get(ref)
                                             for ref in locations}})
        else:
            unverified.append(f"{page}/{visual}")
    if conflicts:
        return _finding(rule, "fail", maps=len(maps), conflicts=conflicts,
                         unverified=sorted(unverified))
    if unverified:
        return _finding(rule, "unknown",
                         reason="Some maps bind uncategorized columns; "
                                "geographic fit unproven",
                         maps=sorted(unverified))
    return _finding(rule, "pass", maps=len(maps))


def insight_no_cross_page_duplicate_grain(
        visuals: Sequence[dict] | None) -> dict:
    """One breakdown must not repeat on another page (INS-02).

    Same readings as INS-01. A pair fails when two visuals on different
    pages carry an equal non-empty measure set and their dimension sets
    are equal (non-empty) or one strictly contains the other. Bare
    cards are exempt: a KPI repeated on an overview page is the summary
    pattern, not a duplicated breakdown. Value-filtered pairs are
    skipped, as in INS-01.
    """
    rule = "insight.no_cross_page_duplicate_grain"
    if not visuals:
        return _finding(rule, "unknown",
                         reason="Measured page-visual grain readings required")
    rows, error = _grain_rows(visuals)
    if error is not None:
        return _finding(rule, "unknown", reason=error)
    conflicts = []
    skipped_filtered = 0
    compared = 0
    for index, first in enumerate(rows):
        for second in rows[index + 1:]:
            if first["page"] == second["page"]:
                continue
            compared += 1
            kind = _pair_kind(first, second, cross_page=True)
            if kind is None:
                continue
            if first["filtered"] or second["filtered"]:
                skipped_filtered += 1
                continue
            conflicts.append({"kind": kind,
                              "pages": sorted([first["page"],
                                               second["page"]]),
                              "visuals": sorted(
                                  [f"{first['page']}/{first['visual']}",
                                   f"{second['page']}/{second['visual']}"]),
                              "types": sorted([first["type"], second["type"]]),
                              "measures": sorted(first["measures"]),
                              "dimensions": sorted(first["dimensions"]
                                                   | second["dimensions"])})
    return _finding(rule, "fail" if conflicts else "pass",
                    visuals=len(rows), pairs_compared=compared,
                    conflicts=conflicts,
                    skipped_filtered_pairs=skipped_filtered)


def _geometry(item: dict) -> tuple[str, str, float, float, float, float, float, bool]:
    """Validate a positioned visual; raise ValueError(reason) if unusable.

    Returns (page, visual, x, y, width, height, z, bound). NaN/Infinity
    prove no geometry. ``z`` defaults to 0 and ``bound`` to True so
    readings without layer/binding facts keep the strict behavior.
    """
    page, visual = item.get("page"), item.get("visual")
    rect = [item.get(key) for key in ("x", "y", "width", "height")]
    if not all(isinstance(v, str) and v for v in (page, visual)):
        raise ValueError("page and visual must be nonempty strings")
    if (not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) for v in rect) or rect[2] < 0 or rect[3] < 0):
        raise ValueError("x, y, width, height must be finite numbers with "
                         "non-negative size")
    x, y, width, height = (float(v) for v in rect)
    raw_z = item.get("z", 0)
    z = float(raw_z) if isinstance(raw_z, (int, float)) and not isinstance(raw_z, bool) else 0.0
    bound = item.get("bound", True)
    return page, visual, x, y, width, height, z, bound is not False


def layout_no_visual_overlap(visuals: Sequence[dict] | None) -> dict:
    """Two visuals on one page must not overlap (LAY-01).

    Each visual needs ``page``, ``visual``, and numeric ``x``/``y``/
    ``width``/``height`` from PBIR positions. A pair fails when their
    rectangles intersect with positive area; edge-touching (zero area)
    passes. Intentional background layering is exempt: when the behind
    visual sits at a lower ``z``, fully contains the front visual, and
    binds no data (``bound`` false), the pair is skipped as background,
    never failed.
    """
    rule = "layout.no_visual_overlap"
    if not visuals:
        return _finding(rule, "unknown",
                         reason="Measured visual geometry required")
    rows = []
    for item in visuals:
        if not isinstance(item, dict):
            return _finding(rule, "unknown",
                             reason="Invalid geometry observation")
        try:
            rows.append(_geometry(item))
        except ValueError as exc:
            return _finding(rule, "unknown", reason=str(exc))
    conflicts = []
    compared = 0
    skipped_background = 0
    for index, first in enumerate(rows):
        for second in rows[index + 1:]:
            if first[0] != second[0]:
                continue
            compared += 1
            left = max(first[2], second[2])
            top = max(first[3], second[3])
            right = min(first[2] + first[4], second[2] + second[4])
            bottom = min(first[3] + first[5], second[3] + second[5])
            if right > left and bottom > top:
                behind, front = (first, second) if first[6] < second[6] else (second, first)
                if (behind[6] != front[6] and not behind[7]
                        and behind[2] <= front[2] and behind[3] <= front[3]
                        and behind[2] + behind[4] >= front[2] + front[4]
                        and behind[3] + behind[5] >= front[3] + front[5]):
                    skipped_background += 1
                    continue
                conflicts.append({"page": first[0],
                                  "visuals": sorted([first[1], second[1]]),
                                  "overlap": {"x": left, "y": top,
                                              "width": right - left,
                                              "height": bottom - top}})
    return _finding(rule, "fail" if conflicts else "pass",
                    visuals=len(rows), pairs_compared=compared,
                    conflicts=conflicts,
                    skipped_background_pairs=skipped_background)


def layout_visuals_within_page(pages: Sequence[dict] | None) -> dict:
    """Every visual must fit inside its page (LAY-02).

    Each page needs ``page``, numeric ``width``/``height``, and
    ``visuals`` with ``visual``/``x``/``y``/``width``/``height``. A
    visual fails when any edge crosses the page bounds. Pages with
    missing size prove nothing and render the rule unknown unless a
    proven violation already fails it.
    """
    rule = "layout.visuals_within_page"
    if not pages:
        return _finding(rule, "unknown",
                         reason="Measured page bounds required")
    conflicts = []
    unverified = []
    for item in pages:
        if not isinstance(item, dict):
            return _finding(rule, "unknown",
                             reason="Invalid page-bounds observation")
        name, width, height = (item.get("page"), item.get("width"),
                               item.get("height"))
        members = item.get("visuals")
        if (not isinstance(name, str) or not name
                or not isinstance(members, list)):
            return _finding(rule, "unknown",
                             reason="page must be a string and visuals a list")
        if (not isinstance(width, (int, float))
                or not isinstance(height, (int, float))
                or isinstance(width, bool) or isinstance(height, bool)
                or not math.isfinite(width) or not math.isfinite(height)
                or width <= 0 or height <= 0):
            unverified.append(name)
            continue
        for member in members:
            if not isinstance(member, dict):
                return _finding(rule, "unknown",
                                 reason="Invalid geometry observation")
            try:
                _, visual, x, y, w, h, _, _ = _geometry(
                    {"page": name, **member})
            except ValueError as exc:
                return _finding(rule, "unknown", reason=str(exc))
            if x < 0 or y < 0 or x + w > width or y + h > height:
                conflicts.append({"kind": "outside_page", "page": name,
                                  "visual": visual,
                                  "rect": {"x": x, "y": y, "width": w,
                                           "height": h},
                                  "page_size": {"width": width,
                                                "height": height}})
    if conflicts:
        return _finding(rule, "fail", pages=len(pages), conflicts=conflicts,
                         unverified=sorted(unverified))
    if unverified:
        return _finding(rule, "unknown",
                         reason="Some pages lack a measurable size",
                         pages=sorted(unverified))
    return _finding(rule, "pass", pages=len(pages))


def layout_composition(pages: Sequence[dict] | None, *,
                       kpi_row_height_15_percent: bool = False) -> dict:
    """Flag three independently grounded PBIR composition policy defects.

    The 15% KPI-row height cap comes from the pinned Microsoft card sizing
    guide. An inferred two-column grid is checked only with exactly four
    same-row cards and two same-row detail panels directly underneath. A
    duplicate slicer heading is flagged only when both are explicitly shown
    and share a meaningful token. These are *static* failures; not claims of
    visible clipping, rendered padding or slicer interaction behavior.
    """
    rule = "layout.composition"
    if not pages:
        return _finding(rule, "unknown", reason="PBIR page/visual facts missing")
    findings: list[dict] = []
    probed = 0
    ignored = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("visuals"), list):
            return _finding(rule, "unknown", reason="Malformed composition facts")
        pid, width, height = page.get("page"), page.get("width"), page.get("height")
        if (not isinstance(pid, str) or not pid or type(width) not in (int, float)
                or type(height) not in (int, float) or not math.isfinite(width)
                or not math.isfinite(height) or width <= 0 or height <= 0):
            ignored.append(pid)
            continue
        members = []
        for v in page["visuals"]:
            if not isinstance(v, dict):
                ignored.append(pid)
                continue
            typ = v.get("type", "")
            if not isinstance(typ, str):
                continue
            kind = typ.casefold()
            if kind == "slicer":
                a, b = v.get("slicer_title"), v.get("slicer_header")
                if (v.get("slicer_title_shown") == "true"
                        and v.get("slicer_header_shown") == "true"
                        and isinstance(a, str) and isinstance(b, str)):
                    noise = {"reporting", "selected", "select", "filter", "filters",
                             "the", "of", "by", "for", "choose", "show"}
                    title_terms = set(re.findall(r"\w+", a.casefold())) - noise
                    header_terms = set(re.findall(r"\w+", b.casefold())) - noise
                    if title_terms & header_terms:
                        findings.append({"kind": "redundant_slicer_caption",
                                         "page": pid, "visual": v.get("visual"),
                                         "container_title": a, "field_header": b})
                    probed += 1
            pos = v.get("position")
            if not isinstance(pos, dict):
                continue
            rect = [pos.get(k) for k in ("x", "y", "width", "height")]
            if (any(type(n) not in (int, float) or not math.isfinite(n)
                    for n in rect) or rect[2] <= 0 or rect[3] <= 0):
                continue
            members.append({"id": v.get("visual"), "type": kind,
                            "x": float(rect[0]), "y": float(rect[1]),
                            "w": float(rect[2]), "h": float(rect[3])})
        # A quartet of metric cards is a visual row, not four independent
        # full-height panels. Require a shared y baseline before applying the
        # compactness budget, so single large cards are not false failures.
        cards = [m for m in members if m["type"] in
                 {"card", "cardvisual", "kpi", "multirowcard"}]
        for top in sorted({m["y"] for m in cards}):
            row = sorted((m for m in cards if abs(m["y"] - top) <= 2),
                         key=lambda m: m["x"])
            if len(row) != 4:
                continue
            probed += 1
            oversized = [m for m in row if m["h"] > 0.15 * height + 0.01]
            if kpi_row_height_15_percent and oversized:
                findings.append({"kind": "kpi_row_crowding", "page": pid,
                                 "max_height_pct": 15, "canvas_height": height,
                                 "cards": [{"visual": m["id"], "height": m["h"],
                                            "height_pct": round(m["h"] / height * 100, 2)}
                                           for m in oversized]})
            lower = [m for m in members if m["type"] not in
                     {"card", "cardvisual", "kpi", "multirowcard", "slicer", "textbox"}
                     and m["y"] >= max(c["y"] + c["h"] for c in row)]
            if not lower:
                continue
            first_y = min(m["y"] for m in lower)
            panels = sorted((m for m in lower if abs(m["y"] - first_y) <= 2),
                            key=lambda m: m["x"])
            # An intentionally asymmetric 2-column dashboard (e.g. 2/3 +
            # 1/3 panels) is not expected to follow 2+2 KPI card anchors.
            # Only enforce pair-to-panel alignment for near-equal halves.
            if (len(panels) != 2
                    or abs(panels[0]["w"] - panels[1]["w"]) > 0.08 * width):
                continue
            probed += 1
            left_end = row[1]["x"] + row[1]["w"]
            right_begin = row[2]["x"]
            alignment = ((row[0]["x"], panels[0]["x"]),
                         (left_end, panels[0]["x"] + panels[0]["w"]),
                         (right_begin, panels[1]["x"]),
                         (row[3]["x"] + row[3]["w"],
                          panels[1]["x"] + panels[1]["w"]))
            tolerance = max(4.0, width * 0.003)
            if any(abs(a - b) > tolerance for a, b in alignment):
                findings.append({"kind": "kpi_detail_grid_drift", "page": pid,
                                 "cards": [m["id"] for m in row],
                                 "detail_panels": [m["id"] for m in panels],
                                 "edges": [[a, b] for a, b in alignment],
                                 "tolerance": tolerance})
    if findings:
        return _finding(rule, "fail", findings=findings, checks=probed,
                        kpi_row_height_15_percent=kpi_row_height_15_percent,
                        basis="PBIR declared layout, rendered review required")
    if ignored:
        return _finding(rule, "unknown", reason="Missing page geometry",
                        pages=ignored, checks=probed)
    return _finding(rule, "pass", checks=probed,
                    basis="PBIR declared layout, rendered review required")


def chart_map_location_labels(maps: Sequence[dict] | None) -> dict:
    """A bubble map must label what its bubbles are (CHT-03).

    This applies to bubble maps only: Shape/Filled Maps encode geography
    differently, and missing/inherited formatting is not a proven false.
    Unsupported map types are outside the applicability of this check.
    """
    rule = "chart.map_location_labels"
    if not maps:
        return _finding(rule, "unknown",
                         reason="Measured map label bindings required")
    conflicts = []
    unresolved = []
    skipped = []
    checked = 0
    for item in maps:
        if not isinstance(item, dict):
            return _finding(rule, "unknown", reason="Invalid map observation")
        page, visual = item.get("page"), item.get("visual")
        if not all(isinstance(v, str) and v for v in (page, visual)):
            return _finding(rule, "unknown",
                             reason="page and visual must be nonempty strings")
        kind = item.get("type", "map")
        if not isinstance(kind, str) or not kind:
            return _finding(rule, "unknown", reason="Map type is unknown")
        kind = kind.casefold()
        if kind in {"shapemap", "filledmap", "azuremap", "arcgismap"}:
            skipped.append({"page": page, "visual": visual, "type": kind})
            continue
        if kind != "map":
            unresolved.append({"page": page, "visual": visual,
                               "reason": "unrecognized map type"})
            continue
        checked += 1
        shown, heat = item.get("labels_shown"), item.get("heatmap")
        if shown is True or heat is True:
            continue
        if shown is False and heat is False:
            conflicts.append({"kind": "unlabeled_map", "page": page,
                              "visual": visual})
        else:
            unresolved.append({"page": page, "visual": visual,
                               "reason": "effective bubble labels/heatmap unknown"})
    status = ("fail" if conflicts else "unknown" if unresolved or not checked
              else "pass")
    return _finding(rule, status, maps=len(maps), checked=checked,
                    conflicts=conflicts, unresolved=unresolved,
                    not_applicable=skipped)
