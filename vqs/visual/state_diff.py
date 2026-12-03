"""Exact per-visual crop diffing across slicer, bookmark, or filter states.

Compares verified target crops between a default state and an interacted state
without invoking an LLM on unchanged visuals:
- Classifies each visual as ``byte_identical`` or ``changed_pixels`` with exact
  ``changed_pixel_fraction``.
- Cross-checks against PBIR ``visualInteractions`` (when provided) to flag
  visuals expected to cross-filter that stayed byte-identical.
- Runs ``inspect_pixels`` on changed crops to catch newly blank, clipped, or
  placeholder visuals triggered by filtered data (e.g., long category labels).
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from .pixel_quality import inspect_pixels

SCHEMA = "vqs.visual-state-diff/1"
_REGRESSION_KINDS = frozenset({
    "rendered_data_visual_blank",
    "rendered_map_plot_blank",
    "edge_clipping_review",
    "broken_or_placeholder_visual_review",
    "low_rendered_contrast_review",
    "table_scrollbar_detected_review",
})


def diff_visual_states(
    before_crops: Sequence[Mapping[str, Any]],
    after_crops: Sequence[Mapping[str, Any]],
    *,
    source_visual_id: str | None = None,
    expected_filtered_targets: Sequence[str] = (),
    pixel_delta_threshold: int = 8,
) -> dict[str, Any]:
    """Compare raw RGB/RGBA/gray target buffers for each visual across two states.

    Each crop entry must provide ``page_id``, ``visual_id``, ``visual_type``,
    ``width``, ``height``, ``channels``, and ``pixels`` (bytes).
    """
    if (isinstance(before_crops, (str, bytes)) or not isinstance(before_crops, Sequence)
            or isinstance(after_crops, (str, bytes)) or not isinstance(after_crops, Sequence)):
        raise TypeError("before_crops and after_crops must be sequences")
    if type(pixel_delta_threshold) is not int or not 0 <= pixel_delta_threshold <= 255:
        raise ValueError("pixel_delta_threshold must be an integer in 0..255")

    def _index(items: Sequence[Mapping[str, Any]], label: str) -> dict[tuple[str, str], Mapping[str, Any]]:
        out: dict[tuple[str, str], Mapping[str, Any]] = {}
        for item in items:
            if not isinstance(item, Mapping):
                raise TypeError(f"{label} entry must be a mapping")
            pid, vid = item.get("page_id"), item.get("visual_id")
            if not isinstance(pid, str) or not pid or not isinstance(vid, str) or not vid:
                raise ValueError(f"{label} entry missing page_id or visual_id")
            if (pid, vid) in out:
                raise ValueError(f"duplicate visual in {label}: {pid}/{vid}")
            out[(pid, vid)] = item
        return out

    before_map = _index(before_crops, "before_crops")
    after_map = _index(after_crops, "after_crops")
    if set(before_map) != set(after_map):
        raise ValueError("before_crops and after_crops have mismatched visual sets")

    expected_set = set(expected_filtered_targets)
    present_visual_ids = {vid for _, vid in before_map}
    missing_expected = sorted(
        vid for vid in expected_set if vid != source_visual_id and vid not in present_visual_ids
    )
    if not before_map:
        return {
            "schema": SCHEMA,
            "status": "blocked",
            "reason": "no visual crops supplied for state comparison",
            "source_visual_id": source_visual_id,
            "visual_count": 0,
            "changed_count": 0,
            "unchanged_count": 0,
            "missing_expected_targets": missing_expected,
            "changed_targets": [],
            "visuals": [],
            "findings": [{
                "page_id": "*",
                "visual_id": None,
                "category": "state_regression",
                "subtype": "missing_state_diff_evidence",
                "severity": "blocked",
                "evidence_basis": "measured_pixel_signal",
                "detail": "State diff received zero visual crops; missing evidence cannot be classified as clean.",
                "measured_discrepancy": {"missing_expected_targets": missing_expected},
                "remediation_hint": "Capture verified before/after visual crops before certifying interaction state.",
            }],
        }

    results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    changed_targets: list[dict[str, str]] = []
    for missing_vid in missing_expected:
        findings.append({
            "page_id": "*",
            "visual_id": missing_vid,
            "category": "state_regression",
            "subtype": "missing_expected_state_target",
            "severity": "blocked",
            "evidence_basis": "measured_pixel_signal",
            "detail": f"Expected cross-filter target {missing_vid} is absent from state-diff crops.",
            "measured_discrepancy": {"missing_target": missing_vid},
            "remediation_hint": "Include all expected cross-filter targets in before/after crop evidence.",
        })

    for key in sorted(before_map):
        page_id, visual_id = key
        b = before_map[key]
        a = after_map[key]
        w, h, ch = b.get("width"), b.get("height"), b.get("channels")
        if (w != a.get("width") or h != a.get("height") or ch != a.get("channels")
                or type(w) is not int or type(h) is not int or ch not in (1, 3, 4)):
            raise ValueError(f"mismatched or invalid crop geometry for {page_id}/{visual_id}")
        b_pix, a_pix = b.get("pixels"), a.get("pixels")
        if (not isinstance(b_pix, (bytes, bytearray)) or not isinstance(a_pix, (bytes, bytearray))
                or len(b_pix) != w * h * ch or len(a_pix) != w * h * ch):
            raise ValueError(f"invalid pixel buffer for {page_id}/{visual_id}")

        b_sha = hashlib.sha256(b_pix).hexdigest()
        a_sha = hashlib.sha256(a_pix).hexdigest()
        if b_sha == a_sha:
            state = "byte_identical"
            changed_frac = 0.0
        else:
            state = "changed_pixels"
            changed = 0
            total = w * h
            for idx in range(0, len(b_pix), ch):
                if any(abs(b_pix[idx + c] - a_pix[idx + c]) > pixel_delta_threshold for c in range(min(3, ch))):
                    changed += 1
            changed_frac = round(changed / total, 5)
            changed_targets.append({"page_id": page_id, "visual_id": visual_id})

        new_regressions: list[str] = []
        if state == "changed_pixels":
            before_qa = inspect_pixels(bytes(b_pix), w, h, ch, visual_type=b.get("visual_type"))
            after_qa = inspect_pixels(bytes(a_pix), w, h, ch, visual_type=a.get("visual_type"))
            before_kinds = {f["kind"] for f in before_qa.get("findings", [])}
            after_kinds = {f["kind"] for f in after_qa.get("findings", [])}
            new_regressions = sorted((after_kinds - before_kinds) & _REGRESSION_KINDS)
            for kind in new_regressions:
                is_hard = kind in ("rendered_data_visual_blank", "rendered_map_plot_blank")
                findings.append({
                    "page_id": page_id,
                    "visual_id": visual_id,
                    "category": "state_regression",
                    "subtype": f"interaction_introduced_{kind}",
                    "severity": "fail" if is_hard else "review",
                    "evidence_basis": "measured_pixel_signal",
                    "detail": f"Interacted state introduced {kind} on {visual_id} (changed_pixel_fraction={changed_frac}).",
                    "measured_discrepancy": {"changed_pixel_fraction": changed_frac, "new_signal": kind},
                    "remediation_hint": "Inspect the interacted visual crop for filter-induced blanking or truncation.",
                })
        elif visual_id in expected_set and visual_id != source_visual_id:
            findings.append({
                "page_id": page_id,
                "visual_id": visual_id,
                "category": "state_regression",
                "subtype": "unexpectedly_frozen_visual",
                "severity": "review",
                "evidence_basis": "measured_pixel_signal",
                "detail": (
                    f"Visual {visual_id} remained byte-identical after interaction on "
                    f"{source_visual_id or 'source'} despite expected cross-filter edge."
                ),
                "measured_discrepancy": {"source_visual_id": source_visual_id, "changed_pixel_fraction": 0.0},
                "remediation_hint": "Verify PBIR visualInteractions and DAX relationships for this visual.",
            })

        results.append({
            "page_id": page_id,
            "visual_id": visual_id,
            "visual_type": a.get("visual_type"),
            "state": state,
            "before_sha256": b_sha,
            "after_sha256": a_sha,
            "changed_pixel_fraction": changed_frac,
            "new_regressions": new_regressions,
        })

    status = (
        "fail" if any(f["severity"] == "fail" for f in findings)
        else "blocked" if any(f["severity"] == "blocked" for f in findings)
        else "review_required" if findings
        else "clean"
    )
    return {
        "schema": SCHEMA,
        "status": status,
        "source_visual_id": source_visual_id,
        "visual_count": len(results),
        "changed_count": len(changed_targets),
        "unchanged_count": len(results) - len(changed_targets),
        "missing_expected_targets": missing_expected,
        "changed_targets": changed_targets,
        "visuals": results,
        "findings": findings,
    }
