"""WP-56: provider absence must not discard source-bound deterministic QA."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.test_visual_regions import _scene_bundle
from vqs.coordinator import run_workflow
from vqs.pbir import source_digest
from vqs.review.bundle import verify
from vqs.review.port import ReviewError


class RefusingReviewer:
    reviewer_id = "fictional-independent-reviewer"

    def __init__(self, mode: str):
        self.failure_mode = mode
        self.calls = 0

    def review(self, bundle_dir: str) -> dict:
        self.calls += 1
        if self.failure_mode == "exception":
            raise ReviewError("synthetic reviewer refused")
        if self.failure_mode == "timeout":
            raise TimeoutError("synthetic timeout")
        return {"observations": [
            {"page_id": page, "check": "composition", "verdict": "blocked"}
            for page in verify(bundle_dir)["pages"]
        ]}


@pytest.fixture
def scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Reuse the calibrated fictional bundle and fake backend from the strict suite."""
    from vqs import capture
    from vqs.powerbi import desktop

    report, bundle = _scene_bundle(tmp_path)
    manifest = json.loads((bundle / "capture-manifest.json").read_text(encoding="utf-8"))

    def fake_capture(report_arg, renders_arg, pid=None, owned_candidate=False, **_kw):
        dst = Path(renders_arg)
        dst.mkdir(parents=True, exist_ok=True)
        for member in bundle.iterdir():
            if member.name not in ("bundle.json", "inventory.json"):
                (dst / member.name).write_bytes(member.read_bytes())
        return {**manifest, "desktop": {"pid": pid if type(pid) is int and pid > 0 else 4242}}

    monkeypatch.setattr(desktop, "desktop_spike_readiness", lambda: {"verdict": "ready", "missing": []})
    monkeypatch.setattr(capture, "capture", fake_capture)
    return report


@pytest.mark.parametrize("mode", ["absent", "resolution", "exception", "timeout", "blocked"])
def test_missing_or_refusing_reviewer_keeps_local_qa(scene, tmp_path: Path, mode: str):
    report = scene
    original = source_digest(report)
    reviewer = (
        None if mode == "absent"
        else "vqs_nonexistent_test_module:reviewer" if mode == "resolution"
        else RefusingReviewer(mode)
    )
    class NoExtraProvider:
        model = "fictional-specialist"
        calls = 0

        def review_task(self, _task, _page, _crop):
            self.calls += 1
            raise AssertionError("specialist must not run without a verified page sweep")

    specialist = NoExtraProvider()
    root = tmp_path / "runs"
    result = run_workflow(
        report_dir=str(report), mode="review", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(root), run_id="provider-independent", reviewer=reviewer,
        specialist_provider=specialist,
    )
    assert specialist.calls == 0
    handoff = next(s for s in result["stages"] if s["stage"] == "handoff")
    assert result["verdict"] == "blocked"
    assert handoff["status"] == "blocked"
    runtime = result["summary"]["visual_qa"]["runtime"]
    assert runtime is not None, "optional review discarded deterministic measurements"
    assert runtime["visual_acceptance"] != "pass"
    assert runtime["bundle_evidence_mode"] == "current_runtime_fresh"
    assert {"pixel_quality", "intersection_audit", "suspect_routing"} <= set(runtime["executed_stages"])
    qa = root / "provider-independent" / "visual-qa.json"
    assert hashlib.sha256(qa.read_bytes()).hexdigest() == runtime["visual_qa_sha256"]
    payload = json.loads(qa.read_bytes())
    assert payload["pixel_audit"] is not None
    assert payload["intersection_audit"] is not None
    assert payload["unified_findings"] is not None
    assert source_digest(report) == original
    if isinstance(reviewer, RefusingReviewer):
        assert reviewer.calls == 1


@pytest.mark.parametrize("tamper", ["source_sha256", "capture_manifest_sha256", "desktop_pid"])
def test_invalid_capture_never_calls_reviewer_or_claims_runtime_qa(scene, tmp_path: Path, tamper: str):
    from copy import deepcopy

    from vqs.coordinator import _handoff_stage

    report = scene
    result = run_workflow(
        report_dir=str(report), mode="review", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(tmp_path / "runs"), run_id="capture-authority", reviewer=None,
    )
    cap = deepcopy(next(s for s in result["stages"] if s["stage"] == "baseline_capture"))
    assert cap["status"] == "pass"
    cap["evidence"][tamper] = -1 if tamper == "desktop_pid" else "0" * 64
    reviewer = RefusingReviewer("exception")
    run_dir = tmp_path / "tampered"
    run_dir.mkdir()
    state = {}
    handoff = _handoff_stage(
        {"report_dir": str(report), "fixer_id": "fictional-fixer", "reviewer": reviewer},
        state, cap["evidence"]["renders"], run_dir, str(run_dir / "bundle"),
        run_id="tampered", stages=[cap],
    )
    assert handoff["status"] == "blocked"
    assert "cannot seal run capture receipt" in handoff["reason"]
    assert reviewer.calls == 0
    assert "visual_qa_runtime" not in state
    assert not (run_dir / "visual-qa.json").exists()


def test_reviewer_called_after_deterministic_measurement(scene, tmp_path: Path, monkeypatch):
    from vqs.visual import qa_orchestrator

    original_audit = qa_orchestrator.audit_regions
    events = []

    def measured(*args, **kwargs):
        result = original_audit(*args, **kwargs)
        events.append("measured")
        return result

    class OrderedReviewer(RefusingReviewer):
        def review(self, bundle_dir):
            events.append("reviewed")
            return super().review(bundle_dir)

    monkeypatch.setattr(qa_orchestrator, "audit_regions", measured)
    result = run_workflow(
        report_dir=str(scene), mode="review", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(tmp_path / "runs"), run_id="measurement-order",
        reviewer=OrderedReviewer("exception"),
    )
    assert result["verdict"] == "blocked"
    assert events == ["measured", "reviewed"]


def test_reviewer_cannot_change_capture_evidence(scene, tmp_path: Path):
    class AlteringReviewer(RefusingReviewer):
        def review(self, bundle_dir):
            observations = super().review(bundle_dir)
            manifest = Path(bundle_dir) / "capture-manifest.json"
            manifest.write_bytes(manifest.read_bytes() + b" ")
            return observations

    root = tmp_path / "runs"
    result = run_workflow(
        report_dir=str(scene), mode="review", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(root), run_id="altered-evidence",
        reviewer=AlteringReviewer("blocked"),
    )
    handoff = next(s for s in result["stages"] if s["stage"] == "handoff")
    assert result["verdict"] == "blocked"
    assert "review evidence changed" in handoff["reason"]
    assert not (root / "altered-evidence" / "visual-qa.json").exists()


def test_broken_adapter_initialization_retains_local_measurement(scene, tmp_path: Path, monkeypatch):
    from vqs.review import port

    def broken(_spec):
        raise RuntimeError("synthetic adapter initialization failure")

    monkeypatch.setattr(port, "resolve_reviewer", broken)
    result = run_workflow(
        report_dir=str(scene), mode="review", scope="desktop",
        config={"data_permissions": {"allow_desktop": True}},
        run_root=str(tmp_path / "runs"), run_id="broken-adapter",
    )
    assert result["verdict"] == "blocked"
    runtime = result["summary"]["visual_qa"]["runtime"]
    assert "pixel_quality" in runtime["executed_stages"]
    assert runtime["visual_acceptance"] != "pass"
