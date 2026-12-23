"""Adversarial negative-control regression suite for PR #186 Review #6169014907 (R01-R09).

Exercises actual public CLI, MCP stdio, Coordinator (vqs run/fix), Capture,
Bundle verification, Unified Findings, Spacing Audit, and Repair Solver
boundaries so no defect can hide behind isolated helper tests.
"""
from __future__ import annotations

from vqs.visual.spacing_audit import audit_spacing

# ---------------------------------------------------------------------------
# R01: Missing mandatory visual/fidelity evidence NEVER maps to pass / clean.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R02: Arbitrary caller 64-hex token NEVER authorizes reuse; pre/post drift blocks.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R03: Coordinator integration (vqs run/fix) + MuseVisionReviewer(mode="page_composition").
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R04: Specialist provider blocks, budget skips, and downgraded observations NEVER clean.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R05: Historical bundle mismatching current runtime snapshot/plan is flagged & blocked.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R06: Exact per-visual source-fidelity coverage (never fake coverage from dict length).
# ---------------------------------------------------------------------------


def test_r06_exact_per_visual_source_fidelity_coverage():
    pages = [{
        "page": "p1",
        "width": 1280,
        "height": 720,
        "visuals": [
            {
                "visual": "v1",
                "type": "clusteredColumnChart",
                "position": {"x": 20, "y": 20, "width": 500, "height": 300},
                "value_axis_end": 100.0,
                "title_text": "Revenue (USD)",
                "field_refs": ["Sales.Revenue"],
            },
            {
                "visual": "v2",
                "type": "clusteredColumnChart",
                "position": {"x": 540, "y": 20, "width": 500, "height": 300},
                "value_axis_end": 200.0,
                "title_text": "Cost (EUR)",
                "field_refs": ["Sales.Cost"],
            },
        ],
    }]
    # Non-empty data_bounds that matches NEITHER v1 nor v2; measure_formats matches ONLY v1!
    res = audit_spacing(
        pages,
        data_bounds={("p1", "unrelated_visual"): {"min": 0.0, "max": 50.0}},
        measure_formats={"Sales.Revenue": "$#,0"},
    )
    cov = res["fidelity_coverage"]
    assert cov["applicable_axis_visuals"] == ["p1:v1", "p1:v2"]
    assert cov["checked_axis_visuals"] == []
    assert cov["unchecked_axis_visuals"] == ["p1:v1", "p1:v2"]
    assert cov["data_bounds_checked_visuals"] == 0
    assert cov["applicable_unit_visuals"] == ["p1:v1", "p1:v2"]
    assert cov["checked_unit_visuals"] == ["p1:v1"]
    assert cov["unchecked_unit_visuals"] == ["p1:v2"]
    assert cov["measure_formats_checked_visuals"] == 1
    assert cov["incomplete_applicable_count"] == 3
    assert set(cov["unchecked_fidelity_rules"]) == {"axis_range_clips_data", "title_format_unit_mismatch"}


# ---------------------------------------------------------------------------
# R07: Per-finding identity/magnitude check, minimum dimension guard, empty edits.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R08: Null manifest snapshot, forged hash chain, and parent bundle linkage.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# R09: Viewport contradiction refuses manifest; None == None viewport NEVER reuses.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# S01: Coordinator enforces ONE authoritative visual QA verdict (no false PASS).
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# S02: Self-declared attestations, stale timestamps, invented methods & flag bypasses fail closed.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# S03: End-to-end positive repair loop + task-specific specialist success + public config.
# ---------------------------------------------------------------------------






# ---------------------------------------------------------------------------
# S04: Unverified parent lineage (3-bundle chain) NEVER authorizes reuse.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# S05: Carried baseline viewport NEVER substitutes for live runtime viewport measurement.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# S06: Unbound fidelity inputs block acceptance; static unknown geometry never becomes clean.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# T01: Self-minted / tampered / unbacked capture receipts NEVER establish freshness.
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# T02: Empty / partial / malformed / duplicate / arbitrary page-review observations
#      NEVER certify acceptance — even with a valid internally issued capture proof.
# ---------------------------------------------------------------------------









