"""Prototype validation only; the stable CLI/MCP contract is unchanged."""
from __future__ import annotations

import hashlib
import json

import pytest

from scripts import lean_design_probe as design
from tests.test_wp66_agent_workflow import _report
from vqs.pbir import source_digest


@pytest.mark.parametrize("delta", [0,6])
def test_probe_compact_summary_preserves_details_and_original(tmp_path, delta):
    report = _report(tmp_path,delta=delta)
    before = source_digest(report)
    out = tmp_path/"private"
    result = design.probe(report,out,repair=True,backend="direct")
    assert len(design._bytes(result))+1 <= design.BUDGET
    raw = (out/"details.json").read_bytes()
    assert result["details"]["sha256"] == hashlib.sha256(raw).hexdigest()
    full = json.loads(raw)
    assert source_digest(report) == before
    assert result["coverage"]["acceptance"] == "not_established"
    assert result["coverage"]["native_render"] == "not_run"
    assert result["quality"]["raw_spacing_findings_before"] == full["visual_qa"]["spacing_audit"]["finding_count"]
    if delta:
        assert result["spacing"]["status"] == "source_verified_candidate", full["spacing_repair"]
        assert result["spacing"]["geometry_guard"] == "pass"
        assert result["spacing"]["actual_layout_after"] == 0
        assert result["quality"]["subject"] == "candidate"
        assert result["quality"]["raw_spacing_findings"] == 0
        assert not result["quality"]["top"]
        assert result["spacing"]["proposed_operations"] == 1
        assert result["details"]["plan_sha256"] == hashlib.sha256((out/"spacing-plan.json").read_bytes()).hexdigest()
        assert (out/result["details"]["candidate"]).is_dir()
    else:
        assert result["spacing"]["status"] == "no_spacing_edit_needed"
        assert result["spacing"]["proposed_operations"] == 0
        assert not (out/"candidate").exists()
        assert not (out/"spacing-plan.json").exists()


@pytest.mark.parametrize("kind", ["existing","inside-source","missing-parent"])
def test_probe_refuses_unsafe_output(tmp_path,kind):
    report = _report(tmp_path)
    before = source_digest(report)
    if kind == "existing":
        target = tmp_path/"existing"
        target.mkdir()
        (target/"keep").write_text("keep",encoding="utf-8")
    elif kind == "inside-source":
        target = report/"output"
    else:
        target = tmp_path/"missing"/"output"
    with pytest.raises(ValueError,match="new private output"):
        design.probe(report,target,repair=True,backend="direct")
    assert source_digest(report) == before
    if kind == "existing":
        assert (target/"keep").read_text(encoding="utf-8") == "keep"
    else:
        assert not target.exists()


def test_probe_guard_refusal_not_reported_as_verified(tmp_path,monkeypatch):
    report = _report(tmp_path)
    monkeypatch.setattr(design,"compare_candidate_layout",lambda *_a,**_k: {"status":"fail"})
    result = design.probe(report,tmp_path/"private",repair=True,backend="direct")
    assert result["spacing"]["status"] == "repair_blocked"
    assert result["spacing"]["geometry_guard"] == "fail"
    assert result["details"]["candidate"] is None
    assert result["coverage"]["acceptance"] == "not_established"


def test_probe_source_change_before_repair_blocks(tmp_path,monkeypatch):
    report = _report(tmp_path)
    actual = design.analyze

    def changed(*args,**kwargs):
        value = actual(*args,**kwargs)
        path = report/"definition/pages/P1/visuals/a/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["position"]["x"] += 1
        path.write_text(json.dumps(doc),encoding="utf-8")
        return value

    monkeypatch.setattr(design,"analyze",changed)
    out = tmp_path/"private"
    with pytest.raises(ValueError,match="source|report changed"):
        design.probe(report,out,repair=True,backend="direct")
    assert not (out/"candidate").exists()
