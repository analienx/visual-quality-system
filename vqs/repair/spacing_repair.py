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
from itertools import islice, pairwise
from pathlib import Path
from typing import Any

from ..visual.spacing_audit import (
    _audit_composition,
    _load_tmdl_measure_formats,
    _read_composition,
    _role,
    audit_spacing,
)

_RECT = ("x", "y", "width", "height")
_EPS = 0.01
_LAYOUT_CATS = frozenset({"outer_layout", "internal_padding"})
_SEVERITY_RANK = {"fail": 0, "blocked": 1, "review": 2}
_MULTI_VISUAL_SUBTYPES = frozenset({
    "gutter_inconsistency",
    "visual_group_gutter_inconsistency",
    "peer_size_inconsistency",
    "peer_padding_inconsistency",
})
MIN_VISUAL_WIDTH = 40.0
MIN_VISUAL_HEIGHT = 24.0
# Limit extra search work independently of report size. Existing solver and
# final verification remain the fallback when the optional search is bounded.
_MAX_OPTIMIZER_VISUALS = 64
_MAX_OPTIMIZER_FINDINGS = 128
_MAX_OPTIMIZER_TRIALS = 24
_MAX_OPTIMIZER_ROUNDS = 3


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
    if finding.get("subtype") == "inconsistent_title_font_size":
        actual, mode = meas.get("value"), meas.get("peer_mode")
        if _finite(actual) and _finite(mode):
            return abs(float(actual)-float(mode))
    if finding.get("subtype") == "zero_framed_padding":
        sides = meas.get("zero_sides")
        if isinstance(sides, list):
            return float(len({side for side in sides if isinstance(side, str)}))
    if finding.get("subtype") == "peer_padding_inconsistency":
        values = meas.get("declared_by_visual")
        if isinstance(values, Mapping):
            # Only compare explicitly measured sides; never treat an inherited
            # or unknown value as zero padding.
            rows = [v for v in values.values() if isinstance(v, list) and len(v) == 4]
            spread = 0.0
            for index in range(4):
                nums = [float(row[index]) for row in rows if _finite(row[index])]
                if len(nums) >= 2:
                    spread += max(nums) - min(nums)
            return spread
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


def _preserves_prominence(page: Mapping[str, Any],
                          before: dict[str, dict[str, float]],
                          after: dict[str, dict[str, float]]) -> bool:
    """Preserve a clearly dominant existing data visual, without inferring intent.

    Deliberately conservative for automatic spacing edits only: size is a
    source signal, not proof of the owner's focal visual or analytical story.
    """
    data_ids = [v["visual"] for v in page.get("visuals", [])
                if isinstance(v, Mapping) and v.get("visual") in before
                and _role(v.get("type")) in ("card", "chart", "table")]
    if len(data_ids) < 2:
        return True

    def area(rects: dict, vid: str) -> float:
        return float(rects[vid]["width"]) * float(rects[vid]["height"])

    ordered = sorted(data_ids, key=lambda vid: (-area(before, vid), vid))
    focal, peers = ordered[0], ordered[1:]
    old_area = area(before, focal)
    old_ratio = old_area / max(area(before, vid) for vid in peers)
    if old_ratio < 1.25:
        return True
    new_area = area(after, focal)
    new_ratio = new_area / max(area(after, vid) for vid in peers)
    return new_area >= old_area * .95 and new_ratio >= old_ratio * .95


def _finding_map(findings: list[dict[str, Any]]) -> dict[tuple[Any, ...], tuple[int, float]]:
    indexed: dict[tuple[Any, ...], tuple[int, float]] = {}
    for finding in findings:
        ident = _finding_identity(finding)
        rank = _SEVERITY_RANK.get(str(finding.get("severity") or "review"), 2)
        magnitude = _finding_magnitude(finding)
        prior = indexed.get(ident, (rank, magnitude))
        # Keep the worst rank AND magnitude even when duplicate findings
        # disagree; the last duplicate must never hide a regression.
        indexed[ident] = (min(rank, prior[0]), max(magnitude, prior[1]))
    return indexed


def _inner_deficits(visual: Mapping[str, Any], rect: Mapping[str, float]) -> dict[str, float]:
    """Lower bound on shortage caused by explicitly declared padding.

    Known sides give a lower bound on consumption; unknown sides are not
    asserted to be zero. These are geometry safeguards, not plot measurements.
    """
    padding = visual.get("padding")
    if not isinstance(padding, Mapping) or _role(visual.get("type")) not in ("card", "chart", "table", "slicer"):
        return {}
    result = {}
    for axis, sides, minimum in (
            ("width", ("left", "right"), MIN_VISUAL_WIDTH),
            ("height", ("top", "bottom"), MIN_VISUAL_HEIGHT)):
        known = [float(padding[side]) for side in sides
                 if _finite(padding.get(side)) and padding[side] >= 0]
        if known and sum(known) > 0:
            result[axis] = max(0., minimum + sum(known) - float(rect[axis]))
    return result


def _inner_space_regressions(before_page: Mapping[str, Any], after_page: Mapping[str, Any],
                             before: dict, after: dict) -> list[tuple[str, str]]:
    old_visuals = {v["visual"]: v for v in before_page.get("visuals", []) if v["visual"] in before}
    regressions = []
    for visual in after_page.get("visuals", []):
        vid = visual["visual"]
        if vid not in old_visuals or vid not in after:
            continue
        old = _inner_deficits(old_visuals[vid], before[vid])
        new = _inner_deficits(visual, after[vid])
        for axis, deficit in new.items():
            if deficit > old.get(axis, 0.) + _EPS:
                regressions.append((vid, axis))
    return regressions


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
    if not _preserves_prominence(page, before_coords, trial_coords):
        return False, "repair would flatten existing data-visual prominence"
    cramped = _inner_space_regressions(page, page, before_coords, trial_coords)
    if cramped:
        return False, "repair reduces known remaining inner content space below the minimum: " + str(cramped)
    before_map = _finding_map(_layout_findings(
        page, before_coords, policy=policy, source_sha256=source_sha256))
    after_map = _finding_map(_layout_findings(
        page, trial_coords, policy=policy, source_sha256=source_sha256))
    return _compare_layout_maps(before_map, after_map, require_strict=require_strict)


def _compare_layout_maps(before_map: dict, after_map: dict, *,
                         require_strict: bool = False) -> tuple[bool, str | None]:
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


def _tight_chain_trials(coords: dict[str, dict[str, float]],
                        findings: list[dict[str, Any]],
                        width: float, height: float):
    """Propose complete translations of connected measured tight-gutter chains.

    Keep visual order and dimensions. Each trial fixes the entire chain at
    its largest declared minimum. Anchoring alternatives allow neighbors and
    outer margins to decide whether moving left, right or both is feasible.
    """
    for axis, pos, size, extent in (
            ("horizontal", "x", "width", width), ("vertical", "y", "height", height)):
        edges: dict[tuple[str, str], Fraction] = {}
        graph: dict[str, set[str]] = {}
        for f in findings:
            if f.get("subtype") != "tight_visual_gutter":
                continue
            meas = f.get("measured_discrepancy", {})
            related = f.get("related_visuals", [])
            vid = f.get("visual_id")
            if (meas.get("axis") != axis or not isinstance(related, list)
                    or len(related) != 1 or vid not in coords or related[0] not in coords
                    or not _finite(meas.get("min_gutter_px"))):
                continue
            pair = tuple(sorted((vid, related[0])))
            if pair[0] == pair[1]:
                continue
            limit = Fraction(str(meas["min_gutter_px"]))
            if limit <= 0:
                continue
            edges[pair] = max(edges.get(pair, limit), limit)
            graph.setdefault(pair[0], set()).add(pair[1])
            graph.setdefault(pair[1], set()).add(pair[0])
        unseen = set(graph)
        while unseen:
            stack = [min(unseen)]
            component: set[str] = set()
            while stack:
                node = stack.pop()
                if node in component:
                    continue
                component.add(node)
                stack.extend(sorted(graph[node] - component))
            unseen -= component
            members = sorted(component, key=lambda v: (coords[v][pos], v))
            pairs = [tuple(sorted((a, b))) for a, b in pairwise(members)]
            if (not pairs or not all(pair in edges for pair in pairs)
                    or sum(len(graph[v]) for v in members) != 2 * len(pairs)):
                continue  # not a simple ordered chain
            gap = max(edges[pair] for pair in pairs)
            offsets = [Fraction(0)]
            for vid in members[:-1]:
                offsets.append(offsets[-1] + Fraction(str(coords[vid][size])) + gap)
            span = offsets[-1] + Fraction(str(coords[members[-1]][size]))
            upper = Fraction(str(extent)) - span
            if upper < 0:
                continue
            anchors = sorted(Fraction(str(coords[v][pos])) - delta
                             for v, delta in zip(members, offsets, strict=True))
            # Median minimizes total translation for a fixed-size chain.
            # Try both endpoints too: one may preserve a nearby alignment.
            n = len(anchors)
            options = [((anchors[(n-1)//2] + anchors[n//2]) / 2),
                       anchors[0], anchors[-1], (anchors[0] + anchors[-1]) / 2]
            tried = set()
            for anchor in options:
                anchor = min(max(anchor, Fraction(0)), upper)
                if anchor in tried:
                    continue
                tried.add(anchor)
                trial = copy.deepcopy(coords)
                for vid, offset in zip(members, offsets, strict=True):
                    value = anchor + offset
                    trial[vid][pos] = int(value) if value.denominator == 1 else float(value)
                if trial != coords:
                    yield trial


def _joint_chain_trials(coords: dict[str, dict[str, float]],
                        findings: list[dict[str, Any]],
                        width: float, height: float):
    """Offer synchronized rows/columns before isolated trials.

    A row-only move can introduce column alignment drift, making it
    impossible to find the better grid through monotonic single-row edits.
    Parallel chains with identical source-relative changes can be evaluated
    as one atomic candidate. The same whole-page veto applies to the union.
    """
    raw = list(islice(_tight_chain_trials(coords, findings, width, height),
                      _MAX_OPTIMIZER_TRIALS))
    cohorts: dict[tuple, list[dict[tuple[str, str], float]]] = {}
    for trial in raw:
        delta = {(vid, axis): rect[axis]
                 for vid, rect in trial.items() for axis in ("x", "y")
                 if rect[axis] != coords[vid][axis]}
        pattern = tuple(sorted(
            (axis, coords[vid][axis], coords[vid]["width" if axis == "x" else "height"], value)
            for (vid, axis), value in delta.items()))
        if pattern:
            cohorts.setdefault(pattern, []).append(delta)
    for deltas in cohorts.values():
        combined: dict[tuple[str, str], float] = {}
        conflict = False
        for delta in deltas:
            for key, value in delta.items():
                if key in combined and combined[key] != value:
                    conflict = True
                    break
                combined[key] = value
            if conflict:
                break
        if conflict or len(deltas) < 2 or len(combined) <= max(map(len, deltas)):
            continue
        joint = copy.deepcopy(coords)
        for (vid, axis), value in combined.items():
            joint[vid][axis] = value
        yield joint
    yield from raw


def _optimize_tight_gutters(
    page: dict[str, Any], original: dict[str, dict[str, float]],
    seed: dict[str, dict[str, float]], *,
    policy: Mapping[str, Any] | None, source_sha256: str | None,
) -> dict[str, dict[str, float]]:
    """Bounded search over verified whole-page alternatives, no screenshots.

    Re-audit every accepted state. Compare all trials to the original source,
    never trade a new/worsened defect for a prettier aggregate score.
    """
    visuals = page.get("visuals", [])
    if (len(original) > _MAX_OPTIMIZER_VISUALS or len(original) != len(visuals)
            or any(not isinstance(v, Mapping) or v.get("parent_group")
                   or v.get("is_visual_group")
                   or _role(v.get("type")) in ("decorative", "unknown")
                   for v in visuals)):
        return seed
    width, height = float(page["width"]), float(page["height"])
    baseline = _layout_findings(page, original, policy=policy, source_sha256=source_sha256)
    if (len(baseline) > _MAX_OPTIMIZER_FINDINGS
            or not any(f["subtype"] == "tight_visual_gutter" for f in baseline)):
        return seed
    baseline_map = _finding_map(baseline)
    movable = {v["visual"] for v in visuals
               if _role(v.get("type")) in ("card", "chart", "table")}
    cache: dict[tuple, tuple[list[dict[str, Any]], dict]] = {}
    def signature(coords: dict) -> tuple:
        return tuple((vid, *(coords[vid][key] for key in _RECT)) for vid in sorted(coords))
    cache[signature(original)] = (baseline, baseline_map)

    def score(coords: dict, indexed: dict) -> tuple:
        defects = []
        for rank in (0, 1, 2):
            magnitudes = [m for r, m in indexed.values() if r == rank]
            defects.extend((len(magnitudes), round(sum(magnitudes), 8)))
        deltas = [abs(float(coords[vid][key]) - float(original[vid][key]))
                  for vid in coords for key in _RECT]
        return (*defects, sum(d > _EPS for d in deltas), round(sum(deltas), 8))

    def measure(coords: dict) -> tuple[list[dict[str, Any]], dict]:
        key = signature(coords)
        if key not in cache:
            findings = _layout_findings(page, coords, policy=policy, source_sha256=source_sha256)
            cache[key] = (findings, _finding_map(findings))
        return cache[key]

    best = seed
    best_findings, best_map = measure(seed)
    if (not _compare_layout_maps(baseline_map, best_map)[0]
            or not _invariants_hold(original, seed, width, height)[0]
            or not _preserves_prominence(page, original, seed)
            or _inner_space_regressions(page, page, original, seed)):
        best, best_findings, best_map = original, baseline, baseline_map
    best_score = score(best, best_map)
    trials = 0
    for round_index in range(_MAX_OPTIMIZER_ROUNDS):
        prior = best
        # First pass also explores the unmodified source if the greedy
        # seed consumed slack that could be used by a better batch.
        starts = [(best, best_findings)]
        if round_index == 0 and best != original:
            starts.append((original, baseline))
        for start, findings in starts:
            for trial in _joint_chain_trials(start, findings, width, height):
                if trials >= _MAX_OPTIMIZER_TRIALS:
                    return best
                trials += 1
                if any(trial[vid] != start[vid] for vid in trial.keys() - movable):
                    continue
                if not _invariants_hold(original, trial, width, height)[0]:
                    continue
                if (not _preserves_prominence(page, original, trial)
                        or _inner_space_regressions(page, page, original, trial)):
                    continue
                measured, indexed = measure(trial)
                if not _compare_layout_maps(baseline_map, indexed, require_strict=True)[0]:
                    continue
                candidate_score = score(trial, indexed)
                if candidate_score < best_score:
                    best, best_findings, best_map, best_score = trial, measured, indexed, candidate_score
        if best == prior:
            break
    return best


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
        if len(original) != len(page.get("visuals", [])):
            held.append({"page": pid, "subtype": "incomplete_geometry",
                         "reason": "automatic repair requires complete unique visual geometry"})
            continue
        updated = copy.deepcopy(original)
        meta = {v["visual"]: v for v in page["visuals"]}
        edge_holds: list[tuple[dict, str, str, str]] = []
        reasons: dict[tuple[str, str], str] = {}
        edit_basis: dict[tuple[str, str], str] = {}

        def _basis_for(finding: Mapping[str, Any]) -> str:
            return (
                "policy_mandated"
                if (finding.get("evidence_basis") == "source_policy_violation"
                    and isinstance(policy, Mapping) and isinstance(source_sha256, str)
                    and len(source_sha256) == 64 and policy.get("source_sha256") == source_sha256)
                else "advisory"
            )

        def _record_basis(
            key: tuple[str, str],
            finding: Mapping[str, Any],
            basis_map: dict[tuple[str, str], str] = edit_basis,
        ) -> None:
            incoming = _basis_for(finding)
            # A coordinate carrying any advisory delta cannot be promoted
            # to policy-mandated just because a later policy translation also
            # changes that coordinate.
            previous = basis_map.get(key)
            basis_map[key] = incoming if previous in (None, incoming) else "advisory"

        # Both ends of a row/column can drift together. A leading-only
        # translation may worsen the trailing edge, and resizing one peer
        # may introduce a size discrepancy. Try one atomic, non-shrinking
        # band envelope before either greedy pass. Use existing edges only.
        if len(original) <= _MAX_OPTIMIZER_VISUALS and not any(v.get("parent_group") for v in meta.values()):
            for leading, trailing, axis, dim, orth, orth_dim in (
                ("left", "right", "x", "width", "y", "height"),
                ("top", "bottom", "y", "height", "x", "width"),
            ):
                links: dict[str, set[str]] = {}
                pairs = []
                for f in page_findings:
                    m = f.get("measured_discrepancy")
                    if f.get("subtype") != "edge_alignment_drift" or not isinstance(m, Mapping):
                        continue
                    a, b = m.get("anchor_visual"), f.get("visual_id")
                    if (m.get("edge") not in (leading, trailing)
                            or not isinstance(a, str) or not isinstance(b, str)
                            or a not in original or b not in original
                            or _role(meta[a].get("type")) not in ("card", "chart", "table")
                            or meta[a].get("type") != meta[b].get("type")):
                        continue
                    links.setdefault(a, set()).add(b)
                    links.setdefault(b, set()).add(a)
                    pairs.append((a, b, m["edge"]))
                while links:
                    members: set[str] = set()
                    stack = [min(links)]
                    while stack:
                        vid = stack.pop()
                        if vid in members:
                            continue
                        members.add(vid)
                        stack.extend(sorted(links.pop(vid, ()), reverse=True))
                    if len(members) < 3 or {edge for a, b, edge in pairs if a in members and b in members} != {leading, trailing}:
                        continue
                    # A band is a set of side-by-side peers, not a nested,
                    # overlapping or wrapped grid. Check the entire band.
                    ordered = sorted(members, key=lambda v: (updated[v][orth], v))
                    if any(updated[a][orth] + updated[a][orth_dim] > updated[b][orth] + _EPS
                           for a, b in pairwise(ordered)):
                        continue
                    starts = [float(updated[v][axis]) for v in ordered]
                    ends = [float(updated[v][axis] + updated[v][dim]) for v in ordered]
                    if (max(starts) - min(starts) > 8.0 or max(ends) - min(ends) > 8.0
                            or max(updated[v][dim] for v in ordered) - min(updated[v][dim] for v in ordered) < _EPS):
                        continue
                    start, end = min(starts), max(ends)
                    # Keep coherent integral edges integral; leave mixed
                    # fractional bounds to the existing conservative solver.
                    if ((not start.is_integer() and any(x.is_integer() for x in starts))
                            or (not end.is_integer() and any(x.is_integer() for x in ends))):
                        continue
                    trial = copy.deepcopy(updated)
                    for v in ordered:
                        trial[v][axis] = _as_type(original[v][axis], start)
                        trial[v][dim] = _as_type(original[v][dim], end - start)
                    if (any(trial[v][dim] < updated[v][dim] - _EPS for v in ordered)
                            or not _invariants_hold(original, trial, float(pw), float(ph))[0]
                            or not _layout_improves(page, updated, trial, policy=policy,
                                                    source_sha256=source_sha256, require_strict=True)[0]):
                        continue
                    for v in ordered:
                        for prop in (axis, dim):
                            if abs(trial[v][prop] - updated[v][prop]) >= _EPS:
                                reasons[(v, prop)] = f"align coupled {leading}/{trailing} edges without shrinking content"
                                edit_basis[(v, prop)] = "advisory"
                    updated = trial

        # First try coupled leading-edge translations on complete ungrouped
        # peer components. Existing integer anchors outrank fractional ones;
        # modal support and minimal movement break ties. Never invent a grid.
        # The existing page-level guard remains the authority, not the score.
        if len(original) <= _MAX_OPTIMIZER_VISUALS and not any(v.get("parent_group") for v in meta.values()):
            for edge, axis in (("left", "x"), ("top", "y")):
                adjacency: dict[str, set[str]] = {}
                for f in page_findings:
                    m = f.get("measured_discrepancy")
                    if not isinstance(m, Mapping):
                        continue
                    a, b = m.get("anchor_visual"), f.get("visual_id")
                    if (f.get("subtype") != "edge_alignment_drift" or m.get("edge") != edge
                            or not isinstance(a, str) or not isinstance(b, str)
                            or a not in original or b not in original
                            or _role(meta[a].get("type")) not in ("card", "chart", "table")
                            or _role(meta[a].get("type")) != _role(meta[b].get("type"))):
                        continue
                    adjacency.setdefault(a, set()).add(b)
                    adjacency.setdefault(b, set()).add(a)
                while adjacency:
                    component: set[str] = set()
                    stack = [min(adjacency)]
                    while stack:
                        vid = stack.pop()
                        if vid in component:
                            continue
                        component.add(vid)
                        stack.extend(sorted(adjacency.pop(vid, ()), reverse=True))
                    if len(component) < 3:
                        continue
                    values = [float(updated[v][axis]) for v in sorted(component)]
                    if max(values) - min(values) > 8.0:
                        continue
                    counts = Counter(values)
                    targets = sorted(counts, key=lambda val: (
                        not val.is_integer(), -counts[val], sum(abs(val-x) for x in values), val))
                    # Try the best few existing anchors only; refuse any
                    # candidate that moves an integer coordinate off-grid.
                    for target in targets[:3]:
                        if not target.is_integer() and any(x.is_integer() for x in values):
                            continue
                        trial = copy.deepcopy(updated)
                        touched = []
                        for v in sorted(component):
                            if abs(float(updated[v][axis]) - target) >= _EPS:
                                trial[v][axis] = _as_type(original[v][axis], target)
                                touched.append(v)
                        if (touched and _invariants_hold(original, trial, float(pw), float(ph))[0]
                                and _layout_improves(page, updated, trial, policy=policy,
                                                     source_sha256=source_sha256, require_strict=True)[0]):
                            updated = trial
                            for v in touched:
                                reasons[(v, axis)] = f"align coupled {edge} edges to existing anchor {target:g}"
                                edit_basis[(v, axis)] = "advisory"
                            break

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
            # Earlier repairs can move the anchor. Never snap to stale
            # coordinates from the initial audit or reintroduce a fixed drift.
            anchor = meas.get("anchor_visual")
            if anchor not in updated or anchor == vid:
                continue
            start_axis, dim = ("x", "width") if edge in ("left", "right") else ("y", "height")
            trailing = edge in ("right", "bottom")
            def edge_value(rect: Mapping[str, float], start: str = start_axis,
                           size: str = dim, end: bool = trailing) -> float:
                return float(rect[start]) + (float(rect[size]) if end else 0.)
            anchor_px = edge_value(updated[anchor])
            target_px = edge_value(updated[vid])
            if abs(anchor_px - target_px) < _EPS:
                continue
            # Audit orientation is deterministic but is not repair authority.
            # Prefer an existing integral edge over a fractional edge.
            if not float(anchor_px).is_integer() and float(target_px).is_integer():
                vid, anchor = anchor, vid
                anchor_px, target_px = target_px, anchor_px
            # For aligned same-type peers, prefer expanding the smaller
            # trailing edge over shrinking the larger. No new query/format
            # changes; the whole-page proof must still strictly improve.
            if (trailing
                    and abs(updated[anchor][start_axis] - updated[vid][start_axis]) < _EPS
                    and str(meta[anchor].get("type")).casefold() == str(meta[vid].get("type")).casefold()
                    and _role(meta[vid].get("type")) in ("card", "chart", "table")
                    and meta[anchor].get("parent_group") == meta[vid].get("parent_group")):
                # Grow the complete matching peer set, not just one pair.
                # Otherwise growing one of three equal small peers would
                # introduce a new edge finding and force an avoidable shrink.
                low, high = sorted((anchor_px, target_px))
                growth = copy.deepcopy(updated)
                touched = []
                orth = "y" if start_axis == "x" else "x"
                orth_size = "height" if orth == "y" else "width"
                for peer in sorted(updated):
                    if (str(meta[peer].get("type")).casefold() != str(meta[vid].get("type")).casefold()
                            or meta[peer].get("parent_group") != meta[vid].get("parent_group")
                            or abs(updated[peer][start_axis] - updated[vid][start_axis]) >= _EPS
                            or abs(edge_value(updated[peer]) - low) >= _EPS):
                        continue
                    if peer not in (vid, anchor) and any(
                        updated[peer][orth] < updated[other][orth] + updated[other][orth_size]
                        and updated[other][orth] < updated[peer][orth] + updated[peer][orth_size]
                        for other in (vid, anchor)):
                        continue
                    if float(edge_value(updated[peer])).is_integer() and not float(high).is_integer():
                        touched = []
                        break
                    growth[peer][dim] = _as_type(original[peer][dim], high - growth[peer][start_axis])
                    touched.append(peer)
                if (touched and _invariants_hold(original, growth, float(pw), float(ph))[0]
                        and _layout_improves(page, updated, growth, policy=policy,
                                             source_sha256=source_sha256, require_strict=True)[0]):
                    updated = growth
                    for peer in touched:
                        reasons[(peer, dim)] = f"expand peer {edge} edge without shrinking content"
                        # The policy may require alignment, but it does not
                        # dictate this particular growth or choice of peers.
                        edit_basis[(peer, dim)] = "advisory"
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
                    reasons[(vid, ax)] = f"snap {edge} edge drift to {anchor}"
                    _record_basis((vid, ax), f)
            else:
                item = {"page": pid, "visual": vid, "subtype": "edge_alignment_drift", "reason": why}
                held.append(item)
                edge_holds.append((item, vid, anchor, edge))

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
            modal = counts.most_common(1)[0][0] if counts.most_common(1)[0][1] > 1 else min(counts)
            # Same native type peers: try growing the smaller container first.
            # This keeps existing content space if the page has room. Do not
            # make unlike visual types equally prominent by default.
            kinds = {str(v.get("type")).casefold() for v in page["visuals"]
                     if v["visual"] in peer_ids}
            targets = list(dict.fromkeys([max(counts), modal])) if len(kinds) == 1 else [modal]
            failures = []
            for target_val in targets:
                trial = copy.deepcopy(updated)
                touched = []
                for v in peer_ids:
                    if abs(float(trial[v][dim]) - target_val) > _EPS:
                        trial[v][dim] = _as_type(original[v][dim], target_val)
                        touched.append(v)
                if not touched:
                    break
                ok, why = _invariants_hold(original, trial, float(pw), float(ph))
                if ok:
                    ok, why = _layout_improves(
                        page, updated, trial, policy=policy, source_sha256=source_sha256,
                    )
                if ok:
                    updated = trial
                    for v in touched:
                        reasons[(v, dim)] = f"align peer {dim} to {target_val} (preserve content where feasible)"
                        _record_basis((v, dim), f)
                    break
                failures.append(why)
            else:
                held.append({"page": pid, "visuals": peer_ids, "subtype": "peer_size_inconsistency",
                             "reason": "; ".join(str(reason) for reason in failures)})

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
            if any(float(updated[a][pos_key]) + float(updated[a][size_key])
                   > float(updated[b][pos_key]) + _EPS for a, b in pairwise(peer_ids)):
                held.append({"page": pid, "visuals": peer_ids, "subtype": f.get("subtype"),
                             "axis": axis, "reason": "gutter chain is no longer a non-overlapping stack"})
                continue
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
                                key = (vid, axis)
                                previous = reasons.get(key)
                                reason = "translate page to satisfy explicit margin policy"
                                reasons[key] = f"{previous}; {reason}" if previous else reason
                                _record_basis(key, margin_findings[0])
                    updated = trial
                else:
                    held.append({"page": pid, "subtype": "page_margin_policy", "reason": why})
            else:
                held.append({"page": pid, "subtype": "page_margin_policy", "reason": why})

        # 5. Try coordinated, size-preserving translations of tight chains.
        # These are advisory candidate choices even when they satisfy an
        # explicit minimum: the policy does not dictate this exact movement.
        optimized = _optimize_tight_gutters(
            page, original, updated, policy=policy, source_sha256=source_sha256)
        if optimized != updated:
            for vid, rect in optimized.items():
                for axis in _RECT:
                    key = (vid, axis)
                    if rect[axis] == original[vid][axis]:
                        reasons.pop(key, None)
                        edit_basis.pop(key, None)
                    elif rect[axis] != updated[vid][axis]:
                        reasons[key] = "optimize measured tight-gutter chain as a page batch"
                        edit_basis[key] = "advisory"
            updated = optimized

        # Final page-level objective improvement gate (F09 + R07).
        if any(original[vid][ax] != updated[vid][ax] for (vid, ax) in reasons):
            improved, why = _layout_improves(
                page, original, updated, policy=policy, source_sha256=source_sha256,
                require_strict=True,
            )
            if not improved:
                held.append({"page": pid, "subtype": "page_net_improvement", "reason": why})
                continue

        # A later safe operation may have resolved a rejected edge snap.
        # Remove only the exact resolved hold, only after final page proof,
        # and only on ungrouped pages (group translation can still be pruned).
        if edge_holds and not any(v.get("parent_group") for v in meta.values()):
            resolved = set()
            for item, vid, anchor, edge in edge_holds:
                axis, dim = ("x", "width") if edge in ("left", "right") else ("y", "height")
                a, b = updated[vid][axis], updated[anchor][axis]
                if edge in ("right", "bottom"):
                    a += updated[vid][dim]
                    b += updated[anchor][dim]
                if abs(a - b) < _EPS:
                    resolved.add(id(item))
            held[:] = [item for item in held if id(item) not in resolved]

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
    from ..pbir import source_digest

    report_path = Path(report)
    digest = source_digest(report_path)
    pages = _read_composition(report_path)
    audit = _audit_composition(
        pages, digest, _load_tmdl_measure_formats(report_path), policy=policy,
    )
    result = _build_spacing_plan_from_audit(pages, audit, policy=policy)
    if source_digest(report_path) != digest:
        raise ValueError("report source changed during spacing repair planning")
    return result


def _build_spacing_plan_from_audit(
    pages: list[dict[str, Any]],
    audit: dict[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure solver over the current caller-owned source facts, not an authority API."""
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
        before_by_id = _finding_map(before_layout)
        after_by_id = _finding_map(after_layout)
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
        return _finding_map([item for item in audit["findings"]
                             if item.get("category") in _LAYOUT_CATS])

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
            if not _preserves_prominence(a, old, new):
                regressions.append({"page": pid, "kind": "data_visual_prominence"})
            for vid, axis in _inner_space_regressions(a, b, old, new):
                regressions.append({"page": pid, "visuals": [vid], "kind": "minimum_inner_" + axis})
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
