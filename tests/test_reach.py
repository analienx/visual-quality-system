"""What a changed formula can reach (`gate`, `look`, `xray`)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_check import _project, by_measure, column, hidden, lit, visual, with_model
from vqs import gate, look, reach
from vqs.check import sheet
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


def test_a_model_that_cannot_be_read_means_every_page(pair):
    models = [f.parent / "R.SemanticModel" / "definition" for f in pair]
    (models[1] / "functions.tmdl").write_bytes(b"\xff\xfe\x00bad")
    assert "cannot be read" in reach.reach(pair[0], models[0], pair[1], models[1])["every"]
    assert "only one" in reach.reach(pair[0], models[0], pair[1], None)["every"]


@pytest.mark.parametrize("group, where", [(False, {"Orders"}), (True, EVERY)])
def test_a_dynamic_format_belongs_to_its_formula_and_a_calculation_item_to_every_page(pair, group, where):
    more = "\n\tcalculationGroup\n\n\t\tcalculationItem Now = SELECTEDMEASURE()\n" if group else ""
    for folder in pair:
        change(folder, "\tcolumn Kind\n", "\tcolumn Kind\n" + more, "tables/Loose.tmdl")
        change(folder, "COUNTROWS(Sales)\n", "COUNTROWS(Sales)\n\n\t\tformatStringDefinition = \"0\"\n")
    change(pair[1], *(("SELECTEDMEASURE()", "SELECTEDMEASURE() * 2", "tables/Loose.tmdl") if group else ('Definition = "0"', 'Definition = "0.0"')))
    assert reached(*pair)[0] == where


def own_formulas(folder: Path, body: object) -> None:
    (folder / "definition" / "reportExtensions.json").write_text(json.dumps(body), encoding="utf-8")


def in_report(formula: str, name: str = "Orders") -> dict:
    return {"name": "extension", "entities": [{"name": "Sales", "measures": [{"name": name, "dataType": "Double", "expression": formula}]}]}


def test_formulas_written_in_the_report_count_too(pair):
    for folder in pair:
        change(folder, "\tmeasure Orders = COUNTROWS(Sales)\n", "")
        own_formulas(folder, in_report("[NET SALES] * 2"))
    assert "Orders = [NET SALES] * 2" in sheet(pair[1])
    assert reached(*pair) == (set(), None)
    own_formulas(pair[1], in_report("[NET SALES] * 3"))  # the model is the same: `gate` passed this up to v0.13.0
    assert reached(*pair) == (EVERY, None)  # a changed report-wide file
    result = gate.run(str(pair[1]), baseline=pair[0], style_only=True)
    assert result["verdict"] == "fail" and result["meaning"]["formulas"][0]["now"].endswith("* 3 dataType: Double")
    own_formulas(pair[1], in_report("[NET SALES] * 2"))
    change(pair[1], "SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2")
    assert reached(*pair) == (EVERY, None)  # model formula -> formula in the report -> visual


@pytest.mark.parametrize("body", [[], {"entities": 7}, {"entities": [7]}, {"entities": [{"name": "Sales", "measures": {"name": "x"}}]}, {"entities": [{"name": "Sales", "measures": [None]}]}])
def test_damaged_formulas_in_the_report_never_narrow_nor_crash(pair, body):
    own_formulas(pair[1], body)
    assert reached(*pair)[0] == EVERY
    sheet(pair[1])


def test_an_older_model_file_is_followed_and_blocks_narrowing_when_damaged(pair, tmp_path):
    def models(change: object = None) -> list[Path]:
        out = []
        for side, amount in (("a", "SUM(Sales[Amount])"), ("b", "SUM(Sales[Amount]) * 2")):
            folder = tmp_path / side
            folder.mkdir(exist_ok=True)
            doc = {"model": {"tables": [{"name": "Sales", "measures": [
                {"name": "Gross", "expression": [amount]}, {"name": "Net Sales", "expression": "[gross]"}, {"name": "Orders", "expression": "1"}],
                "columns": [{"name": "Amount"}], "partitions": [{"name": "p", "source": {"type": "m", "expression": "x"}}]}]}}
            if change and side == "b":
                doc = change(doc)
            (folder / "model.bim").write_text(json.dumps(doc), encoding="utf-8")
            out.append(folder)
        return out

    def found(change: object = None) -> dict:
        a, b = models(change)
        return reach.reach(pair[0], a, pair[1], b)

    good = found()
    assert good["every"] is None and set(good["formulas"]) == {"Gross"}
    assert {page for page, _ in good["visuals"]["Gross"]} == {pages(pair[1])[n] for n in ("Overview", "Areas")}
    def table(doc: dict, **more: object) -> dict:
        return {"model": {"tables": [{**doc["model"]["tables"][0], **more}]}}

    for damage in (lambda d: [], lambda d: {"model": []}, lambda d: {"model": {"tables": {}}}, lambda d: {"model": {"tables": [3]}}, lambda d: table(d, measures=[3]),
                   lambda d: table(d, columns=7), lambda d: table(d, columns=[{"name": "Amount", "expression": "[Orders]"}]), lambda d: {"model": {**d["model"], "relationships": [{"name": "r"}]}}):
        assert found(damage)["every"]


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


def test_a_model_next_to_a_report_with_an_online_model_is_not_its_model(report, tmp_path):
    link = {"version": "4.0", "datasetReference": {"byConnection": {"connectionString": "semanticmodelid=x"}}}
    copy = tmp_path / "copy" / "R.Report"
    shutil.copytree(report, copy)
    model = str(report.parent / "R.SemanticModel" / "definition")
    assert reach.reach(report, model, copy, None)["every"]  # its own model is missing in the copy
    for folder in (report, copy):
        (folder / "definition.pbir").write_text(json.dumps(link), encoding="utf-8")
    assert reach.reach(report, model, copy, None) is None
    (copy / "definition.pbir").write_text("[]", encoding="utf-8")
    assert reach.reach(report, model, copy, None)["every"]
