"""One command gives real PBIR visual findings and safely synthesized edits."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from test_r6_e07_authoring import _project

from vqs.cli import main
from vqs.triage import _report_input, analyze, markdown

SOURCE = Path(__file__).parent / "powerbi" / "fixtures" / "mini_report"
TYPOGRAPHY_POLICY = {"design_profile": {
    "policies": {"peer_typography_consistency": True}}}


def _fixture(tmp_path: Path, *, moved: bool = False) -> Path:
    report = tmp_path / "original.Report"
    shutil.copytree(SOURCE, report)
    if moved:
        visual_file = (report / "definition/pages/P1/visuals/"
                       "titlebox/visual.json")
        doc = json.loads(visual_file.read_text(encoding="utf-8"))
        doc["position"]["x"] = -20
        visual_file.write_text(json.dumps(doc), encoding="utf-8")
    return report


def test_readable_triage_separates_render_unknown_from_failure(tmp_path: Path):
    report = _fixture(tmp_path)
    result = analyze(str(report), run_root=str(tmp_path / "runs"),
                     run_id="baseline", config=TYPOGRAPHY_POLICY)
    assert result["status"] == "diagnosed"
    assert result["summary"]["pages"] == 1
    assert result["summary"]["visuals"] == 5
    assert result["summary"]["proven_issues"] == 0
    assert result["summary"]["needs_evidence"] >= 1
    assert result["plan"] is None
    output = markdown(result)
    assert "Needs evidence:" in output
    assert "NOT visual approval" in output
    assert "None" not in output.split("Prioritized work")[1].split(
        "What this cannot prove")[0]


def test_markdown_limits_findings_but_keeps_json_complete(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="summary")
    assert result["status"] == "diagnosed"
    result["findings"] = result["findings"] * 4
    total = len(result["findings"])
    output = markdown(result)
    assert f"{total - 3} more finding(s)" in output
    assert output.count("   - Location:") == 3
    assert len(json.loads(json.dumps(result))["findings"]) == total


def test_triage_names_literal_titles_and_keeps_visual_ids(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    visual_file = report / "definition/pages/P1/visuals/titlebox/visual.json"
    visual = json.loads(visual_file.read_text(encoding="utf-8"))
    visual["visual"]["visualContainerObjects"] = {
        "title": [{"properties": {"text": {"expr": {
            "Literal": {"Value": "'Revenue''s trend'"}
        }}}}]
    }
    visual_file.write_text(json.dumps(visual), encoding="utf-8")
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="titled")
    issue = next(item for item in result["findings"]
                 if item["check"] == "layout.visuals_within_page")
    assert any("Revenue's trend (titlebox)" in label for label in issue["visual_labels"])
    assert "Revenue's trend (titlebox)" in markdown(result)


def test_markdown_shows_blocker_and_owner_decision_for_same_check(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="mixed")
    finding = result["findings"][0]
    finding["visual_labels"] = [f"Label ({i})" for i in range(5)]
    finding["decision_count"] = 1
    result["decisions"] = [
        {"check": finding["check"], "status": "unsupported", "reason": "Missing interaction evidence"},
        {"check": finding["check"], "status": "needs_owner_decision", "reason": "Choose the preferred layout"},
    ]
    output = markdown(result)
    assert "Label (3) (+1 more; use --format json)" in output
    assert "1 owner decision — Choose the preferred layout" in output
    assert "Evidence needed — Missing interaction evidence" in output


def test_triage_labels_use_visual_directory_for_location(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    visual_file = report / "definition/pages/P1/visuals/titlebox/visual.json"
    visual = json.loads(visual_file.read_text(encoding="utf-8"))
    visual["name"] = "another-visual-name"
    visual_file.write_text(json.dumps(visual), encoding="utf-8")
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="directory-id")
    issue = next(item for item in result["findings"]
                 if item["check"] == "layout.visuals_within_page")
    assert any("Page one / textbox (titlebox)" in label for label in issue["visual_labels"])


def test_triage_escapes_control_characters_in_chart_titles(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    visual_file = report / "definition/pages/P1/visuals/titlebox/visual.json"
    visual = json.loads(visual_file.read_text(encoding="utf-8"))
    visual["visual"]["visualContainerObjects"] = {
        "title": [{"properties": {"text": {"expr": {
            "Literal": {"Value": "'Sales\u001b[2J\u202ehidden'"}
        }}}}]
    }
    visual_file.write_text(json.dumps(visual), encoding="utf-8")
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="safe-title")
    output = markdown(result)
    assert "\u001b" not in output
    assert "\u202e" not in output
    assert r"\u001b" in output
    assert r"\u202e" in output


def test_triage_project_root_keeps_resolved_semantic_model(tmp_path: Path):
    report = _fixture(tmp_path)
    definition = tmp_path / "model.SemanticModel" / "definition"
    definition.mkdir(parents=True)
    resolved_report, model = _report_input(str(tmp_path), None)
    assert Path(resolved_report) == report.resolve()
    assert Path(model) == definition.resolve()
    explicit = tmp_path / "explicit-model"
    assert Path(_report_input(str(tmp_path), str(explicit))[1]) == explicit.resolve()


def test_markdown_escapes_all_untrusted_fields(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="unsafe-text")
    hostile = "x\u001b[2J\u202ehidden\nspoof"
    result["report"] = hostile
    result["findings"][0]["recommendation"] = hostile
    result["findings"][0]["next_step"] = hostile
    result["findings"][0]["decision_reasons"] = [hostile]
    output = markdown(result)
    assert "\u001b" not in output and "\u202e" not in output
    assert "\nspoof" not in output
    assert r"\u001b" in output and r"\u202e" in output and r"\nspoof" in output
    blocked = markdown({"status": "blocked", "blocked_reasons": [hostile]})
    assert "\u001b" not in blocked and "\u202e" not in blocked and "\nspoof" not in blocked


def test_markdown_cannot_inject_links_or_code_spans(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(report), run_root=str(tmp_path / "runs"), run_id="markup")
    hostile = "` ![probe](https://tracker.invalid/pixel)"
    result["report"] = hostile
    result["findings"][0]["recommendation"] = hostile
    output = markdown(result)
    assert "**Report:** `` " + hostile + " ``" in output
    result["report"] = "https://tracker.invalid/pixel"
    assert "**Report:** ` https://tracker.invalid/pixel `" in markdown(result)


def test_triage_cli_rejects_malformed_explicit_config(tmp_path: Path, capsys):
    report = _fixture(tmp_path)
    config = tmp_path / "vqs.json"
    config.write_text("[]", encoding="utf-8")
    code = main(["triage", str(report), "--config", str(config)])
    result = json.loads(capsys.readouterr().out)
    assert code == 2
    assert result["status"] == "blocked"
    assert "config document is not an object" in result["blocked_reasons"]


def test_triage_cli_applies_project_configuration(tmp_path: Path, capsys, monkeypatch):
    report = _fixture(tmp_path)
    config = tmp_path / "vqs.json"
    config.write_text(json.dumps({"supported_states": ["another-state"]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code = main(["triage", str(report), "--run-root", str(tmp_path / "runs"),
                 "--run-id", "configured", "--format", "json"])
    result = json.loads(capsys.readouterr().out)
    assert code == 2
    assert result["status"] == "blocked"
    assert any("supported_states" in reason for reason in result["blocked_reasons"])


def test_typed_suggestion_for_real_visual_geometry(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(report), run_root=str(tmp_path / "runs"),
                     run_id="geometry")
    assert result["status"] == "diagnosed", result
    assert result["summary"]["proven_issues"] >= 1
    issue = next(item for item in result["findings"]
                 if item["check"] == "layout.visuals_within_page")
    assert issue["priority"] == "high"
    assert issue["candidate_count"] >= 1, result["decisions"]
    assert issue["proposals"][0]["old"] == -20
    assert issue["proposals"][0]["new"] == 0
    assert "titlebox" in json.dumps(issue)
    assert "Suggested edit:" in markdown(result)
    assert result["plan"] is not None
    assert result["plan"]["operations"]
    assert any("titlebox" in op["writes"][0]
               for op in result["plan"]["operations"])
    assert result["source_sha256"]
    # Triage itself is read-only: the source visual is still out of canvas.
    path = report / "definition/pages/P1/visuals/titlebox/visual.json"
    assert json.loads(path.read_text(encoding="utf-8"))["position"]["x"] == -20


def test_cli_markdown_json_and_plan_export(tmp_path: Path, capsys):
    report = _fixture(tmp_path, moved=True)
    output = tmp_path / "report.md"
    plan = tmp_path / "candidate-plan.json"
    exit_code = main([
        "triage", str(report), "--run-root", str(tmp_path / "runs"),
        "--run-id", "cli-triage", "--out", str(output),
        "--plan-out", str(plan),
    ])
    assert exit_code == 0
    assert "Prioritized work" in output.read_text(encoding="utf-8")
    assert "titlebox" in output.read_text(encoding="utf-8")
    assert json.loads(plan.read_text(encoding="utf-8"))["operations"]
    printout = capsys.readouterr()
    assert not printout.err


def test_triage_resolves_project_root_and_refuses_ambiguity(tmp_path: Path):
    report = _fixture(tmp_path, moved=True)
    result = analyze(str(tmp_path), run_root=str(tmp_path / "runs"), run_id="project-root")
    assert result["status"] == "diagnosed"
    assert Path(result["report_dir"]) == report.resolve()

    shutil.copytree(report, tmp_path / "second.Report")
    result = analyze(str(tmp_path), run_root=str(tmp_path / "runs"), run_id="ambiguous-root")
    assert result["status"] == "blocked"
    assert "2 report folders" in result["blocked_reasons"][0]


def test_triage_fails_closed_for_unreadable_sources(tmp_path: Path):
    result = analyze(str(tmp_path / "missing.Report"),
                     run_root=str(tmp_path / "no-runs"))
    assert result["status"] == "blocked"
    assert result["plan"] is None
    assert "blocked" in markdown(result).lower()


def test_second_independent_fixture_can_be_diagnosed(tmp_path: Path):
    _proj, report = _project(tmp_path)
    result = analyze(str(report), run_root=str(tmp_path / "runs"),
                     run_id="second")
    assert result["status"] == "diagnosed", result
    assert result["summary"]["pages"] == 1
    assert result["summary"]["visuals"] == 1
    assert result["run_id"] == "second"
    assert (tmp_path / "runs" / "second" / "manifest.json").is_file()


def test_plan_not_exported_if_no_candidate(tmp_path: Path):
    report = _fixture(tmp_path)
    plan = tmp_path / "missing-plan.json"
    exit_code = main(["triage", str(report), "--run-root",
                      str(tmp_path / "runs"), "--run-id", "no-plan",
                      "--plan-out", str(plan)])
    assert exit_code == 0
    assert not plan.exists()


def test_pbip_input_resolves_report_and_local_semantic_model(tmp_path: Path):
    from test_u4_promotion import _project as create_project

    project, report = create_project(tmp_path, "pbip-project")
    semantic_definition = project / "Model.SemanticModel" / "definition"
    semantic_definition.mkdir()
    (semantic_definition / "tables").mkdir()
    (semantic_definition / "tables" / "T.tmdl").write_text(
        "table T\n\n    measure Example = 1\n", encoding="utf-8")
    pbip = project / "Report.pbip"
    pbip.write_text(json.dumps({"version": "1.0", "artifacts": [
        {"report": {"path": report.name}}
    ]}), encoding="utf-8")
    result = analyze(str(pbip), run_root=str(tmp_path / "runs"),
                     run_id="pbip-run")
    assert result["status"] == "diagnosed", result
    assert result["report_dir"] == str(report)
    assert result["model_dir"] == str(semantic_definition)
    assert result["model_sha256"]


def test_pbip_escaping_project_is_refused(tmp_path: Path):
    pbip = tmp_path / "unsafe.pbip"
    pbip.write_text(json.dumps({"version": "1.0", "artifacts": [
        {"report": {"path": "../escape.Report"}}
    ]}), encoding="utf-8")
    result = analyze(str(pbip), run_root=str(tmp_path / "no-runs"))
    assert result["status"] == "blocked"
    assert result["plan"] is None
    assert not (tmp_path / "no-runs").exists()


def test_functional_triage_to_verified_repair_reduces_defects(tmp_path: Path):
    from vqs.pipeline import repair_candidate, verify_candidate
    from vqs.repair.execute import tree_digest

    original = _fixture(tmp_path, moved=True)
    original_sha = tree_digest(original)
    before = analyze(str(original), run_root=str(tmp_path / "runs"),
                     run_id="before", config=TYPOGRAPHY_POLICY)
    assert before["summary"]["proven_issues"] == 1
    assert before["plan"] is not None
    plan_path = tmp_path / "safe-plan.json"
    plan_path.write_text(json.dumps(before["plan"]), encoding="utf-8")
    candidate = tmp_path / "candidate.Report"
    repair = repair_candidate(
        str(plan_path), str(original), str(candidate),
        run_root=str(tmp_path / "runs"), run_id="fix",
        authoring_backend="direct", authoring_assurance="portable")
    assert repair["verdict"] == "pass", repair
    verified = verify_candidate(run_root=str(tmp_path / "runs"), run_id="fix")
    assert verified["verdict"] == "pass", verified
    after = analyze(str(candidate), run_root=str(tmp_path / "runs"),
                    run_id="after", config=TYPOGRAPHY_POLICY)
    assert after["status"] == "diagnosed", after
    assert after["summary"]["proven_issues"] == 0
    assert after["summary"]["typed_candidates"] == 0
    assert tree_digest(original) == original_sha
    # No fake general visual approval: the unresolved render issue survives.
    assert after["summary"]["needs_evidence"] >= 1


def test_malformed_optional_visual_locations_do_not_crash():
    from vqs.triage import _locations

    assert _locations({"evidence": {
        "conflicts": None, "failures": "unknown", "pending": [],
    }}) == []


def test_proven_visual_locations_exclude_unverified_pairs():
    from vqs.triage import _locations

    evidence = {"evidence": {
        "conflicts": [{"visuals": ["P1/proved-a", "P2/proved-b"]}],
        "pending": [{"visuals": ["P1/not-measured", "P2/proved-b"]}],
    }}
    assert _locations(evidence, include_pending=False) == ["P1/proved-a", "P2/proved-b"]
    assert _locations(evidence) == ["P1/not-measured", "P1/proved-a", "P2/proved-b"]
