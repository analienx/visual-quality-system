"""Independent answer observation is bounded, source-derived and never reuse authority."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_capture_plan import _make_pbip
from tests.test_design_native_loop import _snapshot_port
from vqs.pbir import source_digest
from vqs.powerbi import design_probes, snapshot
from vqs.powerbi.modeling import ModelingError, ModelingScope


def _bind(report,page,visual,*,group=False):
    path=report/f"definition/pages/{page}/visuals/{visual}/visual.json"
    doc=json.loads(path.read_bytes())
    def field(kind,name):
        return {"field":{kind:{"Expression":{"SourceRef":{"Entity":"Sales"}},
                               "Property":name}}}
    state={"Y":{"projections":[field("Measure","Revenue")]}}
    if group:
        state["Category"]={"projections":[field("Column","Region")]}
    doc["visual"]["query"]={"queryState":state}
    path.write_text(json.dumps(doc),encoding="utf-8")


def test_large_model_uses_answer_probes_without_exporting_facts(tmp_path,monkeypatch):
    report=_make_pbip(tmp_path)
    for i in range(1,4):
        _bind(report,f"p{i}",f"v{i}")
    port,calls=_snapshot_port(monkeypatch,report,[],count=5_000_000)
    port._allow_scoped=True
    upstream=port._execute
    value={"amount":125}
    def execute(query,scope,max_rows):
        if '__vqs_m0' in query:
            calls.append(query)
            assert max_rows<=258
            return {"rows":[{"[__vqs_m0]":value["amount"]}],"rowCount":1}
        return upstream(query,scope,max_rows)
    monkeypatch.setattr(port,"_execute",execute)
    scope=ModelingScope(source_sha256=source_digest(report))
    first=port.readiness(scope)
    assert first["method"]==design_probes.METHOD
    assert "data_snapshot_attestation" not in first
    assert first["design_answer_coverage"]["supported_visuals"]==3
    assert first["design_answer_coverage"]["observed_questions"]==1
    assert not any("SELECTCOLUMNS('Sales'" in q for q in calls)
    assert sum("__vqs_m0" in q for q in calls)==1
    assert port.readiness(scope)["query_hash"]==first["query_hash"]
    value["amount"]+=1
    assert port.readiness(scope)["query_hash"]!=first["query_hash"]


def test_grouped_answer_refuses_silent_truncation_and_is_order_independent(tmp_path):
    report=_make_pbip(tmp_path,pages=("p1",))
    _bind(report,"p1","v1",group=True)
    records=[{"[__vqs_g0]":"A","[__vqs_m0]":5,"[__vqs_count]":2},
             {"[__vqs_g0]":"B","[__vqs_m0]":7,"[__vqs_count]":2}]
    def execute(query,limit):
        assert "SUMMARIZECOLUMNS" in query and "COUNTROWS(__vqs_answer)" in query
        assert limit==258
        return {"rows":records}
    def observe():
        return design_probes.observe_questions(report,execute,snapshot._records,snapshot._canonical)
    first,coverage=observe()
    assert first and coverage["observed_questions"]==1
    records.reverse()
    assert observe()[0]==first
    records.pop()
    digest,coverage=observe()
    assert digest is None and coverage["unknown_questions"]==1


def test_answer_compiler_never_executes_arbitrary_field_expression(tmp_path):
    report=_make_pbip(tmp_path,pages=("p1",))
    _bind(report,"p1","v1")
    path=report/"definition/pages/p1/visuals/v1/visual.json"
    doc=json.loads(path.read_bytes())
    doc["visual"]["query"]["queryState"]["Y"]["projections"][0]["field"]["Measure"]["Property"]="bad] EVALUATE"
    path.write_text(json.dumps(doc),encoding="utf-8")
    questions,coverage=design_probes.compile_questions(report)
    assert not questions and coverage["unsupported_visuals"]==1


def test_records_refuse_contradictory_vendor_row_count():
    with pytest.raises(ModelingError,match="row count"):
        snapshot._records({"rows":[{"a":1}],"rowCount":2},("a",),5)


def test_contoso_has_meaningful_source_derived_probe_coverage():
    report=Path(__file__).resolve().parents[1]/"examples/contoso-retail/Contoso Retail.Report"
    questions,coverage=design_probes.compile_questions(report)
    assert 0<len(questions)<=design_probes.MAX_QUESTIONS
    assert coverage["supported_visuals"]>len(questions)
    assert all("EVALUATE" in q.query()[0] for q in questions)
