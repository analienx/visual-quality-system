"""Tests for WP-54 targeted specialists, suspect routing, review caching, and unified findings."""
from __future__ import annotations

import json

from tests.test_visual_regions import _scene_bundle
from vqs.review.adaptive_port import AdaptiveVisualReviewPort
from vqs.review.cache import ReviewDeduplicationCache
from vqs.review.findings import SCHEMA as FINDINGS_SCHEMA
from vqs.review.findings import unify_findings
from vqs.review.muse import PAGE_COMPOSITION_CHECKS, MuseVisionReviewer, _validate_result
from vqs.review.specialists import ALL_SPECIALISTS, specialist_by_code
from vqs.visual.regions import build_regions
from vqs.visual.risk import SUSPECT_ROUTING_VERSION, route_suspects


def test_all_nine_specialists_registered_with_unique_codes_and_checks():
    assert len(ALL_SPECIALISTS) == 9
    codes = [s.code for s in ALL_SPECIALISTS]
    assert len(set(codes)) == 9
    for expected in (
        "kpi_clipping",
        "table_matrix_overflow",
        "chart_plot_occupancy",
        "padding_asymmetry",
        "text_clipping",
        "legibility_contrast",
        "occlusion_conflict",
        "broken_visual_state",
        "interaction_response",
    ):
        spec = specialist_by_code(expected)
        assert spec is not None
        assert len(spec.checks) == 3
    assert specialist_by_code("nonexistent") is None


def test_route_suspects_sends_only_flagged_visuals_and_skips_benign_layering():
    routing = route_suspects(
        spacing_audit={
            "findings": [
                {"page_id": "p1", "visual_id": "v_pad", "subtype": "zero_framed_padding", "severity": "review"},
                {"page_id": "p1", "visual_id": "v_axis", "subtype": "axis_range_clips_data", "severity": "fail"},
            ],
        },
        pixel_audit={
            "regions": [
                {"page_id": "p1", "visual_id": "v_clean", "visual_type": "clusteredColumnChart", "findings": []},
                {"page_id": "p1", "visual_id": "v_clip", "visual_type": "clusteredBarChart",
                 "findings": [{"kind": "edge_clipping_review", "severity": "review"}]},
                {"page_id": "p1", "visual_id": "v_lowc", "visual_type": "card",
                 "findings": [{"kind": "low_rendered_contrast_review", "severity": "review"}]},
                {"page_id": "p1", "visual_id": "v_err", "visual_type": "lineChart",
                 "findings": [{"kind": "broken_or_placeholder_visual_review", "severity": "review"}]},
                {"page_id": "p1", "visual_id": "v_tbl", "visual_type": "pivotTable",
                 "findings": [{"kind": "table_scrollbar_detected_review", "severity": "review"}]},
            ],
        },
        intersection_audit={
            "intersections": [
                {"page_id": "p1", "from_visual_id": "bg", "to_visual_id": "kpi1",
                 "classification": "decorative_layering_benign", "severity": "pass"},
                {"page_id": "p1", "from_visual_id": "slicer1", "to_visual_id": "chart1",
                 "classification": "rendered_occlusion_suspect", "severity": "review"},
            ],
        },
        state_diff={
            "findings": [
                {"page_id": "p1", "visual_id": "v_frozen", "subtype": "unexpectedly_frozen_visual", "severity": "review"},
            ],
        },
    )
    assert routing["schema"] == SUSPECT_ROUTING_VERSION
    pairs = {(t["visual_id"], t["specialist"]) for t in routing["tasks"]}
    assert ("v_clean", "chart_plot_occupancy") not in pairs
    assert ("kpi1", "occlusion_conflict") not in pairs
    assert {
        ("v_axis", "chart_plot_occupancy"),
        ("v_pad", "padding_asymmetry"),
        ("v_clip", "text_clipping"),
        ("v_lowc", "legibility_contrast"),
        ("v_err", "broken_visual_state"),
        ("v_tbl", "table_matrix_overflow"),
        ("chart1", "occlusion_conflict"),
        ("v_frozen", "interaction_response"),
    } == pairs
    # Highest-severity fail task comes first.
    assert routing["tasks"][0]["visual_id"] == "v_axis"
    assert routing["tasks"][0]["priority_severity"] == "fail"


def test_adaptive_port_executes_routed_tasks_and_deduplicates_via_cache(tmp_path):
    _report, bundle = _scene_bundle(tmp_path)
    regions_dir = tmp_path / "regions"
    build_regions(str(bundle), str(regions_dir))
    manifest = json.loads((regions_dir / "regions.json").read_text(encoding="utf-8"))
    first = manifest["regions"][0]
    page_id, visual_id = first["page_id"], first["visual_id"]

    class _FakeProvider:
        model = "independent-vision-model"

        def __init__(self) -> None:
            self.calls = 0

        def review_task(self, task, _page, _crop):
            self.calls += 1
            answer = {
                check: {
                    "verdict": "fail" if check == task.checks[0] else "pass",
                    "observed_symptom": check == task.checks[0],
                    "observation": f"Measured visible check {check} cleanly in target crop.",
                    "visible_evidence": f"Visible boundary detail for {check} in crop.",
                    "location_hint": "Right border edge",
                    "severity_proposal": "medium" if check == task.checks[0] else "none",
                    "repair_hypothesis": "Widen visual by 12px" if check == task.checks[0] else None,
                    "cannot_establish": [],
                }
                for check in task.checks
            }
            return {
                "answer": answer,
                "receipt": {
                    "task_id": task.task_id,
                    "provider": "fake",
                    "actual_model": self.model,
                    "model_provenance": "provider_runtime_event",
                    "effort": "high",
                },
            }

    provider = _FakeProvider()
    cache = ReviewDeduplicationCache(tmp_path / "cache.json")
    routed = [(page_id, visual_id, "padding_asymmetry")]

    port1 = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir), provider=provider, routed_tasks=routed, cache=cache,
    )
    out1 = port1.review(str(bundle))
    assert provider.calls == 1
    assert any("specialist.padding_asymmetry." in obs["check"] for obs in out1["observations"])

    # Second run over identical verified crop hits the cache -> zero extra provider calls!
    port2 = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir), provider=provider, routed_tasks=routed, cache=cache,
    )
    port2.review(str(bundle))
    assert provider.calls == 1
    assert port2.last_specialist_evidence["reviews"][0]["cached"] is True
    assert cache.stats()["hits"] == 1


def test_f03_review_cache_never_reuses_fallback_model_b_answer_for_requested_model_a(tmp_path):
    """F03 exact reproduction: first call requests Model A, provider falls back to Model B.
    Second call requests Model A -> MUST NOT reuse Model B's cached answer!
    """
    _report, bundle = _scene_bundle(tmp_path)
    regions_dir = tmp_path / "regions"
    build_regions(str(bundle), str(regions_dir))
    manifest = json.loads((regions_dir / "regions.json").read_text(encoding="utf-8"))
    first = manifest["regions"][0]
    routed = [(first["page_id"], first["visual_id"], "padding_asymmetry")]

    class _FallbackThenPrimaryProvider:
        model = "model-a"

        def __init__(self) -> None:
            self.calls = 0

        def review_task(self, task, _page, _crop):
            self.calls += 1
            actual = "model-b" if self.calls == 1 else "model-a"
            answer = {
                check: {
                    "verdict": "pass",
                    "observed_symptom": False,
                    "observation": f"Review from {actual} for {check}.",
                    "visible_evidence": f"Evidence observed by {actual}.",
                    "location_hint": "Center plot",
                    "severity_proposal": "none",
                    "repair_hypothesis": None,
                    "cannot_establish": [],
                }
                for check in task.checks
            }
            return {
                "answer": answer,
                "receipt": {
                    "task_id": task.task_id,
                    "provider": "fake",
                    "actual_model": actual,
                    "model_provenance": "provider_runtime_event",
                    "effort": "high",
                },
            }

    provider = _FallbackThenPrimaryProvider()
    cache = ReviewDeduplicationCache(tmp_path / "cache-f03.json")

    port1 = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir), provider=provider, routed_tasks=routed, cache=cache,
    )
    port1.review(str(bundle))
    assert provider.calls == 1
    assert port1.last_specialist_evidence["reviews"][0]["receipt"]["actual_model"] == "model-b"
    assert port1.last_specialist_evidence["reviews"][0]["model_mismatch_fallback"] is True

    # Second call still requests model-a: MUST miss cache and call provider again!
    port2 = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir), provider=provider, routed_tasks=routed, cache=cache,
    )
    port2.review(str(bundle))
    assert provider.calls == 2
    assert port2.last_specialist_evidence["reviews"][0]["receipt"]["actual_model"] == "model-a"
    assert port2.last_specialist_evidence["reviews"][0].get("cached") is not True

    # Third call requesting model-a now hits model-a's own cached entry cleanly!
    port3 = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir), provider=provider, routed_tasks=routed, cache=cache,
    )
    port3.review(str(bundle))
    assert provider.calls == 2
    assert port3.last_specialist_evidence["reviews"][0]["cached"] is True
    assert port3.last_specialist_evidence["reviews"][0]["receipt"]["actual_model"] == "model-a"


def test_muse_page_composition_slim_mode_validates_three_checks():
    reviewer = MuseVisionReviewer(mode="page_composition")
    assert reviewer._checks == PAGE_COMPOSITION_CHECKS
    obs = _validate_result(
        {
            "checks": [
                {"check": c, "verdict": "pass", "detail": f"Whole-page {c} is balanced and readable."}
                for c in PAGE_COMPOSITION_CHECKS
            ],
        },
        "p1",
        "a" * 64,
        expected_checks=PAGE_COMPOSITION_CHECKS,
    )
    assert len(obs) == 3
    assert all(o["detail"]["review_method"] == "independent-muse-page-composition-v1" for o in obs)


def test_unify_findings_deduplicates_and_marks_corroborated_source_and_pixel():
    unified = unify_findings(
        spacing_audit={
            "findings": [
                {
                    "page_id": "p1", "visual_id": "v1",
                    "category": "internal_padding", "subtype": "asymmetric_rendered_padding",
                    "severity": "review", "evidence_basis": "measured_source_signal",
                    "detail": "Declared left/right padding differs.",
                    "measured_discrepancy": {"declared_skew_px": 16},
                    "remediation_hint": "Normalize container padding.",
                },
            ],
        },
        pixel_audit={
            "regions": [
                {
                    "page_id": "p1", "visual_id": "v1",
                    "target_bbox_px": [10, 20, 210, 140], "crop_sha256": "c" * 64,
                    "metrics": {"left_margin_fraction": 0.05, "right_margin_fraction": 0.34},
                    "findings": [{"kind": "unbalanced_visual_padding_review", "severity": "review", "remedy": "Rebalance visual padding."}],
                },
            ],
        },
        specialist_evidence={
            "reviews": [
                {
                    "page_id": "p1", "visual_id": "v1", "specialist": "padding_asymmetry",
                    "crop_sha256": "c" * 64,
                    "response": {
                        "margin_balance": {
                            "verdict": "fail", "observed_symptom": True,
                            "observation": "Right margin leaves a 34% empty void.",
                            "visible_evidence": "Empty right band",
                            "location_hint": "Right edge",
                            "repair_hypothesis": "Expand plot width",
                        },
                    },
                },
            ],
        },
    )
    assert unified["schema"] == FINDINGS_SCHEMA
    assert unified["raw_finding_count"] == 3
    assert unified["deduplicated_count"] == 2
    by_key = {f["finding_key"]: f for f in unified["findings"]}
    corroborated = by_key["p1:v1:internal_padding:asymmetric_rendered_padding"]
    assert corroborated["evidence_basis"] == "corroborated_source_and_pixel"
    assert corroborated["sources"] == ["pixel_quality", "spacing_audit"]
    assert corroborated["region_bbox_px"] == [10, 20, 210, 140]
    assert corroborated["crop_sha256"] == "c" * 64
    spec_obs = by_key["p1:v1:padding_asymmetry:margin_balance"]
    assert spec_obs["evidence_basis"] == "vision_specialist_observation"
    assert spec_obs["severity"] == "fail"
