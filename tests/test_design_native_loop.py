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


def _ws_summary(self):
    return {"desktop_launches":0,"reloads":0,"reload_seconds":[]}


class _BridgePort:
    """Synthetic Desktop port over the same fake Bridge status the capture sees."""
    def __init__(self,bridge):
        self.bridge=bridge
        self.reloads=[]
    def status(self):
        return json.loads(self.bridge(["status"],60)[1])
    def reload(self,pid):
        self.reloads.append(pid)
        return {"status":"ok","pid":pid,"result":{"success":True}}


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
    port,calls=_snapshot_port(monkeypatch,report,rows)
    first=port.readiness(scope)["data_snapshot_attestation"]
    # Desktop's internal RowNumber-<GUID> column is not DAX-referenceable.
    column_queries=[q for q in calls if "INFO.VIEW.COLUMNS" in q]
    assert len(column_queries)==2 and all('[Type] <> "RowNumber"' in q for q in column_queries)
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
    seen_targets=[]
    # Review R6: round 1 carries a render-guided trial; the continuation has
    # only source edits, so it is judged on its own (no trial targets) and
    # round 1's trial is never re-judged against round 2's comparison.
    real_build=design.build_design_plan
    trial={"page":"p","visual":"v","target":{"kind":"edge_contact","side":"right"}}
    def build(*args,**kwargs):
        built=real_build(*args,**kwargs)
        if not seen_targets and not kwargs.get("_rendered_spacing"):
            built["verification"]["render_guided_trial_count"]=1
            built["render_guided_trials"]=[trial]
        return built
    monkeypatch.setattr(design,"build_design_plan",build)
    class Session:
        workspace_summary=_ws_summary
        def __init__(self,report,sha,out,baseline_bundle=None):
            self.out=out
            self.attempts=[]
            self.bundle=None
            self.bundle_sha="a"*64
        def prepare(self,**kwargs):
            return None
        def compare(self,candidate,sha,*,source_improved=False,targets=None):
            assert source_digest(candidate)==sha
            assert source_improved
            seen_targets.append(targets)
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
    assert seen_targets==[[trial],None]
    metrics=full["metrics"]
    assert metrics["authority"]=="diagnostic_only" and metrics["wall_seconds"]>=0
    # No capture-work.json was written by the fake: unknown, never zero.
    assert metrics["screenshots"] is None and metrics["semantic_queries"] is None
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
        workspace_summary=_ws_summary
        def __init__(self,*args,**kwargs):
            self.attempts=[]
        def prepare(self,**kwargs):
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


@pytest.mark.parametrize("scenario",["row_snapshot","multi_generation","nine_visuals","literal_page","scoped_large","scoped_pair","scoped_mismatch","scoped_same","scoped_outside"])
def test_render_session_real_capture_planner_and_calibrated_comparison(tmp_path,monkeypatch,scenario):
    """Actual capture, bundle, region and comparison code; synthetic runtime ports.

    The stronger-attestation control exercises lineage independently of the
    deliberately weaker local table-snapshot producer. It does not claim
    that the local vendor port can produce that stronger evidence.
    """
    import shutil
    from pathlib import Path

    from tests.test_capture_plan import _FakeModeling, _make_attestation
    from vqs import capture as capture_mod
    from vqs.review.bundle import pack, verify
    from vqs.visual.regions import _encode_crop, build_regions

    pages=tuple(f"p{i}" for i in range(1,10 if scenario=="nine_visuals" else 4))
    original=_make_pbip(tmp_path/"original",pages=pages)
    if scenario.startswith("scoped_"):
        from tests.test_design_scoped_probes import _bind
        for i,page in enumerate(pages,1):
            _bind(original,page,f"v{i}")
    if scenario=="literal_page":
        path=original/"definition/pages/p3/visuals/v3/visual.json"
        doc=json.loads(path.read_bytes())
        doc["visual"]={"visualType":"textbox","objects":{"general":[{"properties":{
            "paragraphs":[{"textRuns":[{"value":"Static instructions",
                                         "textStyle":{"fontSize":"12px"}}]}]}}]},
            "visualContainerObjects":{}}
        path.write_text(json.dumps(doc),encoding="utf-8")
    if scenario=="multi_generation":
        monkeypatch.setattr(snapshot,"METHOD","tabular-metadata-and-table-checksums-v1")
    shutil.copytree(original.parent,tmp_path/"candidate"/"Sample")
    candidate=tmp_path/"candidate"/"Sample"/original.name
    edited=set(pages if scenario=="nine_visuals" else ("p1",))
    for i,page in enumerate(pages,1):
        if page in edited:
            target=candidate/f"definition/pages/{page}/visuals/v{i}/visual.json"
            visual=json.loads(target.read_text())
            visual["position"]["width"]=208
            target.write_text(json.dumps(visual))
    second=tmp_path/"second"/"Sample"/original.name
    if scenario=="multi_generation":
        shutil.copytree(candidate.parent,second.parent)
        target=second/"definition/pages/p2/visuals/v2/visual.json"
        visual=json.loads(target.read_text())
        visual["position"]["width"]=208
        target.write_text(json.dumps(visual))
    active={"report":original,"pid":4242}
    requests=[]
    viewport="640x480@1x"

    class Modeling(_FakeModeling):
        def __init__(self,report,*,target_pid,allow_scoped=False):
            super().__init__(desktop_pid=target_pid)
            self.identity="source-model:"+snapshot._source_model(report)[1]
            self.report=report
        def readiness(self,scope):
            result=super().readiness(scope)
            result["scope_echo"]["model"]=self.identity
            if scenario.startswith("scoped_"):
                from vqs.powerbi.design_probes import METHOD, compile_questions
                _,coverage=compile_questions(self.report)
                result.pop("data_snapshot_attestation",None)
                result.update(method=METHOD,design_answer_coverage={
                    **coverage,"observed_questions":coverage["unique_questions"],"unknown_questions":0},
                    probed_tables=["Sales"],required_tables=["Sales"],table_counts={"Sales":120},
                    coverage="full_model",declared_table_count=1)
                if scenario=="scoped_mismatch" and source_digest(self.report)==source_digest(candidate):
                    result["query_hash"]="2"*64
                return result
            result["data_snapshot_attestation"]=_make_attestation(
                scope.source_sha256,desktop_pid=self.desktop_pid,
                model=self.identity,method=snapshot.METHOD)
            return result
        def close(self):
            pass

    def png(page):
        samples=bytearray(b"\xff"*(640*480*3))
        # Two content bands within the visual. Candidate moves one edge inwards.
        shown=source_digest(active["report"])
        right=195 if ((shown==source_digest(candidate) and page in edited and scenario!="scoped_same")
                      or (second.exists() and shown==source_digest(second) and page in ("p1","p2"))) else 215
        for y in range(35,110):
            for x in range(35,right):
                if y<55 or y>=75:
                    index=(y*640+x)*3
                    samples[index:index+3]=b"\x20\x50\x90"
        if scenario=="scoped_outside" and shown==source_digest(candidate) and page in edited:
            index=(300*640+300)*3
            samples[index:index+3]=b"\x00\x00\x00"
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
            for page in pages:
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
    if scenario!="scoped_pair":
        capture_mod.capture(str(original),str(baseline_renders),pid=4242,scale=1,
                            live_data=True,_snapshot_model=True)
        pack(str(original),str(baseline_renders),str(baseline_bundle),"test")
        assert verify(str(baseline_bundle),report=str(original))["review_image_basis"]=="verified_canvas"
        regions=build_regions(str(baseline_bundle),str(tmp_path/"regions"),report=str(original))
        assert regions["regions"]
    opened=[]
    def open_instance(port,source,target,**kwargs):
        opened.append(target)
        active.update(report=Path(target),pid=4243)
        return {"instance":{"pid":active["pid"]}}
    port=_BridgePort(bridge)
    monkeypatch.setattr(design_runtime,"LocalBridgePort",lambda:port)
    monkeypatch.setattr(design_runtime,"RELOAD_SETTLE_POLL",0)
    monkeypatch.setattr(design_runtime,"open_candidate_instance",open_instance)
    monkeypatch.setattr(design_runtime,"reload_instance",lambda port,instance:instance)
    out=tmp_path/"private"
    out.mkdir()
    session=design_runtime.RenderSession(original,source_digest(original),out,
                                         None if scenario=="scoped_pair" else baseline_bundle)
    session.scale=1
    requests.clear()
    session.prepare(candidate=candidate,candidate_sha=source_digest(candidate))
    if scenario=="scoped_pair":
        assert requests==["p1"]
        assert session.bundle==out/"baseline-renders"
        assert not (session.bundle/"capture-manifest.json").exists()
    requests.clear()
    result=session.compare(candidate,source_digest(candidate),source_improved=True)
    if scenario=="scoped_mismatch":
        assert result["decision"]["action"]=="hold_candidate",result
        assert "answers changed" in result["error"]["detail"]
        assert not requests
        return
    fresh = ["p1"] if scenario=="multi_generation" or scenario.startswith("scoped_") else ["p1","p2"] if scenario=="literal_page" else list(pages)
    assert result.get("capture",{}).get("fresh_pages")==len(fresh),result
    expected_carried=0 if scenario.startswith("scoped_") else len(pages)-len(fresh)
    assert result["capture"]["carried_pages"]==expected_carried
    assert requests==fresh
    assert result["comparison"]["verdict"]=="blocked"
    if scenario.startswith("scoped_"):
        expected_action={"scoped_same":"stop_no_visible_effect",
                         "scoped_outside":"retain_baseline"}.get(scenario,"review_scoped_candidate")
        assert result["decision"]["action"]==expected_action,result
        expected_pixel={"scoped_same":"stop_no_visible_effect",
                        "scoped_outside":"retain_baseline"}.get(scenario,"prefer_candidate_for_review")
        assert result["scoped_review"]["pixel_recommendation"]["action"]==expected_pixel,result
        assert session.report==original
        assert result["scoped_review"]["observed_questions"]==1
        assert not result["comparison_details"]["controlled_context"]
        assert result["capture"]["carried_pages"]==0
        assert expected_action in result["comparison"]["note"]
        assert result["scoped_review"]["observed_pages"]==1
        assert result["scoped_review"]["unobserved_pages"]==2
        observation=out/result["observation"]
        assert (observation/"design-observation.json").exists()
        assert not (observation/"capture-manifest.json").exists()
        from vqs.visual.compare import compare_renders
        with pytest.raises(ValueError):
            pack(str(candidate),str(observation),str(out/"invalid-release-bundle"),"test")
        with pytest.raises(ValueError):
            compare_renders(session.bundle,observation,baseline_report=original,candidate_report=candidate)
        return
    assert result["decision"]["action"]=="prefer_candidate_for_review",result
    assert session.report==candidate
    if scenario=="nine_visuals":
        assert len(result["comparison_details"]["observations"])==9
        assert all(o["status"]=="measured" for o in result["comparison_details"]["observations"])
    if scenario=="multi_generation":
        requests.clear()
        later=session.compare(second,source_digest(second),source_improved=True)
        assert later["decision"]["action"]=="prefer_candidate_for_review",later
        assert requests==["p2"]
        assert later["capture"]["fresh_pages"]==1
        assert later["capture"]["carried_pages"]==2
        ancestors=[str(out/"render-bundle-1"),str(baseline_bundle)]
        assert verify(str(out/"render-bundle-2"),report=str(second),
                      parent_bundle_dirs=ancestors)["lineage_status"]=="parent_bundle_verified"
        with pytest.raises(ValueError,match="parent bundle"):
            verify(str(out/"render-bundle-2"),report=str(second),parent_bundle_dirs=ancestors[:1])
        manifest=json.loads((out/"render-bundle-1"/"capture-manifest.json").read_bytes())
        current=json.loads((out/"render-bundle-2"/"capture-manifest.json").read_bytes())
        from vqs.visual.candidate import controlled_context
        assert not controlled_context(manifest,current,list(pages),{"p2"},reports=(candidate,second),
                                      allow_fresh_measured_canvas=True)
        assert session.report==second


def test_snapshot_transport_bound_before_json(monkeypatch):
    import io
    monkeypatch.setattr(snapshot,"MAX_FRAME_BYTES",12)
    box={}
    snapshot.SnapshotModelingClient._read_target(io.StringIO("x"*100+"\n"),box)
    assert "error" in box and "line" not in box
    box={}
    snapshot.SnapshotModelingClient._read_target(io.StringIO("あ"*6+"\n"),box)
    assert "error" in box and "line" not in box


def test_snapshot_counts_two_batched_calls(tmp_path,monkeypatch):
    report=_make_pbip(tmp_path)
    port=snapshot.SnapshotModelingClient(report,target_pid=123)
    calls=[]
    def execute(query,scope,max_rows):
        calls.append(query)
        return {"rows":[{"[n0]":12,"[n1]":0,"[n2]":20}]}
    monkeypatch.setattr(port,"_execute",execute)
    result=list(port._count_probes(["Sales","Measures","Customers"],ModelingScope()))
    assert len(calls)==2
    assert result==[(name,[{"[n]":n}],[{"[n]":n}]) for name,n in
                    (("Sales",12),("Measures",0),("Customers",20))]


def test_literal_reuse_excludes_dynamic_and_action_surfaces():
    from vqs.capture_plan import _literal_textbox
    doc={"position":{"x":0,"y":0,"width":200,"height":120},
         "visual":{"visualType":"textbox","objects":{"general":[{"properties":{
        "paragraphs":[{"textRuns":[{"value":"Instructions"}]}]}}]}}}
    assert _literal_textbox(doc)
    doc["visual"]["query"]={"queryState":{}}
    assert not _literal_textbox(doc)
    del doc["visual"]["query"]
    doc["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]["url"]="https://example.com"
    assert not _literal_textbox(doc)


def test_budget_block_retains_source_candidate_without_render_retry(tmp_path,monkeypatch):
    report=_fixture(tmp_path)
    sha=source_digest(report)
    calls=[]
    class Session:
        def __init__(self,*args,**kwargs):
            pass
        def prepare(self,**kwargs):
            calls.append("baseline")
            raise snapshot.SnapshotLimitError("snapshot exceeds local row/cell budget")
    monkeypatch.setattr(design_runtime,"RenderSession",Session)
    result=design.probe(report,tmp_path/"private",repair=True,backend="direct",desktop=True)
    assert calls==["baseline"]
    assert result["outcome"]=="source_verified_candidate" and result["verdict"]=="blocked"
    assert result["details"]["candidate"] is not None
    assert "snapshot_budget_exceeded" in result["next"] and "do not retry" in result["next"]
    assert not result["rendered"]["current_candidate_rendered"]
    assert source_digest(report)==sha


@pytest.mark.parametrize("recommendation,action",[
    ("prefer_candidate_for_review","review_scoped_candidate"),
    ("hold_candidate","review_scoped_candidate"),
    ("retain_baseline","retain_baseline"),
    ("stop_no_visible_effect","stop_no_visible_effect"),
])
def test_scoped_review_returns_candidate_without_second_attempt(tmp_path,monkeypatch,recommendation,action):
    report=_fixture(tmp_path)
    sha=source_digest(report)
    class Session:
        workspace_summary=_ws_summary
        def __init__(self,*args,**kwargs):
            self.attempts=[]
        def prepare(self,**kwargs):
            return None
        def compare(self,*args,**kwargs):
            result={"decision":{"action":action},
                    "comparison":{"verdict":"blocked"},
                    "scoped_review":{"observed_questions":1,"unique_questions":2,
                                     "unsupported_visuals":3,"cleared":1,"reduced":0,
                                     "new":0,"worsened":0,"unexplained_pages":0,"unmeasured_visuals":0,
                                     "observed_pages":1,"unobserved_pages":0,
                                     "pixel_recommendation":{"action":recommendation,
                                                             "reason":"observed pixels only"}}}
            self.attempts.append(result)
            assert len(self.attempts)==1
            return result
    monkeypatch.setattr(design_runtime,"RenderSession",Session)
    result=design.probe(report,tmp_path/"private",repair=True,backend="direct",desktop=True)
    assert result["verdict"]=="blocked"
    assert result["coverage"]["native_render"]=="compared_review_only"
    assert result["coverage"]["acceptance"]=="not_established"
    assert result["rendered"]["scoped_recommendation"]==recommendation
    assert "observed pixels only" in result["next"]
    if action=="review_scoped_candidate":
        assert result["outcome"]=="source_verified_candidate"
        assert result["rendered"]["current_candidate_rendered"]
        assert result["details"]["candidate"] is not None
        assert "1/2 independent answers" in result["next"]
    else:
        assert result["outcome"]=="repair_blocked"
        assert not result["rendered"]["current_candidate_rendered"]
        assert result["details"]["candidate"] is None
        assert action in result["next"]
    assert source_digest(report)==sha


@pytest.mark.parametrize("drift_snapshot", [False, True])
def test_ordinary_import_snapshot_uses_affected_page_observation_without_full_capture(
    tmp_path, monkeypatch, drift_snapshot
):
    """Ordinary Import models without a full baseline bundle capture ONLY affected pages."""
    import shutil
    from pathlib import Path

    from tests.test_capture_plan import _FakeModeling, _make_attestation
    from vqs import capture as capture_mod
    from vqs.review.bundle import pack
    from vqs.visual.compare import compare_renders
    from vqs.visual.regions import _encode_crop

    pages = ("p1", "p2", "p3", "p4", "p5")
    original = _make_pbip(tmp_path / "original", pages=pages)
    shutil.copytree(original.parent, tmp_path / "candidate" / "Sample")
    candidate = tmp_path / "candidate" / "Sample" / original.name
    target = candidate / "definition/pages/p1/visuals/v1/visual.json"
    visual = json.loads(target.read_text(encoding="utf-8"))
    visual["position"]["width"] = 208
    target.write_text(json.dumps(visual), encoding="utf-8")

    active = {"report": original, "pid": 4242}
    requests: list[str] = []
    viewport = "640x480@1x"

    class Modeling(_FakeModeling):
        def __init__(self, report, *, target_pid, allow_scoped=False):
            super().__init__(desktop_pid=target_pid)
            self.identity = "source-model:" + snapshot._source_model(report)[1]
            self.report = report

        def readiness(self, scope):
            result = super().readiness(scope)
            result["scope_echo"]["model"] = self.identity
            snap_hash = ("9" * 64) if (drift_snapshot and source_digest(self.report) == source_digest(candidate)) else ("1" * 64)
            result["data_snapshot_attestation"] = _make_attestation(
                scope.source_sha256, desktop_pid=self.desktop_pid,
                model=self.identity, method=snapshot.METHOD, snapshot_sha256=snap_hash,
            )
            return result

        def close(self):
            pass

    def png(page):
        samples = bytearray(b"\xff" * (640 * 480 * 3))
        right = 195 if (source_digest(active["report"]) == source_digest(candidate) and page == "p1") else 215
        for y in range(35, 110):
            for x in range(35, right):
                if y < 55 or y >= 75:
                    idx = (y * 640 + x) * 3
                    samples[idx:idx + 3] = b"\x20\x50\x90"
        return _encode_crop(bytes(samples), 640, 480, 3)

    def bridge(args, timeout):
        if args[0] == "--version":
            return 0, "1.0.0"
        if args[0] == "status":
            return 0, json.dumps({"instances": [{
                "pid": active["pid"], "reportDir": str(active["report"]),
                "currentFilePath": str(active["report"].with_suffix(".pbip")),
                "bridgeStatus": "connected", "hasUnsavedChanges": False,
                "desktopVersion": "2.159.883.0", "viewport": viewport,
            }]})
        if args[0] == "screenshot-all":
            raise AssertionError("affected-page ordinary Import observation must not call screenshot-all")
        if args[0] == "screenshot":
            page = args[1]
            requests.append(page)
            path = Path(args[args.index("--output") + 1])
            path.write_bytes(png(page))
            return 0, json.dumps({"status": "ok", "pageId": page, "outputPath": str(path), "viewport": viewport})
        raise AssertionError(args)

    monkeypatch.setattr(capture_mod, "_bridge", bridge)
    monkeypatch.setattr(snapshot, "SnapshotModelingClient", Modeling)
    port = _BridgePort(bridge)
    monkeypatch.setattr(design_runtime, "LocalBridgePort", lambda: port)
    monkeypatch.setattr(design_runtime, "RELOAD_SETTLE_POLL", 0)
    monkeypatch.setattr(
        design_runtime, "open_candidate_instance",
        lambda port, source, tgt, **kw: (active.update(report=Path(tgt), pid=4243) or {"instance": {"pid": 4243}}),
    )
    monkeypatch.setattr(design_runtime, "reload_instance", lambda port, instance: instance)

    out = tmp_path / "private"
    out.mkdir()
    session = design_runtime.RenderSession(original, source_digest(original), out, baseline_bundle=None)
    session.scale = 1
    session.prepare(candidate=candidate, candidate_sha=source_digest(candidate))
    # Baseline captured ONLY the 1 affected page out of 5 (80% capture reduction).
    assert requests == ["p1"]
    assert session.bundle == out / "baseline-renders"
    assert (session.bundle / "design-observation.json").is_file()
    assert not (session.bundle / "capture-manifest.json").exists()
    base_obs = json.loads((session.bundle / "design-observation.json").read_text(encoding="utf-8"))
    assert base_obs["design_observation"]["observation_basis"] == "exact_row_snapshot_affected_pages"
    assert base_obs["design_observation"]["full_report_equivalence"] == "unproven"

    requests.clear()
    result = session.compare(candidate, source_digest(candidate), source_improved=True)
    # Snapshot drift is rejected before requesting candidate screenshots.
    assert requests == ([] if drift_snapshot else ["p1"])
    if drift_snapshot:
        assert result["decision"]["action"] == "hold_candidate"
        assert "Exact design data snapshot changed" in result["error"]["detail"]
        assert session.report == original
        return

    assert result["decision"]["action"] == "prefer_candidate_for_review", result
    assert result["capture"]["fresh_pages"] == 1
    assert result["capture"]["carried_pages"] == 0
    assert result["affected_page_observation"]["observed_pages"] == ["p1"]
    assert result["affected_page_observation"]["unobserved_pages"] == ["p2", "p3", "p4", "p5"]
    assert result["affected_page_observation"]["full_report_equivalence"] == "unproven"
    assert session.report == candidate
    cand_obs = out / result["observation"]
    assert (cand_obs / "design-observation.json").is_file()
    assert not (cand_obs / "capture-manifest.json").exists()
    # Release/full-bundle paths still refuse partial observations.
    with pytest.raises(ValueError):
        pack(str(candidate), str(cand_obs), str(out / "bad-bundle"), "test")
    with pytest.raises(ValueError):
        compare_renders(session.bundle, cand_obs, baseline_report=original, candidate_report=candidate)
