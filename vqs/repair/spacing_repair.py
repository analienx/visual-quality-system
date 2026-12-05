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
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..visual.spacing_audit import _role, audit_report_spacing, audit_spacing

_RECT = ("x", "y", "width", "height")
_EPS = 0.01
_LAYOUT_CATS = frozenset({"outer_layout", "internal_padding"})
_SEVERITY_RANK = {"fail": 0, "blocked": 1, "review": 2}
_MULTI_VISUAL_SUBTYPES = frozenset({
    "gutter_inconsistency",
    "visual_group_gutter_inconsistency",
    "peer_size_inconsistency",
})
MIN_VISUAL_WIDTH = 40.0
MIN_VISUAL_HEIGHT = 24.0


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
        orig = original.get(vid)
        if orig is not None:
            # R07: Enforce minimum safe content dimensions whenever a visual is shrunk.
            if float(rect["width"]) < float(orig["width"]) - _EPS and float(rect["width"]) < MIN_VISUAL_WIDTH:
                return False, f"adjusted visual {vid} width {rect['width']} below minimum {MIN_VISUAL_WIDTH}"
            if float(rect["height"]) < float(orig["height"]) - _EPS and float(rect["height"]) < MIN_VISUAL_HEIGHT:
                return False, f"adjusted visual {vid} height {rect['height']} below minimum {MIN_VISUAL_HEIGHT}"
    ids = sorted(candidate)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if _overlap_area(candidate[a], candidate[b]) > _overlap_area(original[a], original[b]) + _EPS:
                return False, f"adjusted layout increases overlap between {a} and {b}"
    return True, None


def _finding_identity(finding: Mapping[str, Any]) -> tuple[Any, ...]:
    """Stable per-finding identity for R07 regression detection."""
    pid = str(finding.get("page_id") or "")
    subtype = str(finding.get("subtype") or "")
    vid = finding.get("visual_id")
    related = [v for v in (finding.get("related_visuals") or []) if isinstance(v, str)]
    meas = finding.get("measured_discrepancy") if isinstance(finding.get("measured_discrepancy"), Mapping) else {}
    discriminator = (
        meas.get("edge")
        or meas.get("axis")
        or meas.get("dimension")
        or meas.get("side")
        or meas.get("margin_side")
        or ""
    )
    if subtype in _MULTI_VISUAL_SUBTYPES:
        members = tuple(sorted({v for v in ([vid] + related) if isinstance(v, str) and v}))
        return (pid, subtype, members, str(discriminator))
    return (pid, subtype, str(vid or ""), tuple(sorted(related)), str(discriminator))


def _finding_magnitude(finding: Mapping[str, Any]) -> float:
    """Extract primary positive discrepancy magnitude for R07 regression checks."""
    meas = finding.get("measured_discrepancy") if isinstance(finding.get("measured_discrepancy"), Mapping) else {}
    for actual_key, limit_key in (
        ("gap_px", "min_gutter_px"),
        ("measured_px", "limit_px"),
        ("declared_px", "limit_px"),
    ):
        actual, limit = meas.get(actual_key), meas.get(limit_key)
        if _finite(actual) and _finite(limit):
            return max(0.0, float(limit) - float(actual))
    for key in ("delta_px", "spread_px", "deficit_px", "excess_px", "remainder_px", "overlap_px", "skew_px"):
        val = meas.get(key)
        if _finite(val):
            return abs(float(val))
    gaps = meas.get("gaps_px")
    if isinstance(gaps, list):
        nums = [float(g) for g in gaps if _finite(g)]
        if len(nums) >= 2:
            return max(nums) - min(nums)
    min_px = meas.get("min_px")
    max_px = meas.get("max_px")
    if _finite(min_px) and _finite(max_px):
        return abs(float(max_px) - float(min_px))
    return 1.0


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
    """Compare per-finding identity, severity, and discrepancy magnitude (R07)."""
    before = _layout_findings(page, before_coords, policy=policy, source_sha256=source_sha256)
    after = _layout_findings(page, trial_coords, policy=policy, source_sha256=source_sha256)

    before_map: dict[tuple[Any, ...], tuple[int, float]] = {}
    for f in before:
        ident = _finding_identity(f)
        sev = _SEVERITY_RANK.get(str(f.get("severity") or "review"), 2)
        mag = _finding_magnitude(f)
        prev = before_map.get(ident)
        if prev is None or sev < prev[0] or (sev == prev[0] and mag > prev[1]):
            before_map[ident] = (sev, mag)

    after_map: dict[tuple[Any, ...], tuple[int, float]] = {}
    for f in after:
        ident = _finding_identity(f)
        sev = _SEVERITY_RANK.get(str(f.get("severity") or "review"), 2)
        mag = _finding_magnitude(f)
        prev = after_map.get(ident)
        if prev is None or sev < prev[0] or (sev == prev[0] and mag > prev[1]):
            after_map[ident] = (sev, mag)

    # 1. Reject any newly introduced finding on a previously clean visual/edge.
    introduced = [ident for ident in after_map if ident not in before_map]
    if introduced:
        return False, "repair introduced new layout defect(s): " + ", ".join(
            sorted(f"{ident[1]}({ident[2]})" for ident in introduced)
        )

    # 2. Reject any severity escalation or discrepancy magnitude worsening.
    strictly_improved = len(after_map) < len(before_map)
    for ident, (after_sev, after_mag) in after_map.items():
        before_sev, before_mag = before_map[ident]
        if after_sev < before_sev:
            return False, f"repair worsened severity of {ident[1]}({ident[2]})"
        if after_mag > before_mag + _EPS:
            return False, (
                f"repair worsened discrepancy magnitude of {ident[1]}({ident[2]}): "
                f"{before_mag:.2f} -> {after_mag:.2f}"
            )
        if after_sev > before_sev or after_mag < before_mag - _EPS:
            strictly_improved = True

    if require_strict and not strictly_improved:
        return False, "repair did not strictly eliminate or reduce any layout defect"
    return True, None


def _margin_translation(
    page: Mapping[str, Any], coords: dict[str, dict[str, float]],
    policy: Mapping[str, Any], width: float, height: float,
) -> tuple[dict[str, dict[str, float]] | None, str | None]:
    """Rigid page translation only: never infer a new visual hierarchy."""
    visuals = page.get("visuals")
    if (not coords or not isinstance(visuals, list) or len(coords) != len(visuals)
            or any(not isinstance(v, Mapping) or v.get("parent_group")
                   or _role(v.get("type")) in ("decorative", "unknown")
                   for v in visuals)):
        return None, "page translation requires complete ungrouped content geometry without decorative anchors"
    rules = policy["rules"]

    def exact(value: float) -> Fraction:
        return Fraction(str(value))

    margin = exact(rules.get("min_page_margin", 0))
    left = min(exact(r["x"]) for r in coords.values())
    right = exact(width) - max(exact(r["x"]) + exact(r["width"]) for r in coords.values())
    top = min(exact(r["y"]) for r in coords.values())
    bottom = exact(height) - max(exact(r["y"]) + exact(r["height"]) for r in coords.values())
    lo_x, hi_x = margin - left, right - margin
    lo_y, hi_y = margin - top, bottom - margin
    if "max_page_margin_skew" in rules:
        skew = exact(rules["max_page_margin_skew"])
        lo_x = max(lo_x, (right - left - skew) / 2)
        hi_x = min(hi_x, (right - left + skew) / 2)
    if lo_x > hi_x or lo_y > hi_y:
        return None, "page margin constraints infeasible without resizing or changing layout"
    # Compute one exact decimal-derived delta. Do not round individual
    # positions: fractional-PBIR layouts must keep their relative offsets.
    dx = min(max(Fraction(0), lo_x), hi_x)
    dy = min(max(Fraction(0), lo_y), hi_y)
    trial = copy.deepcopy(coords)
    for rect in trial.values():
        for axis, delta in (("x", dx), ("y", dy)):
            if delta:
                shifted = exact(rect[axis]) + delta
                rect[axis] = int(shifted) if shifted.denominator == 1 else float(shifted)
    return trial, None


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
        edit_basis: dict[tuple[str, str], str] = {}

        def _basis_for(finding: Mapping[str, Any]) -> str:
            return (
                "policy_mandated"
                if finding.get("severity") == "fail"
                or finding.get("evidence_basis") == "source_policy_violation"
                else "advisory"
            )

        def _record_basis(
            key: tuple[str, str],
            finding: Mapping[str, Any],
            basis_map: dict[tuple[str, str], str] = edit_basis,
        ) -> None:
            incoming = _basis_for(finding)
            if basis_map.get(key) != "policy_mandated":
                basis_map[key] = incoming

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
                    _record_basis((vid, ax), f)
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
                    _record_basis((v, dim), f)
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
                    _record_basis((v, pos_key), f)
            else:
                held.append({
                    "page": pid, "visuals": touched, "subtype": f.get("subtype"),
                    "axis": axis, "reason": why,
                })

        # 4. Explicit policy-bound page margins. Do not recenter advisory
        # asymmetric layouts; the owner may intend a hero/sidebar design.
        margin_findings = [
            f for f in page_findings
            if f.get("subtype") in ("page_margin_below_minimum", "page_margin_asymmetry")
            and f.get("evidence_basis") == "source_policy_violation"
        ]
        if (margin_findings and isinstance(policy, Mapping)
                and isinstance(source_sha256, str) and len(source_sha256) == 64
                and policy.get("source_sha256") == source_sha256):
            trial, why = _margin_translation(page, updated, policy, float(pw), float(ph))
            if trial is not None:
                ok, why = _invariants_hold(original, trial, float(pw), float(ph))
                if ok:
                    ok, why = _layout_improves(
                        page, updated, trial, policy=policy,
                        source_sha256=source_sha256, require_strict=True,
                    )
                if ok:
                    for vid in trial:
                        for axis in ("x", "y"):
                            if trial[vid][axis] != updated[vid][axis]:
                                reasons[(vid, axis)] = "translate page to satisfy explicit margin policy"
                                _record_basis((vid, axis), margin_findings[0])
                    updated = trial
                else:
                    held.append({"page": pid, "subtype": "page_margin_policy", "reason": why})
            else:
                held.append({"page": pid, "subtype": "page_margin_policy", "reason": why})

        # Final page-level objective improvement gate (F09 + R07).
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
                "basis": edit_basis.get((vid, axis), "advisory"),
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

    # Translate any grouped-visual canvas-space edits back to source-local
    # PBIR coordinates (holding edits that would escape their parent group or
    # lack verified local coordinates so we never write canvas coordinates into
    # a group-relative visual.json).
    visual_meta: dict[tuple[str, str], dict[str, Any]] = {}
    for page in pages:
        pid = page.get("page")
        if not isinstance(pid, str):
            continue
        for v in page.get("visuals", []):
            if isinstance(v, dict) and isinstance(v.get("visual"), str):
                visual_meta[(pid, v["visual"])] = v

    translated_edits: list[dict[str, Any]] = []
    canvas_sim_edits: list[dict[str, Any]] = []
    by_visual: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for edit in edits:
        by_visual.setdefault((edit["page"], edit["visual"]), []).append(edit)

    for key, v_edits in by_visual.items():
        meta = visual_meta.get(key)
        parent_id = meta.get("parent_group") if isinstance(meta, dict) else None
        if not parent_id:
            translated_edits.extend(v_edits)
            canvas_sim_edits.extend(v_edits)
            continue
        local_pos = _rect(meta.get("local_position") if isinstance(meta, dict) else None)
        parent_meta = visual_meta.get((key[0], parent_id))
        parent_pos = _rect(parent_meta.get("position") if isinstance(parent_meta, dict) else None)
        if local_pos is None or parent_pos is None:
            held.append({
                "page_id": key[0], "visual_id": key[1],
                "reason": "grouped visual lacks verified local/parent bounds; repair held",
            })
            continue
        trial_local = dict(local_pos)
        local_batch: list[dict[str, Any]] = []
        valid_group_batch = True
        def _clean_coord(val: float) -> int | float:
            rounded = round(val, 4)
            return int(rounded) if rounded == int(rounded) else rounded

        for edit in v_edits:
            axis = edit["path"][-1]
            if axis in ("x", "y"):
                delta = float(edit["new"]) - float(edit["old"])
                old_local = trial_local[axis]
                new_local = round(old_local + delta, 4)
                trial_local[axis] = new_local
                local_batch.append({
                    **edit,
                    "old": _clean_coord(old_local),
                    "new": _clean_coord(new_local),
                })
            elif axis in ("width", "height"):
                old_local = trial_local[axis]
                new_local = float(edit["new"])
                trial_local[axis] = new_local
                local_batch.append({
                    **edit,
                    "old": _clean_coord(old_local),
                    "new": _clean_coord(new_local),
                })
            else:
                valid_group_batch = False
                break
        if (not valid_group_batch
                or trial_local["x"] < -_EPS or trial_local["y"] < -_EPS
                or trial_local["width"] <= 0 or trial_local["height"] <= 0
                or trial_local["x"] + trial_local["width"] > parent_pos["width"] + _EPS
                or trial_local["y"] + trial_local["height"] > parent_pos["height"] + _EPS):
            held.append({
                "page_id": key[0], "visual_id": key[1],
                "reason": "grouped visual edit would exceed parent visualGroup bounds; held",
            })
            continue
        translated_edits.extend(local_batch)
        for edit, local in zip(v_edits, local_batch, strict=True):
            axis = edit["path"][-1]
            new_canvas = (float(edit["old"]) + float(local["new"]) - float(local["old"])
                          if axis in ("x", "y") else float(local["new"]))
            canvas_sim_edits.append({**edit, "new": new_canvas})

    # Group-local translation can hold only part of an originally valid batch.
    # Verify the actual retained subset, including geometry invariants, before
    # exposing executable operations. Independent pages can still proceed.
    accepted_pages: set[str] = set()
    for page in pages:
        pid = page.get("page")
        subset = [e for e in canvas_sim_edits if e["page"] == pid]
        if not subset:
            continue
        coords = {v["visual"]: _rect(v.get("position")) for v in page["visuals"]}
        if (not coords or any(r is None for r in coords.values())
                or not _finite(page.get("width")) or not _finite(page.get("height"))):
            held.append({"page": pid, "subtype": "final_plan_geometry", "reason": "incomplete page geometry"})
            continue
        before = {vid: r for vid, r in coords.items() if r is not None}
        after = copy.deepcopy(before)
        for edit in subset:
            after[edit["visual"]][edit["path"][-1]] = edit["new"]
        ok, why = _invariants_hold(before, after, float(page["width"]), float(page["height"]))
        if ok:
            ok, why = _layout_improves(
                page, before, after, policy=policy,
                source_sha256=audit["source_sha256"], require_strict=True,
            )
        if ok:
            accepted_pages.add(pid)
        else:
            held.append({"page": pid, "subtype": "final_plan_geometry", "reason": why})
    edits = [e for e in translated_edits if e["page"] in accepted_pages]
    canvas_sim_edits = [e for e in canvas_sim_edits if e["page"] in accepted_pages]

    # Simulate the combined plan in canvas-space to verify before/after improvement.
    sim_pages = copy.deepcopy(pages)
    edits_by_target: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for edit in canvas_sim_edits:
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

    # R07: Verify per-finding improvement across the combined plan; empty edits are NEVER verified improvements.
    plan_improved = False
    if edits:
        before_by_id = {_finding_identity(f): (
            _SEVERITY_RANK.get(str(f.get("severity") or "review"), 2),
            _finding_magnitude(f),
        ) for f in before_layout}
        after_by_id = {_finding_identity(f): (
            _SEVERITY_RANK.get(str(f.get("severity") or "review"), 2),
            _finding_magnitude(f),
        ) for f in after_layout}
        no_new = all(ident in before_by_id for ident in after_by_id)
        no_regress = all(
            after_by_id[ident][0] >= before_by_id[ident][0]
            and after_by_id[ident][1] <= before_by_id[ident][1] + _EPS
            for ident in after_by_id
            if ident in before_by_id
        )
        strictly_better = (
            len(after_by_id) < len(before_by_id)
            or any(
                after_by_id[ident][0] > before_by_id[ident][0]
                or after_by_id[ident][1] < before_by_id[ident][1] - _EPS
                for ident in after_by_id
                if ident in before_by_id
            )
        )
        plan_improved = bool(no_new and no_regress and strictly_better)

    if edits and not plan_improved:
        held.append({"subtype": "combined_plan_net_improvement",
                     "reason": "final combined plan did not prove strict improvement"})
        edits = []
        after_layout = before_layout

    plan_ops = []
    write_targets: set[str] = set()
    affected_pages: set[str] = set()
    policy_mandated_count = 0
    advisory_count = 0
    for edit in edits:
        rel_target = f"definition/pages/{edit['page']}/visuals/{edit['visual']}/visual.json"
        write_targets.add(rel_target)
        affected_pages.add(edit["page"])
        if edit.get("basis") == "policy_mandated":
            policy_mandated_count += 1
        else:
            advisory_count += 1
        plan_ops.append({
            "type": edit["op"],
            "selector": {"page": edit["page"], "visual": edit["visual"]},
            "path": edit["path"],
            "old": edit["old"],
            "value": edit["new"],
            "basis": edit.get("basis", "advisory"),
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
            "no_edits_applied": len(edits) == 0,
            "net_improvement_verified": plan_improved,
            "policy_mandated_edit_count": policy_mandated_count,
            "advisory_edit_count": advisory_count,
            "affected_pages": sorted(affected_pages),
            "rendered_verification_status": (
                "pending_affected_page_recapture" if edits else "not_applicable_no_edits"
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


def compare_candidate_layout(
    baseline: str | Path, candidate: str | Path, *,
    baseline_sha256: str | None, candidate_sha256: str | None,
    touched_pages: set[str],
) -> dict[str, Any]:
    """Compare actual candidate source geometry before any expensive reload.

    This is a conservative source-only regression guard, not visual or data
    acceptance. Unchanged pre-existing defects are not a new regression.
    """
    from ..pbir import read_report_files, source_inventory
    from ..visual.composition import composition_facts

    result: dict[str, Any] = {
        "status": "blocked",
        "baseline_source_sha256": baseline_sha256,
        "candidate_source_sha256": candidate_sha256,
        "authority": "source geometry only; no rendered or data acceptance",
        "pages_checked": [],
        "regressions": [],
    }

    def bound() -> bool:
        for path, digest in ((baseline, baseline_sha256), (candidate, candidate_sha256)):
            inventory = source_inventory(Path(path))
            if (not digest or inventory["digest"] != digest or not inventory["report_files"]
                    or any(issue["rule"] != "model_reference_absent" for issue in inventory["issues"])):
                return False
        return True

    def geometry(page: dict) -> dict[str, dict[str, float]]:
        coords = {}
        for visual in page["visuals"]:
            vid = visual["visual"]
            rect = _rect(visual.get("position"))
            if not isinstance(vid, str) or vid in coords or rect is None:
                raise ValueError("invalid or duplicate visible visual geometry")
            coords[vid] = rect
        return coords

    def findings(page: dict, digest: str) -> dict[tuple, tuple[int, float]]:
        audit = audit_spacing([page], source_sha256=digest)
        indexed: dict[tuple, tuple[int, float]] = {}
        for item in audit["findings"]:
            if item.get("category") not in _LAYOUT_CATS:
                continue
            key = _finding_identity(item)
            rank = _SEVERITY_RANK.get(str(item.get("severity")), 2)
            magnitude = _finding_magnitude(item)
            old = indexed.get(key, (rank, magnitude))
            # Never let a duplicate with a lower magnitude hide a regression.
            indexed[key] = (min(rank, old[0]), max(magnitude, old[1]))
        return indexed

    def overflow(rect: dict, width: float, height: float) -> tuple[float, ...]:
        return (max(0., -rect["x"]), max(0., -rect["y"]),
                max(0., rect["x"] + rect["width"] - width),
                max(0., rect["y"] + rect["height"] - height))

    try:
        if not touched_pages or not bound():
            raise ValueError("missing or stale baseline/candidate source binding")
        def measured(path: str | Path) -> dict[str, dict]:
            report = read_report_files(Path(path))
            # Refuse unreadable/missing visuals rather than comparing two
            # equally incomplete inventories as if they were complete.
            if any(issue["rule"] in {
                "report_unreadable", "page_doc_missing", "page_doc_unreadable",
                "visual_doc_missing", "visual_doc_unreadable", "visual_group_invalid",
                "unsupported_schema",
            } for issue in report["issues"]):
                raise ValueError("incomplete PBIR page/visual inventory")
            return {p["page"]: p for p in composition_facts(report)}

        before, after = measured(baseline), measured(candidate)
        if before.keys() != after.keys() or not touched_pages <= before.keys():
            raise ValueError("page identities changed or touched page is absent")
        regressions: list[dict[str, Any]] = []
        # Read all pages: source geometry changes on an allegedly untouched
        # page must never escape the guard. Compare only changed/touched pages.
        for pid in sorted(before):
            a, b = before[pid], after[pid]
            if (a["width"], a["height"]) != (b["width"], b["height"]):
                raise ValueError("page canvas changed")
            if pid not in touched_pages and a == b:
                continue
            width, height = a["width"], a["height"]
            if not (_finite(width) and _finite(height) and width > 0 and height > 0):
                raise ValueError("invalid page canvas")
            old, new = geometry(a), geometry(b)
            if old.keys() != new.keys():
                raise ValueError("visible visual identities changed")
            result["pages_checked"].append(pid)
            for vid, rect in new.items():
                prev = old[vid]
                if any(y > x + _EPS for x, y in zip(
                        overflow(prev, width, height), overflow(rect, width, height), strict=True)):
                    regressions.append({"page": pid, "visuals": [vid], "kind": "canvas_overflow"})
                for axis, minimum in (("width", MIN_VISUAL_WIDTH), ("height", MIN_VISUAL_HEIGHT)):
                    if rect[axis] < prev[axis] - _EPS and rect[axis] < minimum:
                        regressions.append({"page": pid, "visuals": [vid], "kind": "minimum_" + axis})
            ids = sorted(new)
            changed = {vid for vid in ids if old[vid] != new[vid]}
            for vid in sorted(changed):
                for other in ids:
                    if other == vid or (other in changed and other < vid):
                        continue
                    if _overlap_area(new[vid], new[other]) > _overlap_area(old[vid], old[other]) + _EPS:
                        regressions.append({"page": pid, "visuals": [vid, other], "kind": "overlap"})
            before_map, after_map = findings(a, baseline_sha256), findings(b, candidate_sha256)
            for key, (rank, magnitude) in after_map.items():
                previous = before_map.get(key)
                if previous is None or rank < previous[0] or magnitude > previous[1] + _EPS:
                    regressions.append({"page": pid, "kind": "spacing_defect", "identity": key})
        if not bound():
            raise ValueError("source changed during layout comparison")
        result["regressions"] = regressions
        result["status"] = "fail" if regressions else "pass"
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        result["reason"] = str(exc)
    return result
