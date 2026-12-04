"""Unified finding deduplication across source, pixel, occlusion, state-diff, and AI passes.

Merges overlapping detections for the same ``(page_id, visual_id, category, subtype)``
into a single traceable finding with explicit ``evidence_basis``:
- ``source_policy_violation``: explicit bound policy or provable source-fidelity fail
- ``corroborated_source_and_pixel``: independent source AND pixel/vision evidence agree
- ``measured_source_signal``: deterministic PBIR/theme observation without policy
- ``measured_pixel_signal``: deterministic rendered-pixel observation
- ``vision_specialist_observation``: image-only specialist review observation

Never silently upgrades an image-only suspicion into a source-policy failure,
and never loses a higher-severity fail when merging.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SCHEMA = "vqs.unified-findings/1"
_SEVERITY_RANK = {"fail": 0, "blocked": 1, "review": 2, "pass": 3}

_PIXEL_CATEGORY_MAP: dict[str, tuple[str, str]] = {
    "rendered_data_visual_blank": ("visual_integrity", "rendered_data_visual_blank"),
    "rendered_map_plot_blank": ("visual_integrity", "rendered_map_plot_blank"),
    "broken_or_placeholder_visual_review": ("visual_integrity", "broken_or_placeholder_visual"),
    "content_budget_violation": ("visual_balance", "content_budget_violation"),
    "sparse_visual_needs_review": ("visual_balance", "sparse_visual_occupancy"),
    "unbalanced_visual_padding_review": ("internal_padding", "asymmetric_rendered_padding"),
    "edge_clipping_review": ("text_clipping", "boundary_edge_clipping"),
    "low_rendered_contrast_review": ("legibility_contrast", "low_rendered_contrast"),
    "table_scrollbar_detected_review": ("table_overflow", "table_scrollbar_detected"),
    "table_trailing_dead_space_review": ("visual_balance", "table_trailing_dead_space"),
}


def _finding_key(page_id: str, visual_id: str | None, category: str, subtype: str) -> str:
    return f"{page_id}:{visual_id or '*'}:{category}:{subtype}"


def _merge_basis(existing: str, incoming: str) -> str:
    if existing == "source_policy_violation" or incoming == "source_policy_violation":
        return "source_policy_violation"
    pair = {existing, incoming}
    source_side = {"measured_source_signal", "corroborated_source_and_pixel"}
    pixel_side = {"measured_pixel_signal", "vision_specialist_observation", "corroborated_source_and_pixel"}
    if (pair & source_side) and (pair & pixel_side):
        return "corroborated_source_and_pixel"
    if existing == "measured_pixel_signal" or incoming == "measured_pixel_signal":
        return "measured_pixel_signal"
    return existing


def unify_findings(
    *,
    spacing_audit: Mapping[str, Any] | None = None,
    pixel_audit: Mapping[str, Any] | None = None,
    intersection_audit: Mapping[str, Any] | None = None,
    state_diff: Mapping[str, Any] | None = None,
    specialist_evidence: Mapping[str, Any] | None = None,
    specialist_observations: Sequence[Mapping[str, Any]] | None = None,
    page_composition_observations: Sequence[Mapping[str, Any]] | None = None,
    verified_na_keys: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Deduplicate and correlate findings across all VQS review passes."""
    merged: dict[str, dict[str, Any]] = {}
    raw_input_count = 0

    def _upsert(
        *,
        page_id: str,
        visual_id: str | None,
        category: str,
        subtype: str,
        severity: str,
        evidence_basis: str,
        source_engine: str,
        detail: str,
        measured_discrepancy: dict[str, Any] | None = None,
        region_bbox_px: list[int] | None = None,
        crop_sha256: str | None = None,
        remediation_hint: str | None = None,
    ) -> None:
        nonlocal raw_input_count
        raw_input_count += 1
        key = _finding_key(page_id, visual_id, category, subtype)
        if key not in merged:
            merged[key] = {
                "finding_key": key,
                "page_id": page_id,
                "visual_id": visual_id,
                "category": category,
                "subtype": subtype,
                "severity": severity,
                "evidence_basis": evidence_basis,
                "sources": [source_engine],
                "details": [detail],
                "measured_discrepancy": dict(measured_discrepancy or {}),
                "region_bbox_px": list(region_bbox_px) if region_bbox_px is not None else None,
                "crop_sha256": crop_sha256,
                "remediation_hint": remediation_hint,
            }
            return
        cur = merged[key]
        if _SEVERITY_RANK.get(severity, 2) < _SEVERITY_RANK.get(cur["severity"], 2):
            cur["severity"] = severity
        cur["evidence_basis"] = _merge_basis(cur["evidence_basis"], evidence_basis)
        if source_engine not in cur["sources"]:
            cur["sources"].append(source_engine)
            cur["sources"].sort()
        if detail and detail not in cur["details"]:
            cur["details"].append(detail)
        if measured_discrepancy:
            cur["measured_discrepancy"].update(measured_discrepancy)
        if region_bbox_px is not None and cur["region_bbox_px"] is None:
            cur["region_bbox_px"] = list(region_bbox_px)
        if crop_sha256 is not None and cur["crop_sha256"] is None:
            cur["crop_sha256"] = crop_sha256
        if remediation_hint and not cur["remediation_hint"]:
            cur["remediation_hint"] = remediation_hint

    if isinstance(spacing_audit, Mapping):
        for item in spacing_audit.get("findings", []) or []:
            if not isinstance(item, Mapping):
                continue
            pid = item.get("page_id")
            if not isinstance(pid, str) or not pid:
                continue
            _upsert(
                page_id=pid,
                visual_id=item.get("visual_id") if isinstance(item.get("visual_id"), str) else None,
                category=str(item.get("category") or "outer_layout"),
                subtype=str(item.get("subtype") or "spacing_issue"),
                severity=str(item.get("severity") or "review"),
                evidence_basis=str(item.get("evidence_basis") or "measured_source_signal"),
                source_engine="spacing_audit",
                detail=str(item.get("detail") or ""),
                measured_discrepancy=(
                    dict(item["measured_discrepancy"])
                    if isinstance(item.get("measured_discrepancy"), Mapping) else {}
                ),
                remediation_hint=item.get("remediation_hint") if isinstance(item.get("remediation_hint"), str) else None,
            )

    if isinstance(pixel_audit, Mapping):
        for region in pixel_audit.get("regions", []) or []:
            if not isinstance(region, Mapping):
                continue
            pid = region.get("page_id")
            vid = region.get("visual_id")
            if not isinstance(pid, str) or not pid:
                continue
            bbox = region.get("target_bbox_px") if isinstance(region.get("target_bbox_px"), list) else None
            crop_sha = region.get("crop_sha256") if isinstance(region.get("crop_sha256"), str) else None
            metrics = region.get("metrics") if isinstance(region.get("metrics"), Mapping) else {}
            for finding in region.get("findings", []) or []:
                if not isinstance(finding, Mapping):
                    continue
                kind = str(finding.get("kind") or "pixel_signal")
                cat, sub = _PIXEL_CATEGORY_MAP.get(kind, ("visual_balance", kind))
                sev = str(finding.get("severity") or "review")
                basis = "source_policy_violation" if kind == "content_budget_violation" else "measured_pixel_signal"
                _upsert(
                    page_id=pid,
                    visual_id=vid if isinstance(vid, str) else None,
                    category=cat,
                    subtype=sub,
                    severity=sev,
                    evidence_basis=basis,
                    source_engine="pixel_quality",
                    detail=str(finding.get("remedy") or kind),
                    measured_discrepancy={
                        "pixel_kind": kind,
                        "left_margin_fraction": metrics.get("left_margin_fraction"),
                        "right_margin_fraction": metrics.get("right_margin_fraction"),
                        "edge_clipping_sides": metrics.get("edge_clipping_sides"),
                        "median_local_contrast_ratio": metrics.get("median_local_contrast_ratio"),
                    },
                    region_bbox_px=bbox,
                    crop_sha256=crop_sha,
                    remediation_hint=finding.get("remedy") if isinstance(finding.get("remedy"), str) else None,
                )

    if isinstance(intersection_audit, Mapping):
        for item in intersection_audit.get("intersections", []) or []:
            if not isinstance(item, Mapping):
                continue
            if item.get("classification") != "rendered_occlusion_suspect":
                continue
            pid = item.get("page_id")
            if not isinstance(pid, str) or not pid:
                continue
            vid = item.get("to_visual_id") if isinstance(item.get("to_visual_id"), str) else None
            bbox = item.get("intersection_bbox_px") if isinstance(item.get("intersection_bbox_px"), list) else None
            _upsert(
                page_id=pid,
                visual_id=vid,
                category="occlusion",
                subtype="rendered_occlusion_suspect",
                severity=str(item.get("severity") or "review"),
                evidence_basis="measured_pixel_signal",
                source_engine="intersection_audit",
                detail=(
                    f"Overlap between {item.get('from_visual_id')} and {item.get('to_visual_id')} "
                    f"has stroke transition rate {item.get('transition_rate')}."
                ),
                measured_discrepancy={
                    "from_visual_id": item.get("from_visual_id"),
                    "to_visual_id": item.get("to_visual_id"),
                    "transition_rate": item.get("transition_rate"),
                },
                region_bbox_px=bbox,
                remediation_hint="Separate overlapping visuals or verify intentional layering.",
            )

    if isinstance(state_diff, Mapping):
        for item in state_diff.get("findings", []) or []:
            if not isinstance(item, Mapping):
                continue
            pid = item.get("page_id")
            if not isinstance(pid, str) or not pid:
                continue
            _upsert(
                page_id=pid,
                visual_id=item.get("visual_id") if isinstance(item.get("visual_id"), str) else None,
                category=str(item.get("category") or "state_regression"),
                subtype=str(item.get("subtype") or "state_regression"),
                severity=str(item.get("severity") or "review"),
                evidence_basis="measured_pixel_signal",
                source_engine="state_diff",
                detail=str(item.get("detail") or ""),
                measured_discrepancy=(
                    dict(item["measured_discrepancy"])
                    if isinstance(item.get("measured_discrepancy"), Mapping) else {}
                ),
                remediation_hint=item.get("remediation_hint") if isinstance(item.get("remediation_hint"), str) else None,
            )

    if isinstance(specialist_evidence, Mapping):
        blocked_provider_emitted = 0
        for rev in specialist_evidence.get("reviews", []) or []:
            if not isinstance(rev, Mapping):
                continue
            pid = rev.get("page_id")
            vid = rev.get("visual_id")
            spec = str(rev.get("specialist") or "specialist")
            crop_sha = rev.get("crop_sha256") if isinstance(rev.get("crop_sha256"), str) else None
            if rev.get("status") == "blocked_provider":
                blocked_provider_emitted += 1
                _upsert(
                    page_id=pid if isinstance(pid, str) and pid else "*",
                    visual_id=vid if isinstance(vid, str) else None,
                    category=spec,
                    subtype="specialist_provider_blocked",
                    severity="blocked",
                    evidence_basis="vision_specialist_observation",
                    source_engine=f"specialist:{spec}",
                    detail=(
                        f"Specialist {spec} was blocked by provider execution for "
                        f"{pid or '*'}/{vid or '*'}."
                    ),
                    measured_discrepancy={
                        "task_id": rev.get("task_id"),
                        "status": "blocked_provider",
                    },
                    crop_sha256=crop_sha,
                    remediation_hint="Re-run specialist review with an available attested vision provider.",
                )
                continue
            response = rev.get("response")
            if not isinstance(pid, str) or not isinstance(response, Mapping):
                continue
            for check_name, decision in response.items():
                if not isinstance(decision, Mapping):
                    continue
                verdict = str(decision.get("verdict") or "blocked")
                # Mirror AdaptiveVisualReviewPort downgrade: image-only pass on
                # scroll_access or row_total_visibility never certifies PASS.
                if (spec == "table_matrix_overflow"
                        and str(check_name) in ("scroll_access", "row_total_visibility")
                        and verdict == "pass"):
                    verdict = "blocked"
                if verdict == "pass":
                    continue
                sev = "fail" if verdict == "fail" else "blocked"
                _upsert(
                    page_id=pid,
                    visual_id=vid if isinstance(vid, str) else None,
                    category=spec,
                    subtype=str(check_name),
                    severity=sev,
                    evidence_basis="vision_specialist_observation",
                    source_engine=f"specialist:{spec}",
                    detail=str(decision.get("observation") or f"{spec}.{check_name}={verdict}"),
                    measured_discrepancy={
                        "visible_evidence": decision.get("visible_evidence"),
                        "location_hint": decision.get("location_hint"),
                        "observed_symptom": decision.get("observed_symptom"),
                    },
                    crop_sha256=crop_sha,
                    remediation_hint=(
                        decision.get("repair_hypothesis")
                        if isinstance(decision.get("repair_hypothesis"), str) else None
                    ),
                )
        raw_skipped = specialist_evidence.get("skipped_by_budget", 0)
        if type(raw_skipped) is int and raw_skipped > 0:
            _upsert(
                page_id="*",
                visual_id=None,
                category="specialist_coverage",
                subtype="specialist_budget_exhausted",
                severity="blocked",
                evidence_basis="vision_specialist_observation",
                source_engine="specialist:budget",
                detail=f"{raw_skipped} routed specialist task(s) were skipped due to call budget.",
                measured_discrepancy={"skipped_by_budget": raw_skipped},
                remediation_hint="Increase max_tasks budget or inspect remaining suspect visuals.",
            )
        raw_blocked_tasks = specialist_evidence.get("blocked_tasks", 0)
        if type(raw_blocked_tasks) is int and raw_blocked_tasks > blocked_provider_emitted:
            _upsert(
                page_id="*",
                visual_id=None,
                category="specialist_coverage",
                subtype="specialist_tasks_blocked",
                severity="blocked",
                evidence_basis="vision_specialist_observation",
                source_engine="specialist:provider",
                detail=f"{raw_blocked_tasks} specialist task(s) blocked during provider execution.",
                measured_discrepancy={"blocked_tasks": raw_blocked_tasks},
                remediation_hint="Resolve provider errors and re-run blocked specialist tasks.",
            )

    if specialist_observations is not None:
        for obs in specialist_observations:
            if not isinstance(obs, Mapping):
                continue
            verdict = str(obs.get("verdict") or "blocked")
            if verdict == "pass":
                continue
            pid = obs.get("page_id")
            page_id = pid if isinstance(pid, str) and pid else "*"
            check = str(obs.get("check") or "specialist_observation")
            detail_obj = obs.get("detail") if isinstance(obs.get("detail"), Mapping) else {}
            vid = detail_obj.get("visual_id") if isinstance(detail_obj.get("visual_id"), str) else None
            spec = "specialist_coverage"
            subtype = check
            if check.startswith("specialist."):
                parts = check.split(".")
                if len(parts) >= 2 and parts[1]:
                    spec = parts[1]
                if len(parts) >= 4:
                    if vid is None and parts[2]:
                        vid = parts[2]
                    subtype = parts[-1]
                elif len(parts) >= 3:
                    subtype = parts[-1]
            sev = (
                "fail" if verdict == "fail"
                else "blocked" if verdict in ("blocked", "unknown")
                else "review"
            )
            detail_text = (
                str(detail_obj.get("reason") or detail_obj.get("status") or check)
                if detail_obj else check
            )
            if isinstance(detail_obj.get("evidence"), Mapping):
                ev_obs = detail_obj["evidence"].get("observation")
                if isinstance(ev_obs, str) and ev_obs.strip():
                    detail_text = ev_obs.strip()
            crop_sha = (
                detail_obj.get("crop_sha256")
                if isinstance(detail_obj.get("crop_sha256"), str) else None
            )
            _upsert(
                page_id=page_id,
                visual_id=vid,
                category=spec,
                subtype=subtype,
                severity=sev,
                evidence_basis="vision_specialist_observation",
                source_engine=f"specialist_observation:{spec}",
                detail=detail_text,
                measured_discrepancy={
                    k: v for k, v in detail_obj.items()
                    if k in (
                        "status",
                        "interactive_scroll_test",
                        "row_visibility_confirmation",
                        "task_id",
                        "executed_tasks",
                    )
                },
                crop_sha256=crop_sha,
            )

    if page_composition_observations is not None:
        if not page_composition_observations:
            _upsert(
                page_id="*",
                visual_id=None,
                category="page_composition",
                subtype="page_composition_incomplete",
                severity="blocked",
                evidence_basis="vision_specialist_observation",
                source_engine="page_composition_review",
                detail="Page-composition review returned zero observations; whole-page review incomplete.",
            )
        for idx, obs in enumerate(page_composition_observations):
            if not isinstance(obs, Mapping):
                _upsert(
                    page_id="*",
                    visual_id=None,
                    category="page_composition",
                    subtype=f"page_composition_malformed_{idx}",
                    severity="blocked",
                    evidence_basis="vision_specialist_observation",
                    source_engine="page_composition_review",
                    detail=f"Page-composition observation {idx} is malformed (not an object).",
                )
                continue
            verdict = str(obs.get("verdict") or "blocked")
            if verdict == "pass":
                continue
            pid = obs.get("page_id")
            page_id = pid if isinstance(pid, str) and pid else "*"
            check = str(obs.get("check") or "page_composition")
            if verdict == "not_applicable":
                if verified_na_keys is not None and (page_id, check) in verified_na_keys:
                    # Source-verified matrix-free N/A: covered, neither PASS nor defect.
                    continue
                verdict = "blocked"
            detail_obj = obs.get("detail") if isinstance(obs.get("detail"), Mapping) else {}
            sev = (
                "fail" if verdict == "fail"
                else "blocked" if verdict in ("blocked", "unknown")
                else "review"
            )
            detail_text = (
                str(detail_obj.get("location_and_reason") or detail_obj.get("reason") or check)
                if detail_obj else check
            )
            _upsert(
                page_id=page_id,
                visual_id=None,
                category="page_composition",
                subtype=check,
                severity=sev,
                evidence_basis="vision_specialist_observation",
                source_engine="page_composition_review",
                detail=detail_text,
                measured_discrepancy={
                    k: v for k, v in detail_obj.items()
                    if k in ("image_sha256", "image_basis", "review_method")
                },
            )

    ordered = sorted(
        merged.values(),
        key=lambda f: (_SEVERITY_RANK.get(f["severity"], 2), f["page_id"], f["visual_id"] or "", f["finding_key"]),
    )
    status = (
        "fail" if any(f["severity"] == "fail" for f in ordered)
        else "blocked" if any(f["severity"] == "blocked" for f in ordered)
        else "review_required" if ordered
        else "clean"
    )
    return {
        "schema": SCHEMA,
        "status": status,
        "raw_finding_count": raw_input_count,
        "deduplicated_count": len(ordered),
        "findings": ordered,
    }
