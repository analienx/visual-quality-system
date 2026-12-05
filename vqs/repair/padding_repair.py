"""Native explicit container padding proposals for the design workflow.

Use observed same-type peer styles, not invented theme defaults. Padding
and geometry share a single source-bound plan. No rendering claim is made.
"""
from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path
from typing import Any

from ..pbir import read_report_files, source_digest
from ..visual.composition import composition_facts
from ..visual.spacing_audit import _audit_composition, _load_tmdl_measure_formats
from .recipes import PADDING_NATIVE_TYPES, PADDING_SIDES, RecipeError, bind_operation, padding_values
from .spacing_repair import (
    _build_spacing_plan_from_audit,
    _compare_layout_maps,
    _finding_map,
    _finite,
    _inner_space_regressions,
    _invariants_hold,
    _layout_findings,
    _layout_improves,
    _rect,
)

_LAYOUT = frozenset({"outer_layout", "internal_padding"})
_PADDING_FINDINGS = frozenset({"peer_padding_inconsistency", "zero_framed_padding"})


def _frame(doc):
    vco = doc["visual"].get("visualContainerObjects", {})
    # Exact declared frame style, not an inference about inherited defaults.
    return tuple(vco.get(key) for key in ("background", "border", "dropShadow"))


def _comparable(a, b):
    ap, av, ad, _ = a
    bp, bv, bd, _ = b
    if (ad["visual"]["visualType"] != bd["visual"]["visualType"]
            or _frame(ad) != _frame(bd)):
        return False
    ar, br = _rect(av.get("position")), _rect(bv.get("position"))
    if ar is None or br is None:
        return False
    if any(min(ar[d], br[d]) < .75 * max(ar[d], br[d])
           for d in ("width", "height")):
        return False
    # Across pages only use the same template slot, not arbitrary charts.
    return ap == bp or all(abs(ar[d] - br[d]) <= 8 for d in ("x", "y"))


def _target(row, cohort):
    values = tuple(row[3][side] for side in PADDING_SIDES)
    peers = [r for r in cohort if _comparable(row, r)]
    # A complete local peer cohort is stronger evidence than copies of
    # a template slot on other pages. Duplicated outliers must not cancel
    # the majority within each page. Cross-page slots help only when the
    # local cohort is too small to establish an independent majority.
    local = [r for r in peers if r[0] == row[0]]
    if len(local) >= 3:
        peers = local
    counts = Counter(tuple(r[3][s] for s in PADDING_SIDES) for r in peers)
    if not counts:
        return None
    target, count = counts.most_common(1)[0]
    if target == values or count < 2 or count * 2 <= len(peers):
        return None
    # Do not manufacture a zero-padding style on another framed visual.
    if any(v == 0 for v in target):
        return None
    return dict(zip(PADDING_SIDES, target, strict=True))


def _operations(pid, vid, doc, target, position):
    """Check each ordered literal replacement against original and trial state."""
    old = padding_values(doc)
    if old is None:
        return []
    rel = f"definition/pages/{pid}/visuals/{vid}/visual.json"
    evolving = copy.deepcopy(doc)
    evolving["position"] = position
    operations = []
    # Reductions before increases prevent an unnecessary intermediate squeeze.
    for side in sorted(PADDING_SIDES, key=lambda s: (target[s] - old[s], s)):
        if target[side] == old[side]:
            continue
        path = ["visual", "visualContainerObjects", "padding", 0, "properties",
                side, "expr", "Literal", "Value"]
        op = {"type": "container.padding.set", "selector": {"page": pid, "visual": vid},
              "path": path, "old": f"{old[side]}D", "value": f"{target[side]}D",
              "basis": "advisory", "writes": [rel],
              "reason": "Match observed majority padding of comparable native peer containers"}
        # Metadata compiler binds every op to the original; executor binds
        # sequentially against the current candidate. Both must be feasible.
        bind_operation(op, doc)
        bind_operation(op, evolving)
        evolving["visual"]["visualContainerObjects"]["padding"][0]["properties"][side]["expr"]["Literal"]["Value"] = op["value"]
        operations.append(op)
    return operations


def _extend_plan(pages, documents, built, formats):
    sha = built["source_sha256"]
    result = copy.deepcopy(built)
    ops = result["plan"]["operations"]
    geometry = list(ops)
    cohort = []
    for page in pages:
        for v in page["visuals"]:
            doc = documents.get((page["page"], v["visual"]))
            values = padding_values(doc)
            if values is not None and not v.get("parent_group") and not v.get("geometry_error"):
                cohort.append((page["page"], v, doc, values))
    added = []
    page_deltas: dict[str, int] = {}

    def audit(page):
        return [f for f in _audit_composition([page], sha, formats)["findings"]
                if f["category"] in _LAYOUT]

    for page in pages:
        pid = page["page"]
        # Group-local geometry requires a separate transform proof. Do not
        # extrapolate ungrouped container changes into that coordinate system.
        if any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"]):
            continue
        current = copy.deepcopy(page)
        by_id = {v["visual"]: v for v in current["visuals"]}
        for op in geometry:
            if op["selector"]["page"] == pid:
                by_id[op["selector"]["visual"]]["position"][op["path"][-1]] = op["value"]
        before = audit(current)
        affected = {vid for f in before if f["subtype"] in _PADDING_FINDINGS
                    for vid in [f.get("visual_id"), *f.get("related_visuals", [])]}
        if not affected:
            continue
        trial = copy.deepcopy(current)
        trial_by_id = {v["visual"]: v for v in trial["visuals"]}
        batch = []
        for row in cohort:
            p, v, doc, _ = row
            vid = v["visual"]
            if p != pid or vid not in affected:
                continue
            target = _target(row, cohort)
            if target is None:
                continue
            try:
                new_ops = _operations(pid, vid, doc, target, by_id[vid]["position"])
            except RecipeError:
                continue
            if new_ops:
                batch.extend(new_ops)
                trial_by_id[vid]["padding"] = dict(target)
        if not batch:
            continue
        after = audit(trial)
        # A padding batch must improve the whole page, not merely normalize
        # one declared side at the cost of a new source finding elsewhere.
        coords = {v["visual"]: _rect(v.get("position")) for v in current["visuals"]}
        if any(r is None for r in coords.values()):
            continue
        if _inner_space_regressions(current, trial, coords, coords):
            continue
        ok, _ = _compare_layout_maps(_finding_map(before), _finding_map(after), require_strict=True)
        if not ok:
            continue
        added.extend(batch)
        page_deltas[pid] = len(after) - len(before)
    if added:
        # Keep the already-proven geometry-only result for the narrow
        # metadata-refusal fallback. Never execute a partial padding batch.
        result["geometry_fallback"] = {
            "operation_count": len(geometry),
            "verification": copy.deepcopy(result["verification"]),
            "edit_count": len(result["edits"]),
            # Each page batch was checked against its post-geometry layout
            # independently. Removing a whole page batch preserves that proof.
            "page_deltas": page_deltas,
        }
        ops.extend(added)
        result["plan"]["write_targets"] = sorted({target for op in ops for target in op["writes"]})
        verification = result["verification"]
        verification["after_layout_finding_count"] += sum(page_deltas.values())
        verification["no_edits_applied"] = False
        verification["net_improvement_verified"] = True
        verification["advisory_edit_count"] += len(added)
        verification["affected_pages"] = sorted({op["selector"]["page"] for op in ops})
        verification["rendered_verification_status"] = "pending_affected_page_recapture"
        for op in added:
            result["edits"].append({"op": op["type"], "page": op["selector"]["page"],
                                    "visual": op["selector"]["visual"], "path": op["path"],
                                    "old": op["old"], "new": op["value"], "basis": "advisory",
                                    "reason": op["reason"]})
    return result


def _extend_render_trials(pages, documents, built, rendered):
    """Add bounded hypotheses, not claimed rendered or source improvements.

    Consume only the in-process verified QA result. A historical edge-contact
    signal may motivate a reversible experiment, not assert its cause.
    Independent pages with existing source edits take priority.
    """
    if not isinstance(rendered, dict):
        return built
    pixel = rendered.get("pixel_audit")
    coverage = rendered.get("coverage", {})
    if (rendered.get("source_sha256") != built["source_sha256"]
            or not isinstance(pixel, dict)
            or pixel.get("source_sha256") != built["source_sha256"]
            or not isinstance(rendered.get("intersection_audit"), dict)
            or coverage.get("bundle_evidence_mode") != "historical_bundle_only"
            or not {"pixel_quality", "intersection_audit"} <= set(coverage.get("executed_stages", []))):
        return built
    by_page = {p["page"]: p for p in pages}
    busy = set(built["verification"]["affected_pages"])
    additions = []
    edits = []
    trials = []
    # Keep one small experiment per otherwise untouched page, at most eight
    # per invocation. Both sides of an axis or multiple axes are ambiguous.
    for region in pixel["regions"]:
        if len(trials) >= 8:
            break
        if region.get("status") != "review_required":
            continue
        signals = {f.get("kind") for f in region.get("findings", [])}
        if ("edge_clipping_review" not in signals
                or signals & {"broken_or_placeholder_visual_review",
                              "sparse_visual_needs_review", "table_scrollbar_detected_review"}):
            continue
        pid, vid = region["page_id"], region["visual_id"]
        page = by_page.get(pid)
        doc = documents.get((pid, vid))
        sides = region.get("metrics", {}).get("edge_clipping_sides")
        if (page is None or not isinstance(doc, dict)
                or not isinstance(sides, list) or len(sides) != 1
                or sides[0] not in PADDING_SIDES):
            continue
        kind = str(doc.get("visual", {}).get("visualType", "")).casefold()
        if (kind not in PADDING_NATIVE_TYPES or kind == "slicer"
                or kind != str(region.get("visual_type", "")).casefold()):
            continue
        if pid in busy:
            continue
        if (not all(_finite(page.get(d)) and page[d] > 0 for d in ("width", "height"))
                or any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"])):
            continue
        # A visible intersection may be the source of the apparent clipped
        # edge. Do not treat this as a container capacity problem.
        if any(i.get("page_id") == pid and i.get("classification") == "rendered_occlusion_suspect"
               and vid in (i.get("from_visual_id"), i.get("to_visual_id"))
               for i in rendered["intersection_audit"].get("intersections", [])):
            continue
        coords = {v["visual"]: _rect(v.get("position")) for v in page["visuals"]}
        if (vid not in coords or any(r is None for r in coords.values())
                or len(coords) != len(page["visuals"]) or len(coords) > 64):
            continue
        side = sides[0]
        axis, dim = ("x", "width") if side in ("left", "right") else ("y", "height")
        old = coords[vid]
        if old[dim] < 32:
            continue
        # A fixed PBIR step, not a purported measurement of clipped content.
        # Try the larger bounded step first, then a smaller one if necessary.
        for amount in (8, 4):
            trial = copy.deepcopy(coords)
            rect = trial[vid]
            rect[dim] = old[dim] + amount
            keys = [dim]
            if side in ("left", "top"):
                rect[axis] = old[axis] - amount
                keys.insert(0, axis)
            if not _invariants_hold(coords, trial, page["width"], page["height"])[0]:
                continue
            if not _layout_improves(page, coords, trial)[0]:
                continue
            # Keep source-improvement proof semantics exactly as before.
            # This route is for source-neutral trials only.
            if _finding_map(_layout_findings(page, coords)) != _finding_map(_layout_findings(page, trial)):
                continue
            rel = f"definition/pages/{pid}/visuals/{vid}/visual.json"
            reason = f"Historical {side} edge-contact signal: bounded enlargement trial; render required"
            pending = []
            evolving = copy.deepcopy(doc)
            try:
                for key in keys:
                    op = {"type": "chart.resize" if key == dim else "spacing.adjust",
                          "selector": {"page": pid, "visual": vid},
                          "path": ["position", key], "old": old[key], "value": rect[key],
                          "writes": [rel], "basis": "advisory", "reason": reason}
                    bind_operation(op, evolving, canvas=(page["width"], page["height"]))
                    evolving["position"][key] = rect[key]
                    pending.append(op)
            except RecipeError:
                continue
            additions.extend(pending)
            for op in pending:
                edits.append({"op": op["type"], "page": pid, "visual": vid,
                              "path": op["path"], "old": op["old"], "new": op["value"],
                              "basis": "advisory", "reason": reason})
            trials.append({"page": pid, "visual": vid, "side": side,
                           "growth_pbir": amount, "crop_sha256": region["crop_sha256"],
                           "bundle_sha256": pixel["bundle_sha256"],
                           "status": "render_required"})
            busy.add(pid)
            break
        else:
            built["held"].append({"page": pid, "visual": vid, "subtype": "render_edge_contact",
                                  "reason": "No bounded enlargement preserves whole-page source geometry"})
    if not additions:
        return built

    def update(proof):
        proof["no_edits_applied"] = False
        proof["advisory_edit_count"] += len(additions)
        proof["affected_pages"] = sorted(set(proof["affected_pages"]) | {t["page"] for t in trials})
        proof["rendered_verification_status"] = "pending_affected_page_recapture"
        proof["render_guided_trial_count"] = len(trials)

    # Keep the existing fallback's geometry prefix and per-page padding proof
    # intact. Trials never touch a page already modified by the source plan.
    fallback = built.get("geometry_fallback")
    ops = built["plan"]["operations"]
    if fallback:
        n, m = fallback["operation_count"], fallback["edit_count"]
        ops[n:n] = additions
        built["edits"][m:m] = edits
        fallback["operation_count"] += len(additions)
        fallback["edit_count"] += len(edits)
        update(fallback["verification"])
    else:
        ops.extend(additions)
        built["edits"].extend(edits)
    built["plan"]["write_targets"] = sorted({w for op in ops for w in op["writes"]})
    update(built["verification"])
    built["render_guided_trials"] = trials
    return built


def build_design_plan(report: str | Path, *, _rendered_qa=None) -> dict[str, Any]:
    """Read one composition and propose a combined geometry/padding batch."""
    path = Path(report)
    sha = source_digest(path)
    found = read_report_files(path)
    if any(i["rule"] in {
        "report_unreadable", "page_doc_missing", "page_doc_unreadable",
        "visual_doc_missing", "visual_doc_unreadable", "visual_group_invalid",
        "unsupported_schema",
    } for i in found["issues"]) or not found["pages"]:
        raise ValueError("incomplete PBIR page or visual inventory")
    pages = composition_facts(found)
    formats = _load_tmdl_measure_formats(path)
    audit = _audit_composition(pages, sha, formats)
    built = _build_spacing_plan_from_audit(pages, audit)
    result = _extend_plan(pages, found["visuals"], built, formats)
    result = _extend_render_trials(pages, found["visuals"], result, _rendered_qa)
    if source_digest(path) != sha:
        raise ValueError("report source changed during design planning")
    return result
