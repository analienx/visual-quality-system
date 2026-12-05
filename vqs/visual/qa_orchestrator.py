"""Coordinated intelligent Visual QA orchestrator (capture once, analyze many ways).

Connects all VQS v0.4.0 analysis stages behind one fail-closed entry point so
CLI, MCP, and Python callers never have to manually stitch together six modules:
1. Change-impact capture planning (``vqs.capture_plan.plan_capture``)
2. Deterministic G0 spacing, grid, design-system & source-fidelity audit
   (``vqs.visual.spacing_audit.audit_report_spacing``)
3. Verified PBIR-crop Pixel QA v2 (``vqs.visual.pixel_quality.audit_regions``)
   when a verified bundle is supplied
4. Intersection-only occlusion audit (``vqs.visual.pixel_quality.audit_intersections``)
   binding ``layout_graph`` z-order, transparency, containment, and rendered pixels
5. Slicer/bookmark state regression diff (``vqs.visual.state_diff.diff_visual_states``)
   when before/after state crops are supplied
6. Deterministic suspect routing (``vqs.visual.risk.route_suspects``)
7. Targeted AI specialists with actual-model review-cache deduplication
   (``vqs.review.cache.ReviewDeduplicationCache`` + ``AdaptiveVisualReviewPort``)
8. Unified finding deduplication (``vqs.review.findings.unify_findings``)
9. Objectively verified candidate-only spacing repair plan
   (``vqs.repair.spacing_repair.build_spacing_plan``)

Missing or uncalibrated stages are ALWAYS surfaced explicitly in ``coverage``;
missing evidence is never classified as clean visual acceptance.
"""
from __future__ import annotations

import copy
import json
import tempfile
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..capture_plan import plan_capture, verify_capture_receipt
from ..evidence import _decode_png, _unfilter_scanlines
from ..pbir import source_digest
from ..repair.spacing_repair import _build_spacing_plan_from_audit
from ..review.adaptive_port import AdaptiveVisualReviewPort
from ..review.bundle import verify as verify_bundle
from ..review.cache import ReviewDeduplicationCache
from ..review.findings import unify_findings
from ..review.port import ReviewError, validate_observations
from .layout_graph import page_graph
from .pixel_quality import audit_intersections, audit_regions
from .regions import RegionError, build_regions
from .risk import route_suspects
from .spacing_audit import _audit_composition, _load_tmdl_measure_formats, _read_composition
from .state_diff import diff_visual_states

SCHEMA = "vqs.visual-qa-run/1"


def _scale_box(rect: Mapping[str, Any], sx: Fraction, sy: Fraction, max_w: int, max_h: int) -> list[int]:
    x0 = max(0, min(max_w, int(Fraction(str(rect["x"])) * sx)))
    y0 = max(0, min(max_h, int(Fraction(str(rect["y"])) * sy)))
    x1 = max(x0, min(max_w, int((Fraction(str(rect["x"])) + Fraction(str(rect["width"]))) * sx)))
    y1 = max(y0, min(max_h, int((Fraction(str(rect["y"])) + Fraction(str(rect["height"]))) * sy)))
    return [x0, y0, x1, y1]


def _run_bundle_intersection_audit(
    pages: list[dict[str, Any]],
    bundle_dir: Path,
    authority: Mapping[str, Any],
) -> dict[str, Any]:
    """Audit intersections against the same source-bound composition used by spacing."""
    comp_by_page = {
        page["page"]: {v["visual"]: v for v in page["visuals"]}
        for page in pages
    }
    inv_path = bundle_dir / "inventory.json"
    inventory = json.loads(inv_path.read_text(encoding="utf-8-sig"))
    all_records: list[dict[str, Any]] = []
    review_images = authority.get("review_images", {})

    for page in inventory.get("pages", []):
        page_id = page.get("id")
        if not isinstance(page_id, str) or page_id not in review_images:
            continue
        graph = page_graph(page)
        intersect_edges = [
            e for e in graph["edges"] if e.get("relation") == "bounding_boxes_intersect"
        ]
        if not intersect_edges:
            continue
        nodes = {n["visual_id"]: n for n in graph["nodes"]}
        comp_visuals = comp_by_page.get(page_id, {})
        img_info = review_images[page_id]
        img_path = bundle_dir / img_info["image"]
        width, height, channels, png = _decode_png(img_path)
        raw = _unfilter_scanlines(width, channels, png)
        cw, ch = page["canvas"]
        sx = Fraction(width, cw)
        sy = Fraction(height, ch)

        descriptors: list[dict[str, Any]] = []
        for edge in intersect_edges:
            fid = edge["from_visual_id"]
            tid = edge["to_visual_id"]
            fnode = nodes.get(fid, {})
            tnode = nodes.get(tid, {})
            fcomp = comp_visuals.get(fid, {})
            tcomp = comp_visuals.get(tid, {})
            descriptors.append({
                "page_id": page_id,
                "from_visual_id": fid,
                "to_visual_id": tid,
                "from_visual_type": fnode.get("visual_type"),
                "to_visual_type": tnode.get("visual_type"),
                "from_z_order": fnode.get("z_order"),
                "to_z_order": tnode.get("z_order"),
                "layering": edge.get("layering"),
                "from_transparency": fcomp.get("background_transparency"),
                "to_transparency": tcomp.get("background_transparency"),
                "from_bbox_px": _scale_box(fnode["rect_pbir"], sx, sy, width, height),
                "to_bbox_px": _scale_box(tnode["rect_pbir"], sx, sy, width, height),
                "intersection_bbox_px": _scale_box(edge["intersection_pbir"], sx, sy, width, height),
            })
        page_occ = audit_intersections(raw, width, height, channels, intersections=descriptors)
        all_records.extend(page_occ["intersections"])

    status = (
        "review_required" if any(r.get("severity") == "review" for r in all_records)
        else "unknown" if any(r.get("classification") == "unknown" for r in all_records)
        else "no_occlusion_suspect"
    )
    return {
        "schema": "vqs.intersection-occlusion-audit/1",
        "status": status,
        "intersections": all_records,
    }


def _assess_bundle_runtime_freshness(
    bundle_path: Path,
    authority: Mapping[str, Any],
    capture_plan: Mapping[str, Any],
    *,
    baseline_bundle: str | Path | None,
    requested_viewport: str | None,
    capture_receipt: Any,
    expected_run_id: str | None = None,
    expected_stage: str | None = None,
    expected_manifest_sha256: str | None = None,
    expected_desktop_pid: int | None = None,
) -> tuple[str, list[str]]:
    """Classify bundle runtime freshness via coordinator-trusted capture proof (T01/S02/R05).

    Never accepts a caller boolean flag, plain dict, or self-minted receipt.
    Only an in-process ``CoordinatorCaptureProof`` bound to the coordinator's
    actual capture-stage manifest bytes, PID, run/stage identity, and timestamp
    proves ``current_runtime_fresh``; any other pre-existing bundle is
    ``historical_bundle_only`` unless independently attested live runtime
    fingerprints match.
    """
    manifest_path = bundle_path / "capture-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "historical_bundle_only", ["bundle_manifest_unreadable"]
    if not isinstance(manifest, Mapping):
        return "historical_bundle_only", ["bundle_manifest_malformed"]

    fps = manifest.get("page_fingerprints")
    cal = manifest.get("calibration")
    plan_fps = capture_plan.get("fingerprints") if isinstance(capture_plan.get("fingerprints"), Mapping) else {}
    mismatches: list[str] = []

    if manifest.get("source_sha256") != capture_plan.get("source_sha256"):
        mismatches.append("bundle_source_sha256_mismatch")

    bundle_vp: str | None = None
    if isinstance(fps, Mapping) and isinstance(fps.get("viewport"), str) and fps["viewport"].strip():
        bundle_vp = fps["viewport"].strip()
    elif isinstance(cal, Mapping) and isinstance(cal.get("viewport"), str) and cal["viewport"].strip():
        bundle_vp = cal["viewport"].strip()

    if capture_receipt is not None:
        ok, receipt_problems = verify_capture_receipt(
            capture_receipt,
            bundle_dir=bundle_path,
            authority=authority,
            expected_source_sha256=str(capture_plan.get("source_sha256") or ""),
            expected_run_id=expected_run_id,
            expected_stage=expected_stage,
            expected_manifest_sha256=expected_manifest_sha256,
            expected_desktop_pid=expected_desktop_pid,
        )
        mismatches.extend(receipt_problems)
        if requested_viewport is not None and bundle_vp != requested_viewport.strip():
            mismatches.append("bundle_viewport_mismatch")
        if (capture_plan.get("data_snapshot_proven")
                and isinstance(fps, Mapping)
                and fps.get("data_snapshot_sha256") != plan_fps.get("data_snapshot_sha256")):
            mismatches.append("bundle_data_snapshot_mismatch")
        return ("current_runtime_fresh", []) if (ok and not mismatches) else ("historical_bundle_only", mismatches)

    if not isinstance(fps, Mapping):
        mismatches.append("bundle_missing_page_fingerprints")
    else:
        bundle_attested = fps.get("data_snapshot_attested") is True
        if not bundle_attested or not capture_plan.get("data_snapshot_proven"):
            mismatches.append("unattested_runtime_data_snapshot")
        elif fps.get("data_snapshot_sha256") != plan_fps.get("data_snapshot_sha256"):
            mismatches.append("bundle_data_snapshot_mismatch")

        plan_vp = plan_fps.get("viewport")
        plan_vp_clean = plan_vp.strip() if isinstance(plan_vp, str) and plan_vp.strip() else None
        if plan_vp_clean is None or bundle_vp is None:
            mismatches.append("unproven_runtime_viewport")
        elif bundle_vp != plan_vp_clean:
            mismatches.append("bundle_viewport_mismatch")

        if fps.get("global_fingerprint") != plan_fps.get("global_fingerprint"):
            mismatches.append("bundle_global_fingerprint_mismatch")
        if fps.get("pages") != plan_fps.get("pages"):
            mismatches.append("bundle_page_fingerprints_mismatch")

    if baseline_bundle is not None and capture_plan.get("strategy") == "full_capture":
        mismatches.append("capture_plan_requires_full_capture")

    return ("historical_bundle_only", mismatches) if mismatches else ("current_runtime_attested", [])


def _resolve_required_page_checks(
    effective_page_reviewer: Any,
    *,
    required_page_checks: Sequence[str] | None,
    enable_muse_page_composition: bool,
    observations_payload: Any = None,
) -> tuple[str, ...]:
    """Resolve the trusted minimum whole-page check contract (T02).

    Never allows an empty check set or arbitrary self-declared check names to
    substitute for ``PAGE_COMPOSITION_CHECKS`` or the equivalent full 7-check
    legacy sweep (``LEGACY_MUSE_CHECKS``).
    """
    from ..review.muse import CHECKS as LEGACY_MUSE_CHECKS
    from ..review.muse import PAGE_COMPOSITION_CHECKS

    if required_page_checks is not None:
        cleaned = tuple(c.strip() for c in required_page_checks if isinstance(c, str) and c.strip())
        cleaned_set = set(cleaned)
        if not (set(PAGE_COMPOSITION_CHECKS).issubset(cleaned_set)
                or set(LEGACY_MUSE_CHECKS).issubset(cleaned_set)):
            raise ReviewError(
                "required_page_checks must include all PAGE_COMPOSITION_CHECKS "
                "or all equivalent legacy CHECKS"
            )
        return cleaned
    rev_mode = getattr(effective_page_reviewer, "mode", None)
    if enable_muse_page_composition or rev_mode == "page_composition":
        return PAGE_COMPOSITION_CHECKS
    if rev_mode == "legacy":
        return LEGACY_MUSE_CHECKS
    # Generic/custom reviewer: accept either the canonical page-composition contract
    # or an explicitly complete equivalent legacy 7-check sweep — never arbitrary checks.
    if isinstance(observations_payload, Mapping):
        obs_list = observations_payload.get("observations")
        if isinstance(obs_list, list):
            observed_checks = {
                item.get("check") for item in obs_list
                if isinstance(item, Mapping) and isinstance(item.get("check"), str)
            }
            if set(LEGACY_MUSE_CHECKS).issubset(observed_checks):
                return LEGACY_MUSE_CHECKS
    return PAGE_COMPOSITION_CHECKS


def run_visual_qa(
    report: str | Path,
    *,
    bundle_dir: str | Path | None = None,
    regions_dir: str | Path | None = None,
    baseline_bundle: str | Path | None = None,
    capture_receipt: Any = None,
    state_before_crops: Sequence[Mapping[str, Any]] | None = None,
    state_after_crops: Sequence[Mapping[str, Any]] | None = None,
    state_source_visual_id: str | None = None,
    expected_filtered_targets: Sequence[str] = (),
    spacing_policy: Mapping[str, Any] | None = None,
    pixel_policy: Mapping[str, Any] | None = None,
    data_bounds: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    measure_formats: Mapping[str, str] | None = None,
    provider: Any = None,
    page_reviewer: Any = None,
    required_page_checks: Sequence[str] | None = None,
    enable_muse_page_composition: bool = False,
    cache_path: str | Path | None = None,
    max_tasks: int = 12,
    scale: int = 2,
    state: str = "default",
    interactions: Sequence[str] | None = None,
    readiness: Mapping[str, Any] | None = None,
    data_snapshot_attestation: Mapping[str, Any] | None = None,
    data_snapshot_sha256: str | None = None,
    desktop_version: str | None = None,
    bridge_version: Sequence[int] | None = None,
    viewport: str | None = None,
    allow_unresolved_model: bool = False,
    _capture_binding: Mapping[str, Any] | None = None,
    _require_page_sweep_for_specialists: bool = False,
    _measurement_work: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Execute the coordinated intelligent Visual QA funnel in one call."""
    report_path = Path(report)
    executed_stages: list[str] = []
    not_run_stages: list[str] = []
    blocked_stages: list[dict[str, str]] = []

    # 1. Change-impact capture plan.
    capture_plan = plan_capture(
        report_path,
        baseline_bundle=baseline_bundle,
        scale=scale,
        state=state,
        interactions=interactions,
        readiness=readiness,
        data_snapshot_attestation=data_snapshot_attestation,
        data_snapshot_sha256=data_snapshot_sha256,
        desktop_version=desktop_version,
        bridge_version=bridge_version,
        viewport=viewport,
        allow_unresolved_model=allow_unresolved_model,
    )
    executed_stages.append("capture_plan")

    # 2. Share one source composition across audit, intersection and repair.
    # No disk/global cache, no externally supplied source facts. The capture
    # plan pins the revision; validate before any provider and before return.
    digest = capture_plan["source_sha256"]
    pages = _read_composition(report_path)
    local_formats = _load_tmdl_measure_formats(report_path)
    spacing_audit = _audit_composition(
        pages, digest, local_formats, policy=spacing_policy,
        data_bounds=data_bounds, measure_formats=measure_formats,
    )
    # The source-only repair audit must not inherit diagnostic caller bounds
    # or explicit format overrides. Preserve its historical separate payload.
    source_audit = (copy.deepcopy(spacing_audit)
                    if data_bounds is None and measure_formats is None
                    else _audit_composition(pages, digest, local_formats, policy=spacing_policy))
    repair_plan = _build_spacing_plan_from_audit(pages, source_audit, policy=spacing_policy)
    if source_digest(report_path) != digest:
        raise ValueError("report source changed during visual QA source analysis")
    executed_stages.append("spacing_audit")

    # 3 & 4. Pixel QA v2 + Intersection Occlusion over verified bundle crops.
    pixel_audit: dict[str, Any] | None = None
    intersection_audit: dict[str, Any] | None = None
    specialist_evidence: dict[str, Any] | None = None
    specialist_observations: list[dict[str, Any]] | None = None
    page_composition_observations: list[dict[str, Any]] | None = None
    cache_stats: dict[str, int] | None = None
    bundle_evidence_mode = "none"
    bundle_runtime_mismatches: list[str] = []
    temp_regions: tempfile.TemporaryDirectory[str] | None = None
    effective_regions_dir: Path | None = None

    try:
        if bundle_dir is not None:
            bundle_path = Path(bundle_dir)
            try:
                authority = verify_bundle(str(bundle_path), report=str(report_path))
                if authority.get("source_sha256") != digest:
                    raise ValueError("verified bundle does not match visual QA source revision")
                binding = _capture_binding if isinstance(_capture_binding, Mapping) else {}
                bundle_evidence_mode, bundle_runtime_mismatches = _assess_bundle_runtime_freshness(
                    bundle_path,
                    authority,
                    capture_plan,
                    baseline_bundle=baseline_bundle,
                    requested_viewport=viewport,
                    capture_receipt=capture_receipt,
                    expected_run_id=binding.get("run_id"),
                    expected_stage=binding.get("stage"),
                    expected_manifest_sha256=binding.get("capture_manifest_sha256"),
                    expected_desktop_pid=binding.get("desktop_pid"),
                )
                if bundle_evidence_mode == "historical_bundle_only":
                    blocked_stages.append({
                        "stage": "bundle_runtime_freshness",
                        "reason": "historical_bundle_only: " + "; ".join(bundle_runtime_mismatches),
                    })
                if regions_dir is not None:
                    effective_regions_dir = Path(regions_dir)
                else:
                    temp_regions = tempfile.TemporaryDirectory(prefix="vqs-qa-regions-")
                    effective_regions_dir = Path(temp_regions.name) / "regions"
                    build_regions(str(bundle_path), str(effective_regions_dir), report=str(report_path))
                pixel_audit = audit_regions(
                    str(bundle_path),
                    str(effective_regions_dir),
                    report=str(report_path),
                    policy=pixel_policy,
                    _measurement_work=_measurement_work,
                )
                executed_stages.append("pixel_quality")
                intersection_audit = _run_bundle_intersection_audit(
                    pages, bundle_path, authority,
                )
                executed_stages.append("intersection_audit")
            except (RegionError, OSError, ValueError, TypeError) as exc:
                blocked_stages.append({"stage": "pixel_and_intersection_qa", "reason": str(exc)})
        else:
            not_run_stages.extend(["pixel_quality", "intersection_audit"])

        # 5. State regression diff (when before/after state crops are supplied).
        state_diff: dict[str, Any] | None = None
        if state_before_crops is not None or state_after_crops is not None:
            if state_before_crops is None or state_after_crops is None:
                blocked_stages.append({
                    "stage": "state_diff",
                    "reason": "both state_before_crops and state_after_crops are required",
                })
            else:
                try:
                    state_diff = diff_visual_states(
                        state_before_crops,
                        state_after_crops,
                        source_visual_id=state_source_visual_id,
                        expected_filtered_targets=expected_filtered_targets,
                    )
                    executed_stages.append("state_diff")
                    if state_diff.get("status") == "blocked":
                        blocked_stages.append({
                            "stage": "state_diff",
                            "reason": str(state_diff.get("reason") or "missing expected state targets"),
                        })
                except (ValueError, TypeError) as exc:
                    blocked_stages.append({"stage": "state_diff", "reason": str(exc)})
        else:
            not_run_stages.append("state_diff")

        # 6. Suspect routing across all deterministic stages.
        suspect_routing = route_suspects(
            spacing_audit=spacing_audit,
            pixel_audit=pixel_audit,
            intersection_audit=intersection_audit,
            state_diff=state_diff,
        )
        executed_stages.append("suspect_routing")

        # 6b. Whole-page composition review (MuseVisionReviewer mode='page_composition' or injected port).
        # T02: Reuse typed observation + full expected-page + required-check validation
        # for every entry path. Empty, partial, malformed, duplicate, or arbitrary-check
        # observations NEVER certify acceptance or set page_sweep_covered=True.
        page_sweep_verified = False
        verified_na_keys: set[tuple[str, str]] = set()
        page_composition_coverage: dict[str, Any] = {
            "verified": False,
            "expected_pages": [],
            "reviewed_pages": [],
            "required_checks": [],
            "verified_not_applicable": [],
            "page_sweep_covered": False,
        }
        # The coordinator requests authority from the current run's verified
        # capture. Historical pixels remain useful for local measurement,
        # but cannot justify spending its external reviewer budget.
        review_allowed = (not _require_page_sweep_for_specialists
                          or bundle_evidence_mode == "current_runtime_fresh")
        effective_page_reviewer = page_reviewer if review_allowed else None
        if effective_page_reviewer is None and enable_muse_page_composition and review_allowed:
            from ..review.muse import MuseVisionReviewer

            effective_page_reviewer = MuseVisionReviewer(mode="page_composition")
        if effective_page_reviewer is not None and bundle_dir is not None and pixel_audit is not None:
            expected_pages = list(authority.get("pages") or [])
            page_composition_coverage["expected_pages"] = expected_pages
            try:
                page_review_out = effective_page_reviewer.review(str(bundle_dir))
                req_checks = _resolve_required_page_checks(
                    effective_page_reviewer,
                    required_page_checks=required_page_checks,
                    enable_muse_page_composition=enable_muse_page_composition,
                    observations_payload=page_review_out,
                )
                page_composition_coverage["required_checks"] = list(req_checks)
                validated_obs = validate_observations(
                    page_review_out,
                    expected_pages,
                    required_checks=req_checks,
                    bundle_dir=bundle_dir,
                )
                page_composition_observations = validated_obs
                verified_na_keys = {
                    (item["page_id"], item["check"])
                    for item in validated_obs
                    if item["verdict"] == "not_applicable"
                }
                page_sweep_verified = True
                page_composition_coverage["verified"] = True
                page_composition_coverage["reviewed_pages"] = sorted(
                    {item["page_id"] for item in validated_obs}
                )
                page_composition_coverage["verified_not_applicable"] = sorted(
                    [pid, chk] for pid, chk in verified_na_keys
                )
                page_composition_coverage["page_sweep_covered"] = True
                executed_stages.append("page_composition_review")
            except (ReviewError, OSError, ValueError, TypeError) as exc:
                blocked_stages.append({"stage": "page_composition_review", "reason": str(exc)})
        else:
            not_run_stages.append("page_composition_review")

        # 7. Targeted AI specialists with review cache deduplication (only when provider + regions available).
        if (provider is not None and bundle_dir is not None and effective_regions_dir is not None
                and review_allowed
                and (not _require_page_sweep_for_specialists or page_sweep_verified)):
            routed_tuples = [
                (t["page_id"], t["visual_id"], t["specialist"])
                for t in suspect_routing["tasks"]
            ]
            if routed_tuples:
                cache_load_failures = 0
                # A JSON cache checksum is integrity, not an independent
                # attestation. Do not import unsealed persisted reviewer
                # answers into current-runtime acceptance. In-run memory
                # remains available; historical diagnostic runs may reuse
                # exact-task persisted results.
                persistent_cache_bypassed = int(
                    cache_path is not None and bundle_evidence_mode in
                    ("current_runtime_fresh", "current_runtime_attested"))
                effective_cache_path = None if persistent_cache_bypassed else cache_path
                try:
                    cache = ReviewDeduplicationCache(effective_cache_path)
                except (OSError, ValueError, TypeError):
                    # Leave the suspect file untouched. A fresh in-memory
                    # cache cannot import stale/corrupt observations.
                    cache = ReviewDeduplicationCache()
                    cache_load_failures = 1
                try:
                    port = AdaptiveVisualReviewPort(
                        regions_dir=str(effective_regions_dir),
                        provider=provider,
                        max_tasks=max_tasks,
                        routed_tasks=routed_tuples,
                        cache=cache,
                        page_sweep_covered=page_sweep_verified,
                    )
                    review_out = port.review(str(bundle_dir))
                    specialist_evidence = port.last_specialist_evidence
                    raw_spec_obs = (
                        review_out.get("observations")
                        if isinstance(review_out, Mapping) else None
                    )
                    if isinstance(raw_spec_obs, list):
                        specialist_observations = raw_spec_obs
                    cache_stats = {**cache.stats(), **port.last_review_work,
                                   "cache_load_failures": cache_load_failures,
                                   "persistent_cache_bypassed": persistent_cache_bypassed}
                    executed_stages.append("targeted_specialists")
                except (ReviewError, OSError, ValueError, TypeError) as exc:
                    blocked_stages.append({"stage": "targeted_specialists", "reason": str(exc)})
            else:
                not_run_stages.append("targeted_specialists_no_suspects")
        else:
            not_run_stages.append("targeted_specialists")
    finally:
        if temp_regions is not None:
            temp_regions.cleanup()

    # 8. Unified finding deduplication (propagates specialist observations + provider/budget blockers).
    unified = unify_findings(
        spacing_audit=spacing_audit,
        pixel_audit=pixel_audit,
        intersection_audit=intersection_audit,
        state_diff=state_diff,
        specialist_evidence=specialist_evidence,
        specialist_observations=specialist_observations,
        page_composition_observations=page_composition_observations,
        verified_na_keys=verified_na_keys,
    )
    executed_stages.append("unified_findings")

    # 9. The source-only plan was computed from the same facts as the audit,
    # before any reviewer callback. A revision change invalidates the run.
    if source_digest(report_path) != digest:
        raise ValueError("report source changed during visual QA")
    executed_stages.append("spacing_repair_plan")

    # R01 + S06: Preserve static unknown geometry; never derive clean from missing findings.
    static_findings = spacing_audit.get("findings", []) or []
    if spacing_audit.get("status") == "unknown":
        static_status = "unknown"
        blocked_stages.append({
            "stage": "spacing_audit_geometry",
            "reason": "static spacing audit encountered unknown or invalid page/visual geometry",
        })
    else:
        static_status = (
            "fail" if any(f.get("severity") == "fail" for f in static_findings)
            else "blocked" if any(f.get("severity") == "blocked" for f in static_findings)
            else "review_required" if static_findings
            else "clean"
        )

    mandatory_missing: list[dict[str, str]] = []
    if "pixel_quality" not in executed_stages:
        mandatory_missing.append({
            "stage": "pixel_quality",
            "reason": "mandatory rendered pixel QA did not execute (verified bundle required)",
        })
    if "intersection_audit" not in executed_stages:
        mandatory_missing.append({
            "stage": "intersection_audit",
            "reason": "mandatory rendered intersection occlusion audit did not execute",
        })
    if "page_composition_review" not in executed_stages:
        mandatory_missing.append({
            "stage": "page_composition_review",
            "reason": "mandatory whole-page visual acceptance review did not execute",
        })
    if suspect_routing["tasks"] and "targeted_specialists" not in executed_stages:
        mandatory_missing.append({
            "stage": "targeted_specialists",
            "reason": (
                f"{len(suspect_routing['tasks'])} routed visual suspect(s) were not "
                "reviewed by targeted specialists"
            ),
        })
    fidelity_cov = spacing_audit.get("fidelity_coverage")
    if isinstance(fidelity_cov, Mapping):
        unchecked_total = fidelity_cov.get("incomplete_applicable_count", 0)
        if isinstance(unchecked_total, int) and unchecked_total > 0:
            mandatory_missing.append({
                "stage": "source_fidelity_coverage",
                "reason": (
                    f"{unchecked_total} applicable visual(s) have unchecked axis or unit "
                    "source-fidelity rules"
                ),
            })
        # S06: Unbound caller-supplied data_bounds / measure_formats are diagnostic only
        # and never satisfy mandatory source-fidelity acceptance.
        unattested_total = fidelity_cov.get("unattested_applicable_count", 0)
        if isinstance(unattested_total, int) and unattested_total > 0:
            mandatory_missing.append({
                "stage": "source_fidelity_provenance",
                "reason": (
                    f"{unattested_total} applicable visual(s) relied on caller_supplied_unbound "
                    "fidelity inputs lacking source/modeling binding"
                ),
            })

    has_blockers = bool(blocked_stages or mandatory_missing or unified["status"] == "blocked")
    if unified["status"] == "fail":
        overall = "fail"
    elif has_blockers:
        overall = "blocked"
    elif unified["status"] == "review_required":
        overall = "review_required"
    else:
        overall = "clean"

    if bundle_evidence_mode not in ("current_runtime_fresh", "current_runtime_attested"):
        visual_acceptance = "blocked"
    elif unified["status"] == "fail":
        visual_acceptance = "fail"
    elif has_blockers:
        visual_acceptance = "blocked"
    elif unified["status"] == "review_required":
        visual_acceptance = "review_required"
    else:
        visual_acceptance = "pass"

    return {
        "schema": SCHEMA,
        "status": overall,
        "static_status": static_status,
        "source_sha256": spacing_audit["source_sha256"],
        "coverage": {
            "executed_stages": executed_stages,
            "not_run_stages": not_run_stages,
            "blocked_stages": blocked_stages,
            "mandatory_missing": mandatory_missing,
            "bundle_evidence_mode": bundle_evidence_mode,
            "bundle_runtime_mismatches": bundle_runtime_mismatches,
            "page_composition_coverage": page_composition_coverage,
            "visual_acceptance": visual_acceptance,
        },
        "capture_plan": capture_plan,
        "spacing_audit": spacing_audit,
        "pixel_audit": pixel_audit,
        "intersection_audit": intersection_audit,
        "state_diff": state_diff,
        "suspect_routing": suspect_routing,
        "page_composition_observations": page_composition_observations,
        "specialist_evidence": specialist_evidence,
        "specialist_observations": specialist_observations,
        "review_cache_stats": cache_stats,
        "unified_findings": unified,
        "spacing_repair_plan": repair_plan,
    }
