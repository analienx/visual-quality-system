"""Adversarial negative-control regression suite for PR #186 Review #6169014907 (R01-R09).

Exercises actual public CLI, MCP stdio, Coordinator (vqs run/fix), Capture,
Bundle verification, Unified Findings, Spacing Audit, and Repair Solver
boundaries so no defect can hide behind isolated helper tests.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest

from tests.test_capture_plan import (
    _SNAP_A,
    _SNAP_B,
    _FakeModeling,
    _make_attestation,
    _make_pbip,
    _png_bytes,
    _run_fake_capture,
)
from tests.test_visual_regions import _scene_bundle
from vqs import capture as capture_mod
from vqs.capture_plan import (
    compute_page_fingerprints,
    plan_capture,
    validate_page_provenance,
)
from vqs.cli import main as cli_main
from vqs.coordinator import run_workflow
from vqs.mcp.server import PROTOCOL_VERSION, serve
from vqs.pbir import source_digest
from vqs.pipeline import visual_qa_report
from vqs.repair.spacing_repair import (
    _invariants_hold,
    _layout_improves,
    build_spacing_plan,
)
from vqs.review.bundle import pack as pack_bundle
from vqs.review.bundle import verify as verify_bundle
from vqs.review.findings import unify_findings
from vqs.review.muse import MuseVisionReviewer
from vqs.review.port import ReviewError, resolve_reviewer
from vqs.visual.qa_orchestrator import run_visual_qa
from vqs.visual.spacing_audit import audit_spacing

# ---------------------------------------------------------------------------
# R01: Missing mandatory visual/fidelity evidence NEVER maps to pass / clean.
# ---------------------------------------------------------------------------


def test_r01_missing_visual_evidence_blocks_pipeline_cli_and_mcp(tmp_path: Path, capsys):
    report = _make_pbip(tmp_path, pages=("p1",))

    # 1. Pipeline wrapper without bundle -> blocked (NOT pass/clean).
    env = visual_qa_report(str(report))
    assert env["static_status"] == "clean"
    assert env["status"] == "blocked"
    assert env["verdict"] == "blocked"
    assert env["coverage"]["visual_acceptance"] == "blocked"
    missing_stages = {m["stage"] for m in env["coverage"]["mandatory_missing"]}
    assert {"pixel_quality", "intersection_audit", "page_composition_review"} <= missing_stages
    assert env["blocked_reasons"]

    # 2. Public CLI `vqs visual-qa <report>` without bundle -> exit 2 (blocked), never 0.
    rc = cli_main(["visual-qa", str(report)])
    assert rc == 2
    cli_doc = json.loads(capsys.readouterr().out)
    assert cli_doc["verdict"] == "blocked"
    assert cli_doc["status"] == "blocked"
    assert cli_doc["static_status"] == "clean"

    # 3. Public MCP `vqs_visual_qa` over stdio without bundle -> blocked, never pass.
    requests = [
        {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "r01-test", "version": "1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "vqs_visual_qa", "arguments": {"report_dir": str(report)}},
        },
    ]
    out_stream = io.StringIO()
    serve(io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n"), out_stream)
    responses = [json.loads(line) for line in out_stream.getvalue().splitlines() if line.strip()]
    mcp_res = json.loads(responses[-1]["result"]["content"][0]["text"])
    assert mcp_res["verdict"] == "blocked"
    assert mcp_res["status"] == "blocked"
    assert mcp_res["static_status"] == "clean"


# ---------------------------------------------------------------------------
# R02: Arbitrary caller 64-hex token NEVER authorizes reuse; pre/post drift blocks.
# ---------------------------------------------------------------------------


def test_r02_bare_caller_snapshot_token_never_reuses_and_pre_post_drift_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    report = _make_pbip(tmp_path)

    # 1. Baseline captured with COUNTROWS-only modeling (NO attestation) + arbitrary caller token.
    renders1 = tmp_path / "renders1"
    m1 = _run_fake_capture(
        monkeypatch, report, renders1,
        data_snapshot_sha256=_SNAP_A,
        attested_snapshot=None,
        seed=1,
    )
    assert m1["page_fingerprints"]["data_snapshot_attested"] is False
    assert m1["page_fingerprints"]["data_snapshot_sha256"] is None
    assert m1["page_fingerprints"]["unattested_caller_snapshot_ignored"] is True
    b1 = tmp_path / "b1"
    pack_bundle(str(report), str(renders1), str(b1), fixer_id="fixer-a")

    # 2. Second run passes the SAME arbitrary caller token while simulated pixels change (seed=99):
    # MUST run full screenshot-all and NEVER reuse stale screenshots!
    calls2: list[list[str]] = []
    renders2 = tmp_path / "renders2"
    m2 = _run_fake_capture(
        monkeypatch, report, renders2,
        baseline_bundle=str(b1),
        calls=calls2,
        data_snapshot_sha256=_SNAP_A,
        attested_snapshot=None,
        seed=99,
    )
    assert m2["capture_strategy"] == "full_capture"
    assert any(c[0] == "screenshot-all" for c in calls2)
    assert all(p["origin"] == "fresh_capture" for p in m2["page_provenance"].values())

    # 3. Pre- vs post-capture modeling attestation drift MUST abort and write NO manifest!
    class _DriftingModeling(_FakeModeling):
        def __init__(self) -> None:
            super().__init__(attested_snapshot=_SNAP_A)
            self._calls = 0

        def readiness(self, scope) -> dict:
            self._calls += 1
            self.attested_snapshot = _SNAP_A if self._calls == 1 else _SNAP_B
            return super().readiness(scope)

    status_payload = {
        "instances": [{
            "pid": 4242,
            "reportDir": str(report),
            "currentFilePath": str(report.with_suffix(".pbip")),
            "bridgeStatus": "connected",
            "hasUnsavedChanges": False,
            "desktopVersion": "2.159.883.0",
        }],
    }

    def fake_bridge(args: list[str], timeout: int) -> tuple[int, str]:
        if args[0] == "--version":
            return 0, "1.0.0"
        if args[0] == "status":
            return 0, json.dumps(status_payload)
        if args[0] == "screenshot-all":
            out_dir = Path(args[args.index("--output-dir") + 1])
            shots = []
            for idx, pid in enumerate(("p1", "p2", "p3")):
                target = out_dir / f"{pid}.png"
                target.write_bytes(_png_bytes(640, 480, seed=idx))
                shots.append({"pageId": pid, "outputPath": str(target), "viewport": "640x480@1x"})
            return 0, json.dumps({"status": "ok", "screenshots": shots, "failures": []})
        raise AssertionError(f"unexpected bridge args: {args}")

    monkeypatch.setattr(capture_mod, "_bridge", fake_bridge)
    renders_drift = tmp_path / "renders_drift"
    with pytest.raises(OSError, match="Data snapshot changed during capture"):
        capture_mod.capture(
            str(report),
            str(renders_drift),
            pid=4242,
            scale=1,
            modeling=_DriftingModeling(),
            viewport="640x480@1x",
        )
    assert not (renders_drift / "capture-manifest.json").exists()

    # 4. Disallowed countrows-only attestation method MUST be rejected!
    bad_att = _make_attestation(source_digest(report), method="countrows-only")
    with pytest.raises(ValueError, match="does not prove data equality"):
        compute_page_fingerprints(report, data_snapshot_attestation=bad_att)


# ---------------------------------------------------------------------------
# R03: Coordinator integration (vqs run/fix) + MuseVisionReviewer(mode="page_composition").
# ---------------------------------------------------------------------------


def test_r03_coordinator_runs_intelligent_visual_qa_and_seals_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    # Verify MuseVisionReviewer(mode="page_composition") has a first-class production caller.
    port, reviewer_id = resolve_reviewer("muse:page_composition")
    assert isinstance(port, MuseVisionReviewer)
    assert port.mode == "page_composition"
    assert reviewer_id == MuseVisionReviewer.reviewer_id

    # Build a calibrated scene bundle so coordinator handoff executes Pixel QA v2 +
    # intersection occlusion + suspect routing + targeted specialists + unified findings.
    report, pre_bundle = _scene_bundle(tmp_path)
    src_manifest = json.loads((pre_bundle / "capture-manifest.json").read_text(encoding="utf-8"))

    def fake_readiness() -> dict:
        return {"verdict": "ready", "missing": []}

    def fake_capture(report_arg: str, renders_arg: str, pid=None, owned_candidate=False, **_kw) -> dict:
        dst = Path(renders_arg)
        dst.mkdir(parents=True, exist_ok=True)
        for member in pre_bundle.iterdir():
            if member.name not in ("bundle.json", "inventory.json"):
                (dst / member.name).write_bytes(member.read_bytes())
        return src_manifest

    import vqs.capture as vqs_cap
    import vqs.powerbi.desktop as vqs_desktop

    monkeypatch.setattr(vqs_desktop, "desktop_spike_readiness", fake_readiness)
    monkeypatch.setattr(vqs_cap, "capture", fake_capture)

    class _CleanReviewer:
        reviewer_id = "independent-page-reviewer"

        def review(self, bundle_dir: str) -> dict:
            authority = verify_bundle(bundle_dir)
            return {
                "observations": [
                    {
                        "page_id": pid,
                        "check": "page_hierarchy",
                        "verdict": "pass",
                        "detail": {"location_and_reason": "Whole-page hierarchy verified cleanly."},
                    }
                    for pid in authority["pages"]
                ],
            }

    class _BlockingSpecialistProvider:
        model = "independent-specialist-model"

        def review_task(self, _task, _page, _crop):
            raise ReviewError("simulated provider outage")

    cfg = {"data_permissions": {"allow_desktop": True}}
    run_root = tmp_path / "runs"

    # 1. Desktop coordinator run without specialist_provider -> seals visual-qa.json & runs Pixel QA v2 + occlusion.
    res = run_workflow(
        report_dir=str(report),
        mode="review",
        scope="desktop",
        config=cfg,
        run_root=str(run_root),
        run_id="r03-coord-ok",
        reviewer=_CleanReviewer(),
    )
    summary = res["summary"]
    assert summary["visual_qa"]["static"] is not None
    assert "capture_plan" in summary["visual_qa"]["static"]
    rt_vqa = summary["visual_qa"]["runtime"]
    assert rt_vqa is not None
    assert rt_vqa["visual_qa_evidence"] == "visual-qa.json"
    qa_file = run_root / "r03-coord-ok" / "visual-qa.json"
    assert qa_file.is_file()
    assert hashlib.sha256(qa_file.read_bytes()).hexdigest() == rt_vqa["visual_qa_sha256"]
    assert "pixel_quality" in rt_vqa["executed_stages"]
    assert "intersection_audit" in rt_vqa["executed_stages"]
    assert "page_composition_review" in rt_vqa["executed_stages"]
    assert rt_vqa["bundle_evidence_mode"] == "current_runtime_fresh"

    # 2. Desktop coordinator run with a blocking specialist provider -> handoff blocks loudly!
    res_blocked = run_workflow(
        report_dir=str(report),
        mode="review",
        scope="desktop",
        config=cfg,
        run_root=str(run_root),
        run_id="r03-coord-spec-blocked",
        reviewer=_CleanReviewer(),
        specialist_provider=_BlockingSpecialistProvider(),
    )
    handoff_stage = next(s for s in res_blocked["stages"] if s["stage"] == "handoff")
    assert handoff_stage["status"] == "blocked"
    assert res_blocked["verdict"] == "blocked"


# ---------------------------------------------------------------------------
# R04: Specialist provider blocks, budget skips, and downgraded observations NEVER clean.
# ---------------------------------------------------------------------------


def test_r04_specialist_blockers_budget_skips_and_downgraded_observations_force_blocked(tmp_path: Path):
    # 1. Exact reproduction from Review #6169014907 R04:
    u1 = unify_findings(
        specialist_evidence={
            "reviews": [{"page_id": "p", "visual_id": "v", "specialist": "kpi_clipping", "status": "blocked_provider"}],
            "skipped_by_budget": 1,
        },
    )
    assert u1["status"] == "blocked"
    subtypes = {f["subtype"] for f in u1["findings"]}
    assert "specialist_provider_blocked" in subtypes
    assert "specialist_budget_exhausted" in subtypes

    # 2. Table/matrix image-only pass on scroll_access/row_total_visibility is downgraded to blocked!
    u2 = unify_findings(
        specialist_evidence={
            "reviews": [{
                "page_id": "p1",
                "visual_id": "tbl1",
                "specialist": "table_matrix_overflow",
                "response": {
                    "scroll_access": {"verdict": "pass", "observation": "Looks fine in still."},
                    "row_total_visibility": {"verdict": "pass", "observation": "Looks fine in still."},
                },
            }],
        },
    )
    assert u2["status"] == "blocked"
    assert {f["subtype"] for f in u2["findings"]} == {"scroll_access", "row_total_visibility"}

    # 3. Orchestrator propagates port.review() observations (including specialist_review_coverage: blocked).
    report, bundle = _scene_bundle(tmp_path)

    class _AllPassProvider:
        model = "independent-vision-model"

        def review_task(self, task, _page, _crop):
            return {
                "answer": {
                    check: {
                        "verdict": "pass",
                        "observed_symptom": False,
                        "observation": f"Measured visible check {check} cleanly on target crop.",
                        "visible_evidence": f"Visible boundary detail confirmed for {check} in crop.",
                        "location_hint": "Center plot area",
                        "severity_proposal": "none",
                        "repair_hypothesis": None,
                        "cannot_establish": [],
                    }
                    for check in task.checks
                },
                "receipt": {
                    "task_id": task.task_id,
                    "provider": "fake",
                    "actual_model": self.model,
                    "model_provenance": "provider_runtime_event",
                    "effort": "high",
                },
            }

    res = run_visual_qa(
        report,
        bundle_dir=bundle,
        provider=_AllPassProvider(),
        max_tasks=1,
        bundle_freshly_captured=True,
    )
    assert res["specialist_observations"] is not None
    assert res["unified_findings"]["status"] in ("fail", "blocked")
    assert res["status"] in ("fail", "blocked")
    assert any(f["subtype"] == "specialist_review_coverage" for f in res["unified_findings"]["findings"])


# ---------------------------------------------------------------------------
# R05: Historical bundle mismatching current runtime snapshot/plan is flagged & blocked.
# ---------------------------------------------------------------------------


def test_r05_historical_bundle_mismatching_current_runtime_is_blocked_for_acceptance(tmp_path: Path):
    report, bundle = _scene_bundle(tmp_path)
    res = run_visual_qa(
        report,
        bundle_dir=bundle,
        baseline_bundle=bundle,
        data_snapshot_sha256=_SNAP_A,
        viewport="1920x1080@2x",
    )
    assert "pixel_quality" in res["coverage"]["executed_stages"]
    assert "intersection_audit" in res["coverage"]["executed_stages"]
    assert res["coverage"]["bundle_evidence_mode"] == "historical_bundle_only"
    assert res["coverage"]["bundle_runtime_mismatches"]
    assert any(b["stage"] == "bundle_runtime_freshness" for b in res["coverage"]["blocked_stages"])
    assert res["coverage"]["visual_acceptance"] == "blocked"
    assert res["status"] in ("fail", "blocked")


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


def test_r07_repair_solver_rejects_same_count_regression_min_size_and_empty_edits(tmp_path: Path):
    # 1. Same-count worsening of edge_alignment_drift magnitude (2px -> 6px) MUST be rejected!
    page = {
        "page": "p1",
        "width": 800,
        "height": 600,
        "visuals": [
            {"visual": "a", "type": "card", "position": {"x": 20, "y": 20, "width": 200, "height": 100}},
            {"visual": "b", "type": "card", "position": {"x": 22, "y": 140, "width": 200, "height": 100}},
        ],
    }
    before_coords = {
        "a": {"x": 20, "y": 20, "width": 200, "height": 100},
        "b": {"x": 22, "y": 140, "width": 200, "height": 100},
    }
    worse_coords = {
        "a": {"x": 20, "y": 20, "width": 200, "height": 100},
        "b": {"x": 26, "y": 140, "width": 200, "height": 100},  # same 1 finding, worse delta 2px -> 6px!
    }
    ok, why = _layout_improves(page, before_coords, worse_coords)
    assert ok is False
    assert "magnitude" in (why or "")

    # 2. Shrinking a visual below safe minimum dimensions MUST be rejected!
    ok_min, why_min = _invariants_hold(
        {"a": {"x": 20, "y": 20, "width": 100, "height": 60}},
        {"a": {"x": 20, "y": 20, "width": 20, "height": 60}},
        800, 600,
    )
    assert ok_min is False
    assert "below minimum" in (why_min or "")

    # 3. Clean report with edits == [] -> net_improvement_verified MUST be False!
    clean_report = _make_pbip(tmp_path, pages=("p1",))
    built = build_spacing_plan(clean_report)
    assert built["edits"] == []
    assert built["verification"]["no_edits_applied"] is True
    assert built["verification"]["net_improvement_verified"] is False
    assert built["verification"]["rendered_verification_status"] == "not_applicable_no_edits"


# ---------------------------------------------------------------------------
# R08: Null manifest snapshot, forged hash chain, and parent bundle linkage.
# ---------------------------------------------------------------------------


def test_r08_provenance_rejects_null_snapshot_forged_chain_and_checks_parent_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    report = _make_pbip(tmp_path)
    fps = compute_page_fingerprints(
        report,
        scale=1,
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        viewport="640x480@1x",
    )
    src = fps["source_sha256"]
    p1_fp = fps["pages"]["p1"]
    carried_entry = {
        "origin": "carried_verified",
        "page_fingerprint": p1_fp,
        "carried_from_page_fingerprint": p1_fp,
        "carried_from_bundle_sha256": "9" * 64,
        "original_source_sha256": src,
        "data_snapshot_sha256": _SNAP_A,
        "sha256": "f" * 64,
    }

    # 1. Carried page when page_fingerprints has data_snapshot_sha256=None MUST fail closed!
    fps_null = dict(fps, data_snapshot_sha256=None, data_snapshot_attested=False, data_snapshot_attestation=None)
    probs_null = validate_page_provenance(
        {"p1": carried_entry, "p2": dict(carried_entry, page_fingerprint=fps["pages"]["p2"], carried_from_page_fingerprint=fps["pages"]["p2"]), "p3": dict(carried_entry, page_fingerprint=fps["pages"]["p3"], carried_from_page_fingerprint=fps["pages"]["p3"])},
        expected_pages=["p1", "p2", "p3"],
        page_images={"p1": "p1.png", "p2": "p2.png", "p3": "p3.png"},
        files={"p1.png": "f" * 64, "p2.png": "f" * 64, "p3.png": "f" * 64},
        page_fingerprints=fps_null,
        manifest_source_sha256=src,
    )
    assert any("lacks attested manifest data_snapshot_sha256" in p for p in probs_null)

    # 2. Forged global_fingerprint breaking hash chain MUST fail closed!
    fps_forged = dict(fps, global_fingerprint="0" * 64)
    probs_forged = validate_page_provenance(
        {"p1": {"origin": "fresh_capture", "page_fingerprint": p1_fp, "sha256": "f" * 64},
         "p2": {"origin": "fresh_capture", "page_fingerprint": fps["pages"]["p2"], "sha256": "f" * 64},
         "p3": {"origin": "fresh_capture", "page_fingerprint": fps["pages"]["p3"], "sha256": "f" * 64}},
        expected_pages=["p1", "p2", "p3"],
        page_images={"p1": "p1.png", "p2": "p2.png", "p3": "p3.png"},
        files={"p1.png": "f" * 64, "p2.png": "f" * 64, "p3.png": "f" * 64},
        page_fingerprints=fps_forged,
        manifest_source_sha256=src,
    )
    assert any("hash chain mismatch" in p for p in probs_forged)

    # 3. Real parent bundle lineage verification: verified vs unverified vs wrong parent.
    r1 = tmp_path / "r1"
    _run_fake_capture(monkeypatch, report, r1)
    b1 = tmp_path / "b1"
    pack_bundle(str(report), str(r1), str(b1), fixer_id="fixer-a")

    r2 = tmp_path / "r2"
    _run_fake_capture(monkeypatch, report, r2, baseline_bundle=str(b1))
    b2 = tmp_path / "b2"
    pack_bundle(str(report), str(r2), str(b2), fixer_id="fixer-a")

    v_unverified = verify_bundle(str(b2), report=str(report))
    assert v_unverified["lineage_status"] == "parent_bundle_unverified"

    v_verified = verify_bundle(str(b2), report=str(report), parent_bundle_dirs=[str(b1)])
    assert v_verified["lineage_status"] == "parent_bundle_verified"

    with pytest.raises(ValueError, match="parent bundle not found"):
        verify_bundle(str(b2), report=str(report), parent_bundle_dirs=[])


# ---------------------------------------------------------------------------
# R09: Viewport contradiction refuses manifest; None == None viewport NEVER reuses.
# ---------------------------------------------------------------------------


def test_r09_viewport_contradiction_and_unproven_none_viewport_refuse_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    report = _make_pbip(tmp_path)
    status_payload = {
        "instances": [{
            "pid": 4242,
            "reportDir": str(report),
            "currentFilePath": str(report.with_suffix(".pbip")),
            "bridgeStatus": "connected",
            "hasUnsavedChanges": False,
            "desktopVersion": "2.159.883.0",
        }],
    }

    def make_bridge(bridge_vp: str | None):
        def fake_bridge(args: list[str], timeout: int) -> tuple[int, str]:
            if args[0] == "--version":
                return 0, "1.0.0"
            if args[0] == "status":
                return 0, json.dumps(status_payload)
            if args[0] == "screenshot-all":
                out_dir = Path(args[args.index("--output-dir") + 1])
                shots = []
                for idx, pid in enumerate(("p1", "p2", "p3")):
                    target = out_dir / f"{pid}.png"
                    target.write_bytes(_png_bytes(640, 480, seed=idx))
                    entry = {"pageId": pid, "outputPath": str(target)}
                    if bridge_vp is not None:
                        entry["viewport"] = bridge_vp
                    shots.append(entry)
                return 0, json.dumps({"status": "ok", "screenshots": shots, "failures": []})
            raise AssertionError(f"unexpected bridge args: {args}")
        return fake_bridge

    # 1. Explicit caller viewport contradicts Bridge measured viewport -> raises OSError before manifest!
    monkeypatch.setattr(capture_mod, "_bridge", make_bridge("640x480@1x"))
    r_mismatch = tmp_path / "r_mismatch"
    with pytest.raises(OSError, match="contradicts Bridge measured viewport"):
        capture_mod.capture(
            str(report), str(r_mismatch), pid=4242, scale=1,
            modeling=_FakeModeling(attested_snapshot=_SNAP_A),
            viewport="1920x1080@2x",
        )
    assert not (r_mismatch / "capture-manifest.json").exists()

    # 2. Explicit caller viewport when Bridge reports NO viewport -> raises OSError before manifest!
    monkeypatch.setattr(capture_mod, "_bridge", make_bridge(None))
    r_unverified_vp = tmp_path / "r_unverified_vp"
    with pytest.raises(OSError, match="could not be verified against Bridge measured viewport"):
        capture_mod.capture(
            str(report), str(r_unverified_vp), pid=4242, scale=1,
            modeling=_FakeModeling(attested_snapshot=_SNAP_A),
            viewport="640x480@1x",
        )
    assert not (r_unverified_vp / "capture-manifest.json").exists()

    # 3. Baseline captured with NO measured viewport (None) + current viewport=None -> NEVER reuses!
    r_none = tmp_path / "r_none"
    capture_mod.capture(
        str(report), str(r_none), pid=4242, scale=1,
        modeling=_FakeModeling(attested_snapshot=_SNAP_A),
        viewport=None,
    )
    b_none = tmp_path / "b_none"
    pack_bundle(str(report), str(r_none), str(b_none), fixer_id="fixer-a")

    plan = plan_capture(
        report,
        baseline_bundle=b_none,
        scale=1,
        readiness={
            "populated": True, "method": "modeling-mcp:repeat-query",
            "probe_table": "Sales", "query_hash": "1" * 64,
            "rowcount": 120, "data_rows": 120,
            "scope_echo": {"model": "Sample.SemanticModel", "roles": [], "filters": None, "period": None},
        },
        data_snapshot_attestation=_make_attestation(source_digest(report), snapshot_sha256=_SNAP_A),
        desktop_version="2.159.883.0",
        bridge_version=[1, 0, 0],
        viewport=None,
    )
    assert plan["strategy"] == "full_capture"
    assert plan["reused_count"] == 0
    assert all(d["reason"] == "unproven_runtime_viewport" for d in plan["decisions"].values())
