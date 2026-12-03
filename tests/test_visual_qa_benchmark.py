"""WP-55 safe spacing repair integration, CLI wiring, and precision/recall/cost benchmark."""
from __future__ import annotations

import json
from pathlib import Path

from tests.test_capture_plan import _make_pbip, _run_fake_capture
from tests.test_pixel_quality_v2 import _canvas
from vqs.capture_plan import plan_capture
from vqs.cli import main as cli_main
from vqs.pbir import source_digest
from vqs.repair.execute import apply_plan
from vqs.repair.spacing_repair import build_spacing_plan, solve_spacing_repairs
from vqs.review.bundle import pack as pack_bundle
from vqs.review.findings import unify_findings
from vqs.visual.pixel_quality import audit_intersections, inspect_pixels
from vqs.visual.risk import route_suspects
from vqs.visual.spacing_audit import audit_report_spacing, audit_spacing
from vqs.visual.state_diff import diff_visual_states


def _make_defective_spacing_report(tmp_path: Path) -> Path:
    report = _make_pbip(tmp_path, pages=("p1", "p2", "p3"))
    p1_visuals = report / "definition" / "pages" / "p1" / "visuals"
    # Replace default v1 with a 3-card row (uneven gutters + height drift) + drifted chart below.
    (p1_visuals / "v1" / "visual.json").unlink()
    (p1_visuals / "v1").rmdir()
    specs = [
        ("c1", "card", 20, 20, 180, 100),
        ("c2", "card", 204, 20, 180, 112),  # 4px tight gutter + 12px height drift
        ("c3", "card", 440, 20, 180, 100),  # 56px uneven gutter (anchor right=620)
        ("ch1", "clusteredColumnChart", 24, 150, 596, 300),  # 4px left-edge drift from c1 (x=20)
    ]
    for vid, vtype, x, y, w, h in specs:
        vdir = p1_visuals / vid
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "visual.json").write_text(json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
            "name": vid,
            "position": {"x": x, "y": y, "width": w, "height": h, "z": 1},
            "visual": {"visualType": vtype, "objects": {}, "visualContainerObjects": {}},
        }), encoding="utf-8")
    return report


def test_spacing_repair_fixes_disposable_candidate_without_touching_original_or_other_pages(
    tmp_path: Path, monkeypatch,
):
    report = _make_defective_spacing_report(tmp_path)
    original_digest = source_digest(report)

    # Create a verified baseline bundle first.
    renders1 = tmp_path / "renders1"
    _run_fake_capture(monkeypatch, report, renders1)
    bundle1 = tmp_path / "bundle1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")

    built = build_spacing_plan(report)
    assert built["edits"], "expected safe spacing repairs for seeded drift/gutter/size defects"
    assert built["held"] == []

    # Apply plan ONLY to a disposable candidate copy.
    candidate = tmp_path / "candidate" / "Sample.Report"
    applied = apply_plan(built["plan"], str(report), str(candidate))
    assert applied["verdict"] == "applied"
    assert source_digest(report) == original_digest, "original report must remain untouched"

    # Re-audit the repaired candidate -> all targeted spacing defects resolved!
    re_audit = audit_report_spacing(candidate)
    remaining = {f["subtype"] for f in re_audit["findings"]}
    assert "edge_alignment_drift" not in remaining
    assert "peer_size_inconsistency" not in remaining
    assert "gutter_inconsistency" not in remaining

    # Incremental capture planning on the repaired candidate -> only p1 needs re-capture!
    plan = plan_capture(
        candidate,
        baseline_bundle=bundle1,
        scale=1,
        readiness={
            "populated": True, "method": "modeling-mcp:repeat-query",
            "probe_table": "Sales", "query_hash": "1" * 64,
            "rowcount": 120, "data_rows": 120,
            "scope_echo": {"model": "Sample.SemanticModel", "roles": [], "filters": None, "period": None},
        },
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
    )
    assert plan["strategy"] == "incremental_partial_capture"
    assert plan["pages_to_capture"] == ["p1"]
    assert plan["pages_reusable"] == ["p2", "p3"]


def test_spacing_repair_holds_unsafe_snap_that_would_overlap_neighbor():
    pages = [{
        "page": "p1", "width": 800, "height": 400,
        "visuals": [
            {"visual": "a", "type": "card", "position": {"x": 20, "y": 20, "width": 100, "height": 80}},
            {"visual": "blocker", "type": "card", "position": {"x": 10, "y": 120, "width": 14, "height": 80}},
            {"visual": "b", "type": "card", "position": {"x": 24, "y": 120, "width": 100, "height": 80}},
        ],
    }]
    audit = audit_spacing(pages)
    edits, held = solve_spacing_repairs(pages, audit)
    # Snapping b from x=24 to x=20 would overlap blocker (x=10..24) -> must be held!
    assert any(h["visual"] == "b" and "overlap" in (h.get("reason") or "") for h in held)
    assert not any(e["visual"] == "b" and e["path"] == ["position", "x"] for e in edits)


def test_cli_plan_capture_and_spacing_audit_subcommands(tmp_path: Path, capsys):
    report = _make_defective_spacing_report(tmp_path)
    code_plan = cli_main(["plan-capture", str(report), "--scale", "1"])
    assert code_plan == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["schema"] == "vqs.capture-plan/1"
    assert plan_out["total_pages"] == 3

    code_audit = cli_main(["spacing-audit", str(report)])
    assert code_audit == 1  # review_required due to seeded spacing defects
    audit_out = json.loads(capsys.readouterr().out)
    assert audit_out["schema"] == "vqs.spacing-audit/1"
    assert audit_out["finding_count"] >= 3


def test_accuracy_and_efficiency_benchmark_zero_false_fails_and_full_defect_recall(
    tmp_path: Path, monkeypatch,
):
    """P2 benchmark: measure false-positive rate on clean layouts, recall on seeded
    defects across source + pixel + occlusion + state-diff, and screenshot reduction.
    """
    navy = (20, 45, 100)
    dark_bg = (22, 26, 34)
    light_ink = (235, 240, 248)

    # --- A. Clean corpus (4 diverse layouts) -> target 0% auto-fail false positives ---
    clean_source_cases = [
        # 1. Clean executive 3-card + 2-chart grid
        [{"page": "exec", "width": 1280, "height": 720, "visuals": [
            {"visual": "c1", "type": "card", "position": {"x": 20, "y": 20, "width": 402, "height": 110}},
            {"visual": "c2", "type": "card", "position": {"x": 438, "y": 20, "width": 402, "height": 110}},
            {"visual": "c3", "type": "card", "position": {"x": 856, "y": 20, "width": 404, "height": 110}},
            {"visual": "ch1", "type": "clusteredColumnChart", "position": {"x": 20, "y": 150, "width": 612, "height": 550}},
            {"visual": "ch2", "type": "lineChart", "position": {"x": 648, "y": 150, "width": 612, "height": 550}},
        ]}],
        # 2. Centered KPI hero
        [{"page": "hero_kpi", "width": 1280, "height": 720, "visuals": [
            {"visual": "k1", "type": "kpi", "position": {"x": 440, "y": 260, "width": 400, "height": 200}},
        ]}],
        # 3. Intentional asymmetric hero + narrow sidebar
        [{"page": "asym", "width": 1280, "height": 720, "visuals": [
            {"visual": "main", "type": "clusteredColumnChart", "position": {"x": 20, "y": 20, "width": 840, "height": 680}},
            {"visual": "side", "type": "barChart", "position": {"x": 880, "y": 20, "width": 380, "height": 680}},
        ]}],
    ]
    clean_source_fails = sum(audit_spacing(case)["status"] == "fail" for case in clean_source_cases)
    # 4. Clean dark-theme high-contrast chart
    dark_clean = _canvas(200, 140, bg=dark_bg, rects=(
        (20, 10, 120, 20, light_ink),
        (24, 34, 62, 118, light_ink),
        (82, 44, 120, 118, light_ink),
        (140, 54, 178, 118, light_ink),
    ))
    dark_res = inspect_pixels(dark_clean, 200, 140, 3, visual_type="clusteredColumnChart")
    clean_fails = clean_source_fails + int(dark_res["status"] == "fail")
    false_positive_fail_rate = clean_fails / (len(clean_source_cases) + 1)
    assert false_positive_fail_rate == 0.0
    assert dark_res["status"] == "no_pixel_issue_proven"

    # --- B. Seeded defect corpus (10 distinct defect categories) -> target >=95% recall ---
    detected: dict[str, bool] = {}

    # 1-5: Source spacing, padding, design-system drift, and fidelity defects
    seeded_source = audit_spacing(
        [{
            "page": "p1", "width": 1280, "height": 720,
            "visuals": [
                {"visual": "c1", "type": "card", "position": {"x": 20, "y": 20, "width": 300, "height": 100},
                 "padding": {"top": 12, "right": 12, "bottom": 12, "left": 12},
                 "title_font_family": "Segoe UI", "border_shown": True},
                {"visual": "c2", "type": "card", "position": {"x": 324, "y": 20, "width": 300, "height": 112},
                 "padding": {"top": 12, "right": 12, "bottom": 12, "left": 12},
                 "title_font_family": "Segoe UI", "border_shown": True},
                {"visual": "c3", "type": "card", "position": {"x": 664, "y": 20, "width": 300, "height": 100},
                 "padding": {"top": 0, "right": 0, "bottom": 0, "left": 0},
                 "title_font_family": "Arial", "border_shown": True},
                {"visual": "ch1", "type": "clusteredColumnChart", "position": {"x": 24, "y": 160, "width": 600, "height": 400},
                 "title_text": "2024 Revenue (EUR)", "value_axis_end": 100.0,
                 "filter_years": ["2025"], "field_refs": ["Sales.Rev"]},
            ],
        }],
        data_bounds={("p1", "ch1"): {"min": 0.0, "max": 250.0}},
        measure_formats={"Sales.Rev": "$#,0"},
    )
    src_subtypes = {f["subtype"] for f in seeded_source["findings"]}
    detected["edge_drift"] = "edge_alignment_drift" in src_subtypes
    detected["gutter_inconsistency"] = "gutter_inconsistency" in src_subtypes
    detected["peer_size_drift"] = "peer_size_inconsistency" in src_subtypes
    detected["design_system_drift"] = "inconsistent_title_font_family" in src_subtypes
    detected["axis_clip_and_currency"] = {"axis_range_clips_data", "title_format_unit_mismatch"} <= src_subtypes

    # 6-9: Pixel QA v2 defects (28% skew, edge clipping, low contrast, error banner)
    skew_res = inspect_pixels(
        _canvas(200, 140, rects=((12, 16, 130, 26, navy), (12, 36, 130, 120, navy))),
        200, 140, 3, visual_type="clusteredColumnChart",
    )
    clip_res = inspect_pixels(
        _canvas(200, 140, rects=((20, 40, 200, 90, navy),)),
        200, 140, 3, visual_type="clusteredBarChart",
    )
    lowc_res = inspect_pixels(
        _canvas(200, 140, rects=((20, 20, 180, 120, (196, 198, 202)),)),
        200, 140, 3, visual_type="clusteredColumnChart",
    )
    err_res = inspect_pixels(
        _canvas(200, 140, rects=((80, 59, 120, 81, (110, 112, 118)),)),
        200, 140, 3, visual_type="clusteredColumnChart",
    )
    detected["padding_skew_28pct"] = "unbalanced_visual_padding_review" in {f["kind"] for f in skew_res["findings"]}
    detected["edge_clipping"] = "edge_clipping_review" in {f["kind"] for f in clip_res["findings"]}
    detected["low_rendered_contrast"] = "low_rendered_contrast_review" in {f["kind"] for f in lowc_res["findings"]}
    detected["broken_error_banner"] = "broken_or_placeholder_visual_review" in {f["kind"] for f in err_res["findings"]}

    # 10: Intersection occlusion + state-diff regression + routing + deduplication
    buf = bytearray(_canvas(200, 140))
    for y in range(20, 80):
        for x in range(110, 170):
            at = (y * 200 + x) * 3
            buf[at:at + 3] = b"\x14\x20\x40" if (x % 3 == 0) else b"\xf2\xf3\xf6"
    occ = audit_intersections(
        bytes(buf), 200, 140, 3,
        intersections=[{
            "page_id": "p1", "from_visual_id": "s1", "from_visual_type": "slicer",
            "to_visual_id": "ch1", "to_visual_type": "clusteredColumnChart",
            "intersection_bbox_px": [110, 20, 170, 80],
        }],
    )
    sdiff = diff_visual_states(
        [{"page_id": "p1", "visual_id": "ch1", "visual_type": "clusteredColumnChart",
          "width": 160, "height": 100, "channels": 3, "pixels": _canvas(160, 100, rects=((20, 20, 140, 80, navy),))}],
        [{"page_id": "p1", "visual_id": "ch1", "visual_type": "clusteredColumnChart",
          "width": 160, "height": 100, "channels": 3, "pixels": _canvas(160, 100)}],
    )
    detected["occlusion_and_state_diff"] = (
        occ["status"] == "review_required" and sdiff["status"] == "fail"
    )

    recall = sum(detected.values()) / len(detected)
    assert recall == 1.0, f"missed seeded defects: {[k for k, v in detected.items() if not v]}"

    # Suspect routing + unified deduplication connect cleanly.
    routed = route_suspects(spacing_audit=seeded_source, intersection_audit=occ, state_diff=sdiff)
    assert routed["task_count"] >= 3
    unified = unify_findings(spacing_audit=seeded_source, intersection_audit=occ, state_diff=sdiff)
    assert unified["status"] == "fail"
    assert unified["deduplicated_count"] <= unified["raw_finding_count"]

    # --- C. Screenshot reduction efficiency on single-page edit ---
    report = _make_pbip(tmp_path / "bench", pages=("p1", "p2", "p3"))
    renders1 = tmp_path / "bench_r1"
    _run_fake_capture(monkeypatch, report, renders1)
    bundle1 = tmp_path / "bench_b1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")
    v2_path = report / "definition" / "pages" / "p2" / "visuals" / "v2" / "visual.json"
    doc = json.loads(v2_path.read_text(encoding="utf-8"))
    doc["position"]["x"] = 44
    v2_path.write_text(json.dumps(doc), encoding="utf-8")
    plan = plan_capture(
        report,
        baseline_bundle=bundle1,
        scale=1,
        readiness={
            "populated": True, "method": "modeling-mcp:repeat-query",
            "probe_table": "Sales", "query_hash": "1" * 64,
            "rowcount": 120, "data_rows": 120,
            "scope_echo": {"model": "Sample.SemanticModel", "roles": [], "filters": None, "period": None},
        },
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
    )
    reduction_ratio = plan["reused_count"] / plan["total_pages"]
    assert reduction_ratio >= 2 / 3
