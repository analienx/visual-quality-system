"""vqs set: all-or-nothing batch edits encoded by Microsoft's catalog; xray --brief stays short."""
import json
import shutil
from pathlib import Path

import pytest

from vqs import agent_edit

FIXTURE = Path(__file__).parent / "powerbi/fixtures/mini_report"


def _fake_cli(*args):
    if args[:2] == ("formatting", "describe-property"):
        _, _, _vtype, obj, prop = args
        if prop == "missing":
            return {"error": {"message": "not found", "details": {"availableProperties": ["fontSize"]}}}
        source = {"_source": "visualContainerObjects"} if obj == "border" else {}
        return {"data": {"property": {"type": "numeric"}, **source}}
    kind, value = args[3], args[4]
    return {"data": {"expr": {"Literal": {"Value": f"{value}{'D' if kind == 'number' else ''}"}}}}


def _visual(report, name):
    return next(report.glob(f"definition/pages/*/visuals/{name}/visual.json"))


def _offline(tmp_path, monkeypatch):
    report = tmp_path / "R.Report"
    shutil.copytree(FIXTURE, report)
    monkeypatch.setattr(agent_edit, "_cli", _fake_cli)
    monkeypatch.setattr(agent_edit, "_report_dir", lambda r: Path(r))
    monkeypatch.setattr(agent_edit, "_undo_root", lambda: tmp_path / "undo")
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: {"status": "valid", "errors": [], "warnings": []})
    return report


def test_set_writes_all_or_nothing_and_places_container_objects(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    name = _visual(report, "*").parent.name
    before = _visual(report, name).read_bytes()

    out, rc = agent_edit.set_properties(report, [f"{name} labels.missing=1", "ghost labels.fontSize=9"])
    assert rc == 2 and "Available: fontSize" in out[0] and "no such visual" in out[1]
    assert _visual(report, name).read_bytes() == before  # an error anywhere writes nothing

    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=12", f"{name} border.radius=8"])
    assert rc == 0 and out[-1].startswith("Microsoft validate: valid")
    assert any(line.startswith("all other ") and "byte-identical" in line for line in out)
    assert any(line.startswith("xray review findings: ") for line in out)
    doc = json.loads(_visual(report, name).read_text(encoding="utf-8"))
    assert doc["visual"]["objects"]["labels"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"] == "12D"
    assert doc["visual"]["visualContainerObjects"]["border"][0]["properties"]["radius"]["expr"]["Literal"]["Value"] == "8D"


@pytest.mark.parametrize("title", ["GM vs 35% target", "P&L; costs < $5 | \u20ac", "It's this year's plan"])
def test_ordinary_titles_are_written_the_way_power_bi_stores_them(tmp_path, monkeypatch, title):
    report = _offline(tmp_path, monkeypatch)
    text = {"data": {"property": {"type": "text"}, "_source": "visualContainerObjects"}}
    monkeypatch.setattr(agent_edit, "_cli", lambda *args: text if args[0] == "formatting" else pytest.fail(f"launched {args}"))
    name = _visual(report, "*").parent.name

    out, rc = agent_edit.set_properties(report, [f"{name} title.text={title}"])
    assert rc == 0, out
    raw = json.loads(_visual(report, name).read_text(encoding="utf-8"))["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"]
    assert raw["expr"]["Literal"]["Value"] == "'" + title.replace("'", "''") + "'"
    assert agent_edit._typeable(raw["expr"]["Literal"]["Value"]) == title


def test_unparseable_line_is_refused():
    out, rc = agent_edit.set_properties(FIXTURE, ["just words"])
    assert rc == 2 and "cannot parse" in out[0]


def test_brief_is_short_and_shows_values_as_set_takes_them():
    report = Path(__file__).parents[1] / "examples/contoso-retail"
    candidates = sorted(report.glob("*.pbip")) if report.exists() else []
    text = agent_edit.brief(candidates[0] if candidates else FIXTURE)
    assert len(text) < 16_000  # ~4K tokens: the whole point is one cheap read
    assert "vqs set REPORT --apply all --dry-run" in text and "vqs set --help" in text
    assert not any(token.endswith(("D", "L")) and token.split("=")[-1][:-1].isdigit()
                   for token in text.split() if "=" in token)  # 8D/1L would not round-trip through vqs set


def test_literal_is_typeable():
    lit = agent_edit._literal
    assert lit({"expr": {"Literal": {"Value": "8D"}}}) == "8"
    assert lit({"expr": {"Literal": {"Value": "1L"}}}) == "1"
    assert lit({"expr": {"Literal": {"Value": "'solid'"}}}) == "solid"
    assert lit({"solid": {"color": {"expr": {"Literal": {"Value": "'#1E4E79'"}}}}}) == "#1E4E79"
    assert lit({"expr": {"Measure": {}}}) == "(expression)" and lit(None) is None


def test_malformed_visual_json_blocks_set_and_brief(tmp_path, monkeypatch):
    import pytest

    report = tmp_path / "R.Report"
    shutil.copytree(FIXTURE, report)
    monkeypatch.setattr(agent_edit, "_report_dir", lambda r: Path(r))
    target = _visual(report, "*")
    for bad in ("{not json", "[1, 2]"):
        target.write_text(bad, encoding="utf-8")
        out, rc = agent_edit.set_properties(report, ["any labels.fontSize=9"])
        assert rc == 2 and "unreadable" in out[0]
        with pytest.raises(ValueError, match="unreadable"):
            agent_edit.brief(report)


def test_undo_restores_once_and_refuses_bad_records(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    name = _visual(report, "*").parent.name
    original = _visual(report, name).read_bytes()
    agent_edit.set_properties(report, [f"{name} labels.fontSize=12"])
    assert _visual(report, name).read_bytes() != original
    undo_dir = tmp_path / "undo"
    record = json.loads((undo_dir / "undo.json").read_text(encoding="utf-8"))

    for bad in ({**record, "files": {"../../outside.json": "0"}}, {**record, "report": str(tmp_path)}, [1]):
        (undo_dir / "undo.json").write_text(json.dumps(bad), encoding="utf-8")
        assert agent_edit.undo(report, undo_dir)[1] == 2  # traversal, wrong report, wrong shape: blocked
    (undo_dir / "undo.json").write_text(json.dumps(record), encoding="utf-8")
    assert agent_edit.undo(report, undo_dir) == (["restored 1 files"], 0)
    assert _visual(report, name).read_bytes() == original
    assert agent_edit.undo(report, undo_dir)[1] == 2  # changed since: never clobbers later edits


def test_drift_edits_copy_only_a_single_safe_majority():
    rows = [{"dimension": "chart_gridline_style", "page": "p", "visual": v, "value": val}
            for v, val in (("a", "solid"), ("b", "default(dotted)"), ("c", "hidden"))]
    assert agent_edit._drift_edits("chart_gridline_style", ["solid"], rows) == ["p/b valueAxis.gridlineStyle=solid"]
    # Solid alone turned faint default lines into harsh ones: the usual transparency belongs to the look.
    faint = {"gridlineTransparency": {"expr": {"Literal": {"Value": "88D"}}}, "gridlineColor": {"solid": {"color": {
        "expr": {"ThemeDataColor": {"ColorId": 1}}}}}}
    assert agent_edit._drift_edits("chart_gridline_style", ["solid"], [{**rows[0], "look": faint}, *rows[1:]]) == [
        "p/b valueAxis.gridlineStyle=solid", "p/b valueAxis.gridlineTransparency=88"]
    assert agent_edit._drift_edits("chart_gridline_style", ["default(dotted)"], rows) == []  # cannot write default
    assert agent_edit._drift_edits("border_radius_card_px", [8.0, 10.0], rows) == []  # no single majority
    pad = [{"dimension": "container_padding_chart", "page": "p", "visual": "a", "value": "unset"}]
    assert agent_edit._drift_edits("container_padding_chart", ["8,8,8,8"], pad) == [
        f"p/a padding.{side}=8" for side in ("top", "right", "bottom", "left")]
    assert agent_edit._drift_edits("container_padding_chart", ["unset"], pad) == []
    assert agent_edit._drift_edits("kpi_row_height_px", [96.0], rows) == []  # geometry is never auto-fixed


def test_apply_refuses_unknown_finding_and_stale_fix(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    before = {p: p.read_bytes() for p in report.rglob("visual.json")}
    out, rc = agent_edit.set_properties(report, [], apply=["nonsense"])
    assert rc == 2 and "no such fix; available:" in out[0]
    name = _visual(report, "*").parent.name
    stale = {"x": {"rule": "r", "page": "P1", "lines": [], "ops": [{
        "file": f"definition/pages/P1/visuals/{name}/visual.json", "op": "replace",
        "pointer": "/position/x", "from": -12345, "to": 1}]}}
    monkeypatch.setattr(agent_edit, "auto_fixes", lambda payload: stale)
    out, rc = agent_edit.set_properties(report, [], apply=["r"])
    assert rc == 2 and "changed since xray read it" in out[0]
    assert {p: p.read_bytes() for p in report.rglob("visual.json")} == before


def test_guide_section_is_written_once_and_keeps_existing_notes(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Team notes\nkeep me\n", encoding="utf-8")
    agent_edit.write_guide(tmp_path)
    agent_edit.write_guide(tmp_path)
    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert text.startswith("# Team notes\nkeep me\n") and text.count("<!-- vqs:start -->") == 1
    assert "vqs set COPY --apply all --dry-run" in text and "describe-property" in text


def test_judgement_fixes_are_never_part_of_apply_all():
    fixes = {"a": {"rule": "table_fit_to_content", "page": "p", "lines": ["p/t x.y=1"], "ops": []},
             "b": {"rule": "fractional_position", "page": "p", "lines": [], "ops": [{"op": "replace"}]},
             "c": {"rule": "drift.kpi_label_weight", "page": "p", "lines": ["p/k labels.bold=true"], "ops": []},
             "d": {"rule": "kpi_fill_outlier", "page": "p", "lines": [], "ops": [{"op": "replace"}]},
             "e": {"rule": "inconsistent_display_units", "page": "p", "severity": "advisory",
                   "lines": [], "ops": [{"op": "replace"}]}}
    assert [f["rule"] for f in agent_edit._select(fixes, ["all"])[0]] == ["drift.kpi_label_weight"]
    assert [f["rule"] for f in agent_edit._select(fixes, ["table_fit_to_content"])[0]] == ["table_fit_to_content"]


def test_wrong_shaped_objects_block_and_failed_write_restores(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    vj = _visual(report, "*")
    name = vj.parent.name
    original = vj.read_bytes()
    doc = json.loads(original.decode("utf-8-sig"))
    doc.setdefault("visual", {})["objects"] = ["not", "a", "dict"]
    vj.write_text(json.dumps(doc), encoding="utf-8")
    snapshot = {p: p.read_bytes() for p in report.rglob("visual.json")}
    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=12"])
    assert rc == 2 and "nothing was written" in out[-1]
    assert {p: p.read_bytes() for p in report.rglob("visual.json")} == snapshot

    vj.write_bytes(original)
    snapshot[vj] = original
    others = [p for p in report.rglob("visual.json") if p.parent.name != name][:2]
    lines = [f"{p.parent.name} border.radius=8" for p in others]
    real_write = Path.write_bytes
    calls = []

    def flaky(self, data):
        if report in self.parents:
            calls.append(self)
        if report in self.parents and len(calls) == 2:
            raise PermissionError("locked")
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", flaky)
    out, rc = agent_edit.set_properties(report, lines)
    assert rc == 2 and "partial writes restored" in out[-1]
    assert {p: p.read_bytes() for p in report.rglob("visual.json")} == snapshot


def test_contradictory_assignments_are_refused(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    name = _visual(report, "*").parent.name
    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=12", f"{name} labels.fontSize=14"])
    assert rc == 2 and "two different values" in out[0]


def test_agent_docs_teach_the_same_quick_path_as_the_guide():
    root = Path(__file__).resolve().parents[1]
    skill = (root / "vqs/agent_skill/SKILL.md").read_text(encoding="utf-8")
    quickstart = (root / "docs/AI_AGENT_QUICKSTART.md").read_text(encoding="utf-8")
    for step in ("--brief", "--apply all --dry-run", "vqs restyle"):  # the measured AGENTS.md text and the docs agree
        assert step in agent_edit.GUIDE and step in skill and step in quickstart, step
    for step in ("vqs agents-md", "vqs gate", "vqs look", "vqs fleet"):
        assert step in skill and step in quickstart, step
    assert "vqs/agent_skill/SKILL.md" in (root / ".agents/skills/vqs/SKILL.md").read_text(encoding="utf-8")
    assert "OPTIONAL" in skill and "OPTIONAL" in agent_edit.GUIDE
    assert agent_edit.GUIDE.index("vqs check REPORT") < agent_edit.GUIDE.index("vqs set")  # agents skipped a text that began with formatting
    assert "working copy" in agent_edit.GUIDE  # the AGENTS.md text must not invite editing the original


def test_apply_all_with_nothing_to_fix_is_not_blocked(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    monkeypatch.setattr(agent_edit, "auto_fixes", lambda payload: {
        "o": {"rule": "table_fit_to_content", "page": "P1", "lines": [], "ops": [{"op": "replace"}]}})
    out, rc = agent_edit.set_properties(report, [], apply=["all"])
    assert rc == 0 and out[0].startswith("nothing to change") and "table_fit_to_content" in out[0]


def test_blocked_report_never_reads_as_zero_findings(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    page = next(report.glob("definition/pages/*/page.json"))
    doc = json.loads(page.read_text(encoding="utf-8"))
    doc.pop("width")  # a page without a canvas size is unmeasurable
    page.write_text(json.dumps(doc), encoding="utf-8")
    try:
        agent_edit.brief(report)
    except ValueError as exc:
        assert "blocked" in str(exc) and "page_metadata_incomplete" in str(exc)
    else:
        raise AssertionError("brief must refuse a blocked report")
    out, rc = agent_edit.set_properties(report, [], apply=["all"])
    assert rc == 2 and "blocked" in out[0]


def test_unresolvable_project_blocks_set_and_undo_without_traceback(tmp_path):
    out, rc = agent_edit.set_properties(tmp_path / "missing.pbip", [], apply=["all"])
    assert rc == 2 and out[-1] == "nothing was written"
    out, rc = agent_edit.undo(tmp_path / "missing.pbip", tmp_path)
    assert rc == 2 and out[-1] == "nothing was restored"


def test_skill_is_installed_for_claude_code_and_codex_and_never_replaces_a_foreign_one(tmp_path, capsys):
    from vqs.cli import main

    foreign = tmp_path / ".claude/skills/vqs/SKILL.md"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("my own notes", encoding="utf-8")
    assert main(["agents-md", str(tmp_path)]) == 0 and main(["agents-md", str(tmp_path)]) == 0
    assert foreign.read_text(encoding="utf-8") == "my own notes" and "not written by vqs" in capsys.readouterr().out
    text = (tmp_path / ".agents/skills/vqs/SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: vqs\ndescription: ") and len(text.split("---")[1]) < 1100


def test_every_command_and_option_the_skill_teaches_exists(capsys):
    import re

    from vqs.cli import main

    skill = (Path(agent_edit.__file__).parent / "agent_skill/SKILL.md").read_text(encoding="utf-8")
    spans = [s for s in re.findall(r"`(vqs [^`]+)`", skill) if s.split()[1].islower()]
    assert len(spans) > 15
    for span in spans:
        with pytest.raises(SystemExit) as stop:
            main([span.split()[1], "--help"])
        shown = capsys.readouterr().out
        assert stop.value.code == 0, span
        for option in re.findall(r"--[a-z-]+", span):
            assert option in shown, (span, option)


def _large(tmp_path, monkeypatch, pages=20):
    report = _offline(tmp_path, monkeypatch)
    root = report / "definition/pages"
    source = next(p.parent for p in sorted(root.glob("*/page.json")))
    for i in range(pages):
        shutil.copytree(source, root / f"big{i:03d}")
    return report


def test_brief_of_a_large_report_is_one_line_per_page_until_pages_are_named(tmp_path, monkeypatch):
    report = _large(tmp_path, monkeypatch)
    text = agent_edit.brief(report)
    assert "Large report" in text and text.count("\n[big") == 20 and " visuals, " in text
    one = agent_edit.brief(report, pages=["big003"])
    assert one.count("\n[big") == 1 and "[big003]" in one and "Large report" not in one
    with pytest.raises(ValueError, match="no such page"):
        agent_edit.brief(report, pages=["nope"])


def test_many_edits_are_grouped_but_all_are_written(tmp_path, monkeypatch):
    report = _large(tmp_path, monkeypatch, 60)
    visuals = [(p.parents[2].name, p.parent.name) for p in sorted(report.glob("definition/pages/big*/visuals/*/visual.json"))]
    name = visuals[0][1]
    lines = [f"{page}/{v} labels.fontSize=12" for page, v in visuals if v == name]
    out, rc = agent_edit.set_properties(report, lines)
    assert rc == 0 and any(line.startswith("60 x labels.fontSize: ") for line in out) and len(out) < 15
    assert "changed 60 files" in out


def test_problems_that_were_there_before_an_edit_do_not_fail_it(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    name = _visual(report, "*").parent.name
    old = {"status": "valid", "errors": [], "warnings": ["duplicate filter name"]}
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: old)
    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=12"])
    assert rc == 0 and "1 were there before the edit" in out[-1]
    answers = iter([old, {**old, "warnings": ["duplicate filter name", "bad value"]}])
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: next(answers))
    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=13"])
    assert rc == 1 and "bad value" in out[-1]
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: {"status": "unavailable"})
    assert agent_edit.set_properties(report, [f"{name} labels.fontSize=14"])[1] == 2  # not checked is never a pass
    offline = {**old, "warnings": [f"{agent_edit.mscli.SCHEMA_UNREACHABLE}: could not fetch"]}
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: offline)  # the same outage before and after
    out, rc = agent_edit.set_properties(report, [f"{name} labels.fontSize=15"])
    assert rc == 2 and "nothing was written" in out[-1]
    answers = iter([{**old, "warnings": []}, {"status": "invalid", "errors": [], "warnings": []}])
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: next(answers))
    assert agent_edit.set_properties(report, [f"{name} labels.fontSize=16"])[1] == 1  # invalid without a listed problem
    answers = iter([{**old, "warningCount": 50}, {**old, "warningCount": 51}])  # the list is capped, the total is not
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: next(answers))
    assert agent_edit.set_properties(report, [f"{name} labels.fontSize=17"])[1] == 1


def test_restyle_does_not_call_an_outage_validated():
    from vqs.restyle import compare_validation

    outage = {"status": "valid", "errors": [], "warnings": [f"{agent_edit.mscli.SCHEMA_UNREACHABLE}: x"]}
    fine = {"status": "valid", "errors": [], "warnings": []}
    assert compare_validation(outage, outage)["state"] == "not_validated"
    assert compare_validation(fine, fine)["state"] == "ok"


def _parsed(**groups):
    """A real validator envelope through the real parser: _parsed(error={"CODE": ["message", ...]})."""
    diagnostics = {code: {"severity": severity, "items": [{"message": m} for m in messages]}
                   for severity, codes in groups.items() for code, messages in codes.items()}
    errors, warnings = (sum(map(len, groups.get(s, {}).values())) for s in ("error", "warning"))
    result = "failed" if errors else "succeededWithWarnings" if warnings else "succeeded"
    return agent_edit.mscli._structured(json.dumps({"data": {
        "result": result, "errorCount": errors, "warningCount": warnings, "diagnostics": diagnostics}}), int(bool(errors)))


def test_an_outage_beyond_the_listed_warnings_is_still_not_validated():
    from vqs.restyle import compare_validation

    outage = _parsed(warning={"PBIR_OLD": [f"w{i}" for i in range(55)], agent_edit.mscli.SCHEMA_UNREACHABLE: ["x"]})
    assert len(outage["warnings"]) == 50 and not any("UNREACHABLE" in w for w in outage["warnings"])
    assert agent_edit.mscli.not_checked(outage)
    assert compare_validation(outage, outage)["state"] == "not_validated"
    lines, code = agent_edit._validation_lines(outage, outage)
    assert code == 2 and "56 warnings" in lines[0]


def test_the_outage_retry_sees_beyond_the_listed_warnings(monkeypatch):
    items = {"PBIR_OLD": {"severity": "warning", "items": [{"message": f"w{i}"} for i in range(55)]},
             agent_edit.mscli.SCHEMA_UNREACHABLE: {"severity": "warning", "items": [{"message": "x"}]}}
    out = json.dumps({"data": {"result": "succeededWithWarnings", "errorCount": 0, "warningCount": 56, "diagnostics": items}})
    calls = []
    monkeypatch.setattr(agent_edit.mscli.shutil, "which", lambda t: "tool")
    monkeypatch.setattr(agent_edit.mscli.time, "sleep", lambda s: None)
    monkeypatch.setattr(agent_edit.mscli, "_run", lambda *a: calls.append(a) or
                        {"returncode": 0, "stdout": out, "stderr": "", "note": None})
    assert agent_edit.mscli.not_checked(agent_edit.mscli.validate("r")) and len(calls) == 3


@pytest.mark.parametrize("fixed", [1, 2])
def test_a_new_error_beyond_the_listed_ones_fails_even_when_others_were_fixed(fixed):
    from vqs.restyle import compare_validation

    before = _parsed(error={"PBIR_OLD": [f"e{i}" for i in range(55)]})
    after = _parsed(error={"PBIR_OLD": [f"e{i}" for i in range(55 - fixed)], "PBIR_ZZ_NEW": ["broken"]})
    result = compare_validation(before, after)
    assert result["state"] == "new_errors" and result["new_errors"] == [{"code": "PBIR_ZZ_NEW", "before": 0, "after": 1}]
    lines, code = agent_edit._validation_lines(before, after)
    assert code == 1 and f"{56 - fixed} errors" in lines[0] and "1 x PBIR_ZZ_NEW" in lines[1]
    # Same code, same total, another place: only an in-place edit can compare messages one by one.
    moved = _parsed(error={"PBIR_OLD": [f"e{i}" for i in range(1, 55)] + ["elsewhere"]})
    assert agent_edit._validation_lines(before, moved)[1] == 1
    assert agent_edit._validation_lines(before, before)[1] == 0
    json.dumps(before)  # stored in receipts


def test_restyle_reports_new_warnings_and_a_report_that_became_invalid():
    from vqs.restyle import compare_validation

    fine = _parsed()
    assert compare_validation(fine, _parsed(warning={"PBIR_W": ["a"]}))["state"] == "new_warnings"
    empty = {"errors": [], "warnings": [], "errorCount": 0}
    assert compare_validation({**empty, "status": "valid"}, {**empty, "status": "invalid"})["state"] == "new_errors"


def test_set_without_a_validator_writes_nothing_and_asks_only_once(tmp_path, monkeypatch):
    report = _offline(tmp_path, monkeypatch)
    path = _visual(report, "*")
    before, calls = path.read_bytes(), []
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: calls.append(d) or {"status": "missing"})
    out, rc = agent_edit.set_properties(report, [f"{path.parent.name} labels.fontSize=14"])
    assert rc == 2 and "--no-validate" in out[-1] and path.read_bytes() == before and len(calls) == 1
    assert agent_edit.set_properties(report, [f"{path.parent.name} labels.fontSize=14"], validate=False)[1] == 0
    answers = iter([{"status": "valid", "errors": [], "warnings": []}, {"status": "timeout"}])  # lost after the write
    monkeypatch.setattr(agent_edit.mscli, "validate", lambda d: next(answers))
    out, rc = agent_edit.set_properties(report, [f"{path.parent.name} labels.fontSize=15"])
    assert rc == 2 and any(line.startswith("undo: ") for line in out) and "not a pass" in out[-1]


@pytest.mark.parametrize("pages", [[""], ["big000", "typo"], ["  "]])
def test_blank_or_unknown_pages_are_refused(tmp_path, monkeypatch, pages):
    from vqs.mcp.server import _dispatch

    report = _large(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="no such page"):
        agent_edit.brief(report, pages=pages)
    assert _dispatch("vqs_xray", {"report_dir": str(report), "brief": True, "pages": pages})["verdict"] == "blocked"
    out, rc = agent_edit.set_properties(report, [], apply=["all"], pages=pages)
    assert rc == 2 and "no such page" in out[0]


def test_set_refuses_an_edit_outside_the_named_pages(tmp_path, monkeypatch):
    report = _large(tmp_path, monkeypatch)
    path = next(report.glob("definition/pages/big001/visuals/*/visual.json"))
    before = path.read_bytes()
    out, rc = agent_edit.set_properties(report, [f"big001/{path.parent.name} labels.fontSize=14"], pages=["big000"])
    assert rc == 2 and "not one of the pages" in out[0] and path.read_bytes() == before


def test_brief_lists_empty_pages_and_mcp_gives_the_real_verdict(tmp_path, monkeypatch):
    from vqs.mcp.server import _dispatch

    report = _large(tmp_path, monkeypatch)
    shutil.rmtree(report / "definition/pages/big019/visuals")
    first, second = sorted(report.glob("definition/pages/big000/visuals/*/visual.json"))[:2]
    doc = json.loads(second.read_text(encoding="utf-8"))
    doc["position"] = json.loads(first.read_text(encoding="utf-8"))["position"]
    second.write_text(json.dumps(doc), encoding="utf-8")
    full = _dispatch("vqs_xray", {"report_dir": str(report)})
    short = _dispatch("vqs_xray", {"report_dir": str(report), "brief": True})
    assert short["verdict"] == full["verdict"] == "fail" and "xray fail" in short["brief"]
    assert "[big019]" in short["brief"] and "[big019] no visuals" in agent_edit.brief(report, pages=["big019"])
    assert _dispatch("vqs_xray", {"report_dir": str(report), "pages": ["big000"]})["verdict"] == "blocked"


def test_xray_options_are_honoured_or_refused(tmp_path, capsys):
    from vqs.cli import main

    report, out = tmp_path / "R.Report", tmp_path / "new" / "brief.txt"
    shutil.copytree(FIXTURE, report)
    assert main(["xray", str(report), "--brief", "--out", str(out)]) == 0
    assert "Findings (" in out.read_text(encoding="utf-8") and not capsys.readouterr().out
    for extra in (["--brief", "--baseline", str(report)], ["--brief", "--format", "json"], ["--pages", "x"],
                  ["--brief", "--pages", ","]):
        assert main(["xray", str(report), *extra]) == 2 and "blocked: " in capsys.readouterr().out


def test_agents_md_refuses_a_missing_folder_and_a_broken_marker(tmp_path, capsys):
    from vqs.cli import main

    assert main(["agents-md", str(tmp_path / "missing")]) == 2 and "not a folder" in capsys.readouterr().out
    notes = tmp_path / "AGENTS.md"
    notes.write_text("<!-- vqs:start -->\nmy notes\n", encoding="utf-8")
    assert main(["agents-md", str(tmp_path)]) == 2 and notes.read_text(encoding="utf-8").endswith("my notes\n")


def test_a_missing_microsoft_tool_is_named_in_the_error(monkeypatch):
    agent_edit._cli.cache_clear()
    monkeypatch.setattr(agent_edit.mscli, "_run", lambda *a: {"returncode": 1, "stdout": "", "stderr": "tool not found\n", "note": None})
    assert agent_edit._cli("expr", "encode") == {"error": {"message": "tool not found"}}
    agent_edit._cli.cache_clear()


def test_a_theme_schema_that_cannot_be_downloaded_is_a_note_not_a_new_problem(monkeypatch):
    from vqs.restyle import compare_validation

    mscli = agent_edit.mscli
    failed = "Theme schema validation skipped because schema could not be loaded: https://example.invalid/theme.json"
    fine, skipped = _parsed(), _parsed(warning={mscli.THEME_UNCHECKED: [failed]})
    check = compare_validation(fine, skipped)
    assert check["state"] == "ok" and check["themeUnchecked"]
    assert not compare_validation(fine, fine)["themeUnchecked"]
    lines, code = agent_edit._validation_lines(fine, skipped)
    assert code == 0 and "  " + mscli.THEME_NOTE in lines and not any(failed in line for line in lines)
    assert "were there before" not in lines[0]
    # A real new warning beside it still counts.
    both = _parsed(warning={mscli.THEME_UNCHECKED: [failed], "PBIR_W": ["a"]})
    assert compare_validation(fine, both)["new_warnings"] == [{"code": "PBIR_W", "before": 0, "after": 1}]
    assert agent_edit._validation_lines(fine, both)[1] == 1
    # The same code for a $schema the validator does not trust is a problem of the report.
    message = 'Theme schema validation skipped because "$schema" is neither a trusted HTTPS URL nor a local file'
    untrusted = _parsed(warning={mscli.THEME_UNCHECKED: [message]})
    assert compare_validation(fine, untrusted)["state"] == "new_warnings" and not mscli.theme_unchecked(untrusted)
    # The download is tried again before it is given up.
    out = json.dumps({"data": {"result": "succeededWithWarnings", "errorCount": 0, "warningCount": 1, "diagnostics": {
        mscli.THEME_UNCHECKED: {"severity": "warning", "items": [{"message": failed}]}}}})
    calls = []
    monkeypatch.setattr(mscli.shutil, "which", lambda t: "tool")
    monkeypatch.setattr(mscli.time, "sleep", lambda s: None)
    monkeypatch.setattr(mscli, "_run", lambda *a: calls.append(a) or
                        {"returncode": 0, "stdout": out, "stderr": "", "note": None})
    assert mscli.theme_unchecked(mscli.validate("r")) and len(calls) == 3
