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
    with pytest.raises(ValueError, match="not an allowlisted"):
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
        return {**src_manifest, "desktop": {"pid": pid if isinstance(pid, int) and pid > 0 else 4242}}

    import vqs.capture as vqs_cap
    import vqs.powerbi.desktop as vqs_desktop

    monkeypatch.setattr(vqs_desktop, "desktop_spike_readiness", fake_readiness)
    monkeypatch.setattr(vqs_cap, "capture", fake_capture)

    class _CleanReviewer:
        reviewer_id = "independent-page-reviewer"

        def review(self, bundle_dir: str) -> dict:
            from vqs.review.muse import PAGE_COMPOSITION_CHECKS

            authority = verify_bundle(bundle_dir)
            return {
                "observations": [
                    {
                        "page_id": pid,
                        "check": chk,
                        "verdict": "pass",
                        "detail": {"location_and_reason": f"Whole-page {chk} verified cleanly."},
                    }
                    for pid in authority["pages"]
                    for chk in PAGE_COMPOSITION_CHECKS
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
        _trusted_live_modeling=True,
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
        _trusted_live_modeling=True,
    )
    assert plan["strategy"] == "full_capture"
    assert plan["reused_count"] == 0
    assert all(d["reason"] == "unproven_runtime_viewport" for d in plan["decisions"].values())


# ---------------------------------------------------------------------------
# S01: Coordinator enforces ONE authoritative visual QA verdict (no false PASS).
# ---------------------------------------------------------------------------


def test_s01_coordinator_blocks_uncalibrated_renders_and_injected_qa_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    from tests.test_u6_reviewer import _composition_pass, _run_review, _SyntheticReviewer

    reviewer = _SyntheticReviewer(observations=_composition_pass("P1"))

    # 1. Uncalibrated raw-window capture (no verified canvas for visual crops) MUST block!
    env_uncal = _run_review(
        tmp_path / "uncal", monkeypatch, reviewer, "s01-uncal", calibrated_canvas=False,
    )
    handoff_uncal = next(s for s in env_uncal["stages"] if s["stage"] == "handoff")
    assert handoff_uncal["status"] == "blocked"
    assert env_uncal["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_uncal["verdict"] == "blocked"

    # 2. Injected exception inside run_visual_qa MUST block coordinator (never pass)!
    import vqs.visual.qa_orchestrator as qa_mod

    def _boom(*_args, **_kwargs):
        raise ValueError("injected QA failure")

    monkeypatch.setattr(qa_mod, "run_visual_qa", _boom)
    env_exc = _run_review(
        tmp_path / "exc", monkeypatch, reviewer, "s01-exc", calibrated_canvas=True,
    )
    handoff_exc = next(s for s in env_exc["stages"] if s["stage"] == "handoff")
    assert handoff_exc["status"] == "blocked"
    assert "injected QA failure" in handoff_exc["reason"]
    assert env_exc["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_exc["verdict"] == "blocked"


# ---------------------------------------------------------------------------
# S02: Self-declared attestations, stale timestamps, invented methods & flag bypasses fail closed.
# ---------------------------------------------------------------------------


def test_s02_self_declared_attestation_and_boolean_freshness_bypass_rejected(tmp_path: Path):
    from vqs.capture_plan import SNAPSHOT_ATTESTATION_SCHEMA, validate_snapshot_attestation

    report, bundle = _scene_bundle(tmp_path)
    src = source_digest(report)

    # 1. Exact GPT-6.2 probe: invented method + 2000 timestamp MUST fail validation!
    forged = {
        "schema": SNAPSHOT_ATTESTATION_SCHEMA,
        "snapshot_sha256": _SNAP_A,
        "method": "invented-not-a-real-method",
        "desktop_pid": 1,
        "model": "made-up",
        "source_sha256": src,
        "observed_utc": "2000-01-01T00:00:00Z",
        "attested_by": "modeling_port",
    }
    validated, err = validate_snapshot_attestation(forged, expected_source_sha256=src)
    assert validated is None and err is not None

    # 2. Even an allowlisted method with stale 2000 timestamp MUST fail freshness!
    stale = dict(forged, method="tabular-metadata-and-table-checksums-v1")
    validated_stale, err_stale = validate_snapshot_attestation(stale, expected_source_sha256=src)
    assert validated_stale is None and "stale" in (err_stale or "")

    # 3. Even a well-formed fresh dict supplied by a standalone caller to plan_capture()
    # MUST NOT set data_snapshot_proven=True or authorize reuse!
    fresh_caller_att = _make_attestation(src, snapshot_sha256=_SNAP_A)
    plan = plan_capture(
        report,
        baseline_bundle=bundle,
        scale=1,
        data_snapshot_attestation=fresh_caller_att,
        viewport="640x360@1x",
        allow_unresolved_model=True,
    )
    assert plan["data_snapshot_proven"] is False
    assert plan["cross_revision_reuse_enabled"] is False
    assert plan["strategy"] == "full_capture"

    # 4. Boolean bundle_freshly_captured bypass no longer exists on run_visual_qa!
    with pytest.raises(TypeError):
        run_visual_qa(report, bundle_dir=bundle, bundle_freshly_captured=True)  # type: ignore[call-arg]

    # 5. External bundle without a verified run capture_receipt stays historical_bundle_only!
    res = run_visual_qa(report, bundle_dir=bundle, allow_unresolved_model=True)
    assert res["coverage"]["bundle_evidence_mode"] == "historical_bundle_only"
    assert res["coverage"]["visual_acceptance"] == "blocked"


# ---------------------------------------------------------------------------
# S03: End-to-end positive repair loop + task-specific specialist success + public config.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", [
    "improvement", "regressive-plan", "reload-refused", "capture-refused", "no-visible-effect",
])
def test_s03_positive_end_to_end_spacing_repair_loop_and_specialist_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str,
):
    regressive = scenario == "regressive-plan"
    from tests.test_u6_reviewer import _renders
    from tests.test_visual_qa_benchmark import _make_defective_spacing_report
    from vqs import coordinator as coord_mod
    from vqs.powerbi import desktop as vqs_desktop
    from vqs.powerbi.author import preflight as author_preflight
    from vqs.review.port import resolve_specialist_provider
    from vqs.visual.spacing_audit import audit_report_spacing

    # 1. Public specialist provider resolution (built-in shorthand).
    sp = resolve_specialist_provider("muse:high:test-vision-model")
    assert getattr(sp, "model", None) == "test-vision-model"
    assert callable(getattr(sp, "review_task", None))

    # 2. Seed a report with real spacing defects (p1 has edge drift, peer height drift, uneven gutters;
    #    p2/p3 are clean) plus a genuine semantic model binding so static review passes cleanly.
    report = _make_defective_spacing_report(tmp_path)
    c1_file = report / "definition" / "pages" / "p1" / "visuals" / "c1" / "visual.json"
    c1_data = json.loads(c1_file.read_text(encoding="utf-8"))
    c1_data["visual"]["query"] = {
        "queryState": {
            "Values": {
                "projections": [{
                    "field": {
                        "Measure": {
                            "Expression": {"SourceRef": {"Entity": "Sales"}},
                            "Property": "Revenue",
                        }
                    },
                    "queryRef": "Sales.Revenue",
                    "nativeQueryRef": "Revenue",
                }]
            }
        }
    }
    c1_file.write_text(json.dumps(c1_data), encoding="utf-8")
    original_sha = source_digest(report)
    assert audit_report_spacing(report)["finding_count"] > 0

    capture_calls: list[tuple[str, str]] = []

    def fake_capture_stage(name: str, rep: str, renders: str, pid: int | None,
                           record, adopted: dict, ctx: dict, **kwargs) -> dict:
        from datetime import UTC, datetime

        from vqs.coordinator import _stage
        from vqs.evidence import digest as file_digest

        capture_calls.append((name, rep))
        if scenario == "capture-refused" and name == "recapture":
            return record(_stage(name, "blocked", reason="synthetic capture refusal"))
        # No-effect control: the capture service returned valid populated
        # baseline pixels again despite the new candidate source identity.
        no_effect = scenario == "no-visible-effect" and name == "recapture"
        _renders(report if no_effect else Path(rep), Path(renders), calibrated_canvas=True)
        manifest_path = Path(renders) / "capture-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if no_effect:
            manifest["source_sha256"] = source_digest(Path(rep))
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return record(_stage(name, "pass", evidence={
            "renders": renders,
            "source_sha256": manifest["source_sha256"],
            "pages": sorted(manifest["page_images"]),
            "capture_manifest_sha256": file_digest(manifest_path),
            "captured_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "desktop_pid": pid or 4242,
            "baseline_bundle_used": kwargs.get("baseline_bundle"),
            "affected_pages": kwargs.get("affected_pages"),
        }))

    class _PassReviewer:
        reviewer_id = "independent-e2e-reviewer"
        calls = 0

        def review(self, bundle_dir: str) -> dict:
            self.calls += 1
            from vqs.review.muse import PAGE_COMPOSITION_CHECKS

            authority = verify_bundle(bundle_dir)
            return {
                "observations": [
                    {
                        "page_id": pid,
                        "check": chk,
                        "verdict": "pass",
                        "detail": {"location_and_reason": f"Whole-page {chk} verified clean."},
                    }
                    for pid in authority["pages"]
                    for chk in PAGE_COMPOSITION_CHECKS
                ],
            }

    class _PassSpecialist:
        model = "independent-e2e-specialist"

        def __init__(self) -> None:
            self.calls = 0

        def review_task(self, task, _page, _crop):
            self.calls += 1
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

    class _FakeBridgePort:
        def __init__(self):
            if regressive:
                raise AssertionError("source-regressive candidate must not reload")
            if scenario == "reload-refused":
                raise vqs_runtime.BridgeUnavailable("synthetic reload refusal")

    monkeypatch.setattr(vqs_desktop, "desktop_spike_readiness", lambda: {"verdict": "ready", "missing": []})
    monkeypatch.setattr(coord_mod, "_capture_stage", fake_capture_stage)
    import vqs.repair.runtime as vqs_runtime

    monkeypatch.setattr(vqs_runtime, "LocalBridgePort", _FakeBridgePort)
    monkeypatch.setattr(
        vqs_runtime,
        "open_candidate_instance",
        lambda _port, _orig, _cand, **_kw: {"instance": {"pid": 5252}},
    )
    monkeypatch.setattr(
        vqs_runtime,
        "reload_instance",
        lambda _port, inst: dict(inst),
    )
    from vqs.powerbi.author import adapter as author_adapter
    from vqs.powerbi.author import compile as author_compile

    monkeypatch.setattr(
        author_preflight,
        "check",
        lambda _backend: {
            "status": "pass",
            "policy": "microsoft",
            "mutation_engine": "vqs_typed",
            "validation_provider": "microsoft",
            "assurance": "microsoft_structural_only",
            "cli": {"path": "/approved/report-author", "version": "0.5.0"},
            "probe": {"available": True, "path": "/approved/report-author", "version": "0.5.0"},
            "skill": {"snapshot": {"sha256": "a" * 64}},
        },
    )
    monkeypatch.setattr(
        author_adapter,
        "validate",
        lambda cand, **_kw: {
            "tool": "powerbi-report-author",
            "package": "@microsoft/powerbi-report-authoring-cli",
            "command": ["/approved/report-author", "validate", str(cand)],
            "status": "valid",
            "returncode": 0,
            "errors": [],
            "warnings": [],
            "raw_tail": "",
        },
    )
    monkeypatch.setattr(
        author_compile,
        "evaluate",
        lambda plan, _rep, _att: {
            "status": "pass",
            "operations": [{"status": "pass"} for _ in plan.get("operations", [])],
        },
    )

    spec_provider = _PassSpecialist()
    page_reviewer = _PassReviewer()
    run_root = tmp_path / "runs"
    extra = {}
    if regressive:
        # Valid scalar position operation, no overlap or out-of-canvas edit.
        # It worsens the existing tight gutter and gap discrepancy.
        rel = "definition/pages/p1/visuals/c2/visual.json"
        plan = {"schema": "vqs.repair-plan/1", "operations": [{
            "type": "spacing.adjust", "selector": {"page": "p1", "visual": "c2"},
            "path": ["position", "x"], "old": 204, "value": 202,
            "writes": [rel], "reason": "synthetic regression control",
        }], "write_targets": [rel],
            "rollback": {"strategy": "discard_disposable_candidate", "original_unchanged": True}}
        plan_path = tmp_path / "regression-plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        extra["plan_path"] = str(plan_path)
    env = run_workflow(
        report_dir=str(report),
        mode="repair",
        scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(run_root),
        run_id="s03-e2e-pass",
        authoring_backend="microsoft",
        reviewer=page_reviewer,
        specialist_provider=spec_provider,
        **extra,
    )

    # Original report strictly untouched.
    assert source_digest(report) == original_sha
    if regressive:
        stages = {s["stage"]: s for s in env["stages"]}
        assert stages["repair"]["status"] == stages["verify"]["status"] == "pass"
        assert stages["candidate_reload"]["status"] == "fail"
        guard = env["summary"]["visual_qa"]["geometry_guard"]
        assert guard["status"] == "fail" and guard["regressions"]
        assert stages["recapture"]["status"] == "blocked"
        assert len(capture_calls) == 1
        assert stages["handoff"]["status"] == "blocked"
        assert env["summary"]["visual_qa"]["runtime"]["bundle_evidence_mode"] == "current_runtime_fresh"
        assert env["summary"]["visual_qa"]["runtime"]["subject"] == "baseline"
        assert spec_provider.calls == page_reviewer.calls == 0
        assert env["summary"]["acceptance"] is False
        return
    if scenario in ("reload-refused", "capture-refused"):
        stages = {s["stage"]: s for s in env["stages"]}
        assert stages["repair"]["status"] == stages["verify"]["status"] == "pass"
        assert stages["recapture"]["status"] == "blocked"
        assert stages["handoff"]["status"] == "blocked"
        assert env["summary"]["visual_qa"]["runtime"]["bundle_evidence_mode"] == "current_runtime_fresh"
        assert env["summary"]["visual_qa"]["runtime"]["subject"] == "baseline"
        assert spec_provider.calls == page_reviewer.calls == 0
        assert env["summary"]["visual_acceptance"]["status"] == "blocked"
        assert env["summary"]["acceptance"] is False
        assert env["verdict"] == "blocked"
        return
    if scenario == "no-visible-effect":
        stages = {s["stage"]: s for s in env["stages"]}
        assert stages["repair"]["status"] == stages["verify"]["status"] == "pass"
        assert stages["recapture"]["status"] == "pass"
        assert stages["handoff"]["status"] == "blocked"
        assert page_reviewer.calls == spec_provider.calls == 0
        assert env["summary"]["visual_qa"]["runtime"]["subject"] == "candidate"
        convergence = env["summary"]["visual_qa"]["runtime"]["render_progress"]
        assert convergence["status"] == "no_visible_effect"
        assert convergence["identical_pages"] == ["p1", "p2", "p3"]
        assert env["summary"]["acceptance"] is False
        return
    assert env["summary"]["visual_qa"]["geometry_guard"]["status"] == "pass"
    assert env["summary"]["visual_qa"]["runtime"]["subject"] == "candidate"
    # Propose synthesized spacing repairs automatically!
    propose_stage = next(s for s in env["stages"] if s["stage"] == "propose")
    assert propose_stage["status"] == "pass"
    assert propose_stage["evidence"].get("spacing_candidates")
    # Repair applied spacing edits to isolated candidate and cleared ALL spacing defects!
    candidate = env["summary"]["candidate"]
    assert candidate is not None
    assert audit_report_spacing(candidate)["finding_count"] == 0
    # Baseline capture sealed baseline-bundle and recapture received it + affected_pages!
    assert len(capture_calls) == 2
    recapture_stage = next(s for s in env["stages"] if s["stage"] == "recapture")
    assert recapture_stage["evidence"]["baseline_bundle_used"] is not None
    assert recapture_stage["evidence"]["affected_pages"] == ["p1"]
    # Authoritative handoff + visual acceptance + final coordinator verdict ALL PASS!
    handoff_stage = next(s for s in env["stages"] if s["stage"] == "handoff")
    assert handoff_stage["status"] == "pass"
    assert handoff_stage["evidence"]["visual_acceptance"] == "pass"
    assert env["summary"]["visual_acceptance"]["status"] == "pass"
    assert env["summary"]["visual_qa"]["runtime"]["bundle_evidence_mode"] == "current_runtime_fresh"
    assert env["summary"]["visual_qa"]["runtime"]["visual_acceptance"] == "pass"
    assert env["summary"]["outcome"] == "accepted"
    assert env["verdict"] == "pass"


def test_s03_specialist_task_coverage_passes_with_whole_page_sweep_and_blocks_standalone(
    tmp_path: Path,
):
    from tests.test_u6_reviewer import _renders
    from vqs.review.adaptive_port import AdaptiveVisualReviewPort
    from vqs.review.findings import unify_findings
    from vqs.visual.regions import build_regions

    report = _make_pbip(tmp_path / "spec_cov", pages=("p1",))
    renders = tmp_path / "renders"
    _renders(report, renders, calibrated_canvas=True)
    bundle = tmp_path / "bundle"
    pack_bundle(str(report), str(renders), str(bundle), fixer_id="fixer-s03")
    regions_dir = tmp_path / "regions"
    build_regions(str(bundle), str(regions_dir), report=str(report))

    class _PassSpecialist:
        model = "independent-specialist-v1"

        def __init__(self) -> None:
            self.calls = 0

        def review_task(self, task, _page, _crop):
            self.calls += 1
            return {
                "answer": {
                    check: {
                        "verdict": "pass",
                        "observed_symptom": False,
                        "observation": f"Clean check {check} observed on target crop.",
                        "visible_evidence": f"Boundary detail confirmed for {check}.",
                        "location_hint": "Center card",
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

    # 1. Standalone specialist port (page_sweep_covered=False): MUST keep blocking whole-page acceptance.
    sp_standalone = _PassSpecialist()
    port_standalone = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir),
        provider=sp_standalone,
        routed_tasks=[("p1", "v1", "kpi_clipping")],
        page_sweep_covered=False,
    )
    out_standalone = port_standalone.review(str(bundle))
    assert sp_standalone.calls == 1
    assert any(
        o["check"] == "specialist_review_coverage" and o["verdict"] == "blocked"
        for o in out_standalone["observations"]
    )
    assert port_standalone.last_specialist_evidence["page_sweep_covered"] is False

    # 2. Coordinated specialist paired with whole-page sweep (page_sweep_covered=True):
    #    task-specific coverage passes cleanly with 0 blocked tasks and unifies to pass!
    sp_coord = _PassSpecialist()
    port_coord = AdaptiveVisualReviewPort(
        regions_dir=str(regions_dir),
        provider=sp_coord,
        routed_tasks=[("p1", "v1", "kpi_clipping")],
        page_sweep_covered=True,
    )
    out_coord = port_coord.review(str(bundle))
    assert sp_coord.calls == 1
    assert not any(o["check"] == "specialist_review_coverage" for o in out_coord["observations"])
    assert any(
        o["check"] == "specialist_task_coverage" and o["verdict"] == "pass"
        for o in out_coord["observations"]
    )
    ev = port_coord.last_specialist_evidence
    assert ev["page_sweep_covered"] is True
    assert ev["requested_tasks"] == 1
    assert ev["completed_tasks"] == 1
    assert ev["blocked_tasks"] == 0
    assert ev["skipped_by_budget"] == 0

    unified = unify_findings(
        specialist_observations=out_coord["observations"],
        page_composition_observations=[
            {"page_id": "p1", "check": "page_hierarchy", "verdict": "pass"}
        ],
    )
    assert unified["status"] == "clean"
    assert unified["findings"] == []


# ---------------------------------------------------------------------------
# S04: Unverified parent lineage (3-bundle chain) NEVER authorizes reuse.
# ---------------------------------------------------------------------------


def test_s04_three_bundle_unverified_parent_lineage_refuses_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    report = _make_pbip(tmp_path)

    # Bundle A: fresh capture.
    r1 = tmp_path / "r1"
    _run_fake_capture(monkeypatch, report, r1)
    b1 = tmp_path / "b1"
    pack_bundle(str(report), str(r1), str(b1), fixer_id="fixer-a")

    # Bundle B: reused from A -> verify(b2) reports parent_bundle_unverified.
    r2 = tmp_path / "r2"
    _run_fake_capture(monkeypatch, report, r2, baseline_bundle=str(b1))
    b2 = tmp_path / "b2"
    pack_bundle(str(report), str(r2), str(b2), fixer_id="fixer-a")
    assert verify_bundle(str(b2), report=str(report))["lineage_status"] == "parent_bundle_unverified"

    # Bundle C using Bundle B as baseline WITHOUT verifying parent Bundle A -> MUST NOT reuse!
    calls3: list[list[str]] = []
    r3 = tmp_path / "r3"
    m3 = _run_fake_capture(
        monkeypatch, report, r3, baseline_bundle=str(b2), calls=calls3, seed=55,
    )
    assert m3["capture_strategy"] == "full_capture"
    assert any(c[0] == "screenshot-all" for c in calls3)
    assert all(p["origin"] == "fresh_capture" for p in m3["page_provenance"].values())


# ---------------------------------------------------------------------------
# S05: Carried baseline viewport NEVER substitutes for live runtime viewport measurement.
# ---------------------------------------------------------------------------


def test_s05_missing_live_viewport_forces_full_capture_and_viewport_drift_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    report = _make_pbip(tmp_path)
    r1 = tmp_path / "r1"
    _run_fake_capture(monkeypatch, report, r1)
    b1 = tmp_path / "b1"
    pack_bundle(str(report), str(r1), str(b1), fixer_id="fixer-a")

    # Bridge status omits live instance["viewport"]; even if caller passes viewport="640x480@1x",
    # capture() MUST NOT reuse carried pages tautologically!
    calls2: list[list[str]] = []
    r2 = tmp_path / "r2"
    m2 = _run_fake_capture(
        monkeypatch, report, r2,
        baseline_bundle=str(b1),
        calls=calls2,
        pass_viewport=False,
    )
    assert m2["capture_strategy"] == "full_capture"
    assert any(c[0] == "screenshot-all" for c in calls2)


# ---------------------------------------------------------------------------
# S06: Unbound fidelity inputs block acceptance; static unknown geometry never becomes clean.
# ---------------------------------------------------------------------------


def test_s06_unbound_fidelity_blocks_acceptance_and_static_unknown_stays_unknown(tmp_path: Path):
    # 1. Visual with hardcoded value_axis_end + caller_supplied_unbound data_bounds ->
    #    counted in unattested_applicable_count and blocks mandatory source-fidelity provenance!
    report = _make_pbip(tmp_path / "fid", pages=("p1",))
    v1_path = report / "definition" / "pages" / "p1" / "visuals" / "v1" / "visual.json"
    v1_doc = json.loads(v1_path.read_text(encoding="utf-8"))
    v1_doc["visual"]["visualType"] = "clusteredColumnChart"
    v1_doc["visual"]["objects"] = {
        "valueAxis": [{"properties": {"end": {"expr": {"Literal": {"Value": "100D"}}}}}],
    }
    v1_path.write_text(json.dumps(v1_doc), encoding="utf-8")

    res_unbound = run_visual_qa(
        report,
        data_bounds={("p1", "v1"): {"min": 0.0, "max": 80.0}},
    )
    fcov = res_unbound["spacing_audit"]["fidelity_coverage"]
    assert fcov["data_bounds_provenance"] == "caller_supplied_unbound"
    assert fcov["unattested_applicable_count"] == 1
    assert any(
        m["stage"] == "source_fidelity_provenance"
        for m in res_unbound["coverage"]["mandatory_missing"]
    )
    assert res_unbound["coverage"]["visual_acceptance"] == "blocked"

    # 2. Invalid/zero visual geometry -> spacing_audit status is 'unknown', and
    #    qa_orchestrator preserves static_status='unknown' (NEVER 'clean') + blocks!
    bad_report = _make_pbip(tmp_path / "bad_geom", pages=("p1",))
    bad_v1 = bad_report / "definition" / "pages" / "p1" / "visuals" / "v1" / "visual.json"
    bad_doc = json.loads(bad_v1.read_text(encoding="utf-8"))
    bad_doc["position"]["width"] = 0
    bad_v1.write_text(json.dumps(bad_doc), encoding="utf-8")

    res_unk = run_visual_qa(bad_report)
    assert res_unk["spacing_audit"]["status"] == "unknown"
    assert res_unk["static_status"] == "unknown"
    assert any(b["stage"] == "spacing_audit_geometry" for b in res_unk["coverage"]["blocked_stages"])
    assert res_unk["status"] == "blocked"


# ---------------------------------------------------------------------------
# T01: Self-minted / tampered / unbacked capture receipts NEVER establish freshness.
# ---------------------------------------------------------------------------


def test_t01_self_minted_and_tampered_capture_receipts_never_certify_freshness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    from datetime import UTC, datetime

    from tests.test_u6_reviewer import (
        _align_u6_layout,
        _desktop_config,
        _ready,
        _renders,
        _SyntheticReviewer,
        _unmix_typography,
    )
    from vqs import coordinator as coord_mod
    from vqs.capture_plan import (
        CoordinatorCaptureProof,
        _issue_coordinator_capture_proof,
        build_capture_receipt,
        verify_capture_receipt,
    )
    from vqs.evidence import digest as file_digest
    from vqs.review.muse import PAGE_COMPOSITION_CHECKS

    report = _make_pbip(tmp_path / "t01_rep", pages=("p1",))
    renders = tmp_path / "t01_renders"
    _renders(report, renders, calibrated_canvas=True)
    bundle = tmp_path / "t01_bundle"
    pack_bundle(str(report), str(renders), str(bundle), fixer_id="fixer-t01")
    authority = verify_bundle(str(bundle), report=str(report))
    verified_digests = {
        pid: info["sha256"] for pid, info in authority["renders"].items()
    }
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Exact GPT-6.2 probe: self-aliased renders_dir==bundle_dir, desktop_pid=None,
    #    default timestamp MUST fail closed at builder level!
    with pytest.raises(ValueError):
        build_capture_receipt(
            run_id="invented-run",
            stage="recapture",
            renders_dir=bundle,
            bundle_dir=bundle,
            source_sha256=authority["source_sha256"],
            bundle_sha256=authority["bundle_sha256"],
            desktop_pid=None,
            page_image_digests=verified_digests,
        )

    # 2. Even with distinct dirs, positive PID, and fresh UTC timestamp, a plain dict
    #    from build_capture_receipt() is NEVER trusted by verify_capture_receipt() or run_visual_qa()!
    self_minted = build_capture_receipt(
        run_id="invented-run",
        stage="recapture",
        renders_dir=renders,
        bundle_dir=bundle,
        source_sha256=authority["source_sha256"],
        bundle_sha256=authority["bundle_sha256"],
        desktop_pid=4242,
        page_image_digests=verified_digests,
        captured_utc=now_iso,
    )
    ok_self, problems_self = verify_capture_receipt(
        self_minted,
        bundle_dir=bundle,
        authority=authority,
        expected_source_sha256=authority["source_sha256"],
    )
    assert ok_self is False
    assert "capture_receipt_untrusted_issuer" in problems_self

    class _CompletePageReviewer:
        def review(self, _bundle_dir: str) -> dict:
            return {
                "observations": [
                    {"page_id": "p1", "check": chk, "verdict": "pass"}
                    for chk in PAGE_COMPOSITION_CHECKS
                ],
            }

    res_self = run_visual_qa(
        report,
        bundle_dir=bundle,
        capture_receipt=self_minted,
        page_reviewer=_CompletePageReviewer(),
        allow_unresolved_model=True,
    )
    assert res_self["coverage"]["bundle_evidence_mode"] == "historical_bundle_only"
    assert "capture_receipt_untrusted_issuer" in res_self["coverage"]["bundle_runtime_mismatches"]
    assert res_self["coverage"]["visual_acceptance"] == "blocked"
    assert res_self["status"] == "blocked"

    # 3. Direct instantiation of CoordinatorCaptureProof with forged MAC is also refused!
    forged_proof = CoordinatorCaptureProof(
        _receipt_json=json.dumps(self_minted, sort_keys=True, separators=(",", ":")),
        _mac=b"\x00" * 32,
    )
    ok_forged, problems_forged = verify_capture_receipt(
        forged_proof,
        bundle_dir=bundle,
        authority=authority,
        expected_source_sha256=authority["source_sha256"],
    )
    assert ok_forged is False
    assert "capture_receipt_untrusted_issuer" in problems_forged

    # 4. Valid coordinator-issued proof with mismatched expected run_id / stage / PID / manifest fails!
    manifest_sha = file_digest(renders / "capture-manifest.json")
    valid_proof = _issue_coordinator_capture_proof(
        run_id="real-run-1",
        stage="baseline_capture",
        renders_dir=renders,
        bundle_dir=bundle,
        source_sha256=authority["source_sha256"],
        bundle_sha256=authority["bundle_sha256"],
        desktop_pid=4242,
        page_image_digests=verified_digests,
        captured_utc=now_iso,
        expected_manifest_sha256=manifest_sha,
    )
    ok_bad_bind, probs_bad_bind = verify_capture_receipt(
        valid_proof,
        bundle_dir=bundle,
        authority=authority,
        expected_source_sha256=authority["source_sha256"],
        expected_run_id="different-run",
        expected_stage="recapture",
        expected_desktop_pid=9999,
        expected_manifest_sha256="f" * 64,
    )
    assert ok_bad_bind is False
    assert "capture_receipt_run_id_mismatch" in probs_bad_bind
    assert "capture_receipt_stage_mismatch" in probs_bad_bind
    assert "capture_receipt_desktop_pid_mismatch" in probs_bad_bind
    assert "capture_receipt_manifest_sha256_mismatch" in probs_bad_bind

    # 5. Coordinator _handoff_stage blocks when capture-stage evidence lacks captured_utc,
    #    has mismatched capture_manifest_sha256, or carries a stale original timestamp!
    import shutil

    from tests.test_u6_reviewer import FIXTURES

    for bad_case in ("missing_timestamp", "mismatched_manifest_sha", "stale_timestamp"):
        case_root = tmp_path / f"coord_{bad_case}"
        rep_c = case_root / "Live.Report"
        mod_c = case_root / "Live.SemanticModel"
        shutil.copytree(FIXTURES / "mini_report", rep_c)
        shutil.copytree(FIXTURES / "mini_model", mod_c)
        _unmix_typography(rep_c)
        _align_u6_layout(rep_c)
        _ready(monkeypatch)

        def _make_bad_capture(case_kind: str):
            def _fake(name, rep, rdir, pid, record, adopted, ctx):
                from vqs.coordinator import _stage

                _renders(Path(rep), Path(rdir), calibrated_canvas=True)
                mp = Path(rdir) / "capture-manifest.json"
                m = json.loads(mp.read_text(encoding="utf-8"))
                ev = {
                    "renders": rdir,
                    "source_sha256": m["source_sha256"],
                    "pages": sorted(m["page_images"]),
                    "capture_manifest_sha256": (
                        "0" * 64 if case_kind == "mismatched_manifest_sha" else file_digest(mp)
                    ),
                    "desktop_pid": 4242,
                }
                if case_kind == "stale_timestamp":
                    ev["captured_utc"] = "2000-01-01T00:00:00Z"
                elif case_kind != "missing_timestamp":
                    ev["captured_utc"] = now_iso
                return record(_stage(name, "pass", evidence=ev))
            return _fake

        monkeypatch.setattr(coord_mod, "_capture_stage", _make_bad_capture(bad_case))
        env = run_workflow(
            report_dir=str(rep_c),
            model_dir=str(mod_c),
            mode="review",
            scope="desktop",
            config=_desktop_config(),
            run_root=str(case_root / "runs"),
            run_id=f"t01-{bad_case}",
            pid=4242,
            reviewer=_SyntheticReviewer(observations=[
                {"page_id": "P1", "check": chk, "verdict": "pass"}
                for chk in PAGE_COMPOSITION_CHECKS
            ]),
        )
        handoff = next(s for s in env["stages"] if s["stage"] == "handoff")
        assert handoff["status"] == "blocked", f"expected blocked for {bad_case}, got {handoff}"
        assert env["summary"]["visual_acceptance"]["status"] == "blocked"
        assert env["verdict"] == "blocked"


# ---------------------------------------------------------------------------
# T02: Empty / partial / malformed / duplicate / arbitrary page-review observations
#      NEVER certify acceptance — even with a valid internally issued capture proof.
# ---------------------------------------------------------------------------


def test_t02_page_review_coverage_validation_negative_controls_and_positive_pass(
    tmp_path: Path,
):
    from datetime import UTC, datetime

    from tests.test_u6_reviewer import _renders
    from vqs.capture_plan import _issue_coordinator_capture_proof
    from vqs.evidence import digest as file_digest
    from vqs.review.findings import unify_findings
    from vqs.review.muse import PAGE_COMPOSITION_CHECKS

    # Two-page calibrated report + genuine internally issued CoordinatorCaptureProof so
    # runtime freshness IS satisfied and T02 page-review gating is tested in isolation.
    report = _make_pbip(tmp_path / "t02_rep", pages=("p1", "p2"))
    renders = tmp_path / "t02_renders"
    _renders(report, renders, calibrated_canvas=True)
    bundle = tmp_path / "t02_bundle"
    pack_bundle(str(report), str(renders), str(bundle), fixer_id="fixer-t02")
    authority = verify_bundle(str(bundle), report=str(report))
    verified_digests = {
        pid: info["sha256"] for pid, info in authority["renders"].items()
    }
    valid_proof = _issue_coordinator_capture_proof(
        run_id="t02-coord-run",
        stage="baseline_capture",
        renders_dir=renders,
        bundle_dir=bundle,
        source_sha256=authority["source_sha256"],
        bundle_sha256=authority["bundle_sha256"],
        desktop_pid=4242,
        page_image_digests=verified_digests,
        captured_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        expected_manifest_sha256=file_digest(renders / "capture-manifest.json"),
    )

    class _StaticObsReviewer:
        def __init__(self, payload):
            self._payload = payload

        def review(self, _bundle_dir: str):
            return self._payload

    negative_cases = [
        # 1. Exact GPT-6.2 probe: empty observations list!
        ("empty", {"observations": []}),
        # 2. Partial page coverage: p1 covered with all checks, p2 omitted!
        ("partial_page", {
            "observations": [
                {"page_id": "p1", "check": chk, "verdict": "pass"}
                for chk in PAGE_COMPOSITION_CHECKS
            ],
        }),
        # 3. Malformed observation item (untyped verdict / non-object).
        ("malformed_verdict", {
            "observations": [
                {"page_id": "p1", "check": "page_hierarchy", "verdict": "looks_fine"},
                {"page_id": "p2", "check": "page_hierarchy", "verdict": "pass"},
            ],
        }),
        ("malformed_non_dict", {"observations": ["not-an-object"]}),
        # 4. Duplicate (page_id, check) observation.
        ("duplicate", {
            "observations": [
                {"page_id": "p1", "check": "page_hierarchy", "verdict": "pass"},
                {"page_id": "p1", "check": "page_hierarchy", "verdict": "pass"},
                {"page_id": "p1", "check": "cross_visual_balance", "verdict": "pass"},
                {"page_id": "p1", "check": "global_glitches", "verdict": "pass"},
                {"page_id": "p2", "check": "page_hierarchy", "verdict": "pass"},
                {"page_id": "p2", "check": "cross_visual_balance", "verdict": "pass"},
                {"page_id": "p2", "check": "global_glitches", "verdict": "pass"},
            ],
        }),
        # 5. Arbitrary unrelated check names without requested PAGE_COMPOSITION_CHECKS!
        ("arbitrary_check", {
            "observations": [
                {"page_id": "p1", "check": "unrelated_note", "verdict": "pass"},
                {"page_id": "p2", "check": "unrelated_note", "verdict": "pass"},
            ],
        }),
    ]

    for label, payload in negative_cases:
        res = run_visual_qa(
            report,
            bundle_dir=bundle,
            capture_receipt=valid_proof,
            page_reviewer=_StaticObsReviewer(payload),
            allow_unresolved_model=True,
        )
        cov = res["coverage"]
        assert cov["bundle_evidence_mode"] == "current_runtime_fresh", label
        assert "page_composition_review" not in cov["executed_stages"], label
        assert any(b["stage"] == "page_composition_review" for b in cov["blocked_stages"]), label
        assert any(m["stage"] == "page_composition_review" for m in cov["mandatory_missing"]), label
        assert cov["page_composition_coverage"]["verified"] is False, label
        assert cov["page_composition_coverage"]["page_sweep_covered"] is False, label
        assert cov["visual_acceptance"] == "blocked", label
        assert res["status"] == "blocked", label

    # Direct unify_findings negative controls: empty or malformed page_composition_observations block!
    assert unify_findings(page_composition_observations=[])["status"] == "blocked"
    assert unify_findings(page_composition_observations=["bad-item"])["status"] == "blocked"  # type: ignore[list-item]

    # Genuine complete positive acceptance case: valid coordinator proof + all expected pages +
    # all PAGE_COMPOSITION_CHECKS passing -> clean visual acceptance!
    complete_obs = [
        {"page_id": pid, "check": chk, "verdict": "pass"}
        for pid in ("p1", "p2")
        for chk in PAGE_COMPOSITION_CHECKS
    ]
    res_pos = run_visual_qa(
        report,
        bundle_dir=bundle,
        capture_receipt=valid_proof,
        page_reviewer=_StaticObsReviewer({"observations": complete_obs}),
        allow_unresolved_model=True,
    )
    pos_cov = res_pos["coverage"]
    assert pos_cov["bundle_evidence_mode"] == "current_runtime_fresh"
    assert "page_composition_review" in pos_cov["executed_stages"]
    assert pos_cov["blocked_stages"] == []
    assert pos_cov["mandatory_missing"] == []
    assert pos_cov["page_composition_coverage"]["verified"] is True
    assert pos_cov["page_composition_coverage"]["page_sweep_covered"] is True
    assert pos_cov["page_composition_coverage"]["reviewed_pages"] == ["p1", "p2"]
    assert pos_cov["visual_acceptance"] == "pass"
    assert res_pos["unified_findings"]["status"] == "clean"
    assert res_pos["status"] == "clean"


def test_t02_coordinator_blocks_arbitrary_check_and_accepts_complete_composition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """T02 residual: standard coordinator refuses arbitrary checks (and self-declared required_checks)."""
    from tests.test_u6_reviewer import _composition_pass, _run_review, _SyntheticReviewer

    # 1. Exact GPT-6.2 probe: generic reviewer emitting only {"page_id": "P1", "check": "unrelated_note", "verdict": "pass"}
    #    MUST block through standard coordinator!
    bad_rev = _SyntheticReviewer(observations=[
        {"page_id": "P1", "check": "unrelated_note", "verdict": "pass"},
    ])
    env_bad = _run_review(tmp_path / "arb", monkeypatch, bad_rev, "t02-coord-arb")
    handoff_bad = next(s for s in env_bad["stages"] if s["stage"] == "handoff")
    assert handoff_bad["status"] == "blocked"
    assert env_bad["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_bad["verdict"] == "blocked"
    qa_doc = json.loads((tmp_path / "arb" / "runs" / "t02-coord-arb" / "visual-qa.json").read_text(encoding="utf-8"))
    assert any(m["stage"] == "page_composition_review" for m in qa_doc["coverage"]["mandatory_missing"])
    assert qa_doc["coverage"]["page_composition_coverage"]["page_sweep_covered"] is False

    # 2. Self-declared required_checks on custom reviewer CANNOT weaken the contract!
    bad_rev_declared = _SyntheticReviewer(observations=[
        {"page_id": "P1", "check": "unrelated_note", "verdict": "pass"},
    ])
    bad_rev_declared.required_checks = ("unrelated_note",)  # type: ignore[attr-defined]
    env_decl = _run_review(tmp_path / "decl", monkeypatch, bad_rev_declared, "t02-coord-decl")
    handoff_decl = next(s for s in env_decl["stages"] if s["stage"] == "handoff")
    assert handoff_decl["status"] == "blocked"
    assert env_decl["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_decl["verdict"] == "blocked"

    # 3. Complete PAGE_COMPOSITION_CHECKS through standard coordinator -> PASS!
    good_rev = _SyntheticReviewer(observations=_composition_pass("P1"))
    env_ok = _run_review(tmp_path / "ok", monkeypatch, good_rev, "t02-coord-ok")
    handoff_ok = next(s for s in env_ok["stages"] if s["stage"] == "handoff")
    assert handoff_ok["status"] == "pass"
    assert env_ok["summary"]["visual_acceptance"]["status"] == "pass"
    assert env_ok["verdict"] == "pass"


def test_t02_legacy_matrix_free_not_applicable_passes_and_invalid_na_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """T02 compatibility: source-verified matrix-free N/A passes; invalid N/A blocks."""
    import shutil

    from tests.test_u6_reviewer import (
        FIXTURES,
        _align_u6_layout,
        _desktop_config,
        _ready,
        _run_review,
        _stub_capture,
        _SyntheticReviewer,
        _unmix_typography,
    )
    from vqs.review.muse import CHECKS as LEGACY_CHECKS

    # 1. Positive matrix-free legacy review: 6 checks PASS + table_matrix_overflow=not_applicable!
    legacy_obs = [
        {
            "page_id": "P1",
            "check": chk,
            "verdict": "not_applicable" if chk == "table_matrix_overflow" else "pass",
        }
        for chk in LEGACY_CHECKS
    ]
    legacy_rev = _SyntheticReviewer(observations=legacy_obs)
    legacy_rev.mode = "legacy"  # type: ignore[attr-defined]
    env_ok = _run_review(tmp_path / "leg_ok", monkeypatch, legacy_rev, "t02-legacy-ok")
    handoff_ok = next(s for s in env_ok["stages"] if s["stage"] == "handoff")
    assert handoff_ok["status"] == "pass"
    assert env_ok["summary"]["visual_acceptance"]["status"] == "pass"
    assert env_ok["verdict"] == "pass"
    qa_ok = json.loads((tmp_path / "leg_ok" / "runs" / "t02-legacy-ok" / "visual-qa.json").read_text(encoding="utf-8"))
    assert qa_ok["coverage"]["page_composition_coverage"]["verified_not_applicable"] == [["P1", "table_matrix_overflow"]]
    assert qa_ok["unified_findings"]["status"] == "clean"
    assert qa_ok["coverage"]["visual_acceptance"] == "pass"
    # Verify reviewer tally preserves N/A distinctly (NOT inflated into PASS count!).
    rev_doc = json.loads((tmp_path / "leg_ok" / "runs" / "t02-legacy-ok" / "reviewer.json").read_text(encoding="utf-8"))
    assert rev_doc["tally"]["pass"] == len(LEGACY_CHECKS) - 1
    assert rev_doc["tally"]["not_applicable"] == 1

    # 2. Invalid N/A on a non-matrix check (text_clipping) on matrix-free page -> BLOCKED!
    bad_na_check = [
        {
            "page_id": "P1",
            "check": chk,
            "verdict": "not_applicable" if chk == "text_clipping" else "pass",
        }
        for chk in LEGACY_CHECKS
    ]
    bad_rev1 = _SyntheticReviewer(observations=bad_na_check)
    bad_rev1.mode = "legacy"  # type: ignore[attr-defined]
    env_bad1 = _run_review(tmp_path / "leg_bad_chk", monkeypatch, bad_rev1, "t02-legacy-bad-chk")
    assert next(s for s in env_bad1["stages"] if s["stage"] == "handoff")["status"] == "blocked"
    assert env_bad1["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_bad1["verdict"] == "blocked"

    # 3. Invalid N/A for table_matrix_overflow on a MATRIX-BEARING page -> BLOCKED!
    mat_root = tmp_path / "leg_matrix"
    rep_m = mat_root / "Live.Report"
    mod_m = mat_root / "Live.SemanticModel"
    shutil.copytree(FIXTURES / "mini_report", rep_m)
    shutil.copytree(FIXTURES / "mini_model", mod_m)
    _unmix_typography(rep_m)
    _align_u6_layout(rep_m)
    # Turn cardx into a pivotTable so P1 IS matrix-bearing in PBIR inventory!
    card_file = rep_m / "definition" / "pages" / "P1" / "visuals" / "cardx" / "visual.json"
    card_doc = json.loads(card_file.read_text(encoding="utf-8"))
    card_doc["visual"]["visualType"] = "pivotTable"
    card_file.write_text(json.dumps(card_doc), encoding="utf-8")
    _ready(monkeypatch)
    _stub_capture(monkeypatch, calibrated_canvas=True)
    env_bad2 = run_workflow(
        report_dir=str(rep_m),
        model_dir=str(mod_m),
        mode="review",
        scope="desktop",
        config=_desktop_config(),
        run_root=str(mat_root / "runs"),
        run_id="t02-legacy-matrix-na",
        pid=4242,
        reviewer=legacy_rev,
    )
    assert next(s for s in env_bad2["stages"] if s["stage"] == "handoff")["status"] == "blocked"
    assert env_bad2["summary"]["visual_acceptance"]["status"] == "blocked"
    assert env_bad2["verdict"] == "blocked"



