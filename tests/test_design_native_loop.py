"""Native route orchestration using synthetic evidence and real source edits."""
from __future__ import annotations

import json

import pytest

from tests.test_capture_plan import _make_pbip
from tests.test_design_convergence import _fixture
from vqs import design, design_runtime
from vqs.pbir import source_digest
from vqs.powerbi import snapshot
from vqs.powerbi.modeling import ModelingError, ModelingScope, StdioModelingClient


def _snapshot_port(monkeypatch,report,rows,*,mode="Import",count=3):
    port=snapshot.SnapshotModelingClient(report,target_pid=123)
    port._model="localhost:12345/db"
    calls=[]
    monkeypatch.setattr(port,"_require_owner",lambda:None)
    def read(_self,scope,**kwargs):
        return {"populated":True,"table_counts":{"Sales":count},
                "scope_echo":{**scope.as_dict(),"model":"localhost:12345/db"}}
    def execute(query,scope,max_rows):
        calls.append(query)
        if "COUNTROWS(INFO.VIEW.TABLES" in query:
            return {"rows":[{"[n]":1,"[c]":2}]}
        if "INFO.VIEW.TABLES" in query:
            return {"rows":[{"[n]":"Sales","[m]":mode}]}
        if "INFO.VIEW.COLUMNS" in query:
            return {"rows":[{"[t]":"Sales","[n]":"Amount","[d]":"Int64"},
                            {"[t]":"Sales","[n]":"Region","[d]":"String"}]}
        assert max_rows==count+1
        return {"rows":rows}
    monkeypatch.setattr(StdioModelingClient,"readiness",read)
    monkeypatch.setattr(port,"_execute",execute)
    return port,calls


def test_snapshot_detects_content_change_at_equal_count_and_ignores_row_order(tmp_path,monkeypatch):
    report=_make_pbip(tmp_path,pages=("p1",))
    scope=ModelingScope(source_sha256=source_digest(report))
    rows=[{"[v0]":12,"[v1]":"A"},{"[v0]":12,"[v1]":"A"},{"[v0]":20,"[v1]":"B"}]
    port,_=_snapshot_port(monkeypatch,report,rows)
    first=port.readiness(scope)["data_snapshot_attestation"]
    rows.reverse()
    assert port.readiness(scope)["data_snapshot_attestation"]["snapshot_sha256"]==first["snapshot_sha256"]
    rows[0]["[v0]"]=21
    second=port.readiness(scope)["data_snapshot_attestation"]
    assert second["snapshot_sha256"]!=first["snapshot_sha256"]
    assert second["model"]==first["model"]
    assert second["desktop_pid"]==123
    assert "Region" not in json.dumps(second)


@pytest.mark.parametrize("mode,rows,count",[
    ("DirectQuery",[],3),
    ("Import",[{"[v0]":1,"[v1]":"A"}],3),
    ("Import",[{"[v0]":1}],1),
    ("Import",[],snapshot.MAX_ROWS+1),
])
def test_snapshot_refuses_remote_truncated_missing_and_over_budget(tmp_path,monkeypatch,mode,rows,count):
    report=_make_pbip(tmp_path,pages=("p1",))
    port,calls=_snapshot_port(monkeypatch,report,rows,mode=mode,count=count)
    with pytest.raises(ModelingError):
        port.readiness(ModelingScope(source_sha256=source_digest(report)))
    if mode!="Import" or count>snapshot.MAX_ROWS:
        assert not any("SELECTCOLUMNS('Sales'" in q for q in calls)


@pytest.mark.parametrize("second_action",["prefer_candidate_for_review","retain_baseline","stop_no_visible_effect"])
def test_render_loop_retains_best_actual_source_candidate(tmp_path,monkeypatch,second_action):
    # Force source convergence to one pass to exercise the evidence-guided
    # continuation on the actual existing six-visual multi-pass fixture.
    report=_fixture(tmp_path)
    sha=source_digest(report)
    monkeypatch.setattr(design,"MAX_ROUNDS",1)
    class Session:
        def __init__(self,report,sha,out,baseline_bundle=None):
            self.out=out
            self.attempts=[]
            self.bundle=None
            self.bundle_sha="a"*64
        def prepare(self):
            return None
        def compare(self,candidate,sha,*,source_improved=False):
            assert source_digest(candidate)==sha
            assert source_improved
            action="prefer_candidate_for_review" if not self.attempts else second_action
            result={"decision":{"action":action},"comparison":{"verdict":"blocked"}}
            self.attempts.append(result)
            if action=="prefer_candidate_for_review":
                self.bundle=self.out/f"bundle-{len(self.attempts)}"
            return result
    monkeypatch.setattr(design_runtime,"RenderSession",Session)
    monkeypatch.setattr(design,"run_visual_qa",lambda report,**kw:{
        "source_sha256":source_digest(report),"coverage":{"bundle_evidence_mode":"none"}})
    out=tmp_path/"private"
    result=design.probe(report,out,repair=True,backend="direct",desktop=True)
    full=json.loads((out/"details.json").read_bytes())
    proof=full["spacing_repair"]
    assert result["outcome"]=="source_verified_candidate",result
    assert len(proof["render_loop"]["attempts"])==2
    assert result["rendered"]["current_candidate_rendered"]
    assert result["coverage"]["acceptance"]=="not_established"
    expected=6 if second_action=="prefer_candidate_for_review" else 7
    assert result["spacing"]["actual_layout_after"]==expected
    assert source_digest(report)==sha
    assert source_digest(out/result["details"]["candidate"])==result["details"]["candidate_sha256"]
    assert len(design._bytes(result))+1<=design.BUDGET


def test_first_render_rejected_does_not_expose_candidate_as_winner(tmp_path,monkeypatch):
    report=_fixture(tmp_path)
    sha=source_digest(report)
    class Session:
        def __init__(self,*args,**kwargs):
            self.attempts=[]
        def prepare(self):
            return None
        def compare(self,*args,**kwargs):
            result={"decision":{"action":"retain_baseline"},"comparison":{"verdict":"blocked"}}
            self.attempts.append(result)
            return result
    monkeypatch.setattr(design_runtime,"RenderSession",Session)
    result=design.probe(report,tmp_path/"private",repair=True,backend="direct",desktop=True)
    assert result["outcome"]=="repair_blocked"
    assert result["details"]["candidate"] is None
    assert not result["rendered"]["current_candidate_rendered"]
    assert source_digest(report)==sha


def test_native_mode_requires_explicit_repair(tmp_path):
    result=design.run_design(tmp_path,tmp_path/"private",propose=True,desktop=True)
    assert result["verdict"]=="blocked"
    assert not (tmp_path/"private").exists()


def test_render_session_real_capture_planner_and_calibrated_comparison(tmp_path,monkeypatch):
    """Only the Desktop and data ports are synthetic; use actual bundle and comparison code."""
    import shutil
    from pathlib import Path

    from tests.test_capture_plan import _FakeModeling, _make_attestation
    from vqs import capture as capture_mod
    from vqs.review.bundle import pack, verify
    from vqs.visual.regions import _encode_crop, build_regions

    original=_make_pbip(tmp_path/"original")
    shutil.copytree(original.parent,tmp_path/"candidate"/"Sample")
    candidate=tmp_path/"candidate"/"Sample"/original.name
    target=candidate/"definition/pages/p1/visuals/v1/visual.json"
    visual=json.loads(target.read_text())
    visual["position"]["width"]=208
    target.write_text(json.dumps(visual))
    active={"report":original,"pid":4242}
    requests=[]
    viewport="640x480@1x"

    class Modeling(_FakeModeling):
        def __init__(self,report,*,target_pid):
            super().__init__(desktop_pid=target_pid)
            self.identity="source-model:"+snapshot._source_model(report)[1]
        def readiness(self,scope):
            result=super().readiness(scope)
            result["scope_echo"]["model"]=self.identity
            result["data_snapshot_attestation"]=_make_attestation(
                scope.source_sha256,desktop_pid=self.desktop_pid,
                model=self.identity,method=snapshot.METHOD)
            return result
        def close(self):
            pass

    def png(page):
        samples=bytearray(b"\xff"*(640*480*3))
        # Two content bands within the visual. Candidate moves one edge inwards.
        right=195 if active["report"]==candidate and page=="p1" else 215
        for y in range(35,110):
            for x in range(35,right):
                if y<55 or y>=75:
                    index=(y*640+x)*3
                    samples[index:index+3]=b"\x20\x50\x90"
        return _encode_crop(bytes(samples),640,480,3)

    def bridge(args,timeout):
        if args[0]=="--version":
            return 0,"1.0.0"
        if args[0]=="status":
            return 0,json.dumps({"instances":[{
                "pid":active["pid"],"reportDir":str(active["report"]),
                "currentFilePath":str(active["report"].with_suffix(".pbip")),
                "bridgeStatus":"connected","hasUnsavedChanges":False,
                "desktopVersion":"2.159.883.0","viewport":viewport}]})
        if args[0]=="screenshot-all":
            directory=Path(args[args.index("--output-dir")+1])
            shots=[]
            for page in ("p1","p2","p3"):
                requests.append(page)
                path=directory/f"{page}.png"
                path.write_bytes(png(page))
                shots.append({"pageId":page,"outputPath":str(path),"viewport":viewport})
            return 0,json.dumps({"status":"ok","screenshots":shots,"failures":[]})
        if args[0]=="screenshot":
            page=args[1]
            requests.append(page)
            path=Path(args[args.index("--output")+1])
            path.write_bytes(png(page))
            return 0,json.dumps({"status":"ok","pageId":page,"outputPath":str(path),"viewport":viewport})
        raise AssertionError(args)

    monkeypatch.setattr(capture_mod,"_bridge",bridge)
    monkeypatch.setattr(snapshot,"SnapshotModelingClient",Modeling)
    baseline_renders=tmp_path/"baseline-renders"
    baseline_bundle=tmp_path/"baseline-bundle"
    capture_mod.capture(str(original),str(baseline_renders),pid=4242,scale=1,
                        live_data=True,_snapshot_model=True)
    pack(str(original),str(baseline_renders),str(baseline_bundle),"test")
    assert verify(str(baseline_bundle),report=str(original))["review_image_basis"]=="verified_canvas"
    regions=build_regions(str(baseline_bundle),str(tmp_path/"regions"),report=str(original))
    assert regions["regions"]
    def open_instance(port,source,target,**kwargs):
        active.update(report=Path(target),pid=4243)
        return {"instance":{"pid":4243}}
    monkeypatch.setattr(design_runtime,"LocalBridgePort",lambda:None)
    monkeypatch.setattr(design_runtime,"open_candidate_instance",open_instance)
    monkeypatch.setattr(design_runtime,"reload_instance",lambda port,instance:instance)
    out=tmp_path/"private"
    out.mkdir()
    session=design_runtime.RenderSession(original,source_digest(original),out,baseline_bundle)
    session.prepare()
    requests.clear()
    result=session.compare(candidate,source_digest(candidate),source_improved=True)
    assert result.get("capture",{}).get("fresh_pages")==1,result
    assert result["capture"]["carried_pages"]==2
    assert requests==["p1"]
    assert result["decision"]["action"]=="prefer_candidate_for_review",result
    assert session.report==candidate
    assert result["comparison"]["verdict"]=="blocked"
