"""Conservative candidate selection for design review, not release acceptance.

Internal policy shared by rendered comparisons. The public comparison verdict
and evidence contract remain unchanged. No writes or provider calls.
"""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any

from ..capture_plan import (
    _normalize_readiness,
    _validate_fingerprint_chain,
    compute_page_fingerprints,
    is_link_or_junction,
    validate_page_provenance,
)
from ..evidence import digest
from ..pbir import read_report_files, source_inventory
from ..repair.recipes import PADDING_NATIVE_TYPES, PADDING_SIDES
from ..repair.spacing_repair import compare_candidate_layout
from .composition import _default_properties

# Only existing unconditional native presentation properties. A new selector,
# expression, property, visibility, query, sort, filter or binding is not
# classified as design-only. Unknown visual types need owner/agent review.
_STYLES = {
    "title": {"fontSize": "size", "fontFamily": "font", "fontColor": "color",
              "alignment": "alignment"},
    "background": {"color": "color", "transparency": "percent"},
    "border": {"color": "color", "width": "border", "radius": "padding"},
    "padding": {side: "padding" for side in PADDING_SIDES},
}
_LIMITS = {"size": (6, 96), "percent": (0, 100), "border": (0, 16), "padding": (0, 64)}


def _literal(slot: Any, kind: str) -> bool:
    if kind == "color":
        if not isinstance(slot, dict) or set(slot) != {"solid"}:
            return False
        solid = slot["solid"]
        if not isinstance(solid, dict) or set(solid) != {"color"}:
            return False
        slot = solid["color"]
    for key in ("expr", "Literal", "Value"):
        if not isinstance(slot, dict) or set(slot) != {key}:
            return False
        slot = slot[key]
    if not isinstance(slot, str):
        return False
    if kind == "color":
        return re.fullmatch(r"'#[0-9A-Fa-f]{6}'", slot) is not None
    if kind == "font":
        return re.fullmatch(r"'[^'\r\n\x00-\x1f]{1,80}'", slot) is not None
    if kind == "alignment":
        return slot in ("'left'", "'center'", "'right'")
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})D", slot):
        return False
    lo, hi = _LIMITS[kind]
    return lo <= int(slot[:-1]) <= hi


def _presentation_only(before: dict, after: dict) -> bool:
    a, b = copy.deepcopy(before), copy.deepcopy(after)
    if a == b:
        return True
    if any(d.get("parentGroupName") or d.get("isHidden") for d in (a, b)):
        return False
    kinds = [d.get("visual", {}).get("visualType") for d in (a, b)]
    if not isinstance(kinds[0], str) or kinds[0] != kinds[1]:
        return False
    if kinds[0].casefold() not in PADDING_NATIVE_TYPES:
        # The source planner also moves data-free visuals (textbox, shape,
        # image). Only x/y/width/height may differ; a query- or filter-bound
        # non-native visual can change what it shows when resized.
        if any(d.get("filterConfig") or not isinstance(d.get("visual"), dict)
               or d["visual"].get("query") or d["visual"].get("filterConfig") for d in (a, b)):
            return False
        p, q = (d.get("position") for d in (a, b))
        if not isinstance(p, dict) or not isinstance(q, dict):
            return False
        for axis in ("x", "y", "width", "height"):
            x, y = p.get(axis), q.get(axis)
            if x == y:
                continue
            if (not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))
                    or (axis in ("width", "height") and min(x, y) <= 0)):
                return False
            p[axis] = y
        return a == b
    for axis in ("x", "y", "width", "height"):
        p, q = (d.get("position", {}) for d in (a, b))
        x, y = p.get(axis), q.get(axis)
        if x == y:
            continue
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y)):
            return False
        if axis in ("width", "height") and min(x, y) <= 0:
            return False
        p[axis] = q[axis]
    left, right = (d["visual"].get("visualContainerObjects") for d in (a, b))
    for group, properties in _STYLES.items():
        p, q = _default_properties(left, group), _default_properties(right, group)
        if p is None or q is None:
            continue
        for key, kind in properties.items():
            if p.get(key) == q.get(key) and (key in p)==(key in q):
                continue
            # A creative author may explicitly set or remove a known
            # presentation literal in an existing default group. Inherited
            # appearance is not known, but analytical meaning is unchanged;
            # actual visual benefit still requires rendering.
            if (key in p and not _literal(p[key],kind)) or (key in q and not _literal(q[key],kind)):
                return False
            if key in q:
                p[key] = q[key]
            else:
                p.pop(key,None)
    return a == b


def _protected_visual_change(before: dict, after: dict) -> bool:
    # Do not characterize every unrecognized styling declaration as a
    # semantic regression. Known protected fields are different from
    # unknown source scope, which needs focused agent/owner inspection.
    for key in ("name","isHidden","parentGroupName","filterConfig","query","visualGroup"):
        if before.get(key)!=after.get(key):
            return True
    a,b = before.get("visual",{}),after.get("visual",{})
    return any(a.get(k)!=b.get(k) for k in (
        "visualType","query","filterConfig","sortDefinition","drillFilterOtherVisuals",
        "visualInteractions","hasDefaultSort"))



def _contained_tree(root: Path) -> bool:
    resolved = root.resolve(strict=True)
    return not any(is_link_or_junction(p) for p in (root, *root.parents)) and all(
        not is_link_or_junction(p) and p.resolve().is_relative_to(resolved)
        for p in root.rglob("*"))


def source_scope(base: Path, candidate: Path, base_sha: str, cand_sha: str) -> dict:
    """Derive affected pages and semantic protection from actual PBIR bytes."""
    result = {"status": "unknown", "pages": [], "visuals": [], "reason": "source scope unavailable"}
    try:
        if base.resolve() == candidate.resolve() or not all(_contained_tree(p) for p in (base, candidate)):
            return result
        inventories = [source_inventory(p) for p in (base, candidate)]
        if [v["digest"] for v in inventories] != [base_sha, cand_sha]:
            return result
        if any(v["issues"] or not v["model_dir"] or not v["model_files"] for v in inventories):
            result["reason"] = "referenced model source not established"
            return result
        model_roots = [Path(v["model_dir"]) for v in inventories]
        if not all(_contained_tree(p) for p in model_roots):
            return result
        model_files = [set(v["model_files"]) for v in inventories]
        if model_files[0] != model_files[1] or any(
                digest(model_roots[0]/rel) != digest(model_roots[1]/rel) for rel in model_files[0]):
            return {**result, "status": "protected_change", "reason": "semantic model source changed"}
        reports = [read_report_files(p) for p in (base, candidate)]
        if any(r["report"] is None or any(i["rule"] in {
                "report_unreadable", "page_doc_missing", "page_doc_unreadable",
                "visual_doc_missing", "visual_doc_unreadable", "visual_group_invalid",
                "unsupported_schema"} for i in r["issues"]) for r in reports):
            return result
        files = [{k: v for k,v in r["files"].items() if ".pbi" not in Path(k).parts}
                 for r in reports]
        if any(v is None for inventory in files for v in inventory.values()):
            return result
        if files[0].keys() != files[1].keys():
            return {**result, "status": "protected_change", "reason": "report file inventory changed"}
        changed = sorted(k for k in files[0] if files[0][k] != files[1][k])
        visual_paths = {f"definition/pages/{p}/visuals/{v}/visual.json": (p,v)
                        for p,v in reports[0]["visuals"]}
        for rel in changed:
            if rel not in visual_paths:
                return {**result, "status": "protected_change", "reason": "non-visual report source changed"}
            key = visual_paths[rel]
            if key not in reports[1]["visuals"]:
                return {**result, "status":"protected_change", "reason":"visual identity changed"}
            one,two = (r["visuals"][key] for r in reports)
            if not _presentation_only(one,two):
                if _protected_visual_change(one,two):
                    return {**result, "status":"protected_change", "reason":"protected semantic or visibility change"}
                return {**result, "status":"unclassified_change",
                        "reason":"visual change outside measured presentation scope; inspect before choosing"}
            if one != two:
                result["visuals"].append(key)
        result["pages"] = sorted({p for p,_ in result["visuals"]})
        if not result["pages"]:
            return {**result, "status": "no_design_change", "reason": "no measured presentation change"}
        guard = compare_candidate_layout(base, candidate, baseline_sha256=base_sha,
                                         candidate_sha256=cand_sha, touched_pages=set(result["pages"]))
        if guard["status"] != "pass":
            return {**result, "status": "regression" if guard["status"]=="fail" else "unknown",
                    "reason": "whole-page source geometry guard " + guard["status"]}
        if [source_inventory(p)["digest"] for p in (base,candidate)] != [base_sha,cand_sha]:
            return {**result, "status": "unknown", "reason": "source changed during classification"}
        return {**result, "status": "presentation_only", "reason": "model and protected PBIR preserved"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, ArithmeticError):
        return result


def controlled_context(base: dict, candidate: dict, pages: list[str], touched: set[str],
                       *, reports: tuple[Path, Path],
                       allow_fresh_measured_canvas=False, owned_candidate=False, owned_baseline=False,
                       parent_bundle_dirs=None, bundle_dirs=None) -> bool:
    """Consistent existing snapshot/default-state receipts, NOT answer parity."""
    contexts = []
    try:
        for i, (manifest, report) in enumerate(zip((base, candidate), reports, strict=True)):
            fp = manifest["page_fingerprints"]
            problems, _, snapshot, attested, viewport = _validate_fingerprint_chain(
                fp, expected_pages=pages, manifest_source_sha256=manifest["source_sha256"])
            if problems or not attested or not snapshot:
                return False
            if not viewport and (not allow_fresh_measured_canvas or not all(
                    manifest["page_provenance"][p]["origin"]=="fresh_capture" for p in pages)):
                return False
            carried = any(p.get("origin")=="carried_verified" for p in manifest["page_provenance"].values())
            if carried:
                if fp["data_snapshot_attestation"]["method"]=="dax-model-table-checksums-v1":
                    from ..capture_plan import _table_snapshot_reusable_pages
                    eligible = _table_snapshot_reusable_pages(report)
                    if any(item.get("origin")=="carried_verified" and page not in eligible
                           for page,item in manifest["page_provenance"].items()):
                        return False
                # A manifest alone is not lineage authority. Verify the
                # exact bundle against the current report and actual parents.
                if bundle_dirs is None or parent_bundle_dirs is None:
                    return False
                from ..evidence import digest
                from ..review.bundle import verify
                root = Path(bundle_dirs[i])
                parents = [str(p) for p in parent_bundle_dirs if Path(p).resolve()!=root.resolve()]
                manifest_path = root/"capture-manifest.json"
                before = digest(manifest_path)
                authority = verify(str(root),report=str(report),parent_bundle_dirs=parents)
                import json
                if (authority["lineage_status"]!="parent_bundle_verified"
                        or json.loads(manifest_path.read_text(encoding="utf-8-sig"))!=manifest
                        or digest(manifest_path)!=before):
                    return False
            if validate_page_provenance(manifest["page_provenance"], expected_pages=pages,
                                        page_images=manifest["page_images"], files=manifest["files"],
                                        page_fingerprints=fp, manifest_source_sha256=manifest["source_sha256"]):
                return False
            ctx = fp["runtime_context"]
            desktop = manifest["desktop"]
            # Bind the receipt's source hashes to current PBIR/model bytes.
            # Do NOT pass its snapshot back as trusted live modeling.
            actual = compute_page_fingerprints(report)
            if (actual["source_sha256"]!=manifest["source_sha256"]
                    or actual["global_source_sha256"]!=fp["global_source_sha256"]
                    or actual["page_local_sha256"]!=fp["page_local_sha256"]):
                return False
            readiness = dict(manifest["data_readiness"])
            readiness["scope_echo"] = readiness.get("scope")
            normalized = _normalize_readiness(readiness)
            # Empty scope and None both mean the producer did not supply
            # detailed scope. They are not independent answer parity.
            claimed = copy.deepcopy(ctx["readiness"])
            if not isinstance(claimed,dict) or not isinstance(normalized,dict):
                return False
            if not claimed.get("scope_echo") and not normalized.get("scope_echo"):
                claimed["scope_echo"] = normalized["scope_echo"] = None
            if claimed != normalized:
                return False
            att = fp["data_snapshot_attestation"]
            if (ctx["state"]!="default" or ctx["interactions"]!=[]
                    or manifest["state"]!="default" or manifest["interactions_applied"]!=[]
                    or (desktop["save_state"]["reported_unsaved"] is not False
                        and not ((owned_candidate if i==1 else owned_baseline)
                                 and desktop["save_state"].get("policy")=="run-owned-candidate"
                                 and desktop["save_state"]["reported_unsaved"] is True))
                    or desktop["pid"]!=att["desktop_pid"]
                    or ctx["data_snapshot_method"]!=att["method"] or ctx["data_snapshot_model"]!=att["model"]
                    or (ctx["readiness"].get("scope_echo") or {}).get("model")!=att["model"]
                    or not isinstance(ctx["desktop_version"],str) or not ctx["desktop_version"]
                    or not isinstance(ctx["bridge_version"],list) or not ctx["bridge_version"]
                    or ctx["scale"]!=desktop["scale"]
                    or ctx["desktop_version"]!=desktop["desktop_version"]
                    or ctx["bridge_version"]!=desktop["bridge_version"]
                    or (i==1 and not all(manifest["page_provenance"][p]["origin"]=="fresh_capture" for p in touched))):
                return False
            contexts.append(ctx)
        if contexts[0]!=contexts[1]:
            return False
        # Carried untouched pages may be ignored ONLY if the exact baseline
        # image bytes and source/state fingerprint are identical. No new
        # lineage authority is inferred from a raw manifest.
        for p in set(pages)-touched:
            if (any(m["page_provenance"][p]["origin"]=="carried_verified" for m in (base,candidate))
                    and (base["page_fingerprints"]["pages"][p]!=candidate["page_fingerprints"]["pages"][p]
                         or base["files"][base["page_images"][p]]!=candidate["files"][candidate["page_images"][p]])):
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def select_candidate(scope: dict, pages: list[dict], observations: list[dict], controlled: bool,
                     *, source_improved=False) -> dict:
    """Choose the next review action; never grant acceptance or promotion."""
    def action(name, reason):
        return {"action":name,"reason":reason}
    if scope["status"] in ("protected_change", "regression"):
        return action("retain_baseline", scope["reason"])
    if scope["status"]!="presentation_only":
        return action("hold_candidate", scope["reason"])
    if not controlled:
        return action("hold_candidate", "data/default-state comparison receipts incomplete or inconsistent")
    return select_observed_candidate(scope, pages, observations, source_improved=source_improved)


def select_observed_candidate(scope: dict, pages: list[dict], observations: list[dict],
                              *, source_improved=False) -> dict:
    """Rank observed pixels only; caller separately establishes authority."""
    def action(name, reason):
        return {"action":name,"reason":reason}
    if scope["status"] in ("protected_change", "regression"):
        return action("retain_baseline", scope["reason"])
    if scope["status"]!="presentation_only" or not pages:
        return action("hold_candidate", "presentation scope or page evidence incomplete")
    if any(p["pixels_unexplained"] for p in pages):
        return action("retain_baseline", "unexplained rendered differences; inspect before retrying")
    if not any(p["pixels_changed"] for p in pages):
        return action("stop_no_visible_effect", "identical rendered canvases; no further blind resize trial")
    regressed = [o for o in observations if o.get("new",0) or o.get("worsened",0)]
    if regressed:
        first = regressed[0]
        kinds = sorted({c["kind"] for c in first.get("signals", [])
                        if c["change"] in ("new","worsened")})
        # Identifiers already present in the existing comparison result;
        # do not repeat arbitrary report text or paths in the summary.
        from ..compact_result import _displayable
        label = f"{first['page']}/{first['visual']}"
        detail = (f" at {label}" if len(label)<=160 and _displayable(label.replace("/"," ")) else "")
        if kinds:
            detail += " (" + ", ".join(kinds[:3]) + ")"
        return action("retain_baseline", "new or worsened measured visual defect"+detail)
    # unchanged_within_tolerance exists only for UNEDITED visuals (compare.py).
    measured = {(o["page"],o["visual"]) for o in observations
                if o["status"] in ("measured","unchanged","unchanged_within_tolerance")}
    # An edited visual on a pixel-identical page has an observed no-effect,
    # but must not be used to claim a quality improvement on another page.
    identical_pages = {p["page"] for p in pages if not p["pixels_changed"]}
    required = {tuple(v) for v in scope["visuals"] if v[0] not in identical_pages}
    if not required<=measured or any(o["status"]=="unmeasured" for o in observations):
        return action("hold_candidate", "affected visual coverage incomplete")
    if any(o.get("cleared",0) or o.get("reduced",0) for o in observations):
        return action("prefer_candidate_for_review", "measured defects reduced without observed regression")
    if source_improved:
        return action("prefer_candidate_for_review", "source design defects reduced without observed rendered regression")
    return action("hold_candidate", "pixels changed but measured quality benefit is unproven")


# Minimum rise of the thumb/track ratio that counts as more capacity.
CAPACITY_RATIO_STEP = 0.02


def _ratio(thumb):
    return thumb.get("thumb_track_ratio") if isinstance(thumb, dict) else None


def trial_target_outcomes(targets: list[dict], observations: list[dict]) -> list[dict]:
    """Did each render-guided trial improve its OWN declared defect?

    Positive evidence only, from both frames of this comparison measured the
    same way: an absent detection is never an improvement, an unrelated
    cleared signal never stands in, and anything malformed is unproven.
    """
    from .compare import DESKTOP_PLACEMENT_PX

    def key(item):
        ids = (item.get("page"), item.get("visual")) if isinstance(item, dict) else ()
        return ids if len(ids) == 2 and all(type(v) is str for v in ids) else None

    by_visual = {key(o): o for o in observations if key(o) is not None}
    outcomes = []
    for trial in targets:
        target = trial.get("target") if isinstance(trial, dict) else None
        obs = by_visual.get(key(trial)) if key(trial) is not None else None
        out = {"page": trial.get("page") if isinstance(trial, dict) else None,
               "visual": trial.get("visual") if isinstance(trial, dict) else None,
               "target": target, "improved": False}
        if not isinstance(target, dict) or not isinstance(obs, dict) or obs.get("status") != "measured":
            out["reason"] = "target not measured in both frames"
        elif target.get("kind") == "edge_contact" and target.get("side") in ("top", "right", "bottom", "left"):
            side = target["side"]
            before, after = (obs[k].get(side) if isinstance(obs.get(k), dict) else None
                             for k in ("insets_px_before", "insets_px_after"))
            if type(before) is int and type(after) is int:
                # Growth within Desktop's placement slack is jitter, not repair.
                grew = after - before > DESKTOP_PLACEMENT_PX
                out.update(before_px=before, after_px=after, improved=grew)
                out["reason"] = "inset grew" if grew else "inset did not grow beyond placement slack"
            else:
                out["reason"] = "inset not measured on the target side in both frames"
        elif target.get("kind") == "table_capacity" and target.get("axis") == "vertical":
            before, after = obs.get("table_scroll_thumb_before"), obs.get("table_scroll_thumb_after")
            gaps = [obs[k].get("bottom") if isinstance(obs.get(k), dict) else None
                    for k in ("insets_px_before", "insets_px_after")]
            if type(_ratio(before)) not in (int, float):
                out["reason"] = "no measured thumb before the trial"
            elif after is not None:
                if type(_ratio(after)) not in (int, float):
                    out["reason"] = "after-trial thumb malformed"
                else:
                    gain = _ratio(after) - _ratio(before)
                    out.update(ratio_before=_ratio(before), ratio_after=_ratio(after),
                               improved=gain >= CAPACITY_RATIO_STEP)
                    out["reason"] = "thumb/track ratio rose" if out["improved"] else "ratio did not rise"
            elif all(type(g) is int for g in gaps) and gaps[1] - gaps[0] > DESKTOP_PLACEMENT_PX:
                # No thumb AND content now ends above the bottom border.
                out.update(ratio_before=_ratio(before), bottom_gap_px=gaps, improved=True,
                           reason="no thumb and measured bottom gap grew")
            else:
                out["reason"] = "no thumb detected but no positive evidence the rows fit"
        else:
            out["reason"] = "unsupported target"
        outcomes.append(out)
    return outcomes
