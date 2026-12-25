"""Where a number comes from (`check --about`)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_check import visual
from tests.test_reach import change, number, of, pages, report  # noqa: F401 - the fixture
from vqs import trail
from vqs.check import _model, sheet
from vqs.cli import main
from vqs.data.tmdl import extract_objects
from vqs.mcp.server import _dispatch


def show(folder: Path, page: str, *visuals: dict) -> None:
    """Puts more visuals on a page."""
    for i, doc in enumerate(visuals):
        place = folder / "definition" / "pages" / pages(folder)[page] / "visuals" / f"more{i}"
        place.mkdir(parents=True)
        (place / "visual.json").write_text(json.dumps({"name": f"more{i}", **doc}), encoding="utf-8")


def add(folder: Path, text: str, file: str = "tables/Sales.tmdl") -> None:
    path = folder.parent / "R.SemanticModel" / "definition" / file
    before = path.read_text(encoding="utf-8")
    path.write_text(before.replace("\tmeasure Orders", f"{text}\n\n\tmeasure Orders") if file.endswith("Sales.tmdl") else before + text, encoding="utf-8")


def test_a_number_is_followed_to_its_data(report):  # noqa: F811
    text = trail.about(report, ["turnover"])  # the name readers see, in any case
    assert "PAGE Overview" in text and "PAGE Areas" in text and "PAGE Orders" not in text and "READERS CANNOT SEE: shows only Year = 2014" in text and "- slicer" in text
    for line in ("Net Sales = CALCULATE([gross]", "Gross = Money.Clean(", "Money.Clean = ( x : NUMERIC ) => ROUND",
                 'the query keeps only rows where [Status] <> "Cancelled" and [Path] <> "..."', "Sales[Area] → Region[Name], SWITCHED OFF",
                 'readers in role North see only Region where Region[Name] = "North"'):
        assert line in text, line
    assert "secret" not in text and "private" not in text and "Orders" not in text and "lineageTag" not in text


def test_a_page_a_title_and_a_formula_nobody_shows_directly(report):  # noqa: F811
    assert "PAGE Orders" in (text := trail.about(report, ["Orders"])) and "Orders = COUNTROWS(Sales)" in text and "Net Sales" not in text
    assert "NO RELATIONSHIP connects Loose" in trail.about(report, ["Sales by kind"])
    assert "NO RELATIONSHIP" not in trail.about(report, ["Overview"])
    sales = report.parent / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl"
    text = sales.read_text(encoding="utf-8")
    for formula, warned in (("COUNTROWS(Sales) + MAX(Loose[Kind])", False), ("SUMX(Sales, 1) + MAX([Kind])", False), ("SELECTEDVALUE(Choice[Choice])", False), ("SUM([Amount])", True)):
        sales.write_text(text.replace('CALCULATE([gross], Region[Name] <> "Test")', formula), encoding="utf-8")
        assert ("NO RELATIONSHIP" in trail.about(report, ["Sales by kind"])) is warned, formula
    sales.write_text(text, encoding="utf-8")
    found = trail.about(report, ["Gross"])
    assert "PAGE Overview" in found and "PAGE Areas" in found and "Net Sales = " not in found.split("FORMULAS THAT USE IT")[0]


def test_pages_opened_another_way_are_followed_too(report):  # noqa: F811
    page = report / "definition" / "pages" / pages(report)["Areas"] / "page.json"
    for more, said in (({"type": "Drillthrough"}, "Areas (drill-through"), ({"type": "Tooltip"}, "Areas (shown when pointing"), ({"visibility": "HiddenInViewMode"}, "Areas (hidden)")):
        page.write_text(json.dumps({**json.loads(page.read_text(encoding="utf-8")), "type": None, "pageBinding": {}, **more}), encoding="utf-8")
        assert f"PAGE {said}" in trail.about(report, ["Net Sales"])
        assert "Areas" not in sheet(report)  # the question about the whole report leaves them out, as before


def test_a_drill_through_page_names_the_value_it_is_opened_for(report):  # noqa: F811
    page = report / "definition" / "pages" / pages(report)["Areas"] / "page.json"
    before = json.loads(page.read_text(encoding="utf-8"))
    page.write_text(json.dumps({**before, "pageBinding": {"type": "Drillthrough", "parameters": [{"fieldExpr": of("Region", "Name")["field"]}]}}), encoding="utf-8")
    text = trail.about(report, ["Net Sales"])
    assert "opened from another page for one selected Name)" in text and "Sales[Area] → Region[Name]" in text
    page.write_text(json.dumps({**before, "pageBinding": {"type": "Drillthrough", "parameters": 7}}), encoding="utf-8")
    assert main(["check", str(report), "--about", "Net Sales"]) == 2


def test_a_role_works_only_through_relationships_that_carry_it(report):  # noqa: F811
    def rule(name: str = "Orders") -> str:  # counts Sales, the role is on Region
        return next((line.split('"North"')[1] for line in trail.about(report, [name]).splitlines() if "readers in role North see only Region" in line), "not told")

    links = "relationships.tmdl"
    assert rule() == "not told"  # the relationship is switched off
    assert rule("Net Sales") == ""  # its formula uses Region itself
    show(report, "Orders", visual("barChart", [of("Region", "Name"), number("Orders")], title="By region"))
    cut = " (no relationship takes this rule to the number)"
    assert rule() == cut
    change(report, "\tisActive: false\n", "", links)
    assert rule() == " (through a relationship)"
    change(report, "fromColumn: Sales.Area\n\ttoColumn: Region.Name", "securityFilteringBehavior: none\n\tfromColumn: Sales.Area\n\ttoColumn: Region.Name", links)
    assert rule() == cut
    # The other way round only when the relationship says so for roles, not just for filters.
    change(report, "securityFilteringBehavior: none\n\tfromColumn: Sales.Area\n\ttoColumn: Region.Name", "crossFilteringBehavior: bothDirections\n\tfromColumn: Region.Name\n\ttoColumn: Sales.Area", links)
    assert rule() == cut
    change(report, "crossFilteringBehavior: bothDirections\n\tfromColumn: Region.Name", "crossFilteringBehavior: bothDirections\n\tsecurityFilteringBehavior: bothDirections\n\tfromColumn: Region.Name", links)
    assert rule() == " (through a relationship)"


def test_a_chart_split_by_a_table_no_filter_comes_from(report):  # noqa: F811
    show(report, "Orders", visual("barChart", [of("Region", "Name"), number("Orders")], title="By region"))
    assert "NO RELATIONSHIP connects Region" in trail.about(report, ["By region"])  # every bar shows the same number in Power BI
    # The same with a detour through another table, which no filter takes.
    add(report, "\nrelationship r4\n\tfromColumn: Loose.Area\n\ttoColumn: Region.Name\n\nrelationship r5\n\tfromColumn: Loose.Day\n\ttoColumn: Dates.Day\n", "relationships.tmdl")
    assert "NO FILTER runs from Region" in trail.about(report, ["By region"])
    change(report, "COUNTROWS(Sales)", "CALCULATE(COUNTROWS(Sales), USERELATIONSHIP(Sales[Area], Region[Name]))")
    assert "NO RELATIONSHIP" not in trail.about(report, ["By region"])


def test_a_long_answer_keeps_its_formulas(report):  # noqa: F811
    whole = trail.about(report, ["Net Sales"])
    _, formulas = whole.split("\n\nFORMULAS\n")
    short = trail.about(report, ["Net Sales"], limit=len(whole) - 100)
    assert short.count("CUT HERE") == 1 and short.endswith(formulas) and len(short) < len(whole)
    assert trail.about(report, ["Net Sales", "Orders"], limit=400).count("CUT HERE") >= 2


def test_hidden_columns_are_no_row_filter(report):  # noqa: F811
    add(report, "\n\ttablePermission Sales\n\t\tcolumnPermission Amount\n\t\t\tmetadataPermission: none\n\t\tcolumnPermission Area = none\n\t\tcolumnPermission Day = read\n", "roles/North.tmdl")
    text = trail.about(report, ["Net Sales"])
    assert "readers in role North cannot see Sales[Amount], Sales[Area]\n" in text + "\n" and "see only Sales" not in text


def test_a_slicer_that_does_not_reach_a_visual(report):  # noqa: F811
    page = report / "definition" / "pages" / pages(report)["Overview"] / "page.json"
    names = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(page.parent.glob("visuals/*/visual.json"))]
    ids = {d["visual"]["visualType"]: d.get("name") for d in names}
    page.write_text(json.dumps({**json.loads(page.read_text(encoding="utf-8")), "visualInteractions": [
        {"source": ids["slicer"], "target": ids["card"], "type": "NoFilter"}]}), encoding="utf-8")
    assert ids["slicer"] and "THIS SLICER DOES NOT CHANGE IT" in trail.about(report, ["Turnover"])


def test_an_incomplete_report_is_refused(report, capsys):  # noqa: F811
    (report / "definition" / "report.json").unlink()
    assert main(["check", str(report), "--about", "Turnover"]) == 2 and capsys.readouterr().out == "blocked: the report is incomplete, report.json is missing\n"


def test_an_unknown_name_is_refused_with_close_names(report, capsys):  # noqa: F811
    assert main(["check", str(report), "--about", "Turnovr"]) == 2 and "Turnover" in capsys.readouterr().out
    assert main(["check", str(report), "--about", "Turnover", "--about", "Orders"]) == 0 and capsys.readouterr().out.count("ABOUT “") == 2
    assert _dispatch("vqs_check", {"report_dir": str(report), "about": ["nothing like it"]})["verdict"] == "blocked"
    assert "Net Sales = " in _dispatch("vqs_check", {"report_dir": str(report), "about": ["Turnover"]})["about"]


def test_formulas_written_in_the_report_and_an_older_model_file(report):  # noqa: F811
    (report / "definition" / "reportExtensions.json").write_text(json.dumps({"entities": [{"name": "Sales", "measures": [
        {"name": "Orders", "expression": "[Net Sales] * 2"}]}, 7]}), encoding="utf-8")
    assert "Orders = [Net Sales] * 2" in trail.about(report, ["Orders"])
    model = report.parent / "R.SemanticModel"
    shutil.rmtree(model / "definition")
    model.joinpath("model.bim").write_text(json.dumps({"model": {
        "tables": [{"name": "Sales", "measures": [{"name": "Net Sales", "expression": ["SUM(", "Sales[Amount])"]}], "columns": [{"name": "Amount"}],
                    "partitions": [{"name": "p", "source": {"type": "m", "expression": "Csv.Document(\"C:\\\\x.csv\")"}}]}],
        "relationships": [{"name": "r", "fromTable": "Sales", "fromColumn": "Day", "toTable": "Dates", "toColumn": "Day"}]}}), encoding="utf-8")
    text = trail.about(report, ["Turnover"])
    assert "Net Sales = SUM( Sales[Amount])" in text and "Sales: loaded from a text file" in text and "x.csv" not in text


@pytest.mark.parametrize("broken", ["", "table", "table T\n\tmeasure", "table T\n\tmeasure X = ```\n\t\t1", "\x00\x01"])
def test_a_damaged_model_never_crashes(report, broken):  # noqa: F811
    (report.parent / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl").write_text(broken, encoding="utf-8")
    text = trail.about(report, ["Overview"])
    assert "judge measures by their names only" in text and "Net Sales = " not in text


# Each of these was missing from the first version, see "Unreleased" in CHANGELOG.md.

def test_visuals_that_show_it_inside_another_formula(report):  # noqa: F811
    add(report, "\tmeasure Gap = [Net Sales] - 5\n\n\tmeasure Words = \"Gap: \" & [Gap]")
    show(report, "Orders", visual("card", [number("Words")], title="In words"))
    text = trail.about(report, ["Turnover"])
    orders = text.split("PAGE Orders")[1].split("FORMULAS")[0]
    assert "“In words”" in orders and "shows it through Words" in orders and "Orders (measure)" not in orders
    using = text.split("FORMULAS THAT USE IT")[1]
    assert "Words = " in using and "Gap = [Net Sales] - 5" in using


def test_formulas_named_only_inside_a_function(report):  # noqa: F811
    add(report, "\nfunction Pick = () => IF(TRUE, [Orders])\n", "functions.tmdl")
    change(report, "COUNTROWS(Sales)", "COUNTROWS(Dates)")
    change(report, 'CALCULATE([gross], Region[Name] <> "Test")', "Pick()")
    text = trail.about(report, ["Turnover"])
    assert "Orders = COUNTROWS(Dates)" in text and "\n  Dates: " in text and "\n  Sales: " not in text


def test_the_tables_in_between_and_the_direction_of_a_filter(report):  # noqa: F811
    (report.parent / "R.SemanticModel" / "definition" / "tables" / "Zones.tmdl").write_text("table Zones\n\tcolumn Zone\n", encoding="utf-8")
    add(report, "\nrelationship r3\n\tfromColumn: Region.Zone\n\ttoColumn: Zones.Zone\n", "relationships.tmdl")
    show(report, "Orders", visual("slicer", [of("Zones", "Zone")], x=500), visual("slicer", [of("Loose", "Kind")], x=700))
    text = trail.about(report, ["Orders"])
    assert "Region[Zone] → Zones[Zone]" in text and "Sales[Area] → Region[Name], SWITCHED OFF" in text
    assert text.count("DOES NOT CHANGE THESE NUMBERS: no relationship") == 2  # Zones only through a relationship that is switched off
    change(report, "\tisActive: false\n", "", "relationships.tmdl")
    text = trail.about(report, ["Orders"])
    assert text.count("DOES NOT CHANGE THESE NUMBERS: no relationship") == 1 and "PROBABLY" not in text
    show(report, "Overview", visual("table", [of("Loose", "Kind"), number("Orders")], x=900), visual("slicer", [of("Loose", "Kind")], x=700))
    assert "DOES NOT CHANGE" not in trail.about(report, ["Orders"]).split("PAGE Overview")[1].split("PAGE ")[0]  # it takes rows away
    add(report, "\tmeasure Keep = IF(SELECTEDVALUE(Loose[Kind]) = \"a\", 1)")
    path = next(f for f in report.glob("definition/pages/*/visuals/*/visual.json") if '"card"' in (t := f.read_text(encoding="utf-8")) and "Orders" in t)
    before = path.read_text(encoding="utf-8")
    path.write_text(json.dumps({**json.loads(before), "filterConfig": {"filters": [{"name": "f", "field": number("Keep")["field"]}]}}), encoding="utf-8")
    text = trail.about(report, ["Orders"])  # the slicer decides whether the card shows anything
    assert "DOES NOT CHANGE" not in text and "Keep = IF(" in text
    path.write_text(before, encoding="utf-8")
    # Filters run from the "to" side: a slicer on the detail table does not change a count of the other one.
    change(report, "COUNTROWS(Sales)", "COUNTROWS(Zones)")
    show(report, "Areas", visual("card", [number("Orders")]))
    (report / "definition" / "pages" / pages(report)["Areas"] / "visuals" / "s").mkdir()
    (report / "definition" / "pages" / pages(report)["Areas"] / "visuals" / "s" / "visual.json").write_text(json.dumps({"name": "s", **visual("slicer", [of("Region", "Name")], x=500)}), encoding="utf-8")
    assert "PROBABLY DOES NOT CHANGE THESE NUMBERS" in trail.about(report, ["Orders"]).split("PAGE Areas")[1]


def test_a_hidden_slicer_only_when_a_button_can_show_it(report):  # noqa: F811
    show(report, "Orders", {**visual("slicer", [of("Dates", "Day")], x=500), "isHidden": True})
    assert "slicer" not in trail.about(report, ["Orders"])
    marks = report / "definition" / "bookmarks"
    marks.mkdir()
    (marks / "a.bookmark.json").write_text(json.dumps({"explorationState": {"sections": {"p": {"visualContainers": {"more0": {}}}}}}), encoding="utf-8")
    assert "(hidden until a button shows it)" in trail.about(report, ["Orders"])
    assert "slicer" not in sheet(report).split("PAGE Orders")[1].split("PAGE ")[0]


def test_the_same_formula_under_another_name_and_a_page_with_its_name(report):  # noqa: F811
    add(report, "\tmeasure Turnover = 1")  # what readers see as “Turnover” on one page is Net Sales
    assert "PAGE Areas" in trail.about(report, ["Turnover"])
    change(report, "measure Turnover = 1", "measure Areas = [Gross]")
    show(report, "Orders", visual("card", [number("Areas")], title="Elsewhere"))
    text = trail.about(report, ["Areas"])
    assert "“Sales by kind”" in text and "“Elsewhere”" in text


def test_pages_that_are_the_same_are_told_once(report):  # noqa: F811
    first = report / "definition" / "pages" / pages(report)["Orders"]
    shutil.copytree(first, first.with_name("copy"))
    doc = json.loads((first / "page.json").read_text(encoding="utf-8"))
    (first.with_name("copy") / "page.json").write_text(json.dumps({**doc, "name": "copy", "displayName": "Orders 2"}), encoding="utf-8")
    text = trail.about(report, ["A clear title"])
    assert text.count("Orders (measure)") == 1 and "exactly the same on: Orders" in text


def test_every_kind_of_field_is_read(report):  # noqa: F811
    add(report, "\tmeasure 'Two  Spaces' = 1\n\n\tmeasure Uses = [Two  Spaces] + 1\n\n\tmeasure 'Uses ' = \"a label\"\n\n\tmeasure More = [Uses] + 1")
    net, group = number("Net Sales")["field"], of("Region", "Name")["field"]["Column"]
    show(report, "Orders", visual("pivotTable", [
        {"field": {"Arithmetic": {"Left": net, "Right": {"ScopedEval": {"Expression": net}}, "Operator": 3}}, "nativeQueryRef": "%GT"},
        {"field": {"SparklineData": {"Measure": number("Gross")["field"], "Groupings": []}}, "nativeQueryRef": "Trend"},
        {"field": {"GroupRef": {**group, "Property": "Name (groups)", "GroupedColumns": []}}},
        {"field": {"NativeVisualCalculation": {"Language": "dax", "Expression": "[Net Sales] - 1", "Name": "Less"}}, "nativeQueryRef": "Less"}, number("Uses")], title="All kinds"))
    text = trail.about(report, ["All kinds"])
    for part in ("Net Sales SHOWN AS “%GT”", "Gross SHOWN AS “Trend”", "Name (groups)", "Less (calculated in the visual: [Net Sales] - 1)", "Two Spaces = 1"):
        assert part in text or part.replace("Two Spaces", "Two  Spaces") in text, part
    show(report, "Areas", visual("card", [number("More")], title="One more"))
    assert "“One more”" in trail.about(report, ["Two  Spaces"])


@pytest.mark.parametrize("dax", [
    '"He said ""yes"""', '"""" & [Gross] & """"',  # three quotes in a row are a quotation mark in a text
    '\n\t\t\t"<style>\n\t\t\tcolor: red; --ink: 1; } </style> http://x" & [Gross]',  # looks like a property and like comments
])
def test_a_text_inside_a_formula_loses_nothing(report, dax):  # noqa: F811
    add(report, f"\tmeasure Quoted = {dax}\n\t\tformatString: 0")
    assert {"Quoted", "Orders", "Net Sales"} <= extract_objects((report.parent / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl").read_text(encoding="utf-8"))["tables"]["Sales"]["measures"].keys()
    formulas = _model(report.parent / "R.SemanticModel" / "definition", report)[0]
    assert formulas["Orders"] == "COUNTROWS(Sales)" and formulas["Quoted"] == " ".join(dax.split()) and "formatString" not in formulas["Quoted"]
