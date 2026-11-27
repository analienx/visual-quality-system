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

from vqs.coordinator import run_workflow as _run_workflow
from vqs.pbir import source_digest
from vqs.repair.decisions import (
    ANSWERS_SCHEMA,
    load,
    resolve,
    subject_of,
    typography_groups,
    waived_checks,
)
from vqs.repair.recipes import RecipeError, bind_operation
from vqs.repair.regress import _diff_paths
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


def test_contoso_comparison_gaps_are_visible_and_unwaivable(tmp_path):
    common = {"report_dir": str(CONTOSO), "mode": "repair", "scope": "static",
              "run_root": str(tmp_path / "runs"), "authoring_backend": "direct"}
    first = run_workflow(**common, run_id="blocked-evidence")
    triage = first["summary"]["repair_triage"]
    checks = {item["check"] for item in triage["evidence_blockers"]}
    assert {"insight.no_duplicate_grain", GRAIN} <= checks
    assert all("decision_id" not in item and "options" not in item
               for item in triage["evidence_blockers"])
    answered = run_workflow(**common, run_id="answered-evidence",
                            decisions=_answers(first, lambda _: "accept"))
    assert answered["verdict"] == "blocked"
    assert not answered["summary"]["acceptance"]
    assert GRAIN not in answered["summary"]["waived_findings"]


def run_workflow(**kwargs):
    """These legacy owner-decision scenarios explicitly opt into typography."""
    config = dict(kwargs.pop("config", {}) or {})
    profile = dict(config.get("design_profile", {}) or {})
    policies = dict(profile.get("policies", {}) or {})
    policies["peer_typography_consistency"] = True
    profile["policies"] = policies
    config["design_profile"] = profile
    return _run_workflow(config=config, **kwargs)


def _blocked(tmp_path: Path, run_id: str = "first") -> dict:
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          run_id=run_id, authoring_backend="direct")
    assert result["verdict"] == "blocked"
    return result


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


def test_blocked_run_exposes_answerable_questions(tmp_path: Path) -> None:
    result = _blocked(tmp_path)
    triage = result["summary"]["repair_triage"]
    assert len(triage["decision_source_sha256"]) == 64
    decisions = triage["decisions"]
    assert len(decisions) == 5
    assert len({item["decision_id"] for item in decisions}) == 5
    for item in decisions:
        assert item["decision_id"].startswith("dec-")
        assert item["question"]
        assert item["options"][-1] == {
            "id": "accept", "effect": "waive", "edits": 0,
            "label": item["options"][-1]["label"]}
    by_cohort = {item.get("cohort"): item for item in decisions}
    grid = by_cohort["pivotTable/grid.textSize"]
    assert [o["id"] for o in grid["options"]] == ["size:10D", "size:11D", "defer", "accept"]
    grain = next(item for item in decisions if item["check"] == GRAIN)
    assert [o["id"] for o in grain["options"]] == ["defer", "accept"]
    assert len(grain["pair"]) == 2
    # Same revision -> identical ids (answers survive a re-run).
    again = _blocked(tmp_path, "second")["summary"]["repair_triage"]
    assert [d["decision_id"] for d in again["decisions"]] == [
        d["decision_id"] for d in decisions]
    assert any("--decisions" in action for action in result["next_actions"])


def test_answers_fix_typography_and_waive_grain(tmp_path: Path) -> None:
    before = source_digest(REPORT)
    blocked = _blocked(tmp_path)
    triage = blocked["summary"]["repair_triage"]
    (group,) = triage["decision_groups"]
    assert "size:10D" in {option["id"] for option in group["options"]}
    answers = _answers(blocked, _ten_or_accept)
    answers["answers"] = [entry for entry in answers["answers"]
                          if entry["decision_id"] not in group["members"]]
    answers["answers"].append({"decision_id": group["decision_id"], "option": "size:10D"})
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          run_id="answered", authoring_backend="direct",
                          decisions=answers)
    summary = result["summary"]
    assert result["verdict"] == "pass"
    assert summary["outcome"] == "accepted_with_waivers"
    assert summary["resolved_findings"] == [TYPO]
    assert summary["remaining_findings"] == []
    assert summary["waived_findings"] == [GRAIN]
    assert summary["new_regressions"] == []
    # Honest quality: the candidate still literally fails the waived rule.
    assert summary["quality_after"] == "fail"
    assert summary["candidate_status"]["status"] == "verified"
    assert summary["repair_triage"]["status"] == "owner_decisions_applied"
    assert summary["promotion_status"]["status"] == "not-performed"
    owner = summary["owner_decisions"]
    assert owner["owner"] == "report owner"
    assert {item["effect"] for item in owner["answered"]} == {"apply", "waive"}
    assert "not G2/G4 review or G6" in owner["authority"]
    stage = next(s for s in result["stages"] if s["stage"] == "owner_decisions")
    assert stage["status"] == "pass"
    assert stage["evidence"]["edits"] == 7
    assert source_digest(REPORT) == before
    candidate = Path(summary["candidate"])
    changed = []
    for path in sorted(REPORT.rglob("*.json")):
        rel = path.relative_to(REPORT)
        old = json.loads(path.read_text(encoding="utf-8-sig"))
        new = json.loads((candidate / rel).read_text(encoding="utf-8-sig"))
        changed += [(rel.parts[-2], diff) for diff in _diff_paths(old, new)]
    assert len(changed) == 7
    assert all(diff[-1] in ("fontSize", "Value") for _visual, diff in changed)


def test_deferring_typography_group_keeps_questions_open(tmp_path):
    original = source_digest(REPORT)
    first = _blocked(tmp_path)
    triage = first["summary"]["repair_triage"]
    (group,) = triage["decision_groups"]
    assert len(group["members"]) == 4
    assert "accept" not in {option["id"] for option in group["options"]}
    answers = _answers(first, lambda _: "")
    answers["answers"] = [{"decision_id": group["decision_id"], "option": "defer"}]
    result = run_workflow(report_dir=str(REPORT), mode="repair", scope="static",
                          run_root=str(tmp_path / "runs"), run_id="deferred",
                          authoring_backend="direct", decisions=answers)
    assert result["verdict"] == "blocked"
    assert result["summary"]["candidate"] is None
    assert result["summary"]["waived_findings"] == []
    assert set(result["summary"]["repair_triage"]["deferred_ids"]) == set(group["members"])
    from vqs.agent_summary import summarize

    concise = summarize(result)
    assert set(group["members"]) <= {item["decision_id"] for item in concise["needs_review"]}
    assert concise["adopt"] is None
    assert source_digest(REPORT) == original


def test_group_and_member_answer_conflict_is_atomic(tmp_path):
    first = _blocked(tmp_path)
    (group,) = first["summary"]["repair_triage"]["decision_groups"]
    answers = _answers(first, lambda _: "")
    answers["answers"] = [{"decision_id": group["decision_id"], "option": "defer"},
                          {"decision_id": group["members"][0], "option": "accept"}]
    result = run_workflow(report_dir=str(REPORT), mode="repair", scope="static",
                          run_root=str(tmp_path / "runs"), run_id="double",
                          authoring_backend="direct", decisions=answers)
    assert result["verdict"] == "blocked"
    step = next(stage for stage in result["stages"] if stage["stage"] == "owner_decisions")
    assert "answered twice" in step["reason"]
    assert step["evidence"]["answered"] == []
    assert result["summary"]["candidate"] is None


def test_group_requires_the_same_verified_font_value_for_every_member():
    source = "a" * 64
    decisions = []
    for index in (1, 2):
        decisions.append({"status": "needs_owner_decision", "check": TYPO,
                          "decision_id": f"dec-typography-{index}",
                          "subject": f"{TYPO}|cohort={index}", "question": "Which size?",
                          "cohort": str(index), "options": [
                              {"id": "size:10D", "effect": "apply", "label": "Use 10",
                               "operations": [{"type": "format.set_explicit",
                                               "value": "10D", "writes": [f"{index}/visual.json"],
                                               "path": ["fontSize"]}]}]})
    (group,) = typography_groups(decisions)
    answers = {"source_sha256": source, "answers": [
        {"decision_id": group["decision_id"], "option": "size:10D"}]}
    assert len(resolve(answers, decisions, source)["operations"]) == 2
    decisions[1]["options"][0]["operations"][0]["value"] = "11D"
    assert typography_groups(decisions) == []
    rejected = resolve(answers, decisions, source)
    assert rejected["issues"]
    assert rejected["operations"] == rejected["waived"] == rejected["answered"] == []


def test_owner_answer_is_stale_after_policy_change_on_same_source(tmp_path):
    first = _blocked(tmp_path)
    answers = _answers(first, lambda _: "accept")
    result = run_workflow(report_dir=str(REPORT), mode="repair", scope="static",
                          run_root=str(tmp_path / "runs"), run_id="changed-policy",
                          authoring_backend="direct", decisions=answers,
                          config={"design_profile": {"policies": {
                              "kpi_row_height_15_percent": True}}})
    assert result["verdict"] == "blocked"
    step = next(stage for stage in result["stages"] if stage["stage"] == "owner_decisions")
    assert "stale" in step["reason"]
    assert step["evidence"]["source_sha256"] == answers["source_sha256"]
    assert step["evidence"]["answered"] == []
    assert result["summary"]["candidate"] is None


def test_deferred_typography_allows_independent_geometry_repair(tmp_path):
    from vqs.agent_summary import summarize

    project = tmp_path / "copy"
    shutil.copytree(REPORT.parent, project)
    report = project / REPORT.name
    title = next(report.rglob("e7ef03f1bb28be594591/visual.json"))
    visual = json.loads(title.read_text(encoding="utf-8-sig"))
    visual["position"]["x"] = -1
    title.write_text(json.dumps(visual), encoding="utf-8")
    original = source_digest(report)
    common = {"report_dir": str(report), "mode": "repair", "scope": "static",
              "run_root": str(tmp_path / "runs"), "authoring_backend": "direct"}
    first = run_workflow(**common, run_id="seeded")
    (group,) = first["summary"]["repair_triage"]["decision_groups"]
    answers = _answers(first, lambda _: "")
    answers["answers"] = [{"decision_id": group["decision_id"], "option": "defer"}]
    result = run_workflow(**common, run_id="seeded-deferred", decisions=answers)
    summary = result["summary"]
    assert "layout.visuals_within_page" in summary["resolved_findings"]
    assert TYPO in summary["remaining_findings"]
    assert summary["candidate_status"]["status"] == "verified"
    assert not summary["acceptance"] and not summary["waived_findings"]
    concise = summarize(result)
    assert concise.get("adopt") is None
    if overflow := concise.get("compact_overflow"):
        assert overflow["owner_decisions_pending"] >= len(group["members"])
    else:
        assert set(group["members"]) <= {item["decision_id"] for item in concise["needs_review"]}
    assert source_digest(report) == original


def test_waivers_only_accept_original_without_candidate(tmp_path: Path) -> None:
    blocked = _blocked(tmp_path)
    result = run_workflow(
        report_dir=str(REPORT), mode="repair", scope="static",
        run_root=str(tmp_path / "runs"), run_id="waive-all",
        authoring_backend="direct",
        decisions=_answers(blocked, lambda _item: "accept"))
    summary = result["summary"]
    assert result["verdict"] == "pass"
    assert summary["outcome"] == "accepted_with_waivers"
    assert summary["candidate"] is None
    assert sorted(summary["waived_findings"]) == [GRAIN, TYPO]
    repair = next(s for s in result["stages"] if s["stage"] == "repair")
    assert repair["status"] == "not_run"


def test_partial_waiver_never_accepts(tmp_path: Path) -> None:
    blocked = _blocked(tmp_path)
    answers = _answers(blocked, lambda _item: "accept")
    answers["answers"] = [a for a in answers["answers"]
                          if a["decision_id"] == next(
                              d["decision_id"] for d in
                              blocked["summary"]["repair_triage"]["decisions"]
                              if d["check"] == GRAIN)]
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          run_id="partial", authoring_backend="direct",
                          decisions=answers)
    summary = result["summary"]
    assert result["verdict"] == "blocked"
    assert summary["acceptance"] is False
    assert summary["waived_findings"] == [GRAIN]
    assert summary["remaining_findings"] == [TYPO]


@pytest.mark.parametrize("tamper", ["stale-source", "unknown-id", "unknown-option",
                                    "conflict"])
def test_bad_answers_block_and_apply_nothing(tmp_path: Path, tamper: str) -> None:
    blocked = _blocked(tmp_path)
    answers = _answers(blocked, _ten_or_accept)
    if tamper == "stale-source":
        answers["source_sha256"] = "0" * 64
    elif tamper == "unknown-id":
        answers["answers"][0]["decision_id"] = "dec-0000000000000000"
    elif tamper == "unknown-option":
        answers["answers"][0]["option"] = "size:99D"
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          run_id=f"bad-{tamper}", authoring_backend="direct",
                          decisions=answers)
    if tamper == "conflict":
        # Two options writing different values to one path must block.
        triage = blocked["summary"]["repair_triage"]
        decisions = synthesize_plan(
            [{"check": TYPO, "status": "fail", "detail": {"evidence": {
                "conflicts": [{"cohort": "x"}], "pending": []}}}], None,
            source_sha256=triage["decision_source_sha256"])["decisions"]
        assert decisions[0]["options"][-1]["id"] == "accept"
        fake = [dict(decisions[0], decision_id="dec-a", subject="a", options=[
            {"id": "one", "effect": "apply", "label": "",
             "operations": [{"writes": ["f"], "path": ["p"], "value": 1}]}]),
                dict(decisions[0], decision_id="dec-b", subject="b", options=[
            {"id": "two", "effect": "apply", "label": "",
             "operations": [{"writes": ["f"], "path": ["p"], "value": 2}]}])]
        doc, issues = load({"schema": ANSWERS_SCHEMA, "owner": "o",
                            "source_sha256": "a" * 64, "answers": [
                                {"decision_id": "dec-a", "option": "one"},
                                {"decision_id": "dec-b", "option": "two"}]})
        assert not issues
        assert resolve(doc, fake, "a" * 64)["issues"]
        return
    stage = next(s for s in result["stages"] if s["stage"] == "owner_decisions")
    assert stage["status"] == "blocked"
    assert result["verdict"] == "blocked"
    assert result["summary"]["candidate"] is None
    assert not any(s["stage"] == "repair" and s["status"] == "pass"
                   for s in result["stages"])


@pytest.mark.parametrize("document,needle", [
    ([], "JSON object"),
    ({"schema": "nope", "owner": "o", "source_sha256": "a" * 64,
      "answers": [{"decision_id": "dec-1", "option": "accept"}]}, "schema"),
    ({"schema": ANSWERS_SCHEMA, "owner": " ", "source_sha256": "a" * 64,
      "answers": [{"decision_id": "dec-1", "option": "accept"}]}, "owner"),
    ({"schema": ANSWERS_SCHEMA, "owner": "o", "source_sha256": "short",
      "answers": [{"decision_id": "dec-1", "option": "accept"}]}, "source_sha256"),
    ({"schema": ANSWERS_SCHEMA, "owner": "o", "source_sha256": "a" * 64,
      "answers": [{"decision_id": "dec-1", "option": ""}]}, "no decision"),
    ({"schema": ANSWERS_SCHEMA, "owner": "o", "source_sha256": "a" * 64,
      "answers": [{"decision_id": "dec-1", "option": "a"},
                  {"decision_id": "dec-1", "option": "b"}]}, "twice"),
])
def test_malformed_answers_rejected_before_any_run(tmp_path: Path, document,
                                                   needle: str) -> None:
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          decisions=document)
    assert result["verdict"] == "blocked"
    assert needle in " ".join(result["blocked_reasons"])
    assert not (tmp_path / "runs").exists()


def test_plan_and_decisions_are_mutually_exclusive(tmp_path: Path) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text("{}", encoding="utf-8")
    result = run_workflow(
        report_dir=str(REPORT), mode="repair", scope="static",
        run_root=str(tmp_path / "runs"), plan_path=str(plan),
        decisions={"schema": ANSWERS_SCHEMA, "owner": "o",
                   "source_sha256": "a" * 64,
                   "answers": [{"decision_id": "dec-1", "option": "accept"}]})
    assert result["verdict"] == "blocked"
    assert "not both" in result["blocked_reasons"][0]


def test_missing_evidence_is_never_waivable() -> None:
    findings = [{"check": "coverage:visual_doc_unreadable", "status": "fail",
                 "detail": {}}]
    decisions = synthesize_plan(findings, None, source_sha256="a" * 64)["decisions"]
    assert decisions[0]["status"] == "unsupported"
    assert "options" not in decisions[0]
    assert waived_checks(findings, None, ["coverage:visual_doc_unreadable"]) == []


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


def test_declare_explicit_adds_only_with_owner_proof() -> None:
    bound = bind_operation(_declare(), _visual_doc({"show": {}}))
    assert bound["old"] is None
    assert bound["new"] == {"expr": {"Literal": {"Value": "11D"}}}
    assert bound["path"][-1] == "textSize"


@pytest.mark.parametrize("doc,override,needle", [
    (_visual_doc({}), {"proof": "render-adapter:x"}, "owner decision"),
    (_visual_doc({"textSize": {}}), {}, "already declared"),
    (_visual_doc({}, selector=True), {}, "selector"),
    (_visual_doc({}), {"old": "10D"}, "old must be null"),
    (_visual_doc({}), {"effective": "12D"}, "owner-chosen"),
    ({"visual": {"objects": {}}}, {}, "missing"),
])
def test_declare_explicit_refusals(doc, override, needle) -> None:
    with pytest.raises(RecipeError, match=needle):
        bind_operation(_declare(**override), doc)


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


def test_microsoft_gate_accepts_owner_size_literals(tmp_path: Path,
                                                    monkeypatch) -> None:
    from vqs.powerbi.author import compile as gate

    blocked = _blocked(tmp_path)
    decisions = blocked["stages"][[s["stage"] for s in blocked["stages"]].index(
        "propose")]["evidence"]["decisions"]
    ops = [op for item in decisions for option in item["options"]
           if option["id"] == "size:10D" for op in option["operations"]]
    assert {op["type"] for op in ops} == {"format.set_explicit",
                                          "format.declare_explicit"}
    attested = {"status": "pass", "validation_provider": "microsoft",
                "assurance": "microsoft_structural_only",
                "skill": {"snapshot": {"sha256": "a" * 64}},
                "cli": {"path": "/cli", "version": "0.5.0"}, "probe": {}}

    def metadata(_att, capability, *names, kind="formatting"):
        if capability == "catalog.describe":
            return {"status": "pass", "sha256": "b" * 64,
                    "data": {"deprecated": False}}
        prop_type = "numeric" if names[-1] == "textSize" else kind
        return {"status": "pass", "sha256": "c" * 64,
                "data": {"property": {"type": prop_type}}}

    monkeypatch.setattr(gate.metadata, "query", metadata)
    receipt = gate.evaluate({"operations": ops}, str(REPORT), attested)
    assert receipt["status"] == "pass", receipt
    assert {r["new"] for r in receipt["operations"]} == {"10D"}
    monkeypatch.setattr(gate.metadata, "query",
                        lambda a, c, *n: metadata(a, c, *n, kind="integer"))
    refused = gate.evaluate({"operations": ops}, str(REPORT), attested)
    assert refused["status"] == "blocked"


def test_cli_template_and_answer_round_trip(tmp_path: Path, capsys) -> None:
    from vqs.cli import main

    project = tmp_path / "proj"
    shutil.copytree(REPORT.parent, project)
    pbip = str(project / "Contoso Retail.pbip")
    runs = str(tmp_path / "runs")
    config = tmp_path / "vqs.json"
    config.write_text(json.dumps({"design_profile": {"policies": {
        "peer_typography_consistency": True}}}), encoding="utf-8")
    assert main(["fix", pbip, "--run-root", runs, "--run-id", "f1",
                 "--authoring-backend", "direct", "--config", str(config)]) == 2
    first = json.loads(capsys.readouterr().out)
    assert first["counts"]["needs_review"] > 0
    assert first["result_ref"]["run_id"] == "f1"
    out = tmp_path / "answers.json"
    assert main(["decisions", "template", "--run-root", runs, "--run-id", "f1",
                 "--out", str(out)]) == 0
    capsys.readouterr()
    assert main(["decisions", "template", "--run-root", runs, "--run-id", "f1",
                 "--out", str(out)]) == 2  # never overwrites
    capsys.readouterr()
    skeleton = json.loads(out.read_text(encoding="utf-8"))
    skeleton["owner"] = "owner"
    for row in skeleton["answers"]:
        row["option"] = "size:10D" if "size:10D" in row["choices"] else "accept"
    out.write_text(json.dumps(skeleton), encoding="utf-8")
    assert main(["fix", pbip, "--run-root", runs, "--run-id", "f2",
                 "--authoring-backend", "direct", "--decisions", str(out),
                 "--config", str(config)]) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["outcome"] == "accepted_with_waivers"
    from vqs.result_store import read_result

    summary = read_result(Path(runs) / "f2", current=True)["envelope"]["summary"]
    assert summary["waived_findings"] == [GRAIN]
    assert summary["candidate_status"]["status"] == "verified"


def test_mcp_run_accepts_inline_decisions(monkeypatch) -> None:
    from vqs.mcp import server
    from vqs.mcp.schemas import validate_call

    spec, error = validate_call("vqs_run", {"run_root": "r", "decisions": {
        "schema": ANSWERS_SCHEMA}})
    assert error is None and spec is not None
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return {"tool": "vqs.run", "verdict": "blocked"}

    monkeypatch.setattr("vqs.coordinator.run_workflow", fake)
    server._dispatch("vqs_run", {"run_root": "r", "facts": {},
                                 "decisions": {"schema": ANSWERS_SCHEMA}})
    assert seen["decisions"] == {"schema": ANSWERS_SCHEMA}


def test_check_is_waived_only_when_every_subject_is_waived() -> None:
    finding = {"check": TYPO, "status": "fail", "detail": {"evidence": {
        "conflicts": [{"cohort": "card/labels.fontSize"},
                      {"cohort": "table/grid.textSize"}], "pending": []}}}
    one = f"{TYPO}|cohort=card/labels.fontSize"
    two = f"{TYPO}|cohort=table/grid.textSize"
    assert waived_checks([finding], None, [one]) == []
    assert waived_checks([finding], None, [one, two]) == [TYPO]
    # Envelope-shaped findings (evidence_basis) are recognized too.
    envelope = {"check": TYPO, "status": "fail",
                "evidence_basis": finding["detail"]}
    assert waived_checks([envelope], None, [one, two]) == [TYPO]
    assert waived_checks([dict(finding, status="blocked")], None,
                         [one, two]) == []


def test_fix_result_lists_changes_and_a_working_adopt_step(tmp_path: Path,
                                                           capsys) -> None:
    """The compact result supplies observed changes and the repair run ID."""
    from vqs.cli import main
    from vqs.result_store import read_result

    project = tmp_path / "proj"
    shutil.copytree(REPORT.parent, project)
    pbip = str(project / "Contoso Retail.pbip")
    runs = str(tmp_path / "runs")
    config = tmp_path / "vqs.json"
    config.write_text(json.dumps({"design_profile": {"policies": {
        "peer_typography_consistency": True}}}), encoding="utf-8")
    assert main(["fix", pbip, "--run-root", runs, "--run-id", "a1",
                 "--authoring-backend", "direct", "--config", str(config)]) == 2
    first = json.loads(capsys.readouterr().out)
    assert first["changes"]["files"] == [] and first["adopt"] is None
    out = tmp_path / "answers.json"
    main(["decisions", "template", "--run-root", runs, "--run-id", "a1",
          "--out", str(out)])
    capsys.readouterr()
    skeleton = json.loads(out.read_text(encoding="utf-8"))
    skeleton["owner"] = "owner"
    for row in skeleton["answers"]:
        row["option"] = "size:10D" if "size:10D" in row["choices"] else "accept"
    out.write_text(json.dumps(skeleton), encoding="utf-8")
    assert main(["fix", pbip, "--run-root", runs, "--run-id", "a2",
                 "--authoring-backend", "direct", "--decisions", str(out),
                 "--config", str(config)]) == 0
    done = json.loads(capsys.readouterr().out)
    receipt = read_result(Path(runs) / "a2", current=True)
    assert done["changes"]["verification"] == "verified"
    assert len(done["changes"]["files"]) == len(receipt["changes"]["files"]) > 0
    assert {c["value"] for c in receipt["envelope"]["plan"]["operations"]} == {"10D"}
    adopt = done["adopt"]
    assert set(adopt) == {"tool", "run_id", "scope", "owner_approval_required"}
    argv = ["promote", "--run-root", runs, "--run-id", adopt["run_id"],
            "--owner-approval", "owner: ok", "--scope", adopt["scope"]]
    before = (project / "Contoso Retail.Report").stat().st_mtime_ns
    assert main(argv) == 0
    capsys.readouterr()
    assert (project / "Contoso Retail.Report.vqs-backup").is_dir()
    assert (project / "Contoso Retail.Report").stat().st_mtime_ns != before


def test_waivers_never_clear_missing_evidence(tmp_path: Path) -> None:
    """Negative control: a waiver may clear a failure, never blocked evidence.

    ``run_check`` reports ``fail`` whenever any check fails, which masks a
    co-existing ``blocked`` finding in the verdict. Before this guard, a
    review run whose every failing check was waived reported
    ``verdict=pass`` / ``acceptance=True`` / ``accepted_with_waivers``
    while blocked oracles stayed in the sealed findings — exactly the
    "missing evidence is never waivable" rule it claimed to honour.
    """
    config = {"oracles": [{"not_a_question": True}]}
    blocked = _blocked(tmp_path)
    answers = _answers(blocked, lambda _item: "accept")
    result = run_workflow(
        report_dir=str(REPORT), mode="review", scope="static",
        run_root=str(tmp_path / "runs"), run_id="evidence-gap",
        authoring_backend="direct", config=config, decisions=answers)
    summary = result["summary"]
    assert result["verdict"] == "blocked"
    assert summary["acceptance"] is False
    assert summary["outcome"] != "accepted_with_waivers"
    # The owner's waivers are still recorded and still honoured...
    assert sorted(summary["waived_findings"]) == [GRAIN, TYPO]
    # ...but the unprovable checks are named, not silently dropped.
    assert "oracle:0" in summary["unwaivable_findings"]
    assert "never waivable" in summary["blocked_reason"]
    assert "oracle:0" in summary["blocked_reason"]
    # The sealed findings still carry the blocked evidence.
    review_run = tmp_path / "runs" / "evidence-gap-review" / "findings.json"
    findings = json.loads(review_run.read_text(encoding="utf-8"))
    assert {"oracle:0"} <= {item["check"] for item in findings
                            if item["status"] == "blocked"}


def test_waivers_still_accept_when_evidence_is_complete(tmp_path: Path) -> None:
    """Positive control: the evidence guard does not block a clean waiver."""
    blocked = _blocked(tmp_path)
    answers = _answers(blocked, lambda _item: "accept")
    result = run_workflow(
        report_dir=str(REPORT), mode="review", scope="static",
        run_root=str(tmp_path / "runs"), run_id="evidence-ok",
        authoring_backend="direct", decisions=answers)
    summary = result["summary"]
    assert result["verdict"] == "pass"
    assert summary["outcome"] == "accepted_with_waivers"
    assert summary["unwaivable_findings"] == []


def test_hand_written_plan_cannot_forge_owner_decision_authority(
        tmp_path: Path) -> None:
    """Negative control: `owner-decision:` is authority, not a string prefix.

    `format.declare_explicit` deliberately changes the rendering and is
    documented as owner-decision-only, but `bind_format_declare` only
    checks that the proof *starts with* `owner-decision:`. Since `--plan`
    and `--decisions` are mutually exclusive, a plan file carrying that
    marker is claiming an authority no sealed answer backs.
    """
    plan = {"schema": "vqs.repair-plan/1", "affected_pages": ["P1"],
            "operations": [{
                "type": "format.declare_explicit",
                "selector": {"page": "P1", "visual": "v"},
                "target": "visual",
                "path": ["visual", "objects", "header", 0, "properties",
                         "textSize"],
                "old": None, "value": "11D", "effective": "11D",
                "proof": "owner-decision:dec-ffffffffffffffff:size:11D"}]}
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    before = source_digest(REPORT)
    result = run_workflow(
        report_dir=str(REPORT), mode="repair", scope="static",
        run_root=str(tmp_path / "runs"), run_id="forged",
        authoring_backend="direct", plan_path=str(plan_file))
    repair = next(s for s in result["stages"] if s["stage"] == "repair")
    assert result["verdict"] == "blocked"
    assert repair["status"] == "blocked"
    assert "cannot carry" in repair["reason"]
    assert "--decisions" in repair["reason"]
    assert source_digest(REPORT) == before


def test_owner_plan_without_decision_proof_is_still_accepted(
        tmp_path: Path) -> None:
    """Positive control: the guard only rejects the forged authority marker."""
    plan = {"schema": "vqs.repair-plan/1", "affected_pages": ["P1"],
            "operations": [{
                "type": "format.set_explicit",
                "selector": {"page": "P1", "visual": "v"},
                "target": "visual",
                "path": ["visual", "objects", "header", 0, "properties",
                         "textSize"],
                "old": "10D", "value": "11D", "effective": "11D",
                "proof": "render-adapter:measured"}]}
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    result = run_workflow(
        report_dir=str(REPORT), mode="repair", scope="static",
        run_root=str(tmp_path / "runs"), run_id="plain-plan",
        authoring_backend="direct", plan_path=str(plan_file))
    repair = next(s for s in result["stages"] if s["stage"] == "repair")
    # It may still fail on its own preconditions, but never on authority.
    assert "cannot carry" not in (repair.get("reason") or "")


def _sealed_owner_op(tmp_path: Path) -> tuple[dict, dict]:
    """One owner-only operation, and its plan, from a really answered run."""
    first = _blocked(tmp_path)
    result = run_workflow(report_dir=str(REPORT), mode="repair",
                          scope="static", run_root=str(tmp_path / "runs"),
                          run_id="answered", authoring_backend="direct",
                          decisions=_answers(first, _ten_or_accept))
    assert result["verdict"] == "pass"
    plan = json.loads((tmp_path / "runs" / "answered" / "plan.json")
                      .read_text(encoding="utf-8"))
    op = next(op for op in plan["operations"]
              if op["type"] == "format.declare_explicit"
              and op["proof"].startswith("owner-decision:"))
    return op, plan


def _one_op_plan(template: dict, op: dict, path: Path) -> Path:
    plan = dict(template, operations=[op], write_targets=list(op["writes"]),
                affected_pages=[op["selector"]["page"]])
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


@pytest.mark.parametrize("route", ["python", "cli", "mcp"])
def test_standalone_repair_cannot_forge_owner_decision_authority(
        tmp_path: Path, route: str, capsys) -> None:
    """Negative control: the `vqs fix --plan` guard is not the only door.

    `vqs repair` and MCP `vqs_repair` execute a plan file directly, and the
    owner-only recipe checks nothing but the `owner-decision:` prefix. An
    agent copying an option's operation into a plan - or inventing a
    decision id and a value no owner chose - must be refused there too,
    before anything is written.
    """
    from vqs.cli import main
    from vqs.mcp import server
    from vqs.pipeline import repair_candidate

    sealed, template = _sealed_owner_op(tmp_path)
    op = dict(sealed, value="37D", effective="37D",
              proof="owner-decision:dec-ffffffffffffffff:size:37D")
    plan_file = _one_op_plan(template, op, tmp_path / "forged.json")
    candidates = tmp_path / "candidates"
    before = source_digest(REPORT)
    args = {"plan_path": str(plan_file), "original": str(REPORT),
            "candidate_root": str(candidates),
            "run_root": str(tmp_path / "runs"), "run_id": f"forged-{route}",
            "authoring_backend": "direct"}
    if route == "python":
        result = repair_candidate(**args)
    elif route == "cli":
        code = main(["repair", args["plan_path"], "--original", args["original"],
                     "--candidate-root", args["candidate_root"],
                     "--run-root", args["run_root"], "--run-id", args["run_id"],
                     "--authoring-backend", "direct"])
        assert code == 2
        result = json.loads(capsys.readouterr().out)
    else:
        # A JSON caller cannot supply the coordinator's sealed set either.
        result = server._dispatch("vqs_repair", dict(
            args, sealed_owner_operations=[json.dumps(op)]))
    assert result["verdict"] == "blocked"
    assert "cannot carry" in result["blocked_reasons"][0]
    assert not candidates.exists()
    assert source_digest(REPORT) == before


def test_public_python_repair_rejects_caller_supplied_authority(tmp_path: Path) -> None:
    from vqs.pipeline import owner_operation_key, repair_candidate

    op, template = _sealed_owner_op(tmp_path)
    forged = dict(op, value="37D", effective="37D",
                  proof="owner-decision:dec-ffffffffffffffff:size:37D")
    plan = _one_op_plan(template, forged, tmp_path / "forged-public.json")
    candidate = tmp_path / "public-candidate"
    with pytest.raises(TypeError, match="sealed_owner_operations"):
        repair_candidate(str(plan), str(REPORT), str(candidate),
                         authoring_backend="direct",
                         sealed_owner_operations=frozenset({owner_operation_key(forged)}))
    assert not candidate.exists()


def test_only_the_exact_sealed_owner_operation_may_run(tmp_path: Path) -> None:
    """Positive control and tamper control for the sealed binding."""
    from vqs.pipeline import _repair_candidate, owner_operation_key

    op, template = _sealed_owner_op(tmp_path)
    sealed = frozenset({owner_operation_key(op)})

    def attempt(operation: dict, name: str) -> dict:
        plan_file = _one_op_plan(template, operation, tmp_path / f"{name}.json")
        return _repair_candidate(
            str(plan_file), str(REPORT), str(tmp_path / name / "Contoso Retail.Report"),
            run_root=str(tmp_path / "runs"), run_id=name,
            authoring_backend="direct", sealed_owner_operations=sealed)

    exact = attempt(op, "exact")
    assert "cannot carry" not in " ".join(exact.get("blocked_reasons") or [])
    assert exact["verdict"] == "pass"
    tampered = attempt(dict(op, value="37D", effective="37D"), "tampered")
    assert tampered["verdict"] == "blocked"
    assert "cannot carry" in tampered["blocked_reasons"][0]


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
