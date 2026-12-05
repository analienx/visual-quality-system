"""WP-55 coordinated Visual QA integration, vertical/horizontal spacing repairs, CLI/MCP, and benchmark."""
from __future__ import annotations

import io
import json
from pathlib import Path

from tests.test_capture_plan import (
    _SNAP_A,
    _SNAP_B,
    _make_attestation,
    _make_pbip,
    _run_fake_capture,
)
from tests.test_pixel_quality_v2 import _canvas
from tests.test_visual_regions import _scene_bundle
from vqs.capture_plan import plan_capture
from vqs.cli import main as cli_main
from vqs.mcp.server import PROTOCOL_VERSION, serve
from vqs.pbir import source_digest
from vqs.repair.execute import apply_plan
from vqs.repair.spacing_repair import build_spacing_plan, solve_spacing_repairs
from vqs.review.bundle import pack as pack_bundle
from vqs.visual.pixel_quality import audit_intersections, inspect_pixels
from vqs.visual.qa_orchestrator import SCHEMA as VQA_SCHEMA
from vqs.visual.qa_orchestrator import run_visual_qa
from vqs.visual.spacing_audit import audit_report_spacing, audit_spacing
from vqs.visual.state_diff import diff_visual_states


def _make_defective_spacing_report(tmp_path: Path) -> Path:
    report = _make_pbip(tmp_path, pages=("p1", "p2", "p3"))
    p1_visuals = report / "definition" / "pages" / "p1" / "visuals"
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


def test_spacing_repair_fixes_disposable_candidate_with_verified_net_improvement(
    tmp_path: Path, monkeypatch,
):
    report = _make_defective_spacing_report(tmp_path)
    original_digest = source_digest(report)

    renders1 = tmp_path / "renders1"
    _run_fake_capture(monkeypatch, report, renders1, data_snapshot_sha256=_SNAP_A)
    bundle1 = tmp_path / "bundle1"
    pack_bundle(str(report), str(renders1), str(bundle1), fixer_id="fixer-a")

    built = build_spacing_plan(report)
    assert built["edits"]
    assert built["held"] == []
    # F05: sibling Sales.tmdl formatString automatically loaded on report!
    assert built["audit"]["fidelity_coverage"]["measure_formats_source"] == "tmdl_local_model"
    assert built["audit"]["fidelity_coverage"]["measure_formats_count"] >= 1
    # F09: solver proves objective net reduction in layout findings!
    assert built["verification"]["net_improvement_verified"] is True
    assert built["verification"]["after_layout_finding_count"] < built["verification"]["before_layout_finding_count"]

    candidate = tmp_path / "candidate" / "Sample.Report"
    applied = apply_plan(built["plan"], str(report), str(candidate))
    assert applied["verdict"] == "applied"
    assert source_digest(report) == original_digest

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
        data_snapshot_attestation=_make_attestation(source_digest(candidate), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
        viewport="640x480@1x",
        _trusted_live_modeling=True,
    )
    assert plan["strategy"] == "incremental_partial_capture"
    assert plan["pages_to_capture"] == ["p1"]
    assert plan["pages_reusable"] == ["p2", "p3"]


def test_f08_f09_vertical_gutter_repair_and_overlap_regression_veto():
    """F08: vertical gutter unevenness is repaired via y-axis; F09: overlapping snap is held."""
    # 1. Vertical column of 3 stacked cards with uneven vertical gutters (4px vs 44px -> equal 24px).
    vertical_pages = [{
        "page": "p1", "width": 800, "height": 600,
        "visuals": [
            {"visual": "v1", "type": "card", "position": {"x": 20, "y": 20, "width": 200, "height": 100}},
            {"visual": "v2", "type": "card", "position": {"x": 20, "y": 124, "width": 200, "height": 100}},
            {"visual": "v3", "type": "card", "position": {"x": 20, "y": 268, "width": 200, "height": 100}},
        ],
    }]
    audit_v = audit_spacing(vertical_pages)
    edits_v, held_v = solve_spacing_repairs(vertical_pages, audit_v)
    assert held_v == []
    assert any(e["visual"] == "v2" and e["path"] == ["position", "y"] and e["new"] == 144 for e in edits_v)

    # 2. Snapping an edge that would overlap a neighbor is held cleanly.
    blocked_pages = [{
        "page": "p1", "width": 800, "height": 400,
        "visuals": [
            {"visual": "a", "type": "card", "position": {"x": 20, "y": 20, "width": 100, "height": 80}},
            {"visual": "blocker", "type": "card", "position": {"x": 10, "y": 120, "width": 14, "height": 80}},
            {"visual": "b", "type": "card", "position": {"x": 24, "y": 120, "width": 100, "height": 80}},
        ],
    }]
    audit_b = audit_spacing(blocked_pages)
    edits_b, held_b = solve_spacing_repairs(blocked_pages, audit_b)
    assert any(h.get("visual") == "b" and "overlap" in (h.get("reason") or "") for h in held_b)
    # The original x=20 snap is still refused. The new optimizer may
    # instead safely move b AWAY from the blocker and open a 6px gutter.
    b_moves = [e for e in edits_b if e["visual"] == "b" and e["path"] == ["position", "x"]]
    assert len(b_moves) == 1 and b_moves[0]["new"] == 30
    assert b_moves[0]["basis"] == "advisory"


def test_f01_coordinated_visual_qa_orchestrator_cli_and_mcp(tmp_path: Path, capsys):
    """F01: one coordinated call orchestrates capture plan, spacing, pixel QA,
    intersection occlusion, state diff, suspect routing, cached specialists,
    unified findings, and safe repair planning—accessible from Python, CLI, and MCP.
    """
    report, bundle = _scene_bundle(tmp_path)
    navy = (20, 45, 100)
    clean_chart = _canvas(160, 100, rects=((20, 20, 140, 80, navy),))

    class _FakeProvider:
        model = "independent-vision-model"

        def __init__(self) -> None:
            self.calls = 0

        def review_task(self, task, _page, _crop):
            self.calls += 1
            answer = {
                check: {
                    "verdict": "pass",
                    "observed_symptom": False,
                    "observation": f"Verified {check} cleanly on crop.",
                    "visible_evidence": f"Target pixels readable for {check}.",
                    "location_hint": "Center body",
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
                    "actual_model": self.model,
                    "model_provenance": "provider_runtime_event",
                    "effort": "high",
                },
            }

    provider = _FakeProvider()
    cache_file = tmp_path / "vqa-cache.json"
    out = run_visual_qa(
        report,
        bundle_dir=bundle,
        state_before_crops=[{"page_id": "p1", "visual_id": "v1", "visual_type": "card",
                             "width": 160, "height": 100, "channels": 3, "pixels": clean_chart}],
        state_after_crops=[{"page_id": "p1", "visual_id": "v1", "visual_type": "card",
                            "width": 160, "height": 100, "channels": 3, "pixels": clean_chart}],
        state_source_visual_id="slicer1",
        expected_filtered_targets=["v1"],
        provider=provider,
        cache_path=cache_file,
        scale=1,
    )
    assert out["schema"] == VQA_SCHEMA
    executed = set(out["coverage"]["executed_stages"])
    assert {
        "capture_plan", "spacing_audit", "pixel_quality", "intersection_audit",
        "state_diff", "suspect_routing", "unified_findings", "spacing_repair_plan",
    } <= executed
    assert out["pixel_audit"] is not None
    assert out["intersection_audit"] is not None
    assert out["state_diff"] is not None

    # CLI `vqs visual-qa` executes the coordinated pipeline directly.
    code_cli = cli_main(["visual-qa", str(report), "--bundle", str(bundle), "--scale", "1"])
    assert code_cli in (0, 1)
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["schema"] == VQA_SCHEMA
    assert "pixel_quality" in cli_payload["coverage"]["executed_stages"]
    assert "intersection_audit" in cli_payload["coverage"]["executed_stages"]

    # MCP `vqs_visual_qa` executes the coordinated pipeline over JSON-RPC stdio!
    requests = [
        json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                               "clientInfo": {"name": "vqs-test", "version": "0"}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "vqs_visual_qa",
                               "arguments": {"report_dir": str(report),
                                             "bundle_dir": str(bundle),
                                             "scale": 1}}}),
    ]
    out_buf = io.StringIO()
    serve(io.StringIO("\n".join(requests) + "\n"), out_buf)
    responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    mcp_res = json.loads(responses[-1]["result"]["content"][0]["text"])
    assert mcp_res["tool"] == "vqs.visual_qa"
    assert mcp_res["schema"] == VQA_SCHEMA
    assert "unified_findings" in mcp_res


def test_f12_seeded_benchmark_with_actual_bridge_call_counts(tmp_path: Path, monkeypatch):
    """F12: measures actual Bridge CLI screenshot calls, false-positive rate on synthetic
    clean layouts, and recall on seeded synthetic defects (including foreground occlusion
    and changed-data identical-rowcount invalidation).
    """
    navy = (20, 45, 100)
    dark_bg = (22, 26, 34)
    light_ink = (235, 240, 248)

    # A. Synthetic clean layouts -> 0 auto-fail false positives.
    clean_cases = [
        [{"page": "exec", "width": 1280, "height": 720, "visuals": [
            {"visual": "c1", "type": "card", "position": {"x": 20, "y": 20, "width": 402, "height": 110}},
            {"visual": "c2", "type": "card", "position": {"x": 438, "y": 20, "width": 402, "height": 110}},
            {"visual": "c3", "type": "card", "position": {"x": 856, "y": 20, "width": 404, "height": 110}},
            {"visual": "ch1", "type": "clusteredColumnChart", "position": {"x": 20, "y": 150, "width": 612, "height": 550}},
            {"visual": "ch2", "type": "lineChart", "position": {"x": 648, "y": 150, "width": 612, "height": 550}},
        ]}],
        [{"page": "hero_kpi", "width": 1280, "height": 720, "visuals": [
            {"visual": "k1", "type": "kpi", "position": {"x": 440, "y": 260, "width": 400, "height": 200}},
        ]}],
        [{"page": "asym", "width": 1280, "height": 720, "visuals": [
            {"visual": "main", "type": "clusteredColumnChart", "position": {"x": 20, "y": 20, "width": 840, "height": 680}},
            {"visual": "side", "type": "barChart", "position": {"x": 880, "y": 20, "width": 380, "height": 680}},
        ]}],
    ]
    dark_clean = _canvas(200, 140, bg=dark_bg, rects=(
        (20, 10, 120, 20, light_ink),
        (24, 34, 62, 118, light_ink),
        (82, 44, 120, 118, light_ink),
        (140, 54, 178, 118, light_ink),
    ))
    assert all(audit_spacing(c)["status"] != "fail" for c in clean_cases)
    assert inspect_pixels(dark_clean, 200, 140, 3, visual_type="clusteredColumnChart")["status"] == "no_pixel_issue_proven"

    # B. Seeded synthetic defects including F04 foreground opaque shape covering chart.
    occ_cover = audit_intersections(
        _canvas(200, 140, rects=((20, 20, 160, 100, (210, 215, 225)),)),
        200, 140, 3,
        intersections=[{
            "page_id": "p1",
            "from_visual_id": "cover_rect", "from_visual_type": "shape",
            "to_visual_id": "sales_chart", "to_visual_type": "clusteredColumnChart",
            "from_z_order": 9, "to_z_order": 1, "layering": "first_above_second",
            "intersection_bbox_px": [20, 20, 160, 100],
        }],
    )
    assert occ_cover["status"] == "review_required"
    assert occ_cover["intersections"][0]["classification"] == "rendered_occlusion_suspect"
    assert inspect_pixels(
        _canvas(200, 140, rects=((20, 40, 200, 90, navy),)),
        200, 140, 3, visual_type="clusteredBarChart",
    )["status"] == "review_required"
    assert diff_visual_states([], [])["status"] == "blocked"

    # C. Actual Bridge screenshot call-count benchmark (not planner estimates!).
    report = _make_pbip(tmp_path / "bench", pages=("p1", "p2", "p3"))
    calls_initial: list[list[str]] = []
    r1 = tmp_path / "bench_r1"
    _run_fake_capture(monkeypatch, report, r1, calls=calls_initial, data_snapshot_sha256=_SNAP_A)
    b1 = tmp_path / "bench_b1"
    pack_bundle(str(report), str(r1), str(b1), fixer_id="fixer-a")

    # 1. Single-page visual edit with proven unchanged data snapshot -> 1 Bridge `screenshot` call vs 3 pages!
    v2 = report / "definition" / "pages" / "p2" / "visuals" / "v2" / "visual.json"
    doc = json.loads(v2.read_text(encoding="utf-8"))
    doc["position"]["x"] = 44
    v2.write_text(json.dumps(doc), encoding="utf-8")
    calls_partial: list[list[str]] = []
    r2 = tmp_path / "bench_r2"
    _run_fake_capture(
        monkeypatch, report, r2, baseline_bundle=str(b1),
        calls=calls_partial, data_snapshot_sha256=_SNAP_A, seed=5,
    )
    actual_shot_calls = [c for c in calls_partial if c[0] in ("screenshot", "screenshot-all")]
    assert len(actual_shot_calls) == 1
    assert actual_shot_calls[0][:2] == ["screenshot", "p2"]

    # 2. Changed data snapshot with SAME rowcount=120 -> forces full `screenshot-all` (0 stale reuse)!
    calls_data_changed: list[list[str]] = []
    r3 = tmp_path / "bench_r3"
    _run_fake_capture(
        monkeypatch, report, r3, baseline_bundle=str(b1),
        calls=calls_data_changed, rowcount=120, data_snapshot_sha256=_SNAP_B, seed=9,
    )
    assert any(c[0] == "screenshot-all" for c in calls_data_changed)
