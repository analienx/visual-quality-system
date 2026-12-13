"""PR gate: only findings a change introduces fail; SARIF/annotations shape."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vqs import gate
from vqs.cli import main
from vqs.config import policy_sha256
from vqs.pbir import source_digest
from vqs.repair.decisions import ANSWERS_SCHEMA, decision_id

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "contoso-retail"
MINI_REPORT = Path(__file__).resolve().parent / "powerbi" / "fixtures" / "mini_report"
NEW_SUBJECT = "typography.format_declaration_consistency|cohort=card/labels.fontSize"


STYLE_CONFIG = {"design_profile": {"policies": {"peer_typography_consistency": True}}}


@pytest.fixture(autouse=True)
def _project_policy(tmp_path, monkeypatch):
    (tmp_path / "vqs.json").write_text(json.dumps(STYLE_CONFIG), encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def _run(*args, **kwargs):
    return gate.run(*args, config=STYLE_CONFIG, **kwargs)


def _evaluate(report):
    return gate.evaluate(report, config=STYLE_CONFIG)


def _id(subject, source):
    return decision_id(subject, source, policy_sha256(STYLE_CONFIG))


def _core(items):
    """Review/geometry items; xray consistency items are asserted separately."""
    return [item for item in items if not item["subject"].startswith("xray.")]


def _copy(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    shutil.copytree(EXAMPLE, target)
    return target / "Contoso Retail.Report"


def _set_size(report: Path, visual: str, obj: str, prop: str, raw: str) -> None:
    path = next(report.rglob(f"visuals/{visual}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    doc["visual"]["objects"][obj][0]["properties"][prop]["expr"]["Literal"]["Value"] = raw
    path.write_text(json.dumps(doc), encoding="utf-8")


def _set_position(report: Path, visual: str, **position: int) -> None:
    path = next(report.rglob(f"visuals/{visual}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    doc["position"].update(position)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def geometry_pair(tmp_path):
    base, head = tmp_path / "base.Report", tmp_path / "head.Report"
    for report in (base, head):
        shutil.copytree(MINI_REPORT, report)
    return base, head


@pytest.mark.parametrize(("old_x", "new_x", "classification", "verdict"), [
    (0, -100, "new", "fail"),
    (-1, -100, "worsened", "fail"),
    (-100, -1, "improved", "pass"),
    (-1, -1, "unchanged", "pass"),
    (-1, 0, "fixed", "pass"),
])
def test_overflow_uses_magnitude(geometry_pair, old_x, new_x, classification, verdict):
    base, head = geometry_pair
    _set_position(base, "cardx", x=old_x)
    _set_position(head, "cardx", x=new_x)
    result = gate.run(str(head), baseline=base)
    assert result["verdict"] == ("fail" if result["new"] else "pass"), result.get("reason")
    assert ("fail" if _core(result["new"]) else "pass") == verdict
    # Moving cardx onto the canvas exposes its real 0px gutters to the spacing audit.
    assert all("cardx" in item["subject"] for item in result["new"] if item not in _core(result["new"]))
    (change,) = [item for item in result["geometry_changes"] if item.get("visual") == "cardx"]
    assert (change["classification"], change["before"]["left"], change["after"]["left"]) == (
        classification, abs(old_x), abs(new_x))
    if verdict == "fail":
        assert _core(result["new"]) == [change]


def test_overlap_magnitude_reaches_sarif_and_annotations(geometry_pair, tmp_path):
    base, head = geometry_pair
    _set_position(base, "titlebox", width=625)
    _set_position(head, "titlebox", width=650)
    result = gate.run(str(head), baseline=base)
    assert result["verdict"] == "fail", result.get("reason")
    (change,) = _core(result["new"])
    assert (change["classification"], change["before"], change["after"]) == (
        "worsened", 56.0, 1456.0)
    (finding,) = [r for r in gate.sarif(result, tmp_path)["runs"][0]["results"]
                  if "before" in r["properties"]]
    assert finding["baselineState"] == "updated"
    assert finding["properties"]["before"] == 56.0
    uri = finding["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri == f"head.Report/definition/pages/P1/visuals/{change['pair'][0]}/visual.json"
    (annotation,) = [a for a in gate.github_annotations(result, tmp_path) if "before=" in a]
    assert f"file={uri}" in annotation
    assert "before=56.0" in annotation and "after=1456.0" in annotation


def test_compare_accepts_item_only_inputs():
    item = {"subject": "example", "status": "fail"}
    result = gate.compare({"items": [item]}, {"items": [item]})
    assert result["unchanged"] == [item]
    assert result["geometry_changes"] == []


def test_overflow_worsens_if_any_edge_grows(geometry_pair):
    base, head = geometry_pair
    _set_position(base, "cardx", x=-100, y=-1)
    _set_position(head, "cardx", x=-1, y=-2)
    result = gate.run(str(head), baseline=base)
    assert result["verdict"] == "fail"
    change = next(item for item in result["new"] if item.get("visual") == "cardx")
    assert change["classification"] == "worsened"
    assert change["before"]["top"] == 1.0 and change["after"]["top"] == 2.0


def test_base_waiver_does_not_cover_worsening_overflow(geometry_pair):
    base, head = geometry_pair
    _set_position(base, "cardx", x=-1)
    _set_position(head, "cardx", x=-100)
    subject = "layout.visuals_within_page|page=P1|visual=cardx"
    for report, verdict in ((base, "fail"), (head, "pass")):
        digest = source_digest(report)
        answers = {"schema": ANSWERS_SCHEMA, "owner": "owner", "source_sha256": digest,
                   "answers": [{"decision_id": _id(subject, digest), "option": "accept"}]}
        result = _run(str(head), baseline=base, decisions=answers)
        assert result["verdict"] == verdict, result.get("reason")


@pytest.mark.parametrize("defect", [
    "legacy", "policy", "edges", "nan", "pair", "duplicate", "kind", "truncated",
])
def test_gate_blocks_unprovable_saved_geometry(geometry_pair, tmp_path, capsys, defect):
    base, head = geometry_pair
    _set_position(base, "cardx", x=-1)
    baseline = tmp_path / "baseline.json"
    assert main(["gate", str(base), "--emit-baseline", str(baseline)]) == 0
    capsys.readouterr()
    doc = json.loads(baseline.read_text(encoding="utf-8"))
    if defect == "legacy":
        doc["schema"] = gate.LEGACY_BASELINE_SCHEMA
    elif defect == "policy":
        doc["policy"]["sha256"] = policy_sha256()
    elif defect == "edges":
        doc["geometry"]["overflow"][0]["edges"] = []
    elif defect == "nan":
        doc["geometry"]["overflow"][0]["edges"]["left"] = float("nan")
    elif defect == "pair":
        doc["geometry"]["overlaps"].pop()
    elif defect == "duplicate":
        doc["geometry"]["overflow"].append(doc["geometry"]["overflow"][0])
    elif defect == "kind":
        doc["items"][0]["check"] = "some.other_rule"
    else:
        doc["items"].clear()
        doc["geometry"]["overflow"].clear()
        doc["geometry"]["overlaps"].clear()
    baseline.write_text(json.dumps(doc), encoding="utf-8")
    assert main(["gate", str(head), "--baseline", str(baseline)]) == 2
    assert json.loads(capsys.readouterr().out)["reason"]


@pytest.fixture
def pair(tmp_path: Path) -> tuple[Path, Path]:
    base, head = _copy(tmp_path, "base"), _copy(tmp_path, "head")
    _set_size(head, "card-096ca6e7", "labels", "fontSize", "30D")
    return base, head


def test_unchanged_revision_passes_with_known_issues(tmp_path: Path) -> None:
    base = _copy(tmp_path, "base")
    result = _run(str(base), baseline=base)
    assert result["verdict"] == "pass"
    assert result["head_verdict"] == "fail"  # known issues still exist
    assert result["counts"]["new"] == 0
    assert len(_core(result["unchanged"])) == 7
    assert any(item["check"].startswith("xray.") for item in result["unchanged"])
    assert {item["check"] for item in result["unchanged"] if item["status"] == "blocked"} == {
        "insight.no_duplicate_grain", "insight.no_cross_page_duplicate_grain"}


def test_only_the_introduced_regression_is_new(pair, tmp_path: Path) -> None:
    base, head = pair
    result = _run(str(head), baseline=base)
    assert result["verdict"] == "fail"
    assert [item["subject"] for item in result["new"]] == [NEW_SUBJECT]
    assert len(_core(result["unchanged"])) == 7
    log = gate.sarif(result, tmp_path)
    assert log["version"] == "2.1.0"
    results = log["runs"][0]["results"]
    assert [r["baselineState"] for r in results].count("new") == 1
    new = next(r for r in results if r["baselineState"] == "new")
    assert new["level"] == "error"
    assert new["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == (
        "head/Contoso Retail.Report/definition/report.json")
    assert len(new["partialFingerprints"]["vqsSubject/v1"]) == 64
    assert {rule["id"] for rule in log["runs"][0]["tool"]["driver"]["rules"]} >= {
        new["ruleId"]}


def test_fixed_issue_is_reported_and_passes(tmp_path: Path) -> None:
    base, head = _copy(tmp_path, "base"), _copy(tmp_path, "head")
    _set_size(head, "product-opportunity", "grid", "textSize", "10D")
    result = _run(str(head), baseline=base)
    assert result["verdict"] == "pass"
    assert "typography.format_declaration_consistency|cohort=pivotTable/grid.textSize" in (
        result["fixed"])


def test_emitted_baseline_round_trips(pair, tmp_path: Path, capsys) -> None:
    base, head = pair
    stored = tmp_path / "baseline.json"
    # Capturing a baseline is its own operation, not a comparison: the
    # documented "store a baseline" command must not fail the CI step
    # that just wrote the file.
    assert main(["gate", str(base), "--emit-baseline", str(stored)]) == 0
    assert json.loads(capsys.readouterr().out)["baseline_written"] == str(stored)
    data = json.loads(stored.read_text(encoding="utf-8"))
    assert data["schema"] == gate.BASELINE_SCHEMA and len(_core(data["items"])) == 7
    assert data["schema"] == "vqs.gate-baseline/3"
    from_json = _run(str(head), baseline=stored)
    from_tree = _run(str(head), baseline=base)
    assert from_json["new"] == from_tree["new"]


def test_owner_waiver_bound_to_head_excuses_only_that_subject(pair) -> None:
    base, head = pair
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner",
               "source_sha256": source_digest(head), "answers": [
                   {"decision_id": _id(NEW_SUBJECT, source_digest(head)),
                    "option": "accept"}]}
    result = _run(str(head), baseline=base, decisions=answers)
    assert result["verdict"] == "pass"
    assert [item["subject"] for item in result["waived"]] == [NEW_SUBJECT]
    # The same answer written for the base revision matches nothing.
    stale = dict(answers, answers=[{"decision_id": _id(
        NEW_SUBJECT, source_digest(base)), "option": "accept"}])
    result = _run(str(head), baseline=base, decisions=stale)
    assert result["verdict"] == "fail"
    assert result["unmatched_waivers"] == 1


def test_owner_waiver_bound_to_base_acknowledges_only_unchanged(pair) -> None:
    """Zephyrus 2 Nov 2026: the owner answers on the original, `vqs fix`
    builds the candidate, the PR head is the candidate. Those answers name
    the base digest; they must still record the waiver for the unchanged
    subject, and never excuse anything the head introduces."""
    base, head = pair
    known = next(item["subject"] for item in _evaluate(str(base))["items"]
                 if item["check"] == "insight.no_cross_page_duplicate_grain"
                 and item["status"] == "fail")
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner",
               "source_sha256": source_digest(base), "answers": [
                   {"decision_id": _id(known, source_digest(base)),
                    "option": "accept"},
                   {"decision_id": _id(NEW_SUBJECT, source_digest(base)),
                    "option": "accept"}]}
    result = _run(str(head), baseline=base, decisions=answers)
    assert [item["subject"] for item in result["waived"]] == [known]
    assert [item["subject"] for item in result["new"]] == [NEW_SUBJECT]
    assert result["verdict"] == "fail"
    assert result["unmatched_waivers"] == 1  # the NEW_SUBJECT answer
    assert known not in [item["subject"] for item in result["unchanged"]]


def test_base_waivers_need_a_reviewed_base_revision(pair, tmp_path: Path,
                                                    capsys) -> None:
    """A stored JSON baseline has no reviewed source, so base-digest answers
    cannot be verified against it and acknowledge nothing (fail closed)."""
    base, head = pair
    stored = tmp_path / "baseline.json"
    main(["gate", str(base), "--emit-baseline", str(stored)])
    capsys.readouterr()
    known = next(item["subject"] for item in _evaluate(str(base))["items"]
                 if item["check"] == "insight.no_cross_page_duplicate_grain"
                 and item["status"] == "fail")
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner",
               "source_sha256": source_digest(base), "answers": [
                   {"decision_id": _id(known, source_digest(base)),
                    "option": "accept"}]}
    result = _run(str(head), baseline=stored, decisions=answers)
    assert result["waived"] == []
    assert result["unmatched_waivers"] == 1


def test_no_baseline_means_everything_is_new(tmp_path: Path) -> None:
    base = _copy(tmp_path, "base")
    result = _run(str(base))
    assert result["verdict"] == "fail"
    assert len(_core(result["new"])) == 7


def test_owner_cannot_waive_unverified_duplicate_pairs(tmp_path: Path) -> None:
    report = _copy(tmp_path, "report")
    digest = source_digest(report)
    items = _evaluate(str(report))["items"]
    unsupported = next(item for item in items
                       if item["check"] == "insight.no_cross_page_duplicate_grain"
                       and item["status"] == "blocked")
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner", "source_sha256": digest,
               "answers": [{"decision_id": _id(unsupported["subject"], digest),
                            "option": "accept"}]}
    result = _run(str(report), decisions=answers)
    assert unsupported["subject"] in [item["subject"] for item in result["new"]]
    assert unsupported["subject"] not in [item["subject"] for item in result["waived"]]


@pytest.mark.parametrize("which", ["head", "baseline-json"])
def test_unreadable_inputs_block(tmp_path: Path, which: str) -> None:
    base = _copy(tmp_path, "base")
    if which == "head":
        result = _run(str(tmp_path / "missing"), baseline=base)
    else:
        bad = tmp_path / "baseline.json"
        bad.write_text('{"schema": "other"}', encoding="utf-8")
        result = _run(str(base), baseline=bad)
    assert result["verdict"] == "blocked"


def test_github_annotation_escapes_workflow_commands(pair, tmp_path: Path) -> None:
    base, head = pair
    result = _run(str(head), baseline=base)
    result["new"][0]["message"] = "line1\nline2 100%"
    (line,) = gate.github_annotations(result, tmp_path)
    assert line.startswith("::error file=head/Contoso Retail.Report/definition/report.json,")
    assert line.endswith("::line1%0Aline2 100%25")
    assert "title=typography.format_declaration_consistency" in line


_RUNNER_COMMANDS = {"error", "warning", "notice", "debug", "group", "endgroup",
                    "add-mask", "add-matcher", "remove-matcher", "echo",
                    "save-state", "set-output", "add-path", "set-env",
                    "stop-commands"}


def _runner_parse(line: str) -> dict | None:
    """What the GitHub Actions runner makes of one stdout line.

    Port of ``ActionCommand.TryParseV2``: the command name is everything
    between the leading ``::`` and the first space (or the closing
    ``::``); unknown names are printed as plain log text, never
    annotations. Properties are unescaped in the runner's order.
    """
    message = line.lstrip()
    end = message.find("::", 2) if message.startswith("::") else -1
    if end < 0:
        return None
    info = message[2:end]
    name, _, props = info.partition(" ")
    if name not in _RUNNER_COMMANDS:
        return None

    def unescape(text: str, mappings: tuple[tuple[str, str], ...]) -> str:
        for token, replacement in mappings:
            text = text.replace(replacement, token)
        return text

    prop_map = (("\r", "%0D"), ("\n", "%0A"), (":", "%3A"), (",", "%2C"), ("%", "%25"))
    data_map = (("\r", "%0D"), ("\n", "%0A"), ("%", "%25"))
    properties = {}
    for entry in filter(None, props.split(",")):
        key, _, value = entry.partition("=")
        properties[key] = unescape(value, prop_map)
    return {"command": name, "properties": properties,
            "data": unescape(message[end + 2:], data_map)}


def test_annotations_are_commands_the_runner_recognises(tmp_path: Path) -> None:
    """Every emitted line must become an annotation, not plain log text.

    ``::error,title=...`` (no space) is an unknown command to the runner,
    so the blocked gate - and any new item without a file - was silently
    not annotated although the docs promise it is.
    """
    blocked = {"verdict": "blocked", "reason": "head: visual_doc_unreadable: P/v\n2nd 100%"}
    (line,) = gate.github_annotations(blocked, tmp_path)
    parsed = _runner_parse(line)
    assert parsed == {"command": "error",
                      "properties": {"title": gate.BLOCKED_RULE},
                      "data": blocked["reason"]}

    item = {"check": "odd:check,name", "subject": "s", "message": "m: 50%, ok\nnext"}
    fileless = {"verdict": "fail", "report": None, "new": [item],
                "unchanged": [], "waived": []}
    (line,) = gate.github_annotations(fileless, tmp_path)
    assert _runner_parse(line) == {"command": "error",
                                   "properties": {"title": "odd:check,name"},
                                   "data": item["message"]}

    located = dict(fileless, report=str(tmp_path / "R, 1.Report"),
                   new=[dict(item, page="P1")])
    (line,) = gate.github_annotations(located, tmp_path)
    parsed = _runner_parse(line)
    assert parsed is not None and parsed["command"] == "error"
    assert parsed["properties"] == {
        "file": "R, 1.Report/definition/pages/P1/page.json",
        "title": "odd:check,name"}
    assert parsed["data"] == item["message"]
    # Negative control: the old shape is exactly what the runner ignores.
    assert _runner_parse("::error,title=vqs.gate.blocked::reason") is None


def test_cli_exit_codes_and_sarif(pair, tmp_path: Path, capsys) -> None:
    base, head = pair
    sarif = tmp_path / "out.sarif"
    code = main(["gate", str(head), "--baseline", str(base), "--sarif", str(sarif),
                 "--sarif-root", str(tmp_path), "--github"])
    out = capsys.readouterr().out
    assert code == 1
    assert out.startswith("::error ")
    assert json.loads(sarif.read_text(encoding="utf-8"))["version"] == "2.1.0"
    assert main(["gate", str(base), "--baseline", str(base)]) == 0
    capsys.readouterr()
    assert main(["gate", str(tmp_path / "nope")]) == 2


def test_blocked_gate_still_annotates_ci(pair, tmp_path: Path, capsys) -> None:
    """A gate that cannot compare is the most severe outcome, not a silent one.

    An unreadable visual document blocks `inspect_report`, so `evaluate`
    never reaches `_items` and the result carries no `new` list. The gate
    previously skipped `--sarif` and `--github` entirely, so CI got exit 2
    with nothing to annotate — it could not tell "the PR broke the report"
    from "the head path is unreadable".
    """
    base, head = pair
    visual = min(Path(head).rglob("visual.json"))
    doc = json.loads(visual.read_text(encoding="utf-8-sig"))
    doc.setdefault("visual", {})["query"] = 7
    visual.write_text(json.dumps(doc), encoding="utf-8")
    sarif_out = tmp_path / "out.sarif"
    code = main(["gate", str(head), "--baseline", str(base),
                 "--sarif", str(sarif_out), "--github"])
    out = capsys.readouterr().out
    assert code == 2
    annotations = [parsed for parsed in map(_runner_parse, out.splitlines()) if parsed]
    assert len(annotations) == 1
    assert annotations[0]["command"] == "error"
    assert annotations[0]["properties"] == {"title": gate.BLOCKED_RULE}
    assert "visual_doc_unreadable" in annotations[0]["data"]
    log = json.loads(sarif_out.read_text(encoding="utf-8"))
    results = log["runs"][0]["results"]
    assert len(results) == 1
    assert results[0]["ruleId"] == gate.BLOCKED_RULE
    assert results[0]["level"] == "error"
    assert "no regression claim is possible" in results[0]["message"]["text"]
    assert log["runs"][0]["tool"]["driver"]["rules"][0]["id"] == gate.BLOCKED_RULE


def _fill_card(report: Path, visual: str, color: str) -> None:
    path = next(report.rglob(f"visuals/{visual}/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    lit = {"expr": {"Literal": {"Value": f"'{color}'"}}}
    doc["visual"].setdefault("visualContainerObjects", {})["background"] = [
        {"properties": {"show": {"expr": {"Literal": {"Value": "true"}}}, "color": {"solid": {"color": lit}}}}]
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def test_new_xray_inconsistency_fails_the_gate(tmp_path: Path) -> None:
    from vqs.xray import xray_report

    base = _copy(tmp_path, "base")
    head = _copy(tmp_path, "head")
    report = head
    row = next(f for f in xray_report(str(report))["pages"] if f["kpi_count"] >= 3)["page_id"]
    cards = sorted(p.parent.name for p in (report / "definition" / "pages" / row).rglob("visual.json")
                   if json.loads(p.read_text(encoding="utf-8"))["visual"]["visualType"].casefold()
                   in ("card", "cardvisual", "kpi", "newcard"))
    _fill_card(report, cards[0], "#EAF1F8")
    result = _run(str(head), baseline=base)
    assert result["verdict"] == "fail"
    assert [i["check"] for i in result["new"]] == ["xray.kpi_fill_outlier"]
    # The owner can accept exactly this finding with a head-bound answer.
    (new,) = result["new"]
    answers = {"schema": ANSWERS_SCHEMA, "owner": "owner", "source_sha256": result["source_sha256"],
               "answers": [{"decision_id": new["decision_id"], "option": "accept"}]}
    accepted = _run(str(head), baseline=base, decisions=answers)
    assert accepted["verdict"] == "pass" and accepted["counts"]["waived"] == 1
    # Negative control: the same edit on both revisions is not new.
    _fill_card(base, cards[0], "#EAF1F8")
    assert _run(str(head), baseline=base)["verdict"] == "pass"


def test_stored_v2_baseline_without_xray_items_blocks(tmp_path: Path, capsys) -> None:
    base = _copy(tmp_path, "base")
    stored = tmp_path / "baseline.json"
    assert main(["gate", str(base), "--emit-baseline", str(stored)]) == 0
    capsys.readouterr()
    data = json.loads(stored.read_text(encoding="utf-8"))
    data["schema"] = gate.PRE_XRAY_BASELINE_SCHEMA
    data["items"] = _core(data["items"])
    stored.write_text(json.dumps(data), encoding="utf-8")
    result = _run(str(base), baseline=stored)
    assert result["verdict"] == "blocked"
    assert "predates xray" in result["reason"]


def _drift_item(magnitude):
    return {"subject": "xray.drift.kpi_row_height_px", "check": "xray.drift.kpi_row_height_px",
            "status": "fail", "magnitude": magnitude}


def test_drift_that_spreads_to_another_page_is_new_and_fixing_one_is_not():
    base = {"items": [_drift_item([2, 1])]}
    assert gate.compare({"items": [_drift_item([2, 2])]}, base)["new"]
    assert gate.compare({"items": [_drift_item([3, 1])]}, base)["new"]
    assert not gate.compare({"items": [_drift_item([2, 1])]}, base)["new"]
    assert not gate.compare({"items": [_drift_item([2, 0])]}, {"items": [_drift_item([2, 1])]})["new"]
    # A base-bound acknowledgement predates the spread, so it cannot excuse it.
    worse = gate.compare({"items": [_drift_item([2, 2])]}, base,
                         acknowledged=["xray.drift.kpi_row_height_px"])
    assert worse["new"] and not worse["waived"]


@pytest.mark.parametrize("magnitude", [None, ["x", 1], [1], [-1, 0], [True, 1]])
def test_stored_baseline_with_malformed_drift_magnitude_blocks(tmp_path, capsys, magnitude):
    base = _copy(tmp_path, "base")
    stored = tmp_path / "baseline.json"
    assert main(["gate", str(base), "--emit-baseline", str(stored)]) == 0
    capsys.readouterr()
    data = json.loads(stored.read_text(encoding="utf-8"))
    drift = next(i for i in data["items"] if i["subject"].startswith("xray.drift."))
    if magnitude is None:
        del drift["magnitude"]
    else:
        drift["magnitude"] = magnitude
    stored.write_text(json.dumps(data), encoding="utf-8")
    result = _run(str(base), baseline=stored)
    assert result["verdict"] == "blocked" and "magnitude" in result["reason"]


def test_spreading_drift_fails_the_gate_end_to_end(tmp_path: Path) -> None:
    from vqs.xray import xray_report

    base = _copy(tmp_path, "base")
    head = _copy(tmp_path, "head")
    drift = {d["dimension"]: d for d in xray_report(str(head))["cross_page_drift"]}
    assert "kpi_row_top_y_px" in drift
    values = drift["kpi_row_top_y_px"]["values_by_page"]
    usual = max(set(map(str, values.values())), key=list(map(str, values.values())).count)
    page = min(p for p, v in values.items() if str(v) == usual)
    for path in (head / "definition" / "pages" / page).rglob("visual.json"):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if doc["visual"]["visualType"].casefold() in ("card", "cardvisual", "kpi", "newcard"):
            doc["position"]["y"] = doc["position"]["y"] + 7
            path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    result = _run(str(head), baseline=base)
    assert "xray.drift.kpi_row_top_y_px" in [i["subject"] for i in result["new"]]


def test_malformed_visual_blocks_the_gate_without_crashing(tmp_path: Path) -> None:
    head = _copy(tmp_path, "head")
    path = next(head.rglob("visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    doc["position"] = {"x": "wide", "y": [], "width": None, "height": True}
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _run(str(head))["verdict"] == "blocked"
