"""Constrained, source-measured PBIR spacing repairs (disposable candidates only).

Emits preconditioned, allowlisted scalar position operations (``spacing.adjust``
and ``chart.resize``) for proven ``vqs.spacing-audit/1`` findings:
- Small edge alignment drift (1..8px snap to anchor)
- Uneven horizontal row gutters AND vertical column gutters across 3+ siblings
- Peer height/width drift within a same-role row band

Hard invariants:
- Every edited visual stays strictly within canvas bounds.
- No visual pair may gain new or larger bounding-box overlap.
- Objective layout verification: re-audits the candidate geometry in memory
  and rejects (holds) any edit that introduces a new layout defect or fails
  to strictly reduce spacing findings.
- Never modifies queries, visual types, filters, or original report files.
"""
from __future__ import annotations

import copy
import math
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..visual.spacing_audit import audit_report_spacing, audit_spacing

_RECT = ("x", "y", "width", "height")
_EPS = 0.01
_LAYOUT_CATS = frozenset({"outer_layout", "internal_padding"})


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


def _layout_findings(
    page: dict[str, Any],
    coords: dict[str, dict[str, float]],
    *,
    policy: Mapping[str, Any] | None = None,
    source_sha256: str | None = None,
) -> list[dict[str, Any]]:
    sim_page = copy.deepcopy(page)
    for v in sim_page.get("visuals", []):
        if isinstance(v, dict) and v.get("visual") in coords:
            pos = dict(v.get("position") or {})
            pos.update(coords[v["visual"]])
            v["position"] = pos
    res = audit_spacing([sim_page], source_sha256=source_sha256, policy=policy)
    return [f for f in res["findings"] if f.get("category") in _LAYOUT_CATS]


def _layout_improves(
    page: dict[str, Any],
    before_coords: dict[str, dict[str, float]],
    trial_coords: dict[str, dict[str, float]],
    *,
    policy: Mapping[str, Any] | None = None,
    source_sha256: str | None = None,
    require_strict: bool = False,
) -> tuple[bool, str | None]:
    before = _layout_findings(page, before_coords, policy=policy, source_sha256=source_sha256)
    after = _layout_findings(page, trial_coords, policy=policy, source_sha256=source_sha256)
    before_subtypes = Counter(f["subtype"] for f in before)
    after_subtypes = Counter(f["subtype"] for f in after)
    worsened = [s for s, cnt in after_subtypes.items() if cnt > before_subtypes.get(s, 0)]
    if worsened:
        return False, "repair introduced or worsened layout defect(s): " + ", ".join(sorted(worsened))
    if require_strict and len(after) >= len(before):
        return False, "repair did not strictly reduce layout finding count"
    if len(after) > len(before):
        return False, "repair increased total layout finding count"
    return True, None


def solve_spacing_repairs(
    pages: list[dict[str, Any]],
    audit_result: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    source_sha256: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Produce safe allowlisted scalar edits verified to objectively improve layout."""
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
                if any(
                    other != vid and abs((float(updated[other]["x"]) + float(updated[other]["width"])) - orig_right) < _EPS
                    for other in updated
                ):
                    trial[vid]["width"] = _as_type(original[vid]["width"], orig_right - new_x)
                    touched_axes.append("width")
            elif edge == "top":
                orig_bot = float(updated[vid]["y"]) + float(updated[vid]["height"])
                new_y = float(anchor_px)
                trial[vid]["y"] = _as_type(original[vid]["y"], new_y)
                touched_axes.append("y")
                if any(
                    other != vid and abs((float(updated[other]["y"]) + float(updated[other]["height"])) - orig_bot) < _EPS
                    for other in updated
                ):
                    trial[vid]["height"] = _as_type(original[vid]["height"], orig_bot - new_y)
                    touched_axes.append("height")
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
                ok, why = _layout_improves(
                    page, updated, trial, policy=policy, source_sha256=source_sha256,
                )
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
                ok, why = _layout_improves(
                    page, updated, trial, policy=policy, source_sha256=source_sha256,
                )
            if ok:
                updated = trial
                for v in touched:
                    reasons[(v, dim)] = f"align peer {dim} to {target_val}"
            else:
                held.append({"page": pid, "visuals": touched, "subtype": "peer_size_inconsistency", "reason": why})

        # 3. Horizontal AND vertical gutter inconsistency (F08).
        for f in page_findings:
            if f.get("subtype") not in ("gutter_inconsistency", "visual_group_gutter_inconsistency"):
                continue
            meas = f.get("measured_discrepancy") if isinstance(f.get("measured_discrepancy"), Mapping) else {}
            axis = meas.get("axis", "horizontal")
            if axis not in ("horizontal", "vertical"):
                held.append({"page": pid, "subtype": f.get("subtype"), "reason": f"unsupported gutter axis {axis!r}"})
                continue
            pos_key, size_key = ("x", "width") if axis == "horizontal" else ("y", "height")
            peer_ids = [f.get("visual_id"), *(f.get("related_visuals") or [])]
            peer_ids = [v for v in peer_ids if isinstance(v, str) and v in updated]
            if len(peer_ids) < 3:
                continue
            peer_ids.sort(key=lambda v: float(updated[v][pos_key]))
            start_anchor = float(updated[peer_ids[0]][pos_key])
            end_anchor = float(updated[peer_ids[-1]][pos_key]) + float(updated[peer_ids[-1]][size_key])
            total_span = sum(float(updated[v][size_key]) for v in peer_ids)
            equal_gap = (end_anchor - start_anchor - total_span) / (len(peer_ids) - 1)
            if equal_gap < 4.0:
                held.append({
                    "page": pid, "visuals": peer_ids, "subtype": f.get("subtype"),
                    "axis": axis,
                    "reason": f"insufficient {axis} span for equal gutters",
                })
                continue
            trial = copy.deepcopy(updated)
            cursor = start_anchor + float(trial[peer_ids[0]][size_key]) + equal_gap
            touched = []
            for v in peer_ids[1:-1]:
                if abs(float(trial[v][pos_key]) - cursor) > _EPS:
                    trial[v][pos_key] = _as_type(original[v][pos_key], cursor)
                    touched.append(v)
                cursor += float(trial[v][size_key]) + equal_gap
            if not touched:
                continue
            ok, why = _invariants_hold(original, trial, float(pw), float(ph))
            if ok:
                ok, why = _layout_improves(
                    page, updated, trial, policy=policy, source_sha256=source_sha256,
                )
            if ok:
                updated = trial
                for v in touched:
                    reasons[(v, pos_key)] = f"equalize {axis} gutter to {equal_gap:.1f}px"
            else:
                held.append({
                    "page": pid, "visuals": touched, "subtype": f.get("subtype"),
                    "axis": axis, "reason": why,
                })

        # Final page-level objective improvement gate (F09).
        if any(original[vid][ax] != updated[vid][ax] for (vid, ax) in reasons):
            improved, why = _layout_improves(
                page, original, updated, policy=policy, source_sha256=source_sha256,
                require_strict=True,
            )
            if not improved:
                held.append({"page": pid, "subtype": "page_net_improvement", "reason": why})
                continue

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
    """Audit a PBIR report and build an allowlisted, objectively verified spacing repair plan."""
    from ..pbir import read_report_files
    from ..visual.composition import composition_facts

    report_path = Path(report)
    found = read_report_files(report_path)
    pages = composition_facts(found)
    audit = audit_report_spacing(report_path, policy=policy)
    edits, held = solve_spacing_repairs(
        pages, audit, policy=policy, source_sha256=audit["source_sha256"],
    )

    # Simulate the combined plan to report verified before/after finding counts.
    sim_pages = copy.deepcopy(pages)
    edits_by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for edit in edits:
        edits_by_target.setdefault((edit["page"], edit["visual"]), []).append(edit)
    for page in sim_pages:
        pid = page.get("page")
        for v in page.get("visuals", []):
            key = (pid, v.get("visual"))
            if key in edits_by_target and isinstance(v.get("position"), dict):
                for edit in edits_by_target[key]:
                    v["position"][edit["path"][-1]] = edit["new"]
    after_audit = audit_spacing(
        sim_pages, source_sha256=audit["source_sha256"], policy=policy,
    )
    before_layout = [f for f in audit["findings"] if f.get("category") in _LAYOUT_CATS]
    after_layout = [f for f in after_audit["findings"] if f.get("category") in _LAYOUT_CATS]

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
        "verification": {
            "before_layout_finding_count": len(before_layout),
            "after_layout_finding_count": len(after_layout),
            "net_improvement_verified": (
                len(after_layout) < len(before_layout) if edits else len(after_layout) == len(before_layout)
            ),
        },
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
