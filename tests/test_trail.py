"""Where a number comes from (`check --about`), and what a changed formula can reach (`gate`, `look`)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_check import _project, by_measure, column, hidden, lit, visual, with_model
from vqs import gate, look, trail
from vqs.check import sheet
from vqs.cli import main
from vqs.mcp.server import _dispatch
from vqs.meaning import compare
from vqs.xray import xray_report

TABLES = {
    "Sales": ("\tmeasure 'Net Sales' = CALCULATE([gross], Region[Name] <> \"Test\")\n\t\tformatString: 0\n\n"
              "\tmeasure Gross = Money.Clean(SUM(Sales[Amount]))\n\n"
              "\tmeasure Orders = COUNTROWS(Sales)\n\n"
              "\tcolumn Amount\n\t\tdataType: double\n\n\tcolumn Day\n\n\tcolumn Area\n\n"
              "\tpartition Sales = m\n\t\tmode: import\n\t\tsource =\n\t\t\t\tlet\n"
              "\t\t\t\t    Source = Sql.Database(\"secret-server.example.com\", \"db\"),\n"
              "\t\t\t\t    Kept = Table.SelectRows(Source, each [Status] <> \"Cancelled\" and [Path] <> \"C:\\private\\x\")\n"
              "\t\t\t\tin\n\t\t\t\t    Kept\n"),
    "Dates": "\tcolumn Day\n",
    "Region": "\tcolumn Name\n",
    "Loose": "\tcolumn Kind\n",
    "Choice": ("\tcolumn Choice\n\n\tpartition Choice = calculated\n\t\tmode: import\n\t\tsource = {(\"Money\", NAMEOF('Sales'[Net Sales]), 0)}\n"),
}


SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
ROOT = {"$schema": f"{SCHEMAS}/report/3.3.0/schema.json", "themeCollection": {"baseTheme": {"name": "CY24SU10"}}}


def of(table: str, name: str) -> dict:
    field = column(name)
    field["field"]["Column"]["Expression"]["SourceRef"]["Entity"] = table
    return field


def number(name: str, shown: str | None = None) -> dict:
    return {"field": by_measure(name)["expr"], "queryRef": f"Sales.{name}", "nativeQueryRef": shown or name}


@pytest.fixture
def report(tmp_path):
    root = tmp_path / "base"
    folder = _project(root, {"Overview": hidden("Year", "2014L"), "Areas": {}, "Orders": {}}, {
        "Overview": [visual("card", [number("Net Sales", "Turnover")]), visual("slicer", [of("Dates", "Day")], x=300)],
        "Areas": [visual("barChart", [of("Loose", "Kind"), number("Net Sales")], title="Sales by kind")],
        "Orders": [visual("card", [number("Orders")])]})
    with_model(folder, TABLES, "Sales.Day Dates.Day")
    model = root / "R.SemanticModel" / "definition"
    (model / "functions.tmdl").write_text("function 'Money.Clean' = ( x : NUMERIC ) => ROUND ( x, 0 )\n\tlineageTag: 1\n", encoding="utf-8")
    links = model / "relationships.tmdl"
    links.write_text(links.read_text(encoding="utf-8") + "\nrelationship r2\n\tisActive: false\n\tfromColumn: Sales.Area\n\ttoColumn: Region.Name\n", encoding="utf-8")
    (model / "roles").mkdir()
    (model / "roles" / "North.tmdl").write_text("role North\n\tmodelPermission: read\n\n\ttablePermission Region = Region[Name] = \"North\"\n", encoding="utf-8")
    (folder / "definition" / "version.json").write_text(json.dumps({"$schema": f"{SCHEMAS}/versionMetadata/1.0.0/schema.json", "version": "2.0.0"}), encoding="utf-8")
    (folder / "definition" / "report.json").write_text(json.dumps(ROOT), encoding="utf-8")
    for page in folder.glob("definition/pages/*/page.json"):
        page.write_text(json.dumps({"$schema": f"{SCHEMAS}/page/2.0.0/schema.json", "width": 1280, "height": 720, **json.loads(page.read_text(encoding="utf-8"))}), encoding="utf-8")
    (model.parent / "definition.pbism").write_text('{"version": "4.0"}', encoding="utf-8")
    (folder / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../R.SemanticModel"}}}), encoding="utf-8")
    return folder


def pages(folder: Path) -> dict[str, str]:
    return {json.loads(f.read_text(encoding="utf-8"))["displayName"]: f.parent.name for f in folder.glob("definition/pages/*/page.json")}


# ---------------------------------------------------------------- where a number comes from

def test_a_number_is_followed_to_its_data(report):
    text = trail.about(report, ["turnover"])  # the name readers see, in any case
    assert "PAGE Overview" in text and "PAGE Areas" not in text and "READERS CANNOT SEE: shows only Year = 2014" in text and "- slicer" in text
    for line in ("Net Sales = CALCULATE([gross]", "Gross = Money.Clean(", "Money.Clean = ( x : NUMERIC ) => ROUND",
                 'the query keeps only rows where [Status] <> "Cancelled" and [Path] <> "..."', "Sales[Area] → Region[Name], SWITCHED OFF",
                 'readers in role North see only Region where Region[Name] = "North"'):
        assert line in text, line
    assert "secret" not in text and "private" not in text and "Orders" not in text and "lineageTag" not in text


def test_a_page_a_title_and_a_formula_nobody_shows_directly(report):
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
    assert "PAGE Overview" in found and "PAGE Areas" in found and "Net Sales = " not in found


def test_pages_opened_another_way_are_followed_too(report):
    page = report / "definition" / "pages" / pages(report)["Areas"] / "page.json"
    for more, said in (({"type": "Drillthrough"}, "Areas (drill-through"), ({"type": "Tooltip"}, "Areas (shown when pointing"), ({"visibility": "HiddenInViewMode"}, "Areas (hidden)")):
        page.write_text(json.dumps({**json.loads(page.read_text(encoding="utf-8")), "type": None, **more}), encoding="utf-8")
        assert f"PAGE {said}" in trail.about(report, ["Net Sales"])
        assert "Areas" not in sheet(report)  # the question about the whole report leaves them out, as before


def test_a_slicer_that_does_not_reach_a_visual(report):
    page = report / "definition" / "pages" / pages(report)["Overview"] / "page.json"
    names = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(page.parent.glob("visuals/*/visual.json"))]
    ids = {d["visual"]["visualType"]: d.get("name") for d in names}
    page.write_text(json.dumps({**json.loads(page.read_text(encoding="utf-8")), "visualInteractions": [
        {"source": ids["slicer"], "target": ids["card"], "type": "NoFilter"}]}), encoding="utf-8")
    assert ids["slicer"] and "THIS SLICER DOES NOT CHANGE IT" in trail.about(report, ["Turnover"])


def test_an_unknown_name_is_refused_with_close_names(report, capsys):
    assert main(["check", str(report), "--about", "Turnovr"]) == 2 and "Turnover" in capsys.readouterr().out
    assert main(["check", str(report), "--about", "Turnover", "--about", "Orders"]) == 0 and capsys.readouterr().out.count("ABOUT “") == 2
    assert _dispatch("vqs_check", {"report_dir": str(report), "about": ["nothing like it"]})["verdict"] == "blocked"
    assert "Net Sales = " in _dispatch("vqs_check", {"report_dir": str(report), "about": ["Turnover"]})["about"]


def test_formulas_written_in_the_report_and_an_older_model_file(report):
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


# ---------------------------------------------------------------- what a change can reach

@pytest.fixture
def pair(report, tmp_path):
    shutil.copytree(report.parent, tmp_path / "head")
    return report, tmp_path / "head" / report.name


def change(folder: Path, old: str, new: str, file: str = "tables/Sales.tmdl") -> None:
    path = folder.parent / "R.SemanticModel" / "definition" / file
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def reached(base: Path, head: Path) -> tuple[set[str], str | None]:
    diff = xray_report(head, baseline=base)["baseline_diff"]
    names = {p: n for n, p in pages(head).items()}
    return {names[p] for p in diff["recommended_recapture_pages"]}, diff.get("every_page_because")


EVERY = {"Overview", "Areas", "Orders"}


@pytest.mark.parametrize("old, new, where", [
    ("COUNTROWS(Sales)", "COUNTROWS(Sales) + 1", {"Orders"}),
    ("SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2", {"Overview", "Areas"}),  # [gross] is used by Net Sales
    ("formatString: 0", "formatString: 0.0", {"Overview", "Areas"}),
    ("\tmeasure Orders =", "\t/// what it means\n\tmeasure Orders =", set()),  # readers never see a description
])
def test_only_pages_that_show_a_changed_formula(pair, old, new, where):
    change(pair[1], old, new)
    assert reached(*pair) == (where, None)


@pytest.mark.parametrize("old, new, file, said", [
    ("dataType: double", "dataType: int64", "tables/Sales.tmdl", "column Amount"),
    ('"Cancelled"', '"Lost"', "tables/Sales.tmdl", "partition Sales"),
    ("isActive: false", "isActive: true", "relationships.tmdl", "relationship r2"),
    ("ROUND ( x, 0 )", "ROUND ( x, 1 )", "functions.tmdl", "function Money.Clean"),
    ('"North"', '"South"', "roles/North.tmdl", "role North"),
])
def test_any_other_change_means_every_page(pair, old, new, file, said):
    change(pair[1], old, new, file)
    where, why = reached(*pair)
    assert where == EVERY and said in why


@pytest.mark.parametrize("file, more", [
    ("tables/Dates.tmdl", "\n\tcolumn Good = IF([ORDERS] > 1, 1)\n"), ("functions.tmdl", "\nfunction F = () => [Orders]\n"),
    ("roles/North.tmdl", "\n\ttablePermission Dates = [Orders] > 0\n")])
def test_a_formula_used_outside_formulas_means_every_page(pair, file, more):
    for folder in pair:
        path = folder.parent / "R.SemanticModel" / "definition" / file
        path.write_text(path.read_text(encoding="utf-8") + more, encoding="utf-8")
    change(pair[1], "COUNTROWS(Sales)", "COUNTROWS(Sales) + 1")
    where, why = reached(*pair)
    assert where == EVERY and "outside the formulas" in why


def test_a_choice_of_fields_a_filter_and_a_question_count_as_showing_it(pair):
    for folder in pair:
        place = folder / "definition" / "pages" / pages(folder)["Orders"]
        first = next(place.glob("visuals/*/visual.json"))
        first.write_text(json.dumps({**visual("card", [of("Choice", "Choice")]), "name": "c"}), encoding="utf-8")
    change(pair[1], "SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2")
    assert reached(*pair) == (EVERY, None)
    for folder in pair:
        place = next((folder / "definition" / "pages" / pages(folder)["Orders"]).glob("visuals/*/visual.json"))
        place.write_text(json.dumps({**visual("qnaVisual"), "name": "q"}), encoding="utf-8")
    assert reached(*pair) == (EVERY, None)
    for folder in pair:
        root = folder / "definition" / "report.json"
        root.write_text(json.dumps({**ROOT, "filterConfig": {"filters": [{"name": "f", "field": by_measure("Net Sales")["expr"]}]}}), encoding="utf-8")
    assert "filter on all pages" in reached(*pair)[1]


@pytest.mark.parametrize("body", ["", "table", "table T\n\tmeasure", "\t\tmeasure X = 1", "table T\n\tmeasure X = ```\n\t\t1", "\x00\x01"])
def test_a_damaged_model_never_narrows_nor_crashes(pair, body):
    path = pair[1].parent / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl"
    path.write_text(body, encoding="utf-8")
    assert reached(*pair)[0] == EVERY
    trail.about(pair[1], ["Overview"])


def test_a_model_that_cannot_be_read_means_every_page(pair):
    (pair[1].parent / "R.SemanticModel" / "definition" / "functions.tmdl").write_bytes(b"\xff\xfe\x00bad")
    found = trail.reach(*(f.parent / "R.SemanticModel" / "definition" for f in pair), pair[1])
    assert "cannot be read" in found["every"] and not found["only_formulas"]


# ---------------------------------------------------------------- what the gate says

def test_the_gate_names_the_formula_and_where_it_is_shown(pair):
    change(pair[1], '<> "Test"', '= "North"')
    found = gate.compact(gate.run(str(pair[1]), baseline=pair[0]))["meaning"]
    [row] = found["formulas"]
    assert row["formula"] == "Net Sales" and '<> "Test"' in row["was"] and '= "North"' in row["now"]
    assert row["shown_on"] == ["Areas: “Sales by kind”", "Overview: “A clear title”"] and "1 formula (Net Sales)" in " ".join(found["notes"])
    assert gate.run(str(pair[1]), baseline=pair[0], style_only=True)["verdict"] == "fail"


def test_notes_say_what_was_and_what_is(pair):
    path = next((pair[1] / "definition" / "pages" / pages(pair[1])["Orders"]).glob("visuals/*/visual.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["query"]["queryState"]["Y"]["projections"] = [number("Net Sales")]
    doc["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"] = lit("'Turnover'")
    path.write_text(json.dumps({**doc, **hidden("Year", "2020L")}), encoding="utf-8")
    notes = " ".join(n["message"] for n in compare(*pair)["notes"])
    for text in ("words changed: A clear title -> Turnover", "fields changed: Orders (measure) -> Net Sales (measure)",
                 "filters changed: none -> filter READERS CANNOT SEE: shows only Year = 2020"):
        assert text in notes, notes


# ---------------------------------------------------------------- what moved in the pictures

def _shot(path: Path, *marks: tuple[int, int, int, int, int]) -> Path:
    import struct
    import zlib

    rows = [bytearray(b"\xff" * 400 * 3) for _ in range(200)]
    for x, y, w, h, value in marks:
        for row in rows[y:y + h]:
            row[x * 3:(x + w) * 3] = bytes([value]) * w * 3

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 400, 200, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows))) + chunk(b"IEND", b""))
    return path


def test_moved_names_the_smallest_visual_around_a_difference(tmp_path):
    boxes = [("panel", (0, 0, 800, 400)), ("card", (100, 100, 200, 100)), ("chart", (400, 100, 300, 200))]  # canvas 800 x 400, picture half that
    plain = _shot(tmp_path / "a.png")
    assert look._moved(plain, _shot(tmp_path / "b.png"), (800, 400), boxes) == []
    assert look._moved(plain, _shot(tmp_path / "c.png", (60, 60, 20, 10, 0)), (800, 400), boxes) == ["card"]
    assert look._moved(plain, _shot(tmp_path / "d.png", (60, 60, 3, 2, 0)), (800, 400), boxes) == []  # a few pixels
    assert look._moved(plain, _shot(tmp_path / "e.png", (60, 60, 20, 10, 240)), (800, 400), boxes) == []  # too faint to see
    assert look._moved(plain, _shot(tmp_path / "f.png", (2, 2, 20, 10, 0)), (800, 400), boxes) == ["panel"]
    assert look._moved(plain, plain, (800, 300), boxes) is None  # the page was not found in the window
