"""Faults an independent review found in `check --about`, `gate` and `look`, one test each (H = high, M = medium)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from tests.test_check import by_measure, hidden, lit, visual
from tests.test_reach import EVERY, _shot, change, number, of, own_formulas, pages, pair, reached, report  # noqa: F401 - fixtures
from tests.test_trail import add, show
from tests.test_v09_features import FakeDesktop, project  # noqa: F401 - fixtures
from vqs import gate, look, reach, trail
from vqs.check import check, sheet
from vqs.cli import main
from vqs.data.tmdl import extract_objects
from vqs.mcp.server import _dispatch


def calculated(dax: str, name: str = "Less") -> dict:
    return {"field": {"NativeVisualCalculation": {"Language": "dax", "Expression": dax, "Name": name}}, "nativeQueryRef": name}


def summed(table: str, name: str, function: int = 0) -> dict:
    return {**(field := of(table, name)), "field": {"Aggregation": {"Expression": field["field"], "Function": function}}}


def rewrite(folder: Path, page: str, more: dict) -> None:
    file = folder / "definition" / "pages" / pages(folder)[page] / "page.json"
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), **more}), encoding="utf-8")


def filtered_by(field: dict) -> dict:
    """A filter that is set, on a page, a visual or the report."""
    return {"filterConfig": {"filters": [{"name": "f", "field": field, "filter": {"Version": 2, "Where": [{"Condition": {"Comparison": {
        "ComparisonKind": 1, "Left": field, "Right": {"Literal": {"Value": "1L"}}}}}]}}]}}


# ---------------------------------------------------------------- H1, H2: calculations made in a visual

def test_h1_a_formula_named_only_in_a_calculation_of_a_visual(pair):  # noqa: F811
    for folder in pair:
        show(folder, "Orders", visual("tableEx", [calculated("[Net Sales] - 1")], title="Calculated"))
    change(pair[1], "SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2")
    assert reached(*pair) == (EVERY, None)
    assert "“Calculated”" in trail.about(pair[0], ["Net Sales"])
    assert "Net Sales = CALCULATE" in trail.about(pair[0], ["Less"])


def test_h2_a_calculation_inside_another_field(report):  # noqa: F811
    show(report, "Orders", visual("tableEx", [{"field": {"Arithmetic": {"Left": calculated("[Net Sales] - 1")["field"], "Operator": 3}}}], title="Wrapped"))
    assert check(report)["verdict"] != "blocked" and "[Net Sales] - 1" in sheet(report)


# ---------------------------------------------------------------- H3: the shared reader

def test_h3_what_belongs_to_a_property_is_no_formula():
    text = ("table T\n\tcolumn OrderDate\n\t\tdataType: dateTime\n\t\tisHidden\n\n\t\tvariation Variation\n\t\t\tisDefault\n\t\t\trelationship: 1234\n\t\t\tdefaultHierarchy: L.H\n\n"
            "\tmeasure Won = SUM(T[a])\n\t\tkpi\n\t\t\tstatusGraphic: Shapes\n\t\t\ttargetExpression: 1\n\n\t\textendedProperty P =\n\t\t\t\t{\n\t\t\t\t  \"version\": 0\n\t\t\t\t}\n\t\tformatString: 0\n\n"
            "\tmeasure Money = [Won]\n\t\tformatStringDefinition =\n\t\t\t\tIF([Won] > 1, \"0\", \"0.0\")\n\n\t\tchangedProperty = Name\n\n"
            "\tmeasure Next =\n\t\t\tVAR a = 1\n\t\t\tRETURN a\n\t\tlineageTag: x\n")
    table = extract_objects(text)["tables"]["T"]
    assert table["columns"]["OrderDate"] == "" and table["measures"]["Won"] == "SUM(T[a])" and table["measures"]["Next"] == "VAR a = 1\nRETURN a"
    assert "IF([Won] > 1" in table["measures"]["Money"] and "changedProperty" not in table["measures"]["Money"]  # how it is shown belongs to it
    assert table["measure_props"]["Won"]["formatString"] == "0" and table["column_props"]["OrderDate"]["dataType"] == "dateTime"


@pytest.mark.parametrize("formula", [
    '"<style>\n\t\t\t--ink: 1; // }\n\t\t\tcolor: red;\n\t\t\t</style>" & [Won]',  # the text starts on the first line
    '\n\t\t"<style>\n\t\tcolor: red;\n\t\t--ink: 1;\n\t\t</style>" & [Won]',  # written less deep than Desktop does
])
def test_h3_a_text_over_several_lines(formula):
    table = extract_objects(f"table T\n\tmeasure Styled = {formula}\n\t\tformatString: 0\n\t\tlineageTag: x\n\n\tmeasure Won = 1 -- 5\" wide\n\t\tlineageTag: y\n")["tables"]["T"]
    assert table["measures"]["Styled"].split() == formula.split() and table["measure_props"]["Styled"]["formatString"] == "0"
    assert table["measure_props"]["Won"]["lineageTag"] == "y" and "lineageTag" not in table["measures"]["Won"]


def test_h3_a_column_with_its_formula_as_a_property(pair):  # noqa: F811
    for folder in pair:
        change(folder, "\tcolumn Day\n", "\tcolumn Day\n\n\tcolumn Good\n\t\texpression: [Orders] * 2\n", "tables/Dates.tmdl")
    change(pair[1], "COUNTROWS(Sales)", "COUNTROWS(Sales) + 1")
    where, why = reached(*pair)
    assert where == EVERY and "column Good" in why
    show(pair[0], "Areas", visual("card", [number("Uses")]))
    add(pair[0], "\tmeasure Uses = MAX(Dates[Good])")
    assert "Good = [Orders] * 2" in trail.about(pair[0], ["Uses"])


# ---------------------------------------------------------------- H4: styling does not change words

def test_h4_other_words_are_no_styling(pair):  # noqa: F811
    path = next((pair[1] / "definition" / "pages" / pages(pair[1])["Orders"]).glob("visuals/*/visual.json"))
    path.write_text(path.read_text(encoding="utf-8").replace("A clear title", "Something else entirely"), encoding="utf-8")
    assert gate.run(str(pair[1]), baseline=pair[0], style_only=True)["verdict"] == "fail"
    assert gate.run(str(pair[1]), baseline=pair[0])["verdict"] == "pass"


# ---------------------------------------------------------------- H5: security roles

@pytest.mark.parametrize("rule, told", [
    ("\t\tcolumnPermission Day = read\n\t\tmetadataPermission: none\n", "cannot see Sales"),
    ("\t\tmetadataPermission: none\n\t\tcolumnPermission Day = read\n", "cannot see Sales"),
    ("\t\tcolumnPermission Day\n\t\t\tmetadataPermission: none\n\t\tmetadataPermission: read\n", "cannot see Sales[Day]"),
])
def test_h5_table_and_column_permissions_in_any_order(report, rule, told):  # noqa: F811
    add(report, f"\n\ttablePermission Sales\n{rule}", "roles/North.tmdl")
    [line] = [x for x in trail.about(report, ["Net Sales"]).splitlines() if "cannot see" in x]
    assert line.endswith(told)


def test_h5_a_role_reaches_a_column_that_is_added_up(report):  # noqa: F811
    change(report, "\tisActive: false\n", "", "relationships.tmdl")
    show(report, "Orders", visual("card", [summed("Sales", "Amount")], title="Added up"), visual("barChart", [of("Loose", "Kind"), summed("Sales", "Amount")], title="Split"))
    text = trail.about(report, ["Added up"])
    assert "role North see only Region" in text and "(through a relationship)" in text
    assert "NO RELATIONSHIP connects Loose" in trail.about(report, ["Split"])


# ---------------------------------------------------------------- H6: what may look different

def expected(pair: tuple[Path, Path]) -> dict:  # noqa: F811
    sides = {side: (str(f), str(f.parent / "R.SemanticModel" / "definition")) for side, f in zip(("before", "after"), pair)}
    return look._expected(sides, False)


def test_h6_a_page_filter_explains_every_visual_on_its_page(pair, tmp_path):  # noqa: F811
    page = pages(pair[1])["Orders"]
    for folder in pair:
        rewrite(folder, "Orders", filtered_by(by_measure("Net Sales")["expr"]))
    change(pair[1], "SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2")
    row = {"before": str(_shot(tmp_path / "a.png")), "after": str(_shot(tmp_path / "b.png", (2, 2, 40, 40, 0)))}
    look._differences({page: row}, {"before": pair[0], "after": pair[1]}, {page: (800, 400)}, expected(pair))
    assert row["looks_different"] and "without_a_reason_in_the_files" not in row and "changed_but_looks_the_same" not in row


@pytest.mark.parametrize("what", ["page", "slicer", "gone"])
def test_h6_a_changed_page_slicer_or_a_removed_visual_is_a_reason(pair, tmp_path, what):  # noqa: F811
    page = pages(pair[1])["Orders"]
    for folder in pair:
        show(folder, "Orders", visual("slicer", [of("Dates", "Day")], x=500), visual("shape", x=0, title=None))
    file = pair[1] / "definition" / "pages" / page / "visuals" / "more0" / "visual.json"
    if what == "page":
        rewrite(pair[1], "Orders", hidden("Year", "2020L"))
    elif what == "slicer":
        file.write_text(file.read_text(encoding="utf-8").replace('"slicer"', '"advancedSlicerVisual"'), encoding="utf-8")
    else:
        file.unlink()
    row = {"before": str(_shot(tmp_path / "a.png")), "after": str(_shot(tmp_path / "b.png", (255, 5, 40, 40, 0), (2, 2, 40, 40, 0)))}
    look._differences({page: row}, {"before": pair[0], "after": pair[1]}, {page: (800, 400)}, expected(pair))
    assert "without_a_reason_in_the_files" not in row
    if what == "gone":
        assert any("(removed)" in x for x in row["looks_different"])


# ---------------------------------------------------------------- M1, M2: models that cannot be read

def test_m1_a_closed_data_model_is_called_closed(tmp_path, report):  # noqa: F811
    models = [tmp_path / side for side in "ab"]
    for n, folder in enumerate(models):
        folder.mkdir()
        (folder / "model.bim").write_text(json.dumps({"fingerprint": str(n)}), encoding="utf-8")
    why = reach.reach(report, models[0], report, models[1])["every"]
    assert "malformed" not in why and "closed" in why


@pytest.mark.parametrize("body", ["null", "7", "[]", '{"model": 3}', "[" * 100_000])
def test_m2_a_damaged_older_model_is_refused(report, body, capsys):  # noqa: F811
    import shutil

    model = report.parent / "R.SemanticModel"
    shutil.rmtree(model / "definition")
    (model / "model.bim").write_text(body, encoding="utf-8")
    assert main(["check", str(report), "--about", "Overview"]) == 2 and capsys.readouterr().out.startswith("blocked: ")
    assert _dispatch("vqs_check", {"report_dir": str(report), "about": ["Overview"]})["verdict"] == "blocked"


# ---------------------------------------------------------------- M3: which table a formula names

@pytest.mark.parametrize("dax, named", [
    ("DATE(2024, 1, 1)", False), ("Date[Day]", True), ("'Date'[Day]", True), ("COUNTROWS(Date)", True), ("VAR t = Date\nRETURN COUNTROWS(t)", True),
    ("FILTER(Date, TRUE)", True), ("[Date]", False), ("\"the Date\"", False), ("Sales[Date]", False), ("UpDate[x]", False)])
def test_m3_a_table_with_the_name_of_a_function(dax, named):
    graph = trail._Graph({"M": dax}, {**trail._empty(), "tables": {"Date": {"columns": {}, "how": "", "text": "", "items": {}}}})
    assert (("table", "Date") in graph.next(("measure", "M"))) is named


# ---------------------------------------------------------------- M4, M5: what the answer left out

def test_m4_formulas_and_tables_of_filters(report):  # noqa: F811
    rewrite(report, "Orders", filtered_by(by_measure("Net Sales")["expr"]))
    text = trail.about(report, ["Orders"])
    assert "Net Sales = CALCULATE" in text.split("FORMULAS")[1]
    rewrite(report, "Orders", filtered_by(of("Region", "Name")["field"]))
    text = trail.about(report, ["Orders"])
    assert "\n  Region: " in text and "Sales[Area] → Region[Name]" in text


def test_m4_a_page_with_a_sentence_written_by_a_formula(report):  # noqa: F811
    add(report, "\tmeasure Sentence = \"Hello \" & [Gross]")
    box = visual("textbox", title=None)
    del box["visual"]["query"]
    box["visual"]["objects"] = {"general": [{"properties": {"paragraphs": [{"textRuns": [{"value": by_measure("Sentence")}]}]}}]}
    show(report, "Orders", box)
    rewrite(report, "Orders", {"displayName": "Cover"})
    text = trail.about(report, ["Cover"])
    assert "text written by measures: Sentence" in text and "Sentence = \"Hello \"" in text.split("FORMULAS")[1]


def test_m4_each_number_of_a_visual_is_checked_on_its_own(report):  # noqa: F811
    add(report, "\tmeasure 'Loose Count' = COUNTROWS(Loose)")
    show(report, "Orders", visual("tableEx", [of("Loose", "Kind"), number("Loose Count"), number("Orders")], title="Both"))
    text = trail.about(report, ["Both"])
    assert re.search(r"NO RELATIONSHIP connects Loose with the tables of Orders:", text) and "tables of Loose Count" not in text
    assert "NO RELATIONSHIP" not in trail.about(report, ["Loose Count"])


def test_m4_a_part_of_a_name_finds_the_page_and_the_numbers(report):  # noqa: F811
    rewrite(report, "Overview", {"displayName": "Gross and more"})
    show(report, "Orders", visual("card", [number("Gross")], title="Elsewhere"))
    text = trail.about(report, ["gros"])
    assert "PAGE Gross and more" in text and "“Elsewhere”" in text


def test_m4_a_slicer_is_told_once(report):  # noqa: F811
    slicer = visual("slicer", [of("Dates", "Day")], x=500)
    slicer["visual"]["visualContainerObjects"]["title"] = [{"properties": {"show": lit("true"), "text": by_measure("Words")}}]
    add(report, "\tmeasure Words = \"All \" & [Net Sales]")
    show(report, "Orders", slicer)  # a page whose name is not the number asked for, or all of it is meant
    on_it = trail.about(report, ["Net Sales"]).split("FORMULAS")[0].split("PAGE Orders")[1].split("PAGE ")[0]
    assert on_it.count("- slicer") == 1 and "shows it through Words" in on_it


def test_m4_every_partition_and_a_calculation_group(report):  # noqa: F811
    change(report, "\tpartition Sales = m\n", "\tpartition Old = m\n\t\tsource = Table.SelectRows(Csv.Document(\"x\"), each [Year] < 2020)\n\n\tpartition Sales = m\n")
    text = trail.about(report, ["Orders"])
    assert "[Year] < 2020" in text and "a text file" in text and "a database" in text and "[Status]" in text
    change(report, "\tcolumn Kind\n", "\tcolumn Kind\n\n\tcalculationGroup\n\n\t\tcalculationItem Now = CALCULATE(SELECTEDMEASURE(), Dates[Day] > 1)\n", "tables/Loose.tmdl")
    add(report, "\tmeasure Pick = SELECTEDVALUE(Loose[Kind])")
    show(report, "Areas", visual("card", [number("Pick")]))
    text = trail.about(report, ["Pick"])
    assert "\n\nCALCULATION GROUPS (each can change every formula)\n  Loose: Now = CALCULATE(" in text and "\n  Dates: " in text


def test_m4_a_cut_answer_keeps_tables_and_roles_and_its_limit(report):  # noqa: F811
    show(report, "Orders", *(visual("card", [summed("Sales", "Amount")], title=f"Card {n} {'x' * 60}", x=n) for n in range(20)))
    whole = trail.about(report, ["Amount"])
    short = trail.about(report, ["Amount"], limit=len(whole) - 500)
    assert "CUT HERE" in short and "TABLES BEHIND IT" in short and len(short) <= len(whole) - 500
    assert trail.about(report, ["Orders", " Orders "]).count("ABOUT") == 1


def test_m5_a_bookmark_that_keeps_a_visual_hidden_shows_nothing(report):  # noqa: F811
    show(report, "Orders", {**visual("slicer", [of("Dates", "Day")], x=500), "isHidden": True})
    marks = report / "definition" / "bookmarks"
    marks.mkdir()

    def state(display: dict, **options: object) -> str:
        (marks / "a.bookmark.json").write_text(json.dumps({"options": options, "explorationState": {"sections": {"p": {"visualContainers": {
            "more0": {"singleVisual": {"visualType": "slicer", **display}}}}}}}), encoding="utf-8")
        return trail.about(report, ["Orders"])

    assert "slicer" not in state({"display": {"mode": "hidden"}})
    assert "(hidden until a button shows it)" in state({})
    assert "slicer" not in state({}, suppressDisplay=True)
    (marks / "a.bookmark.json").write_text("{", encoding="utf-8")
    assert main(["check", str(report), "--about", "Orders"]) == 2


@pytest.mark.parametrize("text, kept", [('[a] = "Yes/No"', True), ('[a] = "say ""hi"" x"', True), ('[a] = "C:\\x"', False), ('[a] = "he said ""C:\\x"""', False),
                                        ('[a] = "a@b.cz"', False), ('[a] = "srv.example.com"', False), ('[a] = "https://x/y"', False), ('[a] = "//srv/share"', False)])
def test_m6_only_addresses_and_paths_are_left_out(text, kept):
    assert (trail._private(text) == text) is kept and ("x\\" not in trail._private(text))


def test_goal_status_and_trend_of_a_kpi(pair):  # noqa: F811
    """They are formulas of their own, under names Power BI makes up; found while the reader was mended."""
    for folder in pair:
        change(folder, "\tmeasure Orders =", "\tmeasure Won = 1\n\t\tformatString: 0\n\n\t\tkpi\n\t\t\ttargetExpression = [Orders] + 1\n\t\t\tstatusExpression =\n\t\t\t\t\tVAR a = [Net Sales]\n\t\t\t\t\tRETURN a\n\n\tmeasure Orders =")
        show(folder, "Orders", visual("card", [number("_Won Status")], title="Only the status"))
    text = trail.about(pair[0], ["_Won Status"])
    assert "_Won Status = VAR a = [Net Sales] RETURN a" in text and "Net Sales = CALCULATE" in text and "Orders =" not in text
    assert "“Only the status”" in trail.about(pair[0], ["Net Sales"])
    assert "_Won Goal" not in trail.about(pair[0], ["Won"]).split("TABLES")[0]
    change(pair[1], "VAR a = [Net Sales]", "VAR a = [Net Sales] * 2")
    pages_, every = reached(*pair)
    assert every is None and len(pages_) == 1


@pytest.mark.parametrize("broken", ["{", "[]", "null"])
def test_h6_a_broken_page_file_blocks_before_anything_opens(project, tmp_path, broken):  # noqa: F811
    head = tmp_path / "head"
    shutil.copytree(project, head, ignore=shutil.ignore_patterns(".pbi"))
    next(head.glob("*.Report/definition/pages/*/page.json")).write_text(broken, encoding="utf-8")
    port = FakeDesktop()
    with pytest.raises(ValueError):
        look.look(head, project, tmp_path / "out", port=port)
    assert not port.opened


# ---------------------------------------------------------------- the follow-up review of 8e28d8b

def test_followup_a_visual_removed_from_a_group_that_stays(pair, tmp_path):  # noqa: F811
    group = {"position": {"x": 400, "y": 0, "z": 0, "width": 300, "height": 300}, "visualGroup": {"displayName": "G", "groupMode": "ScaleMode"}}
    for folder in pair:
        show(folder, "Orders", group, {**visual("shape", x=10, title=None), "parentGroupName": "more0"})
    page = pages(pair[1])["Orders"]
    (pair[1] / "definition" / "pages" / page / "visuals" / "more1" / "visual.json").unlink()
    row = {"before": str(_shot(tmp_path / "a.png")), "after": str(_shot(tmp_path / "b.png", (255, 5, 40, 40, 0)))}
    look._differences({page: row}, {"before": pair[0], "after": pair[1]}, {page: (800, 400)}, expected(pair))
    assert any("(removed)" in x for x in row["looks_different"])


def test_followup_fences_are_no_part_of_a_formula(tmp_path):
    fence = "```"
    (tmp_path / "tables").mkdir()
    (tmp_path / "tables" / "T.tmdl").write_text(
        f"table T\n\n\tmeasure A = 1\n\t\tkpi\n\t\t\ttargetExpression = {fence}\n\t\t\t\t\t[A]\n\t\t\t\t\t{fence}\n\n"
        f"\tcolumn C = {fence}\nVAR x = T[x]\nRETURN x\n\t\t\t{fence}\n\t\tformatString: 0\n\t\tdataType: int64\n\n"
        f"\tcalculationGroup\n\n\t\tcalculationItem I = {fence}\n\t\t\t\tSELECTEDMEASURE()\n\t\t\t\t{fence}\n\t\t\tformatStringDefinition = \"0\"\n", encoding="utf-8")
    (tmp_path / "functions.tmdl").write_text(f"function f = {fence}\n\t\t(a) => a\n\t\t{fence}\n\tlineageTag: 1\n", encoding="utf-8")
    model = trail._from_tmdl(tmp_path)
    assert model["kpis"] == {"_A Goal": "[A]"} and model["functions"] == {"f": "(a) => a"}
    assert model["tables"]["T"]["columns"]["C"] == "VAR x = T[x]\nRETURN x"
    item = model["tables"]["T"]["items"]["I"]
    assert item.startswith("SELECTEDMEASURE()") and 'formatStringDefinition = "0"' in item and fence not in item


def test_followup_a_page_without_a_number_says_so(report):  # noqa: F811
    page = report / "definition" / "pages" / pages(report)["Orders"]
    for file in page.glob("visuals/*/visual.json"):
        file.unlink()
    show(report, "Orders", visual("shape", title=None))
    assert "no number is shown there" in trail.about(report, ["Orders"]).split("FORMULAS")[0]
    (page / "visuals" / "more0" / "visual.json").write_text(json.dumps(
        {"name": "more0", **visual("textbox", title=None, text={"text": by_measure("Net Sales")})}), encoding="utf-8")
    assert "no number is shown there" not in trail.about(report, ["Orders"])


def _queries(folder: Path, **bodies: str) -> dict:
    (folder / "tables").mkdir(parents=True)
    (folder / "tables" / "T.tmdl").write_text("table T\n\tcolumn k\n\t\tdataType: int64\n" + "".join(
        f"\n\tpartition {name} = m\n\t\tsource =\n\t\t\t\t{body}\n" for name, body in bodies.items()), encoding="utf-8")
    return trail._from_tmdl(folder)


def test_followup_row_filters_of_several_queries_are_not_read_as_one(tmp_path):
    year = 'Table.SelectRows(Sql.Database(s, d), each [Year] = {})'
    text = trail._told(_queries(tmp_path / "differ", a=year.format(2023), b=year.format(2024), c="Sql.Database(s, d)"), "T", set())
    assert "2023; [Year] = 2024" not in text and "do not keep the same rows" in text
    assert "[Year] = 2023" in text and "[Year] = 2024" in text and "keeps all rows" in text
    same = trail._told(_queries(tmp_path / "same", a=year.format(2023), b=year.format(2023) + " & x"), "T", set())
    assert "the query keeps only rows where [Year] = 2023" in same and "same rows" not in same
    both = "Table.Combine({Table.SelectRows(x, each [New]), Table.SelectRows(x, each not [New])})"
    assert "combines several sources" in trail._told(_queries(tmp_path / "combined", a=both), "T", set())
    one = trail._told(_queries(tmp_path / "branch", a="Table.Combine({Table.SelectRows(x, each [New]), y})"), "T", set())
    assert "need not apply to every row: [New]" in one and "keeps only rows" not in one


@pytest.mark.parametrize("body", [
    ["expression: T[a] + 1"],
    ["expression:", "\tT[a] + 1"],
    ["expression =", "\tT[a] + 1"],
    ["expression = ```", "\tT[a] + 1", "\t```"],
])
def test_followup_a_column_formula_written_as_a_property(body):
    lines = ["\t\tdataType: int64", *(f"\t\t{line}" for line in body), "\t\tlineageTag: x"]
    assert reach._formula_of("column C", lines) == "T[a] + 1"
    assert reach._formula_of("column C", ["\t\tdataType: int64"]) == ""


def test_followup_gate_prints_no_fences_and_fencing_alone_is_no_change(pair):  # noqa: F811
    models = [str(f.parent / "R.SemanticModel" / "definition") for f in pair]
    change(pair[1], "measure Orders = COUNTROWS(Sales)", "measure Orders = ```\n\t\t\tCOUNTROWS(Sales)\n\t\t\t```")
    assert not reach.reach(pair[0], models[0], pair[1], models[1])["formulas"]
    change(pair[1], "\t\t\tCOUNTROWS(Sales)", "\t\t\tCOUNTROWS(Sales) + 1")
    [row] = reach.changed_formulas(reach.reach(pair[0], models[0], pair[1], models[1]), pair[1])
    assert "```" not in row["was"] + row["now"] and "COUNTROWS(Sales) + 1" in row["now"]
    # Backticks inside a text of the formula are part of it.
    assert reach._clean("```", ["SUM(x)", "```", "targetExpression = ```", "5", "```", 'x = "```"']) == 'SUM(x)\ntargetExpression =\n5\nx = "```"'
