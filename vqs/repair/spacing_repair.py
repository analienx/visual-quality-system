"""Constrained, source-measured PBIR spacing repairs (disposable candidates only).

Emits preconditioned, allowlisted scalar position operations (``spacing.adjust``
and ``chart.resize``) for proven ``vqs.spacing-audit/1`` findings:
- Small edge alignment drift (1..8px snap to anchor)
- Uneven row gutters across 3+ non-overlapping siblings (fixed outer anchors)
- Peer height/width drift within a same-role row band

Hard invariants:
- Every edited visual stays strictly within canvas bounds.
- No visual pair may gain new or larger bounding-box overlap.
- Never modifies queries, visual types, filters, or original report files.
- Ambiguous or unsafe adjustments are returned in ``held``, never forced.
"""
from __future__ import annotations

import copy
import math
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..visual.spacing_audit import audit_report_spacing

_RECT = ("x", "y", "width", "height")
_EPS = 0.01


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _rect(pos: Any) -> dict[str, float] | None:
    if (not isinstance(pos, Mapping)
            or not all(_finite(pos.get(k)) for k in _RECT)
            or float(pos["width"]) <= 0 or float(pos["height"]) <= 0):
        return None
    return {k: pos[k] for k in _RECT}


def _overlap_area(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    w = min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"])
    h = min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"])
    return max(0.0, w) * max(0.0, h)


def _as_type(old: float, new: float) -> int | float:
    if type(old) is int and float(new).is_integer():
        return int(new)
    return round(float(new), 2)


def _invariants_hold(
    original: dict[str, dict[str, float]],
    candidate: dict[str, dict[str, float]],
    width: float,
    height: float,
) -> tuple[bool, str | None]:
    for vid, rect in candidate.items():
        if (rect["x"] < 0 or rect["y"] < 0 or rect["width"] <= 0 or rect["height"] <= 0
                or rect["x"] + rect["width"] > width + _EPS
                or rect["y"] + rect["height"] > height + _EPS):
            return False, f"adjusted visual {vid} leaves canvas bounds"
    ids = sorted(candidate)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if _overlap_area(candidate[a], candidate[b]) > _overlap_area(original[a], original[b]) + _EPS:
                return False, f"adjusted layout increases overlap between {a} and {b}"
    return True, None


def solve_spacing_repairs(
    pages: list[dict[str, Any]],
    audit_result: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Produce safe allowlisted scalar edits for deterministic spacing findings."""
    findings = audit_result.get("findings", []) if isinstance(audit_result, Mapping) else []
    if not isinstance(pages, list) or not isinstance(findings, list):
        return [], [{"reason": "invalid pages or spacing audit payload"}]

    all_edits: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []

    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("page"), str):
            continue
        pid = page["page"]
        pw, ph = page.get("width"), page.get("height")
        if not (_finite(pw) and _finite(ph) and float(pw) > 0 and float(ph) > 0):
            continue
        page_findings = [f for f in findings if isinstance(f, Mapping) and f.get("page_id") == pid]
        if not page_findings:
            continue

        original: dict[str, dict[str, float]] = {}
        for v in page.get("visuals", []):
            if not isinstance(v, Mapping) or not isinstance(v.get("visual"), str):
                continue
            r = _rect(v.get("position"))
            if r is not None:
                original[v["visual"]] = r
        updated = copy.deepcopy(original)
        reasons: dict[tuple[str, str], str] = {}

        # 1. Edge alignment drift (left/top/right/bottom snap within <= 8px).
        for f in page_findings:
            if f.get("subtype") != "edge_alignment_drift":
                continue
            vid = f.get("visual_id")
            meas = f.get("measured_discrepancy") if isinstance(f.get("measured_discrepancy"), Mapping) else {}
            edge = meas.get("edge")
            anchor_px = meas.get("anchor_px")
            if vid not in updated or edge not in ("left", "top", "right", "bottom") or not _finite(anchor_px):
                continue
            trial = copy.deepcopy(updated)
            touched_axes: list[str] = []
            if edge == "left":
                orig_right = float(updated[vid]["x"]) + float(updated[vid]["width"])
                new_x = float(anchor_px)
                trial[vid]["x"] = _as_type(original[vid]["x"], new_x)
                touched_axes.append("x")
                # Preserve existing right-edge alignment with any sibling if it already aligned.
                if any(
                    other != vid and abs((float(updated[other]["x"]) + float(updated[other]["width"])) - orig_right) < _EPS
                    for other in updated
                ):
                    trial[vid]["width"] = _as_type(original[vid]["width"], orig_right - new_x)
                    touched_axes.append("width")
            elif edge == "top":
                trial[vid]["y"] = _as_type(original[vid]["y"], float(anchor_px))
                touched_axes.append("y")
            elif edge == "right":
                new_w = float(anchor_px) - float(trial[vid]["x"])
                if new_w <= 0:
                    continue
                trial[vid]["width"] = _as_type(original[vid]["width"], new_w)
                touched_axes.append("width")
            elif edge == "bottom":
                new_h = float(anchor_px) - float(trial[vid]["y"])
                if new_h <= 0:
                    continue
                trial[vid]["height"] = _as_type(original[vid]["height"], new_h)
                touched_axes.append("height")
            ok, why = _invariants_hold(original, trial, float(pw), float(ph))
            if ok:
                updated = trial
                for ax in touched_axes:
                    reasons[(vid, ax)] = f"snap {edge} edge drift to {meas.get('anchor_visual')}"
            else:
                held.append({"page": pid, "visual": vid, "subtype": "edge_alignment_drift", "reason": why})

        # 2. Peer size inconsistency (match modal/minimum safe height or width).
        for f in page_findings:
            if f.get("subtype") != "peer_size_inconsistency":
                continue
            meas = f.get("measured_discrepancy") if isinstance(f.get("measured_discrepancy"), Mapping) else {}
            dim = meas.get("dimension")
            if dim not in ("height", "width"):
                continue
            peer_ids = [f.get("visual_id"), *(f.get("related_visuals") or [])]
            peer_ids = [v for v in peer_ids if isinstance(v, str) and v in updated]
            if len(peer_ids) < 2:
                continue
            counts = Counter(round(float(updated[v][dim]), 2) for v in peer_ids)
            target_val = counts.most_common(1)[0][0] if counts.most_common(1)[0][1] > 1 else min(counts)
            trial = copy.deepcopy(updated)
            touched: list[str] = []
            for v in peer_ids:
                if abs(float(trial[v][dim]) - target_val) > _EPS:
                    trial[v][dim] = _as_type(original[v][dim], target_val)
                    touched.append(v)
            if not touched:
                continue
            ok, why = _invariants_hold(original, trial, float(pw), float(ph))
            if ok:
                updated = trial
                for v in touched:
                    reasons[(v, dim)] = f"align peer {dim} to {target_val}"
            else:
                held.append({"page": pid, "visuals": touched, "subtype": "peer_size_inconsistency", "reason": why})

        # 3. Horizontal row gutter inconsistency (equalize middle visuals between fixed outer anchors).
        for f in page_findings:
            if f.get("subtype") not in ("gutter_inconsistency", "visual_group_gutter_inconsistency"):
                continue
            peer_ids = [f.get("visual_id"), *(f.get("related_visuals") or [])]
            peer_ids = [v for v in peer_ids if isinstance(v, str) and v in updated]
            if len(peer_ids) < 3:
                continue
            peer_ids.sort(key=lambda v: float(updated[v]["x"]))
            left_anchor = float(updated[peer_ids[0]]["x"])
            right_anchor = float(updated[peer_ids[-1]]["x"]) + float(updated[peer_ids[-1]]["width"])
            total_w = sum(float(updated[v]["width"]) for v in peer_ids)
            equal_gap = (right_anchor - left_anchor - total_w) / (len(peer_ids) - 1)
            if equal_gap < 4.0:
                held.append({"page": pid, "visuals": peer_ids, "subtype": f.get("subtype"),
                             "reason": "insufficient horizontal span for equal gutters"})
                continue
            trial = copy.deepcopy(updated)
            cursor = left_anchor + float(trial[peer_ids[0]]["width"]) + equal_gap
            touched = []
            for v in peer_ids[1:-1]:
                if abs(float(trial[v]["x"]) - cursor) > _EPS:
                    trial[v]["x"] = _as_type(original[v]["x"], cursor)
                    touched.append(v)
                cursor += float(trial[v]["width"]) + equal_gap
            if not touched:
                continue
            ok, why = _invariants_hold(original, trial, float(pw), float(ph))
            if ok:
                updated = trial
                for v in touched:
                    reasons[(v, "x")] = f"equalize horizontal row gutter to {equal_gap:.1f}px"
            else:
                held.append({"page": pid, "visuals": touched, "subtype": f.get("subtype"), "reason": why})

        for (vid, axis), reason in sorted(reasons.items()):
            if original[vid][axis] == updated[vid][axis]:
                continue
            all_edits.append({
                "page": pid,
                "visual": vid,
                "op": "spacing.adjust" if axis in ("x", "y") else "chart.resize",
                "path": ["position", axis],
                "old": original[vid][axis],
                "new": updated[vid][axis],
                "reason": reason,
            })

    return all_edits, held


def build_spacing_plan(
    report: str | Path,
    *,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit a PBIR report and build an allowlisted repair plan for safe spacing fixes."""
    from ..pbir import read_report_files
    from ..visual.composition import composition_facts

    report_path = Path(report)
    found = read_report_files(report_path)
    pages = composition_facts(found)
    audit = audit_report_spacing(report_path, policy=policy)
    edits, held = solve_spacing_repairs(pages, audit)
    plan_ops = []
    write_targets: set[str] = set()
    for edit in edits:
        rel_target = f"definition/pages/{edit['page']}/visuals/{edit['visual']}/visual.json"
        write_targets.add(rel_target)
        plan_ops.append({
            "type": edit["op"],
            "selector": {"page": edit["page"], "visual": edit["visual"]},
            "path": edit["path"],
            "old": edit["old"],
            "value": edit["new"],
            "writes": [rel_target],
            "reason": edit["reason"],
        })
    return {
        "schema": "vqs.spacing-repair-plan/1",
        "source_sha256": audit["source_sha256"],
        "audit": audit,
        "edits": edits,
        "held": held,
        "plan": {
            "schema": "vqs.repair-plan/1",
            "operations": plan_ops,
            "write_targets": sorted(write_targets),
            "rollback": {
                "strategy": "discard_disposable_candidate",
                "original_unchanged": True,
            },
        },
    }
