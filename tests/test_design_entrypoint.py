"""Installed CLI and MCP design route, no live capture or provider calls."""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.test_mcp import _open, _session
from tests.test_visual_regions import _scene_bundle
from tests.test_wp66_agent_workflow import _report
from vqs import design
from vqs.cli import main
from vqs.pbir import source_digest
from vqs.visual import qa_orchestrator
from vqs.visual.regions import build_regions


def test_installed_cli_proposes_compact_plan_without_candidate(tmp_path,capsys):
    report=_report(tmp_path,delta=6)
    out=tmp_path/"private"
    sha=source_digest(report)
    assert main(["design",str(report),"--out",str(out),"--propose"])==0
    raw=capsys.readouterr().out
    result=json.loads(raw)
    assert len(raw.encode("utf-8"))<=design.BUDGET
    assert result["tool"]=="vqs.design"
    assert result["outcome"]=="proposed"
    assert result["spacing"]["proposed_operations"]==1
    assert not (out/"candidate").exists()
    assert result["details"]["sha256"]==hashlib.sha256((out/"details.json").read_bytes()).hexdigest()
    assert source_digest(report)==sha
    detail=json.loads((out/"details.json").read_bytes())
    assert detail["visual_qa"]["spacing_repair_plan"]["audit"] is None
    assert detail["visual_qa"]["spacing_repair_plan"]["audit_ref"]=="visual_qa.spacing_audit"


def test_mcp_default_clean_design_is_noop(tmp_path):
    report=_report(tmp_path,delta=0)
    out=tmp_path/"private"
    call={"jsonrpc":"2.0","id":9,"method":"tools/call",
          "params":{"name":"vqs_design","arguments":{"report_dir":str(report),"out":str(out)}}}
    response=_session(_open()+[json.dumps(call)])[-1]
    wire=response["result"]["content"][0]["text"]
    assert len(wire.encode("utf-8"))<=design.BUDGET
    result=json.loads(wire)
    assert result["outcome"]=="no_spacing_edit_needed"
    assert result["coverage"]["acceptance"]=="not_established"
    assert not (out/"candidate").exists()


def test_existing_bundle_reuses_regions_without_recropping(tmp_path,monkeypatch):
    report,bundle=_scene_bundle(tmp_path,extra={"v2":{"x":40,"y":30,"width":80,"height":60,"z":6}})
    regions=tmp_path/"regions"
    build_regions(str(bundle),str(regions),report=str(report))
    def no_recrop(*_args,**_kwargs):
        raise AssertionError("existing verified regions must be reused")
    monkeypatch.setattr(qa_orchestrator,"build_regions",no_recrop)
    out=tmp_path/"private"
    result=design.probe(report,out,bundle_dir=bundle,regions_dir=regions)
    assert result["rendered"]["status"]=="existing_verified_source_bundle"
    assert result["rendered"]["subject"]=="original"
    assert not result["rendered"]["current_candidate_rendered"]
    assert result["coverage"]["native_render"]=="not_run"
    assert result["coverage"]["acceptance"]=="not_established"
    assert len(design._bytes(result))+1<=design.BUDGET


def test_stale_bundle_stays_blocked_not_current_evidence(tmp_path):
    report,bundle=_scene_bundle(tmp_path)
    path=report/"definition/pages/p1/visuals/v1/visual.json"
    doc=json.loads(path.read_text(encoding="utf-8-sig"))
    doc["position"]["x"]+=1
    path.write_text(json.dumps(doc),encoding="utf-8")
    result=design.probe(report,tmp_path/"private",bundle_dir=bundle)
    assert result["rendered"]["status"]=="blocked"
    assert result["rendered"]["finding_count"]==0
    assert result["coverage"]["acceptance"]=="not_established"


def test_regions_without_bundle_refused_before_any_output(tmp_path):
    report=_report(tmp_path)
    out=tmp_path/"private"
    result=design.run_design(report,out,regions_dir=tmp_path/"regions")
    assert result["verdict"]=="blocked"
    assert not out.exists()


def test_default_design_requests_candidate_and_proposal_does_not(tmp_path,monkeypatch):
    seen=[]
    def spy(source,out,**kwargs):
        seen.append(kwargs["repair"])
        return {"verdict":"pass"}
    monkeypatch.setattr(design,"probe",spy)
    design.run_design(tmp_path,tmp_path/"first")
    design.run_design(tmp_path,tmp_path/"second",propose=True)
    assert seen==[True,False]


def test_wrong_shaped_intent_cli_refuses(tmp_path,capsys):
    report=_report(tmp_path)
    intent=tmp_path/"intent.json"
    intent.write_text("[]",encoding="utf-8")
    out=tmp_path/"private"
    assert main(["design",str(report),"--out",str(out),"--intent",str(intent)])==2
    assert json.loads(capsys.readouterr().out)["outcome"]=="invalid_intent"
    assert not out.exists()


@pytest.mark.parametrize("kind", ["malformed","absent"])
def test_missing_or_unreadable_visual_never_returns_clean(tmp_path,kind):
    report=_report(tmp_path,delta=0)
    visual=report/"definition/pages/P1/visuals/a/visual.json"
    if kind=="malformed":
        visual.write_text("{",encoding="utf-8")
    else:
        visual.unlink()
    result=design.run_design(report,tmp_path/"private",propose=True)
    assert result["verdict"]=="blocked"


def test_mcp_desktop_option_explicit_and_propose_conflict(tmp_path):
    report=_report(tmp_path,delta=6)
    out=tmp_path/"private"
    call={"jsonrpc":"2.0","id":9,"method":"tools/call",
          "params":{"name":"vqs_design","arguments":{"report_dir":str(report),"out":str(out),
                                                      "desktop":True,"propose":True}}}
    response=_session(_open()+[json.dumps(call)])[-1]
    result=json.loads(response["result"]["content"][0]["text"])
    assert result["verdict"]=="blocked"
    assert not out.exists()
