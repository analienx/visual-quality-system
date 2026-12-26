"""Charts that repeat one number in every row. Each harmless case is one that is found, with a single reason to be fine added."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_check import visual
from tests.test_independent_review import calculated, summed
from tests.test_pbix import write
from tests.test_reach import change, number, of, report  # noqa: F401 - the fixture
from tests.test_trail import add, show
from vqs.check import check

KIND = of("Loose", "Kind")


def found(folder: Path) -> list[str]:
    result = check(folder)
    assert result["verdict"] != "blocked", result
    return [place for f in result["findings"] if f["rule"] == "same_in_every_row" for place in f["where"] if place.startswith("Orders")]


def link(folder: Path, ends: str, *more: str) -> None:
    start, end = ends.split()
    add(folder, f"\nrelationship {start}\n\tfromColumn: {start}\n\ttoColumn: {end}\n" + "".join(f"\t{line}\n" for line in more), "relationships.tmdl")


def table(folder: Path, name: str, text: str) -> None:
    (folder.parent / "R.SemanticModel" / "definition" / "tables" / f"{name}.tmdl").write_text(f"table {name}\n{text}", encoding="utf-8")


@pytest.mark.parametrize(("fields", "text"), [
    ([KIND, number("Orders")], "the same Orders for every Kind"),
    ([KIND, number("Orders"), number("Gross", "Gross sales")], "the same Orders and Gross sales for every Kind"),
    ([KIND, summed("Sales", "Amount")], "the same Amount for every Kind"),
    ([of("Dates", "Day"), KIND, number("Orders")], "the same Orders for every Kind"),
    ([of("Region", "Name"), number("Orders")], "the same Orders for every Name"),  # that relationship is switched off
])
@pytest.mark.parametrize("kind", ["barChart", "pivotTable", "shapeMap"])
def test_a_chart_that_repeats_its_number(report, kind, fields, text):  # noqa: F811
    show(report, "Orders", visual(kind, fields, title="By kind"))
    assert found(report) == [f"Orders: “By kind” shows {text}"]


def test_a_filter_that_only_runs_the_other_way(report):  # noqa: F811
    link(report, "Loose.Kind Sales.Area")
    show(report, "Orders", visual("barChart", [KIND, number("Orders")]))
    assert len(found(report)) == 1


@pytest.mark.parametrize("fine", [
    lambda r: link(r, "Sales.Area Loose.Kind"),
    lambda r: link(r, "Loose.Kind Sales.Area", "crossFilteringBehavior: bothDirections"),
    lambda r: (link(r, "Sales.Area Loose.Kind", "isActive: false"), change(r, "COUNTROWS(Sales)", "CALCULATE(COUNTROWS(Sales), USERELATIONSHIP(Sales[Area], Loose[Kind]))")),
    lambda r: (link(r, "Loose.Kind Sales.Area"), change(r, "COUNTROWS(Sales)", "CALCULATE(COUNTROWS(Sales), CROSSFILTER(Loose[Kind], Sales[Area], BOTH))")),
    lambda r: change(r, "COUNTROWS(Sales)", "COUNTROWS(Sales) * MAX(Loose[Kind])"),  # the formula reads it
    lambda r: change(r, "COUNTROWS(Sales)", "95"),  # one value on purpose
    lambda r: table(r, "Time", "\tcalculationGroup\n\n\t\tcalculationItem Now = CALCULATE(SELECTEDMEASURE(), USERELATIONSHIP(Sales[Area], Region[Name]))\n\n\tcolumn Name\n"),
])
def test_a_number_that_something_connects(report, fine):  # noqa: F811
    show(report, "Orders", visual("barChart", [KIND, number("Orders")]))
    assert found(report)
    fine(report)
    assert not found(report)


def test_a_formula_that_turns_a_filter_around_further_down(report):  # noqa: F811
    link(report, "Loose.Kind Region.Name")
    link(report, "Loose.Kind Sales.Area")
    show(report, "Orders", visual("barChart", [of("Region", "Name"), number("Orders")]))
    assert found(report)  # Region filters Loose, and Loose filters nothing
    change(report, "COUNTROWS(Sales)", "CALCULATE(COUNTROWS(Sales), CROSSFILTER(Loose[Kind], Sales[Area], BOTH))")
    assert not found(report)  # the formula does not name Region


@pytest.mark.parametrize("doc", [
    visual("barChart", [KIND, number("Orders"), number("Kinds")]),  # a flat line next to one that moves can be a target
    visual("barChart", [KIND, number("Kinds"), number("Orders")]),
    visual("bulletChart1443347686880", [KIND, number("Orders")]),  # an add-on may draw anything
    visual("keyDriversVisual", [KIND, number("Orders")]),  # shows influences, not numbers
    visual("barChart", [of("Choice", "Choice"), number("Orders")]),  # readers choose the field
    visual("barChart", [KIND, number("Somewhere else")]),
    visual("barChart", [KIND, summed("Somewhere else", "Amount")]),
    visual("barChart", [KIND, number("Orders"), calculated("[Orders] + INDEX(1)")]),
    visual("barChart", [KIND, number("Orders"), {"field": {"Percentile": {"Expression": KIND["field"], "K": 0.5}}}]),  # a kind of field it does not know
    visual("barChart", [KIND]),
    visual("card", [number("Orders")]),
    {**visual("barChart", [KIND, number("Orders")]), "isHidden": True},
])
def test_charts_it_says_nothing_about(report, doc):  # noqa: F811
    add(report, "\tmeasure Kinds = COUNTROWS(Loose)")
    show(report, "Orders", doc)
    assert not found(report)


def test_what_only_shows_on_pointing_at_a_bar_splits_nothing(report):  # noqa: F811
    doc = visual("barChart", [of("Dates", "Day"), number("Orders")])
    doc["visual"]["query"]["queryState"]["Tooltips"] = {"projections": [KIND]}
    show(report, "Orders", doc)
    assert not found(report)


def test_a_template_shows_its_relationships(report, tmp_path):  # noqa: F811
    show(report, "Orders", visual("barChart", [KIND, number("Orders")]))
    model = {"tables": [{"name": "Sales", "columns": [{"name": "Area"}], "measures": [{"name": "Orders", "expression": "COUNTROWS(Sales)"}]}, {"name": "Loose", "columns": [{"name": "Kind"}]}]}
    link = {"name": "r", "fromTable": "Sales", "fromColumn": "Area", "toTable": "Loose", "toColumn": "Kind"}
    for links, hits in (([], 1), ([link], 0), ([{**link, "isActive": False}], 1)):
        body = json.dumps({"model": {**model, "relationships": links}}).encode("utf-16-le")
        assert len(found(write(tmp_path / f"{len(links)}{hits}.pbit", extra={"DataModelSchema": body}, report=report))) == hits


@pytest.mark.parametrize("damaged", [None, '{"model": 7}', "[" * 200_000, '{"model": {"tables": [7, {"name": "Sales", "columns": 3}], "relationships": [4]}}'])
def test_without_a_readable_data_model_the_other_rules_still_work(report, damaged):  # noqa: F811
    show(report, "Orders", visual("barChart", [KIND, number("Orders")]))
    before = {f["rule"] for f in check(report)["findings"]}
    model = report.parent / "R.SemanticModel"
    shutil.rmtree(model / "definition" if damaged else model)
    if damaged:
        (model / "model.bim").write_text(damaged, encoding="utf-8")
    else:
        (report / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {"byConnection": {"connectionString": "x"}}}), encoding="utf-8")
    assert {f["rule"] for f in check(report)["findings"]} == before - {"same_in_every_row"} != before
