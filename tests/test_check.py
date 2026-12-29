"""`vqs check`: every rule fires on its case, and stays silent on the look-alike next to it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from vqs.check import RULES, check, question, render_text, sheet


def lit(value: str) -> dict:
    return {"expr": {"Literal": {"Value": value}}}


def column(name: str, function: int | None = None, shown: str | None = None) -> dict:
    field = {"Column": {"Expression": {"SourceRef": {"Entity": "T"}}, "Property": name}}
    if function is not None:
        field = {"Aggregation": {"Expression": field, "Function": function}}
    return {"field": field, "queryRef": f"T.{name}", "nativeQueryRef": shown or name}


def visual(kind: str = "barChart", fields=(), title: str | None = "A clear title", x: int = 0, y: int = 0, **objects) -> dict:
    container = {} if title is None else {"title": [{"properties": {"show": lit("true"), "text": lit(f"'{title}'")}}]}
    if title == "":
        container = {"title": [{"properties": {"show": lit("false")}}]}
    return {"position": {"x": x, "y": y, "z": 0, "width": 200, "height": 200},
            "visual": {"visualType": kind, "query": {"queryState": {"Y": {"projections": list(fields)}}},
                       "objects": {k: [{"properties": v}] for k, v in objects.items()}, "visualContainerObjects": container}}


def hidden(name: str, *values: str, negated: bool = False, shown: bool = False) -> dict:
    condition = {"In": {"Expressions": [column(name)["field"]], "Values": [[{"Literal": {"Value": v}}] for v in values]}}
    return {"filterConfig": {"filters": [{"field": column(name)["field"], "isHiddenInViewMode": not shown, "filter": {
        "Version": 2, "Where": [{"Condition": {"Not": {"Expression": condition}} if negated else condition}]}}]}}


@pytest.fixture
def report(tmp_path):
    def build(*visuals: dict, page: dict | None = None, name: str = "Overview", root: dict | None = None, more: tuple[str, ...] = ()) -> dict:
        folder = tmp_path / f"r{len(list(tmp_path.iterdir()))}" / "R.Report"
        base = folder / "definition"
        for n, title in enumerate((name, *more)):
            (base / "pages" / f"p{n}").mkdir(parents=True)
            (base / "pages" / f"p{n}" / "page.json").write_text(json.dumps(
                {"name": f"p{n}", "displayName": title, "width": 1280, "height": 720, **((page or {}) if n == 0 else {})}), encoding="utf-8")
        (base / "report.json").write_text(json.dumps(root or {}), encoding="utf-8")
        for n, doc in enumerate(visuals):
            place = base / "pages" / "p0" / "visuals" / f"v{n}"
            place.mkdir(parents=True)
            (place / "visual.json").write_text(json.dumps({"name": f"v{n}", **doc}), encoding="utf-8")
        result = check(folder)
        assert result["verdict"] != "blocked", result
        return {f["rule"]: f["where"] for f in result["findings"]}
    return build


SALES = column("Sales")


def test_hidden_filters(report):
    assert report(page=hidden("Year", "2014L")) == {"hidden_filter": ["Overview: only Year = 2014"]}
    assert report(root=hidden("Month", "'Dec'", negated=True)) == {"hidden_filter": ["All pages: without Month = Dec"]}
    pane = {"objects": {"outspacePane": [{"properties": {"visible": lit("false")}}]}}
    assert "hidden_filter" in report(page=hidden("Year", "2014L", shown=True), root=pane)
    assert report(page=hidden("Year", "2014L", shown=True)) == {}  # readers can see it
    assert report(page=hidden("Year", "2014L"), name="Results 2014") == {}  # the page says it
    note = {"position": {}, "visual": {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [
        {"textRuns": [{"value": "Figures for the year "}, {"value": "2014 only"}]}]}}]}}}
    assert report(note, page=hidden("Year", "2014L")) == {}
    assert report(page=hidden("Is Current", "true")) == {} and report(page=hidden("Name", "null", negated=True)) == {}


def test_numbers_that_mean_nothing(report):
    assert report(visual("card", [column("Customer ID", 0)])) == {"adds_up_ids": ["Overview: “A clear title” adds up Customer ID"]}
    assert report(visual("card", [column("Customer ID", 5)])) == {} and report(visual("card", [column("Paid", 0)])) == {}
    assert "adds_up_rates" in report(visual("card", [column("Margin %", 0)]))
    assert report(visual("barChart", [column("Margin %", 0)])) == {}  # one bar per category can be fine
    assert "bars_not_from_zero" in report(visual("columnChart", [SALES], valueAxis={"start": lit("80D")}))
    assert report(visual("columnChart", [SALES], valueAxis={"start": lit("0D")})) == {}
    assert report(visual("lineChart", [SALES], valueAxis={"start": lit("80D")})) == {}


def test_titles(report):
    region, product = column("Region"), column("Product Category")
    wrong = visual("barChart", [region, SALES], "Sales by Product Category")
    assert "title_names_other_field" in report(wrong, visual("barChart", [product, SALES], "Range", x=300))
    assert report(wrong) == {}  # nothing in the report is called that, so it may just be another word
    assert report(visual("barChart", [column("Product Category Name"), SALES], "Sales by Product Category"), visual("table", [product], "x", x=300)) == {}
    twins = [visual("barChart", [region], "Sales"), visual("barChart", [product], "Sales", x=300)]
    assert report(*twins) == {"same_title": ["Overview: 2 × “Sales”"]}
    twins[1]["position"]["x"] = 0
    assert report(*twins) == {}  # one on top of the other: a button switches them
    assert "no_title" in report(visual("pieChart", [SALES], ""))
    assert report(visual("pieChart", [SALES], "", y=40), {"position": {"x": 0, "y": 0, "width": 200, "height": 35},
                                                         "visual": {"visualType": "textbox"}}) == {}


def test_names(report):
    assert report(visual("tableEx", [column("cust_nm")])) == {"technical_name": ["Overview: cust_nm"]}
    assert "technical_name" in report(visual("barChart", [column("Qty", 0, "Sum of Qty")], None))
    assert report(visual("barChart", [column("cust_nm")], "Customers")) == {}
    assert report(name="Page 1", more=("Details",)) == {"default_page_name": ["Page 1"]}
    assert report(name="Page 1") == {}


def test_the_text_is_for_people_and_ranked(tmp_path):
    rows = [{"rule": r, "problem": RULES[r][0], "count": 9, "where": ["Page: x"], "fix": RULES[r][1]} for r in RULES]
    text = render_text({"verdict": "needs_review", "report": "a/Sales.pbix", "pages": 2, "findings": rows, "note": "n"})
    assert text.startswith("Sales.pbix: 2 pages, 14 things readers may trip over, the worst 5 first\n\n1. A chart repeats the same number")
    assert "and 8 more" in text and "\nAlso: " in text and not any(rule in text for rule in RULES if "_" in rule)
    (tmp_path / "R.Report" / "definition" / "pages").mkdir(parents=True)
    assert check(tmp_path / "R.Report")["verdict"] == "blocked" and check(Path("nowhere"))["verdict"] == "blocked"


def _project(tmp_path: Path, pages: dict[str, dict], visuals: dict[str, list[dict]]) -> Path:
    folder = tmp_path / "S.Report"
    for page, doc in pages.items():
        (folder / "definition" / "pages" / page).mkdir(parents=True)
        (folder / "definition" / "pages" / page / "page.json").write_text(json.dumps({"name": page, "displayName": page, **doc}), encoding="utf-8")
        for n, one in enumerate(visuals.get(page, [])):
            place = folder / "definition" / "pages" / page / "visuals" / f"v{n}"
            place.mkdir(parents=True)
            (place / "visual.json").write_text(json.dumps({"name": f"v{n}", **one}), encoding="utf-8")
    (folder / "definition" / "report.json").write_text("{}", encoding="utf-8")
    return folder


def test_the_sheet_tells_what_readers_cannot_see(tmp_path):
    renamed = {**column("Pipeline"), "displayName": "Won last year"}
    chart = visual("lineChart", [renamed, column("Discount", 0, "Discount %")], title="Trend", valueAxis={"logAxisScale": lit("true"), "titleText": lit("'Revenue'")})
    chart["visual"]["query"]["sortDefinition"] = {"sort": [{"field": renamed["field"], "direction": "Descending"}]}
    text = sheet(_project(tmp_path, {"Overview": hidden("Year", "2014L")}, {"Overview": [chart]}))
    for part in ("READERS CANNOT SEE: shows only Year = 2014", "Pipeline SHOWN AS “Won last year”", "sum of Discount SHOWN AS “Discount %”",
                 "LOGARITHMIC", "is labelled Revenue", "sorted by Pipeline descending", "title “Trend”"):
        assert part in text, text


def test_the_sheet_tells_a_saved_slicer_choice(tmp_path):
    chosen = hidden("Region", "'Europe'")["filterConfig"]["filters"][0]["filter"]
    slicer = visual("slicer", [column("Region")], general={"filter": {"filter": chosen}})
    assert "OPENS WITH A CHOICE ALREADY MADE: shows only Region = Europe" in sheet(_project(tmp_path, {"Overview": {}}, {"Overview": [slicer]}))


def test_the_question_says_when_it_is_cut(tmp_path):
    folder = _project(tmp_path, {"Overview": {}}, {"Overview": [visual("barChart", [SALES])] * 9})
    assert "CUT HERE" in question(folder, limit=200) and "CUT HERE" not in question(folder)


def test_hidden_pages_count_only_when_a_button_leads_there(tmp_path):
    button = {"visual": {"visualType": "actionButton", "visualContainerObjects": {"visualLink": [{"properties": {
        "show": lit("true"), "type": lit("'PageNavigation'"), "navigationSection": lit("'Detail'")}}]}}}
    pages = {"Overview": {}, "Detail": {"visibility": "HiddenInViewMode"}, "Draft": {"visibility": "HiddenInViewMode"}}
    folder = _project(tmp_path, pages, {"Overview": [button], "Detail": [visual("barChart", [SALES])], "Draft": [visual("barChart", [SALES])]})
    text = sheet(folder)
    assert "PAGE Detail" in text and "PAGE Draft" not in text
    assert check(folder)["pages"] == 2


def test_the_sheet_quotes_formulas_and_admits_when_it_cannot(tmp_path):
    measure = {"field": {"Measure": {"Expression": {"SourceRef": {"Entity": "T"}}, "Property": "Goal"}}, "queryRef": "T.Goal"}
    folder = _project(tmp_path, {"Overview": {}}, {"Overview": [visual("card", [measure])]})
    assert "not readable here" in sheet(folder)
    model = tmp_path / "S.SemanticModel" / "definition" / "tables"
    model.mkdir(parents=True)
    (model / "T.tmdl").write_text("table T\n\tmeasure Goal = [Won] * 0.6\n\tmeasure Won = SUM(T[Sales])\n\tmeasure Unused = 1\n", encoding="utf-8")
    (folder / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../S.SemanticModel"}}}), encoding="utf-8")
    text = sheet(folder)
    assert "Goal = [Won] * 0.6" in text and "Won = SUM(T[Sales])" in text and "Unused" not in text


@pytest.mark.parametrize("broken", ["[]", '{"visual": {"visualType": "pageNavigator", "objects": {"pages": [7, {"selector": 3}]}}}',
                                    '{"visual": {"objects": {"valueAxis": 5}}, "filterConfig": {"filters": [{"filter": {"Where": 3, "From": 2}, "type": "TopN"}, 4]}}'])
def test_malformed_input_never_crashes(tmp_path, broken):
    folder = _project(tmp_path, {"Overview": {}}, {"Overview": [visual("card", [SALES])]})
    (folder / "definition" / "pages" / "Overview" / "visuals" / "v0" / "visual.json").write_text(broken, encoding="utf-8")
    if check(folder)["verdict"] != "blocked":
        sheet(folder)


def on(role: str, *fields: dict) -> dict:
    return {role: {"projections": list(fields)}}


def chart(kind: str, filters: dict | None = None, title: str = "A clear title", sort: str | None = None, axis: dict | None = None, **roles) -> dict:
    doc = visual(kind, [], title, **({"valueAxis": axis} if axis else {}))
    doc["visual"]["query"]["queryState"] = {k: v for role, field in roles.items() for k, v in on(role, field).items()}
    if sort:
        doc["visual"]["query"]["sortDefinition"] = {"sort": [{"field": column(sort)["field"], "direction": "Ascending"}]}
    return {**doc, **(filters or {})}


def top(count: int) -> dict:
    query = {"Top": count, "OrderBy": [{"Direction": 2, "Expression": column("Sales", 0)["field"]}]}
    return {"filterConfig": {"filters": [{"field": column("Region")["field"], "type": "TopN", "filter": {
        "From": [{"Expression": {"Subquery": {"Query": {"Select": [column("Region")["field"]], **query}}}}], "Where": []}}]}}


def test_only_the_top_few(report):
    bars = {"Category": column("Region"), "Y": SALES}
    assert "only_the_top" in report(chart("barChart", top(5), "Sales by region", **bars))
    for title in ("Top 5 regions", "TopN by region", "Our 5 regions", "Largest regions"):
        assert "only_the_top" not in report(chart("barChart", top(5), title, **bars)), title
    assert "only_the_top" not in report(chart("card", top(1), "Region of the month", **bars))


def test_a_logarithmic_axis(report):
    line = {"Category": column("Date"), "Y": column("Sales", 0)}
    assert "log_axis" in report(chart("lineChart", axis={"logAxisScale": lit("true")}, **line))
    assert not report(chart("lineChart", axis={"logAxisScale": lit("true")}, title="Cases, logarithmic", **line))
    assert not report(chart("lineChart", axis={"logAxisScale": lit("false")}, **line))


def test_parts_of_a_whole_made_of_rates(report):
    parts = {"Category": column("Region"), "Series": column("Status")}
    assert "parts_of_rates" in report(chart("pieChart", Y=column("Price", 1), **parts))
    assert "parts_of_rates" in report(chart("columnChart", Y=column("Margin %", 0), **parts))
    assert "parts_of_rates" not in report(chart("clusteredColumnChart", Y=column("Margin %", 0), **parts))
    assert "parts_of_rates" not in report(chart("pieChart", Y=column("Share %", 0), **parts))
    assert "parts_of_rates" not in report(chart("columnChart", Y=column("Memory MB", 1), **parts))


def test_a_slicer_nobody_can_see(tmp_path, report):
    def slicer(**more) -> dict:
        chosen = hidden("Device", "'Phone'")["filterConfig"]["filters"][0]["filter"]
        return {**visual("slicer", [column("Device")], general={"filter": {"filter": chosen}}), **more}
    assert report(slicer(isHidden=True)) == {"hidden_filter": ["Overview: only Device = Phone"]}
    for _ in range(2):  # the choice must not pile up in a server that stays open
        assert sheet(next(tmp_path.glob("r0/*.Report"))).count("Device = Phone") == 1
    for plumbing in ("'n/a'", "'Not defined'", "'_Total'"):
        assert not report(page=hidden("Region", plumbing, negated=True)), plumbing
    assert not report(slicer())
    assert not report(slicer(isHidden=True), slicer())  # the same choice is in sight
    assert not report(slicer(isHidden=True), page={"visualInteractions": [{"source": "v0", "target": "v1", "type": "NoFilter"}]})
    folder = next(tmp_path.glob("r0/*.Report"))
    (folder / "definition" / "bookmarks").mkdir()
    (folder / "definition" / "bookmarks" / "b.bookmark.json").write_text('{"v0": "shown by a button"}', encoding="utf-8")
    assert check(folder)["verdict"] == "pass"


def test_weekdays_out_of_order(tmp_path):
    from vqs.check import _find

    def build(name: str, prop: str, sort: str | None = None) -> dict:
        folder, model = tmp_path / name / "R.Report", tmp_path / name / "R.SemanticModel"
        place = folder / "definition" / "pages" / "p" / "visuals" / "v"
        place.mkdir(parents=True)
        (place.parents[1] / "page.json").write_text('{"name": "p", "displayName": "Overview"}', encoding="utf-8")
        (folder / "definition" / "report.json").write_text("{}", encoding="utf-8")
        (place / "visual.json").write_text(json.dumps(chart("columnChart", sort=sort, Category=column("Weekday Name"), Y=SALES)), encoding="utf-8")
        (model / "definition" / "tables").mkdir(parents=True)
        (model / "definition" / "tables" / "T.tmdl").write_text(f"table T\n\n\tcolumn 'Weekday Name'\n\t\tdataType: string\n{prop}\n", encoding="utf-8")
        return _find(folder, model)[0]
    assert build("a", "")["calendar_order"] == ["Overview: “A clear title” lists Weekday Name"]
    assert not build("b", "\t\tsortByColumn: 'Weekday Number'\n").get("calendar_order")
    assert not build("c", "", sort="Weekday Number").get("calendar_order")


@pytest.mark.parametrize("wrong", [None, 7, "x", [], {"filter": 3}, [{"properties": {"filter": {"filter": []}, "logAxisScale": 5}}]])
def test_wrong_shapes_do_not_crash_the_new_rules(report, wrong):
    doc = chart("slicer", Y=SALES)
    doc["visual"]["objects"] = {"general": wrong, "valueAxis": wrong}
    report({**doc, "isHidden": True}, {**chart("barChart", Y=SALES), "filterConfig": wrong}, page={"visualInteractions": wrong, "filterConfig": wrong})


def by_measure(name: str) -> dict:
    return {"expr": {"Measure": {"Expression": {"SourceRef": {"Entity": "T"}}, "Property": name}}}


def with_model(folder: Path, tables: dict[str, str], links: str = "Sales.Day Dates.Day") -> Path:
    model = folder.parent / "R.SemanticModel" / "definition"
    (model / "tables").mkdir(parents=True)
    for name, body in tables.items():
        (model / "tables" / f"{name}.tmdl").write_text(f"table {name}\n{body}", encoding="utf-8")
    start, _, end = links.partition(" ")
    (model / "relationships.tmdl").write_text(f"relationship r\n\tfromColumn: {start}\n\ttoColumn: {end}\n" if links else "", encoding="utf-8")
    return folder


@pytest.mark.parametrize("dax,links,silent", [
    ("DIVIDE([On Time], SELECTEDVALUE(Goal[Percent], 95))", "Sales.Day Dates.Day", True),
    ("SUM(Goal[Percent])", "Sales.Day Dates.Day", False),  # the table holds figures
    ("CALCULATE([On Time], TREATAS(VALUES(Goal[Percent]), Sales[Day]))", "Sales.Day Dates.Day", False),  # carried over to the data
    ("SELECTEDVALUE(Goal[Percent])", "Sales.Day Goal.Percent", False),  # related to the data
    ("SELECTEDVALUE(Goal[Percent])", "", False)])  # a model without any relationship proves nothing
def test_a_hidden_choice_that_is_only_a_setting(tmp_path, dax, links, silent):
    choice = hidden("Percent", "'95 %'")["filterConfig"]["filters"][0]["filter"]
    choice["From"] = [{"Name": "g", "Entity": "Goal", "Type": 0}]
    folder = _project(tmp_path, {"Overview": {}}, {"Overview": [
        {**visual("slicer", [column("Percent")], general={"filter": {"filter": choice}}), "name": "s", "isHidden": True}, visual("card", [SALES])]})
    with_model(folder, {"Sales": f"\tmeasure Hit = {dax}\n\tcolumn Day\n", "Goal": "\tcolumn Percent\n", "Dates": "\tcolumn Day\n"}, links)
    assert bool(check(folder)["findings"]) is not silent
    # Someone who judges the report still has to know the value.
    assert ("setting READERS CANNOT SEE, used by formulas: Percent = 95 %" if silent else "filter READERS CANNOT SEE: shows only Percent = 95 %") in sheet(folder)


def test_texts_made_by_formulas_are_named_and_count_as_told(tmp_path):
    def build(name: str, dax: str) -> Path:
        title = visual("barChart", [SALES], title=None)
        title["visual"]["visualContainerObjects"] = {"title": [{"properties": {"text": by_measure("Heading")}}],
                                                     "subTitle": [{"properties": {"show": lit("true"), "text": lit("'Darker = more'")}}]}
        shape = visual("shape", title=None, text={"text": by_measure("Header"), "fontColor": {"solid": {"color": lit("'#E8EDF4'")}}, "horizontalAlignment": lit("'center'")})
        card = visual("card", [SALES], value={"fontColor": {"solid": {"color": by_measure("Alarm")}}},
                      referenceLabel={"value": by_measure("Last Year")}, dataPoint={"fill": {"solid": {"color": by_measure("Ink")}}})
        folder = _project(tmp_path / name, {"Overview": hidden("Region", "'North'")}, {"Overview": [title, shape, card]})
        return with_model(folder, {"T": f"\tmeasure Heading = {dax}\n\tmeasure Header = \"Hello\"\n\tmeasure 'Last Year' = 1\n"
                                        "\tmeasure Alarm = IF([Last Year] > 0, \"#FF0000\")\n\tmeasure Ink = \"#14213D\"\n"})
    folder = build("a", '"Sales " & SELECTEDVALUE(T[Region])')
    assert "hidden_filter" not in {f["rule"] for f in check(folder)["findings"]}
    text = sheet(folder)
    for part in ("title written by measure Heading, subtitle “Darker = more”", "text written by measures: Header", "next to the number: Last Year",
                 "colour set by Alarm", 'Header = "Hello"', "Heading = "):
        assert part in text, part
    assert "#E8EDF4" not in text and "center" not in text and "Ink" not in text  # formatting says nothing to a reader
    assert "hidden_filter" in {f["rule"] for f in check(build("b", 'IF(T[Region] = "North", "Sales")'))["findings"]}  # not said to readers


def test_a_long_formula_shows_its_result(tmp_path):
    measure = {"field": by_measure("Long")["expr"], "queryRef": "T.Long"}
    folder = with_model(_project(tmp_path, {"Overview": {}}, {"Overview": [visual("card", [measure])]}),
                        {"T": f"\tmeasure Long = VAR a = 1 {'+ 1 ' * 400} RETURN a * [Rate]\n\tmeasure Rate = 0.5\n"})
    text = sheet(folder)
    assert "RETURN a * [Rate]" in text and "Rate = 0.5" in text and len(text) < 1200


@pytest.mark.parametrize("body", ["", "[]", '{"model": 3}', '{"model": {"tables": {"a": 1}, "relationships": [4]}}', "[" * 200_000, "\x00"])
def test_a_damaged_model_file_is_only_unreadable(tmp_path, body):
    folder = _project(tmp_path, {"Overview": {}}, {"Overview": [visual("card", [{"field": by_measure("Goal")["expr"], "queryRef": "T.Goal"}])]})
    (tmp_path / "S.SemanticModel").mkdir()
    (tmp_path / "S.SemanticModel" / "model.bim").write_text(body, encoding="utf-8")
    assert check(folder)["verdict"] == "pass" and "not readable here" in sheet(folder)
