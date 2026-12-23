"""Answerable owner decisions: questions -> owner answers -> verified candidate.

Uses a disposable fictional PBIP with fully measured duplicate evidence for
positive owner-decision controls. Unmodified Contoso provides a separate
negative control for unsupported comparisons.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vqs.repair.decisions import ANSWERS_SCHEMA, subject_of
from vqs.repair.synthesize import synthesize_plan

CONTOSO = (Path(__file__).resolve().parents[1] / "examples" /
           "contoso-retail" / "Contoso Retail.Report")
REPORT = CONTOSO
TYPO = "typography.format_declaration_consistency"
GRAIN = "insight.no_cross_page_duplicate_grain"


@pytest.fixture(scope="module", autouse=True)
def _fully_measured_owner_fixture(tmp_path_factory):
    project = tmp_path_factory.mktemp("fully-measured-owner") / "project"
    shutil.copytree(CONTOSO.parent, project)
    report = project / CONTOSO.name
    for path in report.rglob("visual.json"):
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        visual = document.get("visual")
        if not isinstance(visual, dict):
            continue
        if visual.get("visualType") == "donutChart":
            visual["visualType"] = "clusteredColumnChart"
        elif visual.get("visualType") == "pivotTable":
            # Use a single displayed level in this synthetic source. Preserve
            # value bindings and typography declarations used by the tests.
            state = visual["query"]["queryState"]
            for role in state.values():
                role["projections"] = [p for p in role["projections"]
                                       if p.get("active", True)]
        else:
            continue
        path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(globals(), "REPORT", report)
        yield








def _answers(result: dict, choose) -> dict:
    triage = result["summary"]["repair_triage"]
    return {"schema": ANSWERS_SCHEMA, "owner": "report owner",
            "source_sha256": triage["decision_source_sha256"],
            "answers": [{"decision_id": item["decision_id"],
                         "option": choose(item)}
                        for item in triage["decisions"]]}


def _ten_or_accept(item: dict) -> str:
    ids = [option["id"] for option in item["options"]]
    return "size:10D" if "size:10D" in ids else "accept"




























def _visual_doc(properties: dict, selector: bool = False) -> dict:
    entry: dict = {"properties": properties}
    if selector:
        entry["selector"] = {"metadata": "x"}
    return {"visual": {"objects": {"header": [entry]}}}


def _declare(**override) -> dict:
    op = {"type": "format.declare_explicit",
          "selector": {"page": "P1", "visual": "v"}, "target": "visual",
          "path": ["visual", "objects", "header", 0, "properties", "textSize"],
          "old": None, "value": "11D", "effective": "11D",
          "proof": "owner-decision:dec-1:size:11D"}
    op.update(override)
    return op






def test_emitter_bindings_can_never_declare() -> None:
    finding = {"check": TYPO, "status": "fail", "detail": {"evidence": {
        "binding": {"op": "format.declare_explicit", "page": "P1",
                    "visual": "v", "path": ["visual", "objects", "header", 0,
                                            "properties", "textSize"]}}}}
    result = synthesize_plan([finding], {"rules": {}})
    assert result["plan"] is None
    assert result["decisions"][0]["status"] == "unsupported"


def test_large_overlap_offers_verified_moves() -> None:
    facts = {"rules": {
        "layout.no_visual_overlap": {"visuals": [
            {"page": "P1", "visual": "a", "x": 0, "y": 0, "width": 100, "height": 100},
            {"page": "P1", "visual": "b", "x": 10, "y": 10, "width": 100, "height": 100},
            {"page": "P1", "visual": "c", "x": 300, "y": 0, "width": 50, "height": 50}]},
        "layout.visuals_within_page": {"pages": [
            {"page": "P1", "width": 1280, "height": 720}]}}}
    finding = {"check": "layout.no_visual_overlap", "status": "fail",
               "detail": {"evidence": {"conflicts": [
                   {"page": "P1", "visuals": ["a", "b"],
                    "overlap": {"x": 10, "y": 10, "width": 90, "height": 90}}]}}}
    result = synthesize_plan([finding], facts, source_sha256="a" * 64)
    decision = result["decisions"][0]
    assert decision["pair"] == ["a", "b"]
    moves = [o for o in decision["options"] if o["effect"] == "apply"]
    assert moves and len(moves) <= 4
    for option in moves:
        (op,) = option["operations"]
        assert op["type"] == "spacing.adjust"
        assert op["path"][0] == "position"
        # every option keeps the moved visual clear of every neighbor
        rects = {v["visual"]: dict(v) for v in
                 facts["rules"]["layout.no_visual_overlap"]["visuals"]}
        moved = dict(rects[op["selector"]["visual"]])
        moved[op["path"][1]] = op["value"]
        for name, other in rects.items():
            if name == op["selector"]["visual"]:
                continue
            assert (moved["x"] + moved["width"] <= other["x"]
                    or other["x"] + other["width"] <= moved["x"]
                    or moved["y"] + moved["height"] <= other["y"]
                    or other["y"] + other["height"] <= moved["y"])






















def _one_op_plan(template: dict, op: dict, path: Path) -> Path:
    plan = dict(template, operations=[op], write_targets=list(op["writes"]),
                affected_pages=[op["selector"]["page"]])
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path








_OVERLAP = "layout.no_visual_overlap"
_OVERLAP_FINDING = [{"check": _OVERLAP, "status": "fail", "detail": {
    "evidence": {"conflicts": [{"page": "P1", "visuals": ["a", "b"],
                                "overlap": {"x": 10, "y": 10,
                                            "width": 20, "height": 20}}]}}}]


def _overlap_facts(visuals: list, pages: list) -> dict:
    return {"rules": {_OVERLAP: {"visuals": visuals},
                      "layout.visuals_within_page": {"pages": pages}}}


def test_overlap_subject_never_depends_on_measurability() -> None:
    """One conflict keeps one subject however much geometry facts carry.

    `subject_of` prefers `pair=` and falls back to `visual=`, so an
    overlap branch that omitted `pair` renamed the subject. Across two
    revisions `vqs gate` then reported one spurious `new` plus one
    spurious `fixed` for an unchanged conflict, and an owner `accept`
    recorded against `pair=a+b` silently stopped excusing it.
    """
    both = [{"page": "P1", "visual": "a", "x": 0, "y": 0,
             "width": 100, "height": 100},
            {"page": "P1", "visual": "b", "x": 10, "y": 10,
             "width": 100, "height": 100}]
    only_a = [both[0]]
    canvas = [{"page": "P1", "width": 1280, "height": 720}]
    subjects = set()
    for facts in (_overlap_facts(both, canvas),      # measurable pair
                  _overlap_facts(only_a, canvas),    # no rect for b
                  _overlap_facts(both, [])):         # no page canvas
        result = synthesize_plan(_OVERLAP_FINDING, facts)
        produced = result["decisions"] + result["candidates"]
        assert produced, "every branch must produce one record"
        for item in produced:
            subjects.add(subject_of(item))
    assert subjects == {f"{_OVERLAP}|page=P1|pair=a+b"}, subjects
