"""Native explicit container padding proposals for the design workflow.

Use observed same-type peer styles, not invented theme defaults. Padding
and geometry share a single source-bound plan. No rendering claim is made.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..pbir import read_report_files, source_digest
from ..visual.composition import _default_literal_slot, _default_properties, composition_facts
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
_TITLE_FINDING = "inconsistent_title_font_size"


def _title_findings(findings):
    return [f for f in findings if f.get("subtype") == _TITLE_FINDING]


def _title_style(doc, visual):
    if (not isinstance(doc, dict) or visual.get("parent_group")
            or visual.get("geometry_error") or visual.get("title_shown") is not True):
        return None
    native = doc.get("visual", {})
    if str(native.get("visualType", "")).casefold() not in PADDING_NATIVE_TYPES:
        return None
    vco = native.get("visualContainerObjects")
    props = _default_properties(vco, "title")
    size = _default_literal_slot(vco, "title", "fontSize")
    text = _default_literal_slot(vco, "title", "text")
    if props is None or size is None or text is None:
        return None
    raw = size["expr"]["Literal"]["Value"]
    label = visual.get("title_text")
    if (not isinstance(raw, str) or not re.fullmatch(r"[1-9][0-9]?D", raw)
            or not 10 <= int(raw[:-1]) <= 24
            or not isinstance(label, str) or not label.strip()
            or any(ord(c) < 32 for c in label)):
        return None
    # Match the entire declared title style except the literal text and
    # size. Do not equate missing styles with effective inherited styles.
    if (_default_literal_slot(vco, "title", "fontFamily") is None
            or not isinstance(visual.get("title_font_family"), str)
            or not visual["title_font_family"].strip()):
        return None
    return (raw, {k: v for k,v in props.items() if k not in ("text","fontSize")}, label)


def _title_repairs(page, documents, findings, policy):
    """Bounded same-page title normalization, not a rendered-fit claim."""
    pid = page["page"]
    if "typography.explicit_title_scale" in policy.get("exceptions", []):
        return []
    focal = policy.get("focal_visual_id")
    targets = {f["visual_id"]:f["measured_discrepancy"].get("peer_mode")
               for f in _title_findings(findings)}
    if not targets:
        return []
    candidates = []
    for v in page["visuals"]:
        vid = v["visual"]
        doc = documents.get((pid, vid))
        rect = _rect(v.get("position"))
        style = _title_style(doc,v)
        if vid != focal and rect is not None and style is not None:
            candidates.append((v,doc,rect,style))
    operations = []
    for v,doc,rect,style in candidates:
        vid = v["visual"]
        if vid not in targets:
            continue
        old, signature, label = style
        peers = [(int(s[0][:-1])) for pv,pdoc,pr,s in candidates
                 if pv.get("type")==v.get("type") and s[1]==signature
                 and _frame(pdoc)==_frame(doc)
                 and all(min(rect[d],pr[d]) >= .9*max(rect[d],pr[d])
                         for d in ("width","height"))]
        counts = Counter(peers)
        if len(peers)<3:
            continue
        target,n = counts.most_common(1)[0]
        prior=int(old[:-1])
        if (target != targets[vid] or target==prior or n<2 or n*3<len(peers)*2
                or abs(target-prior)>3 or max(target,prior)>1.25*min(target,prior)):
            continue
        if target>prior:
            # Unknown padding cannot establish available inner space. This
            # conservative text-capacity heuristic is only a trial filter.
            pad = v.get("padding")
            if not isinstance(pad,dict) or not all(_finite(pad.get(side)) for side in PADDING_SIDES):
                continue
            if (len(label)*target*4/3 > rect["width"]-pad["left"]-pad["right"]-12
                    or target*4/3+24 > rect["height"]-pad["top"]-pad["bottom"]):
                continue
        rel=f"definition/pages/{pid}/visuals/{vid}/visual.json"
        op={"type":"typography.size","selector":{"page":pid,"visual":vid},
            "path":["visual","visualContainerObjects","title",0,"properties",
                    "fontSize","expr","Literal","Value"],
            "old":old,"value":f"{target}D","basis":"advisory","writes":[rel],
            "reason":"Match explicit title size of comparable native peers; verify rendered fit"}
        try:
            bind_operation(op,doc)
        except RecipeError:
            continue
        operations.append(op)
    return operations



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


def _extend_plan(pages, documents, built, formats, intent=None):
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
    title_deltas: dict[str, int] = {}
    padding_pages = []
    title_before = len(_title_findings(built["audit"]["findings"]))
    policies = {p["page_id"]:p for p in (intent or {}).get("pages", [])}

    def audit(page):
        return _audit_composition([page], sha, formats)["findings"]

    def layout(findings):
        return [f for f in findings if f["category"] in _LAYOUT]

    for page in pages:
        pid = page["page"]
        # Group-local geometry requires a separate transform proof.
        if any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"]):
            continue
        current = copy.deepcopy(page)
        by_id = {v["visual"]: v for v in current["visuals"]}
        for op in geometry:
            if op["selector"]["page"] == pid:
                by_id[op["selector"]["visual"]]["position"][op["path"][-1]] = op["value"]
        initial = audit(current)
        before = layout(initial)
        current_findings = initial
        affected = {vid for f in before if f["subtype"] in _PADDING_FINDINGS
                    for vid in [f.get("visual_id"), *f.get("related_visuals", [])]}
        batch = []
        if affected:
            trial = copy.deepcopy(current)
            trial_by_id = {v["visual"]: v for v in trial["visuals"]}
            padding_ops = []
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
                    padding_ops.extend(new_ops)
                    trial_by_id[vid]["padding"] = dict(target)
            if padding_ops:
                trial_findings = audit(trial)
                after = layout(trial_findings)
                coords = {v["visual"]: _rect(v.get("position")) for v in current["visuals"]}
                if (all(r is not None for r in coords.values())
                        and not _inner_space_regressions(current, trial, coords, coords)
                        and _compare_layout_maps(_finding_map(before), _finding_map(after), require_strict=True)[0]):
                    current = trial
                    current_findings = trial_findings
                    batch.extend(padding_ops)
                    padding_pages.append(pid)
        # Title changes are evaluated on the post-geometry/padding page.
        # Both formatting families form a single page-local atomic batch.
        pre_title = current_findings
        title_ops = _title_repairs(current, documents, pre_title, policies.get(pid, {}))
        if title_ops:
            trial = copy.deepcopy(current)
            by_id = {v["visual"]:v for v in trial["visuals"]}
            for op in title_ops:
                by_id[op["selector"]["visual"]]["title_font_size"] = float(op["value"][:-1])
            after_title = audit(trial)
            delta = len(_title_findings(after_title))-len(_title_findings(pre_title))
            if (delta < 0 and _compare_layout_maps(_finding_map(pre_title),
                                                  _finding_map(after_title), require_strict=True)[0]
                    and _finding_map(layout(pre_title)) == _finding_map(layout(after_title))):
                current = trial
                current_findings = after_title
                batch.extend(title_ops)
                title_deltas[pid] = delta
        if batch:
            added.extend(batch)
            page_deltas[pid] = len(layout(current_findings)) - len(before)
    if added:
        # Keep the independently proven geometry prefix. Refusal of one
        # formatting operation discards that page's entire formatting batch.
        result["geometry_fallback"] = {
            "operation_count": len(geometry),
            "verification": copy.deepcopy(result["verification"]),
            "edit_count": len(result["edits"]),
            "page_deltas": page_deltas,
            "padding_pages": padding_pages,
            "title_page_deltas": title_deltas,
            "title_finding_before": title_before,
        }
        ops.extend(added)
        result["plan"]["write_targets"] = sorted({target for op in ops for target in op["writes"]})
        verification = result["verification"]
        verification["after_layout_finding_count"] += sum(page_deltas.values())
        verification["no_edits_applied"] = False
        verification["net_improvement_verified"] = bool(verification["net_improvement_verified"] or padding_pages)
        if title_deltas:
            verification.update(title_finding_before=title_before,
                                title_finding_after=title_before+sum(title_deltas.values()),
                                title_improvement_verified=True)
        verification["advisory_edit_count"] += len(added)
        verification["affected_pages"] = sorted({op["selector"]["page"] for op in ops})
        verification["rendered_verification_status"] = "pending_affected_page_recapture"
        for op in added:
            result["edits"].append({"op": op["type"], "page": op["selector"]["page"],
                                    "visual": op["selector"]["visual"], "path": op["path"],
                                    "old": op["old"], "new": op["value"], "basis": "advisory",
                                    "reason": op["reason"]})
    return result


def _render_trial_targets(report):
    """Cheap source eligibility for a possible render-only native repair."""
    from ..visual.spacing_audit import _read_composition
    for page in _read_composition(report):
        if any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"]):
            continue
        if not 0<len(page["visuals"])<=64:
            continue
        for v in page["visuals"]:
            kind=str(v.get("type","")).casefold()
            pos=_rect(v.get("position"))
            if (kind in PADDING_NATIVE_TYPES and kind!="slicer" and pos is not None
                    and min(pos["width"],pos["height"])>=32):
                return True
    return False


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
        side = sides[0]
        reason = f"Historical {side} edge-contact signal: bounded enlargement trial; render required"
        if _bounded_trial(page, doc, pid, vid, side, reason, additions, edits, trials, built,
                          {"crop_sha256": region["crop_sha256"], "bundle_sha256": pixel["bundle_sha256"]}):
            busy.add(pid)
    return _merge_trials(built, additions, edits, trials)


def _bounded_trial(page, doc, pid, vid, side, reason, additions, edits, trials, built, evidence,
                   amounts=(8, 4), subtype="render_edge_contact"):
    """One reversible enlargement on the given side, or a held reason."""
    coords = {v["visual"]: _rect(v.get("position")) for v in page["visuals"]}
    if (vid not in coords or any(r is None for r in coords.values())
            or len(coords) != len(page["visuals"]) or len(coords) > 64):
        return False
    axis, dim = ("x", "width") if side in ("left", "right") else ("y", "height")
    old = coords[vid]
    if old[dim] < 32:
        return False
    # Edge contact: a fixed PBIR step, not a measurement of clipped content
    # (larger first). Capacity: one measured amount.
    for amount in amounts:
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
        # The defect this trial must measurably improve to be preferred.
        target = ({"kind": "table_capacity", "axis": "vertical"} if subtype == "render_table_capacity"
                  else {"kind": "edge_contact", "side": side})
        trials.append({"page": pid, "visual": vid, "side": side, "target": target,
                       "growth_pbir": amount, **evidence, "status": "render_required"})
        return True
    built["held"].append({"page": pid, "visual": vid, "subtype": subtype,
                          "reason": "No bounded enlargement preserves whole-page source geometry"})
    return False


# Initial thresholds in capture pixels. Calibrate per visual type from the
# inset distributions real observations produce; record calibrated values.
EDGE_CONTACT_PX = 1
TIGHT_PADDING_PX = 2
CONTENT_MARGIN_PX = 12
PREDICTED_DELTA_TOLERANCE_PX = 2
_PLOT_TYPES = frozenset({
    "clusteredcolumnchart", "clusteredbarchart", "columnchart", "barchart",
    "linechart", "areachart", "stackedcolumnchart", "stackedbarchart",
    "shapemap", "azuremap", "map", "filledmap"})
_SPACING_ACTIONS = {
    "edge_contact": "bounded_enlargement_trial",
    "padding_tight": "review_peer_padding",
    "renderer_or_content_margin": "hold_not_container_padding",
    "plot_area_margin": "hold_not_settable_in_pbir",
    "renderer_padding_not_effective": "hold_no_further_padding_ops",
    "title_body_gap": "advisory_review",
    "table_capacity_overflow": "measured_enlargement_trial",
    "table_capacity_advisory": "advisory_review",
    "table_horizontal_overflow": "advisory_review",
}

# Trial only near-fitting tables: estimated thumb/track ratio >= this. It is
# a scrollbar estimate, not a row count; below it the overflow is advisory
# (no automatic trial), which says nothing about designer intent.
CAPACITY_MIN_THUMB_TRACK_RATIO = 0.75
# Report px added past the measured need: one partial row of rounding.
CAPACITY_SLACK_PBIR = 4


def _table_capacity(obs):
    """(page, visual, thumb, crop_scale, horizontal, basis) from one observation, or None."""
    if not isinstance(obs, dict):
        return None
    if obs.get("status") == "measured":
        thumb, crop = obs.get("table_scroll_thumb_after"), obs.get("crop_scale")
        signals = [(c.get("kind"), c.get("scope")) for c in obs.get("signals") or ()
                   if isinstance(c, dict) and c.get("after") is not None]
        basis = "measured_after"
    elif obs.get("status") in ("unchanged", "unchanged_within_tolerance"):
        res = obs.get("residual")
        if not (isinstance(res, dict) and res.get("status") == "measured"):
            return None
        thumb, crop = res.get("table_scroll_thumb"), res.get("crop_scale")
        signals = [(c.get("kind"), c.get("scope")) for c in res.get("signals") or () if isinstance(c, dict)]
        basis = "single_frame_residual"
    else:
        return None
    horizontal = ("table_scrollbar_detected_review", "horizontal") in signals
    if thumb is None and not horizontal:
        return None
    if thumb is not None and not (
            isinstance(thumb, dict) and all(type(thumb.get(k)) is int for k in ("top", "track_bottom"))
            and type(thumb.get("thumb_track_ratio")) in (int, float) and 0 < thumb["thumb_track_ratio"] < 1
            and thumb["track_bottom"] > thumb["top"]):
        return None
    if not (isinstance(crop, list) and len(crop) == 2
            and all(type(v) in (int, float) and 0 < v <= 8 for v in crop)):
        return None
    return obs.get("page"), obs.get("visual"), thumb, crop, horizontal, basis


def _int_px(value):
    return value if type(value) is int and 0 <= value < 100000 else None


def classify_rendered_spacing(observations, documents, scale, operations=()):
    """Explain each measured rendered side; pixel foreground is not padding.

    Pure function over existing per-visual observation metrics, declared PBIR
    padding and visual type. Distinguishes edge contact, binding container
    padding, renderer/content whitespace, unsettable plot-area margin and the
    title-to-body gap. External spacing stays PBIR-geometry based. A padding
    op whose observed inset delta misses its prediction marks the visual not
    effective. Malformed records yield no class and no action.
    """
    if (not isinstance(observations, list) or type(scale) not in (int, float)
            or not 0 < scale <= 4 or not isinstance(documents, dict)):
        return []
    predicted = {}
    for op in operations if isinstance(operations, (list, tuple)) else ():
        try:
            if (op["type"] == "container.padding.set" and op["path"][-1] in PADDING_SIDES
                    and type(op["old"]) is int and type(op["value"]) is int):
                key = (op["selector"]["page"], op["selector"]["visual"], op["path"][-1])
                predicted[key] = op["value"] - op["old"]
        except (KeyError, TypeError, IndexError):
            continue
    items = []
    for obs in observations:
        if not isinstance(obs, dict):
            continue
        basis = None
        if obs.get("status") in ("unchanged", "unchanged_within_tolerance"):
            # Pre-existing defects of a preserved crop, inspected once on the
            # selected candidate's own frame; there is no delta to check.
            res = obs.get("residual")
            if not (isinstance(res, dict) and res.get("status") == "measured"
                    and isinstance(res.get("insets_px"), dict)):
                continue
            obs = {"page": obs.get("page"), "visual": obs.get("visual"),
                   "insets_px_after": res["insets_px"], "crop_scale": res.get("crop_scale")}
            basis = "single_frame_residual"
        elif obs.get("status") != "measured":
            continue
        pid, vid, after = obs.get("page"), obs.get("visual"), obs.get("insets_px_after")
        doc = documents.get((pid, vid))
        if not isinstance(pid, str) or not isinstance(vid, str) or not isinstance(after, dict):
            continue
        kind = str(doc.get("visual", {}).get("visualType", "")).casefold() if isinstance(doc, dict) else ""
        declared = padding_values(doc) if isinstance(doc, dict) else None
        delta = obs.get("insets_delta_px") if isinstance(obs.get("insets_delta_px"), dict) else {}
        # Insets are in the crops' own screenshot px; the capture's nominal
        # scale differs from them (Desktop 2.159 Manufacturing: 2 vs 2.30).
        crop = obs.get("crop_scale")
        if crop is not None and not (isinstance(crop, list) and len(crop) == 2
                                     and all(type(v) in (int, float) and 0 < v <= 8 for v in crop)):
            continue
        for side in PADDING_SIDES:
            inset = _int_px(after.get(side))
            if inset is None:
                continue
            item = {"page": pid, "visual": vid, "side": side, "px": inset}
            if basis:
                item["basis"] = basis
            side_scale = scale if crop is None else crop[0 if side in ("left", "right") else 1]
            want = predicted.get((pid, vid, side))
            want = None if want is None else want * side_scale
            got = delta.get(side)
            if want is not None and type(got) is int and abs(got - want) > PREDICTED_DELTA_TOLERANCE_PX:
                item.update(cls="renderer_padding_not_effective", predicted_px=want, observed_delta_px=got)
            elif inset <= EDGE_CONTACT_PX:
                item["cls"] = "edge_contact"
            elif declared is not None:
                excess = inset - declared[side] * side_scale
                item["declared_px"] = round(declared[side] * side_scale, 2)
                if excess <= TIGHT_PADDING_PX:
                    item["cls"] = "padding_tight"
                elif excess > CONTENT_MARGIN_PX:
                    item["cls"] = "plot_area_margin" if kind in _PLOT_TYPES else "renderer_or_content_margin"
                else:
                    continue
            else:
                continue
            item["action"] = _SPACING_ACTIONS[item["cls"]]
            items.append(item)
        gap = _int_px(obs.get("title_body_gap_px_after"))
        if gap is not None:
            items.append({"page": pid, "visual": vid, "side": "title", "px": gap,
                          "cls": "title_body_gap", "action": _SPACING_ACTIONS["title_body_gap"]})
    return items


def _extend_observed_trials(pages, documents, built, spacing):
    """Edge contact seen on the selected candidate's own affected-page pixels.

    Partial observations carry no full QA, so this is their only pixel route
    into the continuation. One contacted side per visual, never a visual whose
    own padding proved ineffective, never one that overlaps a neighbour (the
    contact could be occlusion). At most eight trials; busy pages skipped.
    """
    if not isinstance(spacing, dict) or spacing.get("source_sha256") != built["source_sha256"]:
        return built
    items = classify_rendered_spacing(spacing.get("observations"), documents,
                                      spacing.get("scale"), spacing.get("operations", ()))
    built["rendered_spacing"] = items
    stuck = {(i["page"], i["visual"]) for i in items if i["cls"] == "renderer_padding_not_effective"}
    contact = {}
    for item in items:
        if item["cls"] == "edge_contact":
            contact.setdefault((item["page"], item["visual"]), []).append(item["side"])
    by_page = {p["page"]: p for p in pages}
    busy = set(built["verification"]["affected_pages"])
    additions, edits, trials = [], [], []
    for (pid, vid), sides in sorted(contact.items()):
        page, doc = by_page.get(pid), documents.get((pid, vid))
        if (len(trials) >= 8 or len(sides) != 1 or (pid, vid) in stuck or pid in busy
                or page is None or not isinstance(doc, dict)):
            continue
        kind = str(doc.get("visual", {}).get("visualType", "")).casefold()
        if kind not in PADDING_NATIVE_TYPES or kind == "slicer":
            continue
        if (not all(_finite(page.get(d)) and page[d] > 0 for d in ("width", "height"))
                or any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"])):
            continue
        rects = {v["visual"]: _rect(v.get("position")) for v in page["visuals"]}
        own = rects.get(vid)
        if own is None or any(
                r is not None and other != vid
                and r["x"] < own["x"] + own["width"] and own["x"] < r["x"] + r["width"]
                and r["y"] < own["y"] + own["height"] and own["y"] < r["y"] + r["height"]
                for other, r in rects.items()):
            continue
        reason = (f"Observed {sides[0]} edge contact on the selected candidate: "
                  "bounded enlargement trial; render required")
        if _bounded_trial(page, doc, pid, vid, sides[0], reason, additions, edits, trials, built,
                          {"observation_sha256": spacing.get("observation_sha256")}):
            busy.add(pid)
    for obs in spacing.get("observations") or ():
        found = _table_capacity(obs)
        if found is None:
            continue
        pid, vid, thumb, crop, horizontal, basis = found
        page, doc = by_page.get(pid), documents.get((pid, vid))
        if page is None or not isinstance(doc, dict):
            continue
        kind = str(doc.get("visual", {}).get("visualType", "")).casefold()
        if kind not in ("tableex", "table", "matrix", "pivottable"):
            continue
        base = {"page": pid, "visual": vid, "basis": basis}
        if horizontal:
            # Columns autosize: a wider box need not clear it. Report only.
            items.append({**base, "side": "right", "px": None, "cls": "table_horizontal_overflow",
                          "action": _SPACING_ACTIONS["table_horizontal_overflow"]})
        if thumb is None:
            continue
        fraction = thumb["thumb_track_ratio"]
        track = thumb["track_bottom"] - thumb["top"] + 1
        need_px = track * (1 / fraction - 1)
        item = {**base, "side": "bottom", "px": round(need_px), "thumb_track_ratio": fraction}
        if fraction < CAPACITY_MIN_THUMB_TRACK_RATIO:
            items.append({**item, "cls": "table_capacity_advisory",
                          "action": _SPACING_ACTIONS["table_capacity_advisory"]})
            continue
        items.append({**item, "cls": "table_capacity_overflow",
                      "action": _SPACING_ACTIONS["table_capacity_overflow"]})
        if len(trials) >= 8 or pid in busy or (pid, vid) in stuck or (
                not all(_finite(page.get(d)) and page[d] > 0 for d in ("width", "height"))
                or any(v.get("parent_group") or v.get("geometry_error") for v in page["visuals"])):
            continue
        amount = -(-need_px // crop[1]) + CAPACITY_SLACK_PBIR  # ceil, report px
        reason = (f"Observed vertical scroll, estimated thumb/track ratio {fraction:.0%}: "
                  f"measured +{int(amount)} px height trial; render required")
        if _bounded_trial(page, doc, pid, vid, "bottom", reason, additions, edits, trials, built,
                          {"observation_sha256": spacing.get("observation_sha256"),
                           "thumb_track_ratio": fraction, "basis": basis},
                          amounts=(int(amount),), subtype="render_table_capacity"):
            busy.add(pid)
    return _merge_trials(built, additions, edits, trials)


def _merge_trials(built, additions, edits, trials):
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


def build_design_plan(report: str | Path, *, _rendered_qa=None, _intent_contract=None,
                      _rendered_spacing=None) -> dict[str, Any]:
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
    if _intent_contract is not None and _intent_contract.get("source_sha256") != sha:
        raise ValueError("title repair intent is stale")
    result = _extend_plan(pages, found["visuals"], built, formats, _intent_contract)
    result = _extend_render_trials(pages, found["visuals"], result, _rendered_qa)
    if _rendered_spacing is not None and not result.get("render_guided_trials"):
        result = _extend_observed_trials(pages, found["visuals"], result, _rendered_spacing)
    if source_digest(path) != sha:
        raise ValueError("report source changed during design planning")
    return result
