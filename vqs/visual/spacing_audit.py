"""Deterministic G0 spacing, grid, design-system drift, and source-fidelity audit.

Evaluates PBIR layout coordinates and declared container/style properties
without requiring Desktop pixels:
1. Outer layout: page margins, edge alignment drift (near-miss 1..8px),
   row/column gutter consistency, peer card/panel sizing, and visualGroup spacing.
2. Internal declared padding: peer padding inconsistency and zero framed padding.
3. Design-system drift: modal font/title/border/shadow/radius/units consistency
   per visual role.
4. Source-to-data fidelity: hardcoded valueAxis bounds clipping live DAX data,
   title-vs-format currency/unit contradictions, and title-vs-filter stale years.

Policy discipline:
- Explicit source-bound ``vqs.spacing-policy/1`` violations emit ``severity="fail"``
  with ``evidence_basis="source_policy_violation"``.
- Without an explicit policy, aesthetic/symmetry signals emit ``severity="review"``
  with ``evidence_basis="measured_source_signal"`` so centered KPIs, asymmetric
  hero+sidebar designs, and intentional callout cards never false-fail.
- Hardcoded axis clipping and explicit title-vs-format currency contradictions
  emit ``severity="fail"`` because they provably misrepresent data.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any

SCHEMA = "vqs.spacing-audit/1"
POLICY_SCHEMA = "vqs.spacing-policy/1"

_DECORATIVE = frozenset({
    "shape", "basicshape", "line", "image", "rectangle", "ellipse", "visualgroup",
})
_CARD_TYPES = frozenset({"card", "cardvisual", "kpi", "newcard"})
_MULTI_ROW_CARD_TYPES = frozenset({"multirowcard", "multirowcardvisual"})
_TABLE_TYPES = frozenset({"table", "tableex", "matrix", "pivottable"})
_SLICER_TYPES = frozenset({"slicer"})
_POLICY_NUMERIC_KEYS = frozenset({
    "min_page_margin",
    "max_page_margin_skew",
    "min_gutter",
    "max_gutter_variance",
    "max_alignment_drift",
    "min_container_padding",
    "max_peer_size_delta",
})
_POLICY_BOOL_KEYS = frozenset({"enforce_design_system_consistency", "enforce_year_match"})
_CURRENCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EUR", re.compile(r"(?:€|\bEUR\b)", re.IGNORECASE)),
    ("GBP", re.compile(r"(?:£|\bGBP\b)", re.IGNORECASE)),
    ("USD", re.compile(r"(?:\$|\bUSD\b)", re.IGNORECASE)),
    ("PCT", re.compile(r"(?:%|\bpercent(?:age)?\b)", re.IGNORECASE)),
)
_FORMAT_UNIT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EUR", re.compile(r"(?:€|\bEUR\b)", re.IGNORECASE)),
    ("GBP", re.compile(r"(?:£|\bGBP\b)", re.IGNORECASE)),
    ("USD", re.compile(r"(?:\$|\bUSD\b)", re.IGNORECASE)),
    ("PCT", re.compile(r"%")),
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _frac(value: float) -> Fraction:
    return Fraction(str(value))


def _role(visual_type: Any) -> str:
    kind = visual_type.casefold() if isinstance(visual_type, str) else ""
    if kind in _DECORATIVE:
        return "decorative"
    if kind in _CARD_TYPES:
        return "card"
    if kind in _MULTI_ROW_CARD_TYPES:
        return "multi_row_card"
    if kind in _TABLE_TYPES:
        return "table"
    if kind in _SLICER_TYPES:
        return "slicer"
    if kind in {"textbox", "actionbutton", "button"}:
        return "chrome"
    if kind:
        return "chart"
    return "unknown"


def _parse_policy(policy: Mapping[str, Any] | None, *, source_sha256: str | None) -> dict[str, Any]:
    if policy is None:
        return {}
    if not isinstance(policy, Mapping) or policy.get("schema") != POLICY_SCHEMA:
        raise ValueError("invalid spacing policy schema")
    if source_sha256 is not None and policy.get("source_sha256") != source_sha256:
        raise ValueError("spacing policy is not bound to exact source_sha256")
    rules = policy.get("rules")
    if not isinstance(rules, Mapping) or not rules:
        raise ValueError("spacing policy rules must be a non-empty object")
    allowed = _POLICY_NUMERIC_KEYS | _POLICY_BOOL_KEYS
    unknown = set(rules) - allowed
    if unknown:
        raise ValueError("unsupported spacing policy rule(s): " + ", ".join(sorted(unknown)))
    parsed: dict[str, Any] = {}
    for key, value in rules.items():
        if key in _POLICY_BOOL_KEYS:
            if type(value) is not bool:
                raise TypeError(f"spacing policy {key} must be boolean")
            parsed[key] = value
        else:
            if not _finite(value) or float(value) < 0:
                raise ValueError(f"spacing policy {key} must be a non-negative finite number")
            parsed[key] = float(value)
    return parsed


def _parse_rect(pos: Any, canvas_w: float, canvas_h: float) -> dict[str, Fraction] | None:
    if not isinstance(pos, Mapping):
        return None
    vals: dict[str, Fraction] = {}
    for key in ("x", "y", "width", "height"):
        raw = pos.get(key)
        if not _finite(raw):
            return None
        val = _frac(float(raw))
        if val < 0 or (key in ("width", "height") and val <= 0):
            return None
        vals[key] = val
    if vals["x"] + vals["width"] > _frac(canvas_w) + Fraction(1, 100):
        return None
    if vals["y"] + vals["height"] > _frac(canvas_h) + Fraction(1, 100):
        return None
    vals["right"] = vals["x"] + vals["width"]
    vals["bottom"] = vals["y"] + vals["height"]
    return vals


def _overlap_1d(a0: Fraction, a1: Fraction, b0: Fraction, b1: Fraction) -> Fraction:
    return max(Fraction(0), min(a1, b1) - max(a0, b0))


def _boxes_overlap(a: dict[str, Fraction], b: dict[str, Fraction]) -> bool:
    return (
        _overlap_1d(a["x"], a["right"], b["x"], b["right"]) > 0
        and _overlap_1d(a["y"], a["bottom"], b["y"], b["bottom"]) > 0
    )


def _finding(
    *,
    page_id: str,
    visual_id: str | None,
    category: str,
    subtype: str,
    severity: str,
    evidence_basis: str,
    detail: str,
    measured: dict[str, Any],
    remediation_hint: str,
    related_visuals: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "page_id": page_id,
        "visual_id": visual_id,
        "related_visuals": list(related_visuals),
        "category": category,
        "subtype": subtype,
        "severity": severity,
        "evidence_basis": evidence_basis,
        "detail": detail,
        "measured_discrepancy": measured,
        "remediation_hint": remediation_hint,
    }


def _contiguous_gutter_chains(gaps: list[tuple[str, str, float]],
                              max_gutter: float = float("inf")) -> list[list[tuple[str, str, float]]]:
    """Never join measured gaps across a skipped or overlapping neighbor, or across a
    section break (a gap wider than max_gutter is layout, not a gutter)."""
    chains: list[list[tuple[str, str, float]]] = []
    for gap in gaps:
        if gap[2] > max_gutter + 1e-6:
            chains.append([])
            continue
        if not chains or not chains[-1] or chains[-1][-1][1] != gap[0]:
            chains.append([])
        chains[-1].append(gap)
    return chains


def _check_outer_layout(
    page_id: str,
    canvas_w: float,
    canvas_h: float,
    items: list[dict[str, Any]],
    rules: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    content = [it for it in items if it["role"] != "decorative"]
    if not content:
        return findings, {"content_visual_count": 0}

    min_left = min(it["rect"]["x"] for it in content)
    min_top = min(it["rect"]["y"] for it in content)
    min_right = _frac(canvas_w) - max(it["rect"]["right"] for it in content)
    min_bottom = _frac(canvas_h) - max(it["rect"]["bottom"] for it in content)
    span_x = float(max(it["rect"]["right"] for it in content) - min_left) / canvas_w

    metrics: dict[str, Any] = {
        "content_visual_count": len(content),
        "page_margins_pbir": {
            "left": round(float(min_left), 2),
            "right": round(float(min_right), 2),
            "top": round(float(min_top), 2),
            "bottom": round(float(min_bottom), 2),
        },
    }

    # 1. Page outer margins.
    if "min_page_margin" in rules:
        limit = rules["min_page_margin"]
        for side, val in (
            ("left", float(min_left)), ("right", float(min_right)),
            ("top", float(min_top)), ("bottom", float(min_bottom)),
        ):
            if val < limit - 1e-6:
                findings.append(_finding(
                    page_id=page_id,
                    visual_id=None,
                    category="outer_layout",
                    subtype="page_margin_below_minimum",
                    severity="fail",
                    evidence_basis="source_policy_violation",
                    detail=f"Page {side} margin ({val:.1f}px) is below policy minimum ({limit:.1f}px).",
                    measured={"side": side, "measured_px": round(val, 2), "limit_px": limit},
                    remediation_hint=f"Increase {side} outer page margin to at least {limit:.0f}px.",
                ))
    lr_skew = abs(float(min_left - min_right))
    if "max_page_margin_skew" in rules:
        limit = rules["max_page_margin_skew"]
        if lr_skew > limit + 1e-6:
            findings.append(_finding(
                page_id=page_id,
                visual_id=None,
                category="outer_layout",
                subtype="page_margin_asymmetry",
                severity="fail",
                evidence_basis="source_policy_violation",
                detail=f"Left/right page margin skew ({lr_skew:.1f}px) exceeds policy ({limit:.1f}px).",
                measured={
                    "left_px": round(float(min_left), 2),
                    "right_px": round(float(min_right), 2),
                    "skew_px": round(lr_skew, 2),
                    "limit_px": limit,
                },
                remediation_hint="Balance left and right outer page margins on a disposable candidate.",
            ))
    elif len(content) >= 2 and span_x >= 0.65 and lr_skew > 24.0:
        findings.append(_finding(
            page_id=page_id,
            visual_id=None,
            category="outer_layout",
            subtype="page_margin_asymmetry",
            severity="review",
            evidence_basis="measured_source_signal",
            detail=f"Left ({float(min_left):.1f}px) and right ({float(min_right):.1f}px) page margins differ by {lr_skew:.1f}px.",
            measured={
                "left_px": round(float(min_left), 2),
                "right_px": round(float(min_right), 2),
                "skew_px": round(lr_skew, 2),
            },
            remediation_hint="Confirm whether asymmetric outer margin is intentional or align rightmost column.",
        ))

    # 2. Edge alignment drift (near-miss 1..8px).
    max_drift = rules.get("max_alignment_drift", 0.0)
    drift_sev = "fail" if "max_alignment_drift" in rules else "review"
    drift_basis = "source_policy_violation" if "max_alignment_drift" in rules else "measured_source_signal"
    near_miss_upper = max(8.0, max_drift + 8.0) if "max_alignment_drift" in rules else 8.0
    near_miss_lower = max(1.0, max_drift) if "max_alignment_drift" in rules else 1.0
    seen_drift: set[tuple[str, str, str]] = set()
    for i, a in enumerate(content):
        for b in content[i + 1:]:
            if a["parent_group"] != b["parent_group"]:
                continue
            for edge, axis in (("x", "left"), ("right", "right"), ("y", "top"), ("bottom", "bottom")):
                # A textbox frame's bottom is not where its text ends, so a
                # title-vs-slicer bottom "drift" is invisible noise.
                if edge == "bottom" and any(
                        str(item["type"] or "").casefold() == "textbox" for item in (a, b)):
                    continue
                # Only compare left/right alignment for vertically stacked peers,
                # and top/bottom alignment for horizontally adjacent peers.
                if edge in ("x", "right"):
                    if _overlap_1d(a["rect"]["y"], a["rect"]["bottom"], b["rect"]["y"], b["rect"]["bottom"]) > 0:
                        continue
                else:
                    if _overlap_1d(a["rect"]["x"], a["rect"]["right"], b["rect"]["x"], b["rect"]["right"]) > 0:
                        continue
                delta = abs(float(a["rect"][edge] - b["rect"][edge]))
                if near_miss_lower <= delta <= near_miss_upper:
                    pair_key = (axis, min(a["visual"], b["visual"]), max(a["visual"], b["visual"]))
                    if pair_key in seen_drift:
                        continue
                    seen_drift.add(pair_key)
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=b["visual"],
                        related_visuals=[a["visual"]],
                        category="outer_layout",
                        subtype="edge_alignment_drift",
                        severity=drift_sev,
                        evidence_basis=drift_basis,
                        detail=(
                            f"Visual {b['visual']} {axis} edge ({float(b['rect'][edge]):.1f}px) drifts "
                            f"{delta:.1f}px from {a['visual']} ({float(a['rect'][edge]):.1f}px)."
                        ),
                        measured={
                            "edge": axis,
                            "anchor_visual": a["visual"],
                            "anchor_px": round(float(a["rect"][edge]), 2),
                            "target_px": round(float(b["rect"][edge]), 2),
                            "delta_px": round(delta, 2),
                        },
                        remediation_hint=f"Snap {b['visual']} {axis} edge to {a['visual']} ({float(a['rect'][edge]):.1f}px).",
                    ))

    # 3. Row/column gutter consistency & tight gutters.
    min_gutter = rules.get("min_gutter", 6.0)
    gutter_min_sev = "fail" if "min_gutter" in rules else "review"
    gutter_min_basis = "source_policy_violation" if "min_gutter" in rules else "measured_source_signal"
    max_gutter_var = rules.get("max_gutter_variance", 8.0)
    max_gutter = rules.get("max_gutter", 64.0)
    gutter_var_sev = "fail" if "max_gutter_variance" in rules else "review"
    gutter_var_basis = "source_policy_violation" if "max_gutter_variance" in rules else "measured_source_signal"

    by_group: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for item in content:
        by_group[item["parent_group"]].append(item)

    row_gutter_records: list[dict[str, Any]] = []
    for group_name, members in by_group.items():
        # Partition into horizontal row bands (>=50% vertical overlap with band anchor).
        sorted_y = sorted(members, key=lambda it: (it["rect"]["y"], it["rect"]["x"]))
        bands: list[list[dict[str, Any]]] = []
        for it in sorted_y:
            placed = False
            for band in bands:
                ref = band[0]["rect"]
                ov = _overlap_1d(ref["y"], ref["bottom"], it["rect"]["y"], it["rect"]["bottom"])
                min_h = min(ref["height"], it["rect"]["height"])
                if min_h > 0 and ov * 2 >= min_h:
                    band.append(it)
                    placed = True
                    break
            if not placed:
                bands.append([it])

        for band in bands:
            band.sort(key=lambda it: it["rect"]["x"])
            gaps: list[tuple[str, str, float]] = []
            for left_it, right_it in pairwise(band):
                if (_boxes_overlap(left_it["rect"], right_it["rect"])
                        or _overlap_1d(left_it["rect"]["y"], left_it["rect"]["bottom"],
                                       right_it["rect"]["y"], right_it["rect"]["bottom"]) <= 0):
                    continue
                gap = float(right_it["rect"]["x"] - left_it["rect"]["right"])
                if gap < 0:
                    continue
                gaps.append((left_it["visual"], right_it["visual"], gap))
                if gap < min_gutter - 1e-6:
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=right_it["visual"],
                        related_visuals=[left_it["visual"]],
                        category="outer_layout",
                        subtype="tight_visual_gutter",
                        severity=gutter_min_sev,
                        evidence_basis=gutter_min_basis,
                        detail=(
                            f"Horizontal gutter between {left_it['visual']} and {right_it['visual']} "
                            f"is only {gap:.1f}px (< {min_gutter:.1f}px)."
                        ),
                        measured={"axis": "horizontal", "gap_px": round(gap, 2), "min_gutter_px": min_gutter},
                        remediation_hint="Increase horizontal gutter between neighboring visuals.",
                    ))
            for chain in _contiguous_gutter_chains(gaps, max_gutter):
                if len(chain) < 2:
                    continue
                chain_ids = [chain[0][0], *(g[1] for g in chain)]
                vals = [g[2] for g in chain]
                spread = max(vals) - min(vals)
                row_gutter_records.append({
                    "group": group_name,
                    "visuals": chain_ids,
                    "gaps_px": [round(v, 2) for v in vals],
                })
                if spread > max_gutter_var + 1e-6:
                    subtype = "visual_group_gutter_inconsistency" if group_name else "gutter_inconsistency"
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=chain_ids[0],
                        related_visuals=chain_ids[1:],
                        category="outer_layout",
                        subtype=subtype,
                        severity=gutter_var_sev,
                        evidence_basis=gutter_var_basis,
                        detail=(
                            f"Row gutters vary by {spread:.1f}px across {len(chain_ids)} visuals "
                            f"({[round(v, 1) for v in vals]})."
                        ),
                        measured={
                            "axis": "horizontal",
                            "group": group_name,
                            "gaps_px": [round(v, 2) for v in vals],
                            "spread_px": round(spread, 2),
                            "max_variance_px": max_gutter_var,
                        },
                        remediation_hint="Distribute sibling visuals evenly across the row band.",
                    ))

            # 4. Peer card/panel size consistency within same band & role.
            max_size_delta = rules.get("max_peer_size_delta", 6.0)
            size_sev = "fail" if "max_peer_size_delta" in rules else "review"
            size_basis = "source_policy_violation" if "max_peer_size_delta" in rules else "measured_source_signal"
            by_role: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for it in band:
                by_role[it["role"]].append(it)
            for role, peers in by_role.items():
                if len(peers) < 2 or role not in ("card", "multi_row_card", "chart", "table"):
                    continue
                heights = [float(p["rect"]["height"]) for p in peers]
                widths = [float(p["rect"]["width"]) for p in peers]
                h_spread = max(heights) - min(heights)
                w_spread = max(widths) - min(widths)
                if h_spread > max_size_delta + 1e-6 and h_spread / max(heights) <= 0.30:
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=peers[0]["visual"],
                        related_visuals=[p["visual"] for p in peers[1:]],
                        category="outer_layout",
                        subtype="peer_size_inconsistency",
                        severity=size_sev,
                        evidence_basis=size_basis,
                        detail=(
                            f"Peer {role} row heights drift by {h_spread:.1f}px "
                            f"({[round(h, 1) for h in heights]})."
                        ),
                        measured={"dimension": "height", "role": role, "values_px": [round(h, 2) for h in heights], "spread_px": round(h_spread, 2)},
                        remediation_hint=f"Match {role} heights across the row band.",
                    ))
                if role == "card" and w_spread > max_size_delta + 1e-6 and w_spread / max(widths) <= 0.30:
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=peers[0]["visual"],
                        related_visuals=[p["visual"] for p in peers[1:]],
                        category="outer_layout",
                        subtype="peer_size_inconsistency",
                        severity=size_sev,
                        evidence_basis=size_basis,
                        detail=(
                            f"Peer card widths drift by {w_spread:.1f}px "
                            f"({[round(w, 1) for w in widths]})."
                        ),
                        measured={"dimension": "width", "role": role, "values_px": [round(w, 2) for w in widths], "spread_px": round(w_spread, 2)},
                        remediation_hint="Match KPI/card widths across the row band.",
                    ))

    metrics["row_gutters"] = row_gutter_records

    # 3b. Vertical column-band gutters (F08: support both horizontal AND vertical gutters).
    col_gutter_records: list[dict[str, Any]] = []
    for group_name, members in by_group.items():
        sorted_x = sorted(members, key=lambda it: (it["rect"]["x"], it["rect"]["y"]))
        col_bands: list[list[dict[str, Any]]] = []
        for it in sorted_x:
            placed = False
            for cband in col_bands:
                ref = cband[0]["rect"]
                ov = _overlap_1d(ref["x"], ref["right"], it["rect"]["x"], it["rect"]["right"])
                min_w = min(ref["width"], it["rect"]["width"])
                if min_w > 0 and ov * 2 >= min_w:
                    cband.append(it)
                    placed = True
                    break
            if not placed:
                col_bands.append([it])

        for cband in col_bands:
            cband.sort(key=lambda it: it["rect"]["y"])
            vgaps: list[tuple[str, str, float]] = []
            for top_it, bot_it in pairwise(cband):
                if (_boxes_overlap(top_it["rect"], bot_it["rect"])
                        or _overlap_1d(top_it["rect"]["x"], top_it["rect"]["right"],
                                       bot_it["rect"]["x"], bot_it["rect"]["right"]) <= 0):
                    continue
                gap = float(bot_it["rect"]["y"] - top_it["rect"]["bottom"])
                if gap < 0:
                    continue
                if (
                    0.0 <= gap <= 4.0
                    and isinstance(top_it.get("type"), str)
                    and isinstance(bot_it.get("type"), str)
                    and top_it["type"].casefold() == "textbox"
                    and bot_it["type"].casefold() == "textbox"
                ):
                    # Tightly abutting title + subtitle textboxes (0..4px) form one composite header.
                    continue
                vgaps.append((top_it["visual"], bot_it["visual"], gap))
                if gap < min_gutter - 1e-6:
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=bot_it["visual"],
                        related_visuals=[top_it["visual"]],
                        category="outer_layout",
                        subtype="tight_visual_gutter",
                        severity=gutter_min_sev,
                        evidence_basis=gutter_min_basis,
                        detail=(
                            f"Vertical gutter between {top_it['visual']} and {bot_it['visual']} "
                            f"is only {gap:.1f}px (< {min_gutter:.1f}px)."
                        ),
                        measured={"axis": "vertical", "gap_px": round(gap, 2), "min_gutter_px": min_gutter},
                        remediation_hint="Increase vertical gutter between stacked visuals.",
                    ))
            for chain in _contiguous_gutter_chains(vgaps, max_gutter):
                if len(chain) < 2:
                    continue
                chain_ids = [chain[0][0], *(g[1] for g in chain)]
                vals = [g[2] for g in chain]
                spread = max(vals) - min(vals)
                col_gutter_records.append({
                    "group": group_name,
                    "visuals": chain_ids,
                    "gaps_px": [round(v, 2) for v in vals],
                })
                if spread > max_gutter_var + 1e-6:
                    subtype = "visual_group_gutter_inconsistency" if group_name else "gutter_inconsistency"
                    findings.append(_finding(
                        page_id=page_id,
                        visual_id=chain_ids[0],
                        related_visuals=chain_ids[1:],
                        category="outer_layout",
                        subtype=subtype,
                        severity=gutter_var_sev,
                        evidence_basis=gutter_var_basis,
                        detail=(
                            f"Column vertical gutters vary by {spread:.1f}px across {len(chain_ids)} visuals "
                            f"({[round(v, 1) for v in vals]})."
                        ),
                        measured={
                            "axis": "vertical",
                            "group": group_name,
                            "gaps_px": [round(v, 2) for v in vals],
                            "spread_px": round(spread, 2),
                            "max_variance_px": max_gutter_var,
                        },
                        remediation_hint="Distribute stacked visuals evenly across the column band.",
                    ))

    metrics["column_gutters"] = col_gutter_records
    return findings, metrics


def _check_internal_padding(
    page_id: str,
    items: list[dict[str, Any]],
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    min_pad = rules.get("min_container_padding")
    by_role: dict[str, list[tuple[str, tuple[float | None, ...]]]] = defaultdict(list)

    for it in items:
        if it["role"] == "decorative":
            continue
        pad = it["padding"]
        declared = {side: val for side, val in pad.items() if val is not None}
        if declared:
            by_role[it["role"]].append(
                (it["visual"], (pad["top"], pad["right"], pad["bottom"], pad["left"])),
            )
            if min_pad is not None:
                for side, val in declared.items():
                    if val < min_pad - 1e-6:
                        findings.append(_finding(
                            page_id=page_id,
                            visual_id=it["visual"],
                            category="internal_padding",
                            subtype="declared_padding_below_minimum",
                            severity="fail",
                            evidence_basis="source_policy_violation",
                            detail=(
                                f"Visual {it['visual']} declared {side} padding ({val:.1f}px) "
                                f"is below policy minimum ({min_pad:.1f}px)."
                            ),
                            measured={"side": side, "declared_px": val, "limit_px": min_pad},
                            remediation_hint=f"Set visualContainerObjects.padding.{side} to at least {min_pad:.0f}px.",
                        ))
            elif (
                not (it["role"] == "slicer" and it.get("slicer_mode") == "dropdown")
                and (it["border_shown"] is True or it["background_shown"] is True)
                and any(val == 0.0 for val in declared.values())
            ):
                zero_sides = sorted(side for side, val in declared.items() if val == 0.0)
                findings.append(_finding(
                    page_id=page_id,
                    visual_id=it["visual"],
                    category="internal_padding",
                    subtype="zero_framed_padding",
                    severity="review",
                    evidence_basis="measured_source_signal",
                    detail=(
                        f"Framed visual {it['visual']} declares 0px container padding on "
                        f"{', '.join(zero_sides)}."
                    ),
                    measured={"zero_sides": zero_sides, "declared_padding": declared},
                    remediation_hint="Add uniform container padding inside bordered/filled visual frames.",
                ))

    for role, entries in by_role.items():
        if len(entries) < 2:
            continue
        # Compare actual declarations on the SAME side only. A missing
        # declaration is inherited/unknown, not a conflicting value.
        differing_sides = []
        for index, side in enumerate(("top", "right", "bottom", "left")):
            known = {vals[index] for _, vals in entries if vals[index] is not None}
            if len(known) > 1:
                differing_sides.append(side)
        if differing_sides:
            findings.append(_finding(
                page_id=page_id,
                visual_id=entries[0][0],
                related_visuals=[vid for vid, _ in entries[1:]],
                category="internal_padding",
                subtype="peer_padding_inconsistency",
                # A minimum is not a uniformity mandate. Above-minimum
                # differences may be deliberate for the content/story.
                severity="review",
                evidence_basis="measured_source_signal",
                detail=f"Peer {role} visuals declare inconsistent container padding values.",
                measured={
                    "role": role,
                    "differing_sides": differing_sides,
                    "declared_by_visual": {vid: list(vals) for vid, vals in entries},
                },
                remediation_hint=f"Normalize visualContainerObjects.padding across peer {role} visuals.",
            ))
    return findings


def _value_kind(item: Mapping[str, Any], measure_formats: Mapping[str, str] | None) -> str | None:
    """percent / currency / number from the bound measures' formatString; None if unknown or mixed."""
    kinds = set()
    for ref in item.get("field_refs") or []:
        fmt = (measure_formats or {}).get(ref)
        if isinstance(fmt, str) and fmt.strip():
            kinds.add("percent" if "%" in fmt else "currency" if any(c in fmt for c in "$€£¥") else "number")
    return kinds.pop() if len(kinds) == 1 else None


def _check_design_system_drift(
    page_id: str,
    items: list[dict[str, Any]],
    rules: dict[str, Any],
    measure_formats: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    enforce = bool(rules.get("enforce_design_system_consistency", False))
    sev = "fail" if enforce else "review"
    basis = "source_policy_violation" if enforce else "measured_source_signal"

    by_role: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        if it["role"] in ("card", "multi_row_card", "chart", "table", "slicer"):
            by_role[it["role"]].append(it)

    tracked_attrs = (
        ("title_font_family", "title font family"),
        ("title_font_size", "title font size"),
        ("border_shown", "container border toggle"),
        ("border_radius", "container border radius"),
        ("drop_shadow_shown", "container drop shadow toggle"),
        ("display_units", "label display units"),
        ("precision", "label decimal precision"),
    )
    for role, peers in by_role.items():
        if len(peers) < 3:
            continue
        for attr, label in tracked_attrs:
            if attr in ("display_units", "precision"):
                # Counts, percentages and currency legitimately differ: compare only same-kind values.
                groups = defaultdict(list)
                for p in peers:
                    kind = _value_kind(p, measure_formats)
                    if kind and p[attr] is not None:
                        # Decimals follow the unit shown ($16.4M vs $40): precision peers also share units.
                        key = (kind, p.get("display_units")) if attr == "precision" else kind
                        groups[key].append((p["visual"], p[attr]))
                observed_sets = list(groups.values())
            else:
                observed_sets = [[(p["visual"], p[attr]) for p in peers if p[attr] is not None]]
            for observed in observed_sets:
                findings.extend(_drift_outliers(page_id, role, attr, label, observed, sev, basis))
    return findings


def _drift_outliers(page_id: str, role: str, attr: str, label: str, observed: list[tuple[str, Any]],
                    sev: str, basis: str) -> list[dict[str, Any]]:
    counts = Counter(val for _, val in observed)
    if len(observed) < 3 or len(counts) <= 1:
        return []
    modal_val, modal_count = counts.most_common(1)[0]
    if modal_count * 3 < len(observed) * 2:
        return []
    return [_finding(
        page_id=page_id,
        visual_id=vid,
        category="design_system_drift",
        subtype=f"inconsistent_{attr}",
        severity=sev,
        evidence_basis=basis,
        detail=(
            f"Visual {vid} ({role}) uses {label}={val!r}, diverging from "
            f"page peer mode {modal_val!r} ({modal_count}/{len(observed)} peers)."
        ),
        measured={
            "role": role,
            "attribute": attr,
            "value": val,
            "peer_mode": modal_val,
            "peer_support": f"{modal_count}/{len(observed)}",
        },
        remediation_hint=f"Align {vid} {label} with peer mode {modal_val!r} unless it is an intentional callout.",
    ) for vid, val in observed if val != modal_val]


def _detect_tokens(text: str, patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> set[str]:
    return {code for code, rx in patterns if rx.search(text)}


def _check_source_fidelity(
    page_id: str,
    items: list[dict[str, Any]],
    rules: dict[str, Any],
    data_bounds: Mapping[tuple[str, str], Mapping[str, float]] | None,
    measure_formats: Mapping[str, str] | None,
) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    findings: list[dict[str, Any]] = []
    bounds_map = data_bounds or {}
    formats_map = measure_formats or {}
    applicable_axis: list[str] = []
    checked_axis: list[str] = []
    unchecked_axis: list[str] = []
    applicable_unit: list[str] = []
    checked_unit: list[str] = []
    unchecked_unit: list[str] = []

    for it in items:
        vid = it["visual"]
        vkey = f"{page_id}:{vid}"
        # 1. Hardcoded axis bounds clipping live DAX data (R06 exact per-visual coverage).
        has_axis_start = it["value_axis_start"] is not None
        has_axis_end = it["value_axis_end"] is not None
        bounds = bounds_map.get((page_id, vid))
        if has_axis_start or has_axis_end:
            applicable_axis.append(vkey)
            dmin = bounds.get("min") if isinstance(bounds, Mapping) else None
            dmax = bounds.get("max") if isinstance(bounds, Mapping) else None
            end_checked = (not has_axis_end) or _finite(dmax)
            start_checked = (not has_axis_start) or _finite(dmin)
            if isinstance(bounds, Mapping) and end_checked and start_checked:
                checked_axis.append(vkey)
            else:
                unchecked_axis.append(vkey)
        if isinstance(bounds, Mapping):
            dmin = bounds.get("min")
            dmax = bounds.get("max")
            if has_axis_end and _finite(dmax) and float(dmax) > it["value_axis_end"]:
                findings.append(_finding(
                    page_id=page_id,
                    visual_id=vid,
                    category="source_fidelity",
                    subtype="axis_range_clips_data",
                    severity="fail",
                    evidence_basis="source_policy_violation",
                    detail=(
                        f"Hardcoded valueAxis.end ({it['value_axis_end']}) clips live data max ({float(dmax)})."
                    ),
                    measured={
                        "bound": "end",
                        "axis_limit": it["value_axis_end"],
                        "data_value": float(dmax),
                    },
                    remediation_hint="Remove hardcoded valueAxis.end or raise it above the live data maximum.",
                ))
            if has_axis_start and _finite(dmin) and float(dmin) < it["value_axis_start"]:
                findings.append(_finding(
                    page_id=page_id,
                    visual_id=vid,
                    category="source_fidelity",
                    subtype="axis_range_clips_data",
                    severity="fail",
                    evidence_basis="source_policy_violation",
                    detail=(
                        f"Hardcoded valueAxis.start ({it['value_axis_start']}) clips live data min ({float(dmin)})."
                    ),
                    measured={
                        "bound": "start",
                        "axis_limit": it["value_axis_start"],
                        "data_value": float(dmin),
                    },
                    remediation_hint="Remove hardcoded valueAxis.start or lower it below the live data minimum.",
                ))

        title = it["title_text"]
        if isinstance(title, str) and title.strip():
            # 2. Title currency/unit contradiction against TMDL measure format string.
            title_units = _detect_tokens(title, _CURRENCY_PATTERNS)
            if title_units:
                applicable_unit.append(vkey)
                resolved_formats: list[tuple[str, str]] = []
                for ref in it["field_refs"]:
                    fmt = formats_map.get(ref)
                    if isinstance(fmt, str) and fmt.strip():
                        resolved_formats.append((ref, fmt))
                direct_fmt = formats_map.get(vkey)
                if isinstance(direct_fmt, str) and direct_fmt.strip():
                    resolved_formats.append((vkey, direct_fmt))
                if resolved_formats:
                    checked_unit.append(vkey)
                else:
                    unchecked_unit.append(vkey)
                for ref, fmt in resolved_formats:
                    fmt_units = _detect_tokens(fmt, _FORMAT_UNIT_PATTERNS)
                    if fmt_units and not (title_units & fmt_units):
                        findings.append(_finding(
                            page_id=page_id,
                            visual_id=vid,
                            category="source_fidelity",
                            subtype="title_format_unit_mismatch",
                            severity="fail",
                            evidence_basis="source_policy_violation",
                            detail=(
                                f"Visual {vid} title {title!r} implies {sorted(title_units)}, "
                                f"contradicting measure {ref} format {fmt!r} ({sorted(fmt_units)})."
                            ),
                            measured={
                                "title": title,
                                "title_units": sorted(title_units),
                                "field_ref": ref,
                                "format_string": fmt,
                                "format_units": sorted(fmt_units),
                            },
                            remediation_hint="Align the visual title unit/currency label with the bound measure format.",
                        ))

            # 3. Hardcoded single year in title contradicting visual-level filter year.
            title_years = sorted(set(_YEAR_RE.findall(title)))
            filter_years = it["filter_years"]
            if len(title_years) == 1 and len(filter_years) == 1 and title_years[0] != filter_years[0]:
                enforce_year = bool(rules.get("enforce_year_match", False))
                findings.append(_finding(
                    page_id=page_id,
                    visual_id=vid,
                    category="source_fidelity",
                    subtype="title_filter_year_mismatch",
                    severity="fail" if enforce_year else "review",
                    evidence_basis="source_policy_violation" if enforce_year else "measured_source_signal",
                    detail=(
                        f"Visual {vid} title references year {title_years[0]} while visual filter pins {filter_years[0]}."
                    ),
                    measured={"title": title, "title_year": title_years[0], "filter_year": filter_years[0]},
                    remediation_hint="Update hardcoded year in title or replace with a dynamic title measure.",
                ))

    return findings, {
        "applicable_axis_visuals": applicable_axis,
        "checked_axis_visuals": checked_axis,
        "unchecked_axis_visuals": unchecked_axis,
        "applicable_unit_visuals": applicable_unit,
        "checked_unit_visuals": checked_unit,
        "unchecked_unit_visuals": unchecked_unit,
    }


def audit_spacing(
    pages: Sequence[Mapping[str, Any]],
    *,
    source_sha256: str | None = None,
    policy: Mapping[str, Any] | None = None,
    data_bounds: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    measure_formats: Mapping[str, str] | None = None,
    data_bounds_provenance: str | None = None,
    measure_formats_provenance: str | None = None,
) -> dict[str, Any]:
    """Run deterministic G0 spacing, grid, design-system, and source-fidelity audit."""
    if isinstance(pages, (str, bytes)) or not isinstance(pages, Sequence):
        raise TypeError("pages must be a sequence of page composition fact objects")
    rules = _parse_policy(policy, source_sha256=source_sha256)

    all_findings: list[dict[str, Any]] = []
    page_summaries: list[dict[str, Any]] = []
    unknown_pages: list[str] = []
    applicable_axis: list[str] = []
    checked_axis: list[str] = []
    unchecked_axis: list[str] = []
    applicable_unit: list[str] = []
    checked_unit: list[str] = []
    unchecked_unit: list[str] = []

    for page in pages:
        if not isinstance(page, Mapping):
            raise TypeError("each page entry must be a JSON object")
        page_id = page.get("page")
        width = page.get("width")
        height = page.get("height")
        visuals = page.get("visuals")
        if not isinstance(page_id, str) or not page_id:
            raise ValueError("page entry missing valid page ID")
        if not (_finite(width) and _finite(height) and float(width) > 0 and float(height) > 0):
            unknown_pages.append(page_id)
            page_summaries.append({"page_id": page_id, "status": "unknown", "reason": "invalid canvas size"})
            continue
        if not isinstance(visuals, list):
            raise TypeError(f"visuals must be a list on page {page_id}")

        parsed_items: list[dict[str, Any]] = []
        invalid_geometry = 0
        for v in visuals:
            if not isinstance(v, Mapping):
                raise TypeError(f"malformed visual object on page {page_id}")
            vid = v.get("visual")
            if not isinstance(vid, str) or not vid:
                raise ValueError(f"missing visual ID on page {page_id}")
            rect = _parse_rect(v.get("position"), float(width), float(height))
            if rect is None:
                invalid_geometry += 1
                continue
            pad = v.get("padding") if isinstance(v.get("padding"), Mapping) else {}
            parsed_items.append({
                "visual": vid,
                "type": v.get("type"),
                "role": _role(v.get("type")),
                "slicer_mode": (
                    v["slicer_mode"].strip().casefold()
                    if isinstance(v.get("slicer_mode"), str) and v["slicer_mode"].strip()
                    else None
                ),
                "rect": rect,
                "parent_group": v.get("parent_group") if isinstance(v.get("parent_group"), str) else None,
                "padding": {
                    side: float(pad[side]) if _finite(pad.get(side)) else None
                    for side in ("top", "right", "bottom", "left")
                },
                "title_text": v.get("title_text") if isinstance(v.get("title_text"), str) else None,
                "title_shown": v.get("title_shown") if type(v.get("title_shown")) is bool else None,
                "title_font_family": v.get("title_font_family") if isinstance(v.get("title_font_family"), str) else None,
                "title_font_size": float(v["title_font_size"]) if _finite(v.get("title_font_size")) else None,
                "border_shown": v.get("border_shown") if type(v.get("border_shown")) is bool else None,
                "border_radius": float(v["border_radius"]) if _finite(v.get("border_radius")) else None,
                "drop_shadow_shown": v.get("drop_shadow_shown") if type(v.get("drop_shadow_shown")) is bool else None,
                "background_shown": v.get("background_shown") if type(v.get("background_shown")) is bool else None,
                "value_axis_start": float(v["value_axis_start"]) if _finite(v.get("value_axis_start")) else None,
                "value_axis_end": float(v["value_axis_end"]) if _finite(v.get("value_axis_end")) else None,
                "display_units": float(v["display_units"]) if _finite(v.get("display_units")) else None,
                "precision": float(v["precision"]) if _finite(v.get("precision")) else None,
                "filter_years": list(v.get("filter_years", [])) if isinstance(v.get("filter_years"), list) else [],
                "field_refs": list(v.get("field_refs", [])) if isinstance(v.get("field_refs"), list) else [],
            })

        outer_findings, outer_metrics = _check_outer_layout(
            page_id, float(width), float(height), parsed_items, rules,
        )
        pad_findings = _check_internal_padding(page_id, parsed_items, rules)
        drift_findings = _check_design_system_drift(page_id, parsed_items, rules, measure_formats)
        fidelity_findings, page_fidelity = _check_source_fidelity(
            page_id, parsed_items, rules, data_bounds, measure_formats,
        )
        applicable_axis.extend(page_fidelity["applicable_axis_visuals"])
        checked_axis.extend(page_fidelity["checked_axis_visuals"])
        unchecked_axis.extend(page_fidelity["unchecked_axis_visuals"])
        applicable_unit.extend(page_fidelity["applicable_unit_visuals"])
        checked_unit.extend(page_fidelity["checked_unit_visuals"])
        unchecked_unit.extend(page_fidelity["unchecked_unit_visuals"])
        page_findings = outer_findings + pad_findings + drift_findings + fidelity_findings
        all_findings.extend(page_findings)
        page_status = (
            "fail" if any(f["severity"] == "fail" for f in page_findings)
            else "unknown" if invalid_geometry > 0
            else "review_required" if page_findings
            else "clean"
        )
        page_summaries.append({
            "page_id": page_id,
            "status": page_status,
            "invalid_geometry_count": invalid_geometry,
            "finding_count": len(page_findings),
            "metrics": outer_metrics,
        })

    overall = (
        "fail" if any(f["severity"] == "fail" for f in all_findings)
        else "unknown" if unknown_pages or any(p["status"] == "unknown" for p in page_summaries)
        else "review_required" if all_findings
        else "clean"
    )
    bounds_prov = (
        data_bounds_provenance
        if data_bounds_provenance is not None
        else ("caller_supplied_unbound" if data_bounds else "not_supplied")
    )
    formats_prov = (
        measure_formats_provenance
        if measure_formats_provenance is not None
        else ("caller_supplied_unbound" if measure_formats else "not_supplied")
    )
    bounds_bound = bounds_prov == "source_bound_modeling_port"
    formats_bound = formats_prov in ("tmdl_local_source_bound", "source_bound_modeling_port")
    bound_checked_axis = sorted(checked_axis) if bounds_bound else []
    unbound_checked_axis = [] if bounds_bound else sorted(checked_axis)
    bound_checked_unit = sorted(checked_unit) if formats_bound else []
    unbound_checked_unit = [] if formats_bound else sorted(checked_unit)
    unchecked_fidelity: list[str] = []
    if unchecked_axis or unbound_checked_axis or not data_bounds:
        unchecked_fidelity.append("axis_range_clips_data")
    if unchecked_unit or unbound_checked_unit or not measure_formats:
        unchecked_fidelity.append("title_format_unit_mismatch")
    incomplete_applicable_count = len(unchecked_axis) + len(unchecked_unit)
    unattested_applicable_count = len(unbound_checked_axis) + len(unbound_checked_unit)
    return {
        "schema": SCHEMA,
        "source_sha256": source_sha256,
        "status": overall,
        "policy_enforced": bool(rules),
        "finding_count": len(all_findings),
        "fidelity_coverage": {
            "data_bounds_supplied": bool(data_bounds),
            "data_bounds_provenance": bounds_prov,
            "data_bounds_checked_visuals": len(checked_axis),
            "applicable_axis_visuals": sorted(applicable_axis),
            "checked_axis_visuals": sorted(checked_axis),
            "bound_checked_axis_visuals": bound_checked_axis,
            "unbound_checked_axis_visuals": unbound_checked_axis,
            "unchecked_axis_visuals": sorted(unchecked_axis),
            "measure_formats_supplied": bool(measure_formats),
            "measure_formats_provenance": formats_prov,
            "measure_formats_count": len(measure_formats or {}),
            "measure_formats_checked_visuals": len(checked_unit),
            "applicable_unit_visuals": sorted(applicable_unit),
            "checked_unit_visuals": sorted(checked_unit),
            "bound_checked_unit_visuals": bound_checked_unit,
            "unbound_checked_unit_visuals": unbound_checked_unit,
            "unchecked_unit_visuals": sorted(unchecked_unit),
            "incomplete_applicable_count": incomplete_applicable_count,
            "unattested_applicable_count": unattested_applicable_count,
            "unchecked_fidelity_rules": unchecked_fidelity,
        },
        "pages": page_summaries,
        "findings": all_findings,
    }


def _load_tmdl_measure_formats(report_path: Path) -> dict[str, str]:
    """Extract Table.Measure / Table.Column formatString declarations from local TMDL."""
    from ..pbir import _resolve_model_dir

    model_dir, _rule, _detail = _resolve_model_dir(report_path)
    if model_dir is None:
        return {}
    tables_dir = model_dir / "tables"
    if not tables_dir.is_dir():
        tables_dir = model_dir / "definition" / "tables"
    if not tables_dir.is_dir():
        return {}
    formats: dict[str, str] = {}
    for tmdl in sorted(tables_dir.glob("*.tmdl")):
        try:
            text = tmdl.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        table_name: str | None = None
        current_member: str | None = None
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("///"):
                continue
            if not raw_line.startswith(("\t", " ")):
                if stripped.startswith("table "):
                    table_name = stripped[6:].strip().strip("'")
                    current_member = None
                continue
            if stripped.startswith(("measure ", "column ")):
                rest = stripped.split(" ", 1)[1]
                name_part = rest.split("=", 1)[0].strip().strip("'")
                current_member = name_part or None
            elif stripped.startswith("formatString:") and table_name and current_member:
                fmt = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                if fmt:
                    formats[f"{table_name}.{current_member}"] = fmt
    return formats


def _read_composition(report_path: Path) -> list[dict[str, Any]]:
    """One invocation-local PBIR composition read; not a persistent cache."""
    from ..pbir import read_report_files
    from .composition import composition_facts

    return composition_facts(read_report_files(report_path))


def audit_report_spacing(
    report: str | Path,
    *,
    policy: Mapping[str, Any] | None = None,
    data_bounds: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    measure_formats: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Read PBIR report files and run the full deterministic G0 spacing/fidelity audit.

    Automatically loads TMDL measure format strings from the declared sibling
    semantic model when ``measure_formats`` is not explicitly supplied, and
    reports explicit ``fidelity_coverage`` so unchecked DAX bounds are never
    silently omitted.
    """
    from ..pbir import source_digest

    report_path = Path(report)
    before_digest = source_digest(report_path)
    pages = _read_composition(report_path)
    local_formats = (_load_tmdl_measure_formats(report_path)
                     if measure_formats is None else {})
    after_digest = source_digest(report_path)
    if after_digest != before_digest:
        raise ValueError("report changed during spacing audit")
    return _audit_composition(
        pages, before_digest, local_formats, policy=policy,
        data_bounds=data_bounds, measure_formats=measure_formats,
    )


def _audit_composition(
    pages: list[dict[str, Any]],
    digest: str,
    local_formats: Mapping[str, str],
    *,
    policy: Mapping[str, Any] | None = None,
    data_bounds: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    measure_formats: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate the same private source facts with explicit fidelity provenance."""
    if measure_formats is not None:
        effective_formats = dict(measure_formats)
        formats_source = "explicit"
        formats_prov = "caller_supplied_unbound"
    else:
        effective_formats = dict(local_formats)
        formats_source = "tmdl_local_model" if effective_formats else "not_supplied"
        formats_prov = "tmdl_local_source_bound" if effective_formats else "not_supplied"
    result = audit_spacing(
        pages,
        source_sha256=digest,
        policy=policy,
        data_bounds=data_bounds,
        measure_formats=effective_formats or None,
        measure_formats_provenance=formats_prov,
    )
    result["fidelity_coverage"]["measure_formats_source"] = formats_source
    return result
