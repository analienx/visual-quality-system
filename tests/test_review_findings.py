"""Faults an independent review found in restyle, check and gate before v0.15.0. All examples are made up."""
from __future__ import annotations

import json
import shutil

import pytest

from tests.test_check import visual
from tests.test_format_versions import PICTURE, _answer
from tests.test_gate_readers import _edit, _new, copies  # noqa: F401 - the fixture
from tests.test_reach import number, of, report  # noqa: F401 - the fixture
from tests.test_repeats import KIND, found
from tests.test_theme_engine import build_report
from tests.test_trail import show
from vqs import colours, gate, meaning, restyle, theme
from vqs.check import added
from vqs.cli import main
from vqs.powerbi.author import mscli
from vqs.source_paths import resolve_project_input

ONLINE = {"version": "4.0", "datasetReference": {"byConnection": {"connectionString": "semanticmodelid=x"}}}


def _lit(value):
    return {"expr": {"Literal": {"Value": value}}}


def _fill(color):
    return {"solid": {"color": _lit(f"'{color}'")}}


def _slot(number, percent=0):
    return {"solid": {"color": {"expr": {"ThemeDataColor": {"ColorId": number, "Percent": percent}}}}}


def _change(file, change):
    doc = json.loads(file.read_text(encoding="utf-8"))
    change(doc)
    file.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def _page(folder, objects, *visuals):
    """A report whose only page has these objects and visuals: (name, visualType, z, more settings)."""
    built = build_report(folder)
    page = min(built.rglob("page.json"))
    _change(page, lambda d: d.update(objects=objects))
    pattern = json.loads(min(page.parent.rglob("visual.json")).read_text(encoding="utf-8"))
    shutil.rmtree(page.parent / "visuals")
    for name, kind, z, more in visuals:
        doc = {k: v for k, v in pattern.items() if k in ("$schema",)} | {
            "name": name, "position": {"x": 0, "y": 0, "z": z, "width": 400, "height": 300}, "visual": {"visualType": kind}}
        doc["visual"].update(more.get("visual", {}))
        doc.update({k: v for k, v in more.items() if k != "visual"})
        (page.parent / "visuals" / name).mkdir(parents=True)
        (page.parent / "visuals" / name / "visual.json").write_text(json.dumps(doc), encoding="utf-8")
    return built


def _words(color="#111111"):
    return {"visual": {"objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
        {"value": "Sales", "textStyle": {"color": color}}]}]}}]}}}


def _picture(name="a.png", transparency="0D"):
    return {"properties": {"image": json.loads(json.dumps(PICTURE).replace("a.png", name)), "transparency": _lit(transparency)}}


def _restyle(built, out, monkeypatch, *more, mode="dark"):
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(built), "--mode", mode, "--out", str(out), *more]) == 0
    return next(out.glob("*.Report"))


def _read(built, pattern):
    return json.loads(min(built.rglob(pattern)).read_text(encoding="utf-8"))


# ---- pictures

@pytest.mark.parametrize("was, now, other_content, fails", [
    (_picture(), _picture(), False, True), (_picture(), _picture("dark.png"), False, False),
    (_picture("a.png", "100D"), _picture("dark.png"), False, False), (_picture(), _picture(), True, False)])
def test_gate_accepts_a_new_picture_on_a_dark_page(tmp_path, was, now, other_content, fails):
    base, head = (_page(tmp_path / side, {"background": [entry]}) for side, entry in (("base", was), ("head", now)))
    for i, side in enumerate((base, head)):
        folder = side / "StaticResources" / "RegisteredResources"
        (folder / "a.png").write_bytes(b"light" if not (i and other_content) else b"dark")
        (folder / "dark.png").write_bytes(b"dark")
    _change(head / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(background="#0E1422", foreground="#FFFFFF"))
    assert ("picture_not_adapted" in {p["rule"] for p in meaning.compare(base, head)["problems"]}) == fails


def test_a_picture_around_the_page_stays_and_so_does_the_one_on_it(tmp_path, monkeypatch, capsys):
    built = _page(tmp_path / "src", {"background": [_picture()], "outspace": [_picture("b.png", "85D")]})
    page = _read(_restyle(built, tmp_path / "out", monkeypatch), "page.json")
    assert (colours.page_picture(page), colours.page_picture(page, "outspace")) == (0, 85)
    assert "left as it is, also one on the page" in capsys.readouterr().out


@pytest.mark.parametrize("bad", [3, "x", {"a": 1}, [3], [{"properties": 3}], None])
@pytest.mark.parametrize("place", ["background", "outspace", "general", "title"])
def test_wrongly_shaped_formatting_blocks(tmp_path, monkeypatch, capsys, place, bad):
    where = {"general": "objects", "title": "visualContainerObjects"}.get(place)
    built = _page(tmp_path / "src", {"background": [_picture()], **({} if where else {place: bad})},
                  ("t", "textbox", 1, {"visual": {where: {place: bad}}} if where else _words()))
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(built), "--mode", "dark", "--out", str(tmp_path / "out")]) == 2
    assert "malformed report" in capsys.readouterr().out and not (tmp_path / "out").exists()
    assert gate.run(str(built), baseline=built, style_only=True)["verdict"] == "blocked"


def test_a_removed_picture_is_no_picture(tmp_path, monkeypatch, capsys):
    empty = {"properties": {"image": {"image": {"name": _lit("''"), "url": _lit("''"), "scaling": _lit("'Fit'")}}, "transparency": _lit("0D")}}
    built = _page(tmp_path / "src", {"background": [empty]})
    page = _read(_restyle(built, tmp_path / "out", monkeypatch), "page.json")
    assert colours.page_picture(page) is None and "see-through" not in capsys.readouterr().out


def test_a_see_through_margin_does_not_leave_a_dark_page_white(tmp_path, monkeypatch):
    built = _page(tmp_path / "src", {"outspace": [{"properties": {"transparency": _lit("100D")}}]}, ("t", "textbox", 1, _words()))
    page = _read(_restyle(built, tmp_path / "out", monkeypatch), "page.json")
    assert page["objects"]["outspace"][0]["properties"]["transparency"] == _lit("0D")


def test_a_copy_where_only_the_margin_changed_passes_its_own_integrity_check(tmp_path, monkeypatch):
    built = _page(tmp_path / "src", {**WHITE, "outspace": [{"properties": {"transparency": _lit("100D")}}]}, ("c", "card", 1, {}))
    copy = _restyle(built, tmp_path / "out", monkeypatch)  # exit 0, not "discard this copy"
    manifest = json.loads((copy.parent / "theme-manifest.json").read_text(encoding="utf-8"))
    assert manifest["candidateDigest"] == restyle.source_digest(copy)


def test_a_page_without_any_formatting_can_turn_dark(tmp_path, monkeypatch):
    built = _page(tmp_path / "src", {}, ("t", "textbox", 1, _words()))
    _change(min(built.rglob("page.json")), lambda d: d.pop("objects"))
    _restyle(built, tmp_path / "out", monkeypatch)


@pytest.mark.parametrize("slot, dark_report, mode", [(1, False, "dark"), (0, True, "light")])
def test_a_black_panel_stays_black_in_dark_mode_and_a_white_one_white(tmp_path, monkeypatch, slot, dark_report, mode):
    panel = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _slot(slot), "transparency": _lit("0D")}}]}}}
    built = _page(tmp_path / "src", WHITE if not dark_report else {}, ("panel", "shape", 1, panel),
                  ("words", "textbox", 5, _words("#FFFFFF" if slot else "#000000")))
    if dark_report:
        _change(built / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(background="#101010", foreground="#FFFFFF"))
    copy = _restyle(built, tmp_path / "out", monkeypatch, mode=mode)
    pairs = [pair for (_, name, _), pair in colours.report_text(copy).items() if name == "words"]
    assert pairs[0][1] == ("#000000" if slot else "#FFFFFF") and theme.contrast_ratio(*pairs[0]) >= 4.5


@pytest.mark.parametrize("kind, group, prop", [("columnChart", "labels", "color"), ("multiRowCard", "dataLabels", "color"),
                                               ("slicer", "header", "fontColor"), ("actionButton", "text", "fontColor"),
                                               ("gauge", "calloutValue", "color")])
@pytest.mark.parametrize("percent", [0, -0.1])
def test_white_text_from_the_theme_does_not_become_the_dark_page_colour(tmp_path, monkeypatch, kind, group, prop, percent):
    objects = {group: [{"properties": {prop: _slot(0, percent)}}]}
    if kind == "actionButton":
        objects["fill"] = [{"properties": {"fillColor": _slot(1), "transparency": _lit("0D")}, "selector": {"id": "default"}}]
    built = _page(tmp_path / "src", {"background": [_picture()]}, ("v", kind, 1, {"visual": {"objects": objects}}))
    copy = _restyle(built, tmp_path / "out", monkeypatch)
    color = colours.resolve(_read(copy, "visual.json")["visual"]["objects"][group][0]["properties"][prop], colours.tokens(copy))
    assert colours.lightness(color) > 0.75


# ---- what lies under a text

NO_PANEL = {"visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]}}
WHITE = {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]}
BLACK_SHAPE = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#000000"), "transparency": _lit("0D")}}]}}}


@pytest.mark.parametrize("kind, more", [("image", {}), ("shape", BLACK_SHAPE)])
@pytest.mark.parametrize("group", [False, True])
def test_a_hidden_visual_is_not_the_background_of_a_visible_text(tmp_path, monkeypatch, kind, more, group):
    hidden = {**more, **({"parentGroupName": "g"} if group else {"isHidden": True})}
    around = [("g", "group", 0, {"isHidden": True})] if group else []
    built = _page(tmp_path / "src", WHITE, *around, ("under", kind, 1, hidden), ("words", "textbox", 5, _words()))
    assert {pair[1] for (_, name, _), pair in colours.report_text(built).items() if name == "words"} == {"#FFFFFF"}
    copy = _restyle(built, tmp_path / "out", monkeypatch)
    pairs = [pair for (_, name, _), pair in colours.report_text(copy).items() if name == "words"]
    assert pairs and theme.contrast_ratio(*pairs[0]) >= 4.5


def test_what_is_hidden_together_is_shown_together(tmp_path):
    built = _page(tmp_path / "src", WHITE, ("under", "shape", 1, {**BLACK_SHAPE, "isHidden": True}),
                  ("words", "textbox", 5, {**_words("#FFFFFF"), "isHidden": True}))
    assert {pair[1] for (_, name, _), pair in colours.report_text(built).items() if name == "words"} == {"#000000"}


@pytest.mark.parametrize("general", [3, "x", {"a": 1}, [3]])
def test_a_wrongly_shaped_text_box_does_not_crash(tmp_path, general):
    built = _page(tmp_path / "src", WHITE, ("words", "textbox", 5, {"visual": {"objects": {"general": general}}}))
    assert colours.report_text(built) == {} and colours.text_on_pictures(built) == {}


@pytest.mark.parametrize("selector", [None, {"id": "default"}])
@pytest.mark.parametrize("before", [{}, WHITE])
def test_gate_sees_dark_text_on_a_page_that_had_no_colour_of_its_own(tmp_path, before, selector):
    dark = {"background": [{"properties": {"color": _fill("#0E1422"), "transparency": _lit("0D")}, **({"selector": selector} if selector else {})}]}
    base, head = (_page(tmp_path / side, objects, ("words", "textbox", 5, _words())) for side, objects in (("base", before), ("head", dark)))
    assert "text_unreadable" in {p["rule"] for p in meaning.compare(base, head)["problems"]}


# ---- themes

@pytest.mark.parametrize("color, ground, mode", [("#FFFFFF", "#FFFFFF", "light"), ("#000000", "#0E1422", "dark")])
def test_white_and_black_can_become_readable_too(color, ground, mode):
    assert theme.contrast_ratio(colours.readable_on(color, [ground], mode, 4.5), ground) >= 4.5


def test_bright_bars_behind_titles_and_cards_follow_dark_mode(tmp_path, monkeypatch):
    built = build_report(tmp_path / "src")
    pale = {"solid": {"color": "#90C8FF"}}
    _change(built / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(visualStyles={
        "clusteredBarChart": {"*": {"title": [{"background": pale, "fontColor": {"solid": {"color": "#111111"}}}]}},
        "cardVisual": {"*": {"fillCustom": [{"$id": "default", "fillColor": pale}], "value": [{"fontColor": {"solid": {"color": "#111111"}}}]}}}))
    copy = _restyle(built, tmp_path / "out", monkeypatch)
    styles, now = colours.custom_theme(copy)["visualStyles"], colours.tokens(copy)
    title, card = styles["clusteredBarChart"]["*"]["title"][0], styles["cardVisual"]["*"]
    for text, ground in ((title["fontColor"], title["background"]), (card["value"][0]["fontColor"], card["fillCustom"][0]["fillColor"])):
        text, ground = colours.resolve(text, now), colours.resolve(ground, now)
        assert colours.lightness(ground) < 0.4 and theme.contrast_ratio(text, ground) >= 4.5


@pytest.mark.parametrize("off", [{"show": False}, {"transparency": 100}])
def test_a_panel_the_theme_does_not_draw_is_no_background(tmp_path, off):
    built = _page(tmp_path / "src", {"background": [{"properties": {"color": _fill("#0E1422"), "transparency": _lit("0D")}}]},
                  ("s", "slicer", 1, {"visual": {"objects": {"header": [{"properties": {"fontColor": _fill("#FFFFFF")}}]}}}))
    _change(built / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(
        visualStyles={"slicer": {"*": {"background": [{"color": {"solid": {"color": "#FFFFFF"}}, **off}]}}}))
    assert {ground for _, ground in colours.report_text(built).values()} == {"#0E1422"}


def test_a_panel_switched_on_again_above_the_base_theme_is_drawn(tmp_path):
    built = build_report(tmp_path / "src")
    folder = built / "StaticResources" / "SharedResources" / "BaseThemes"
    folder.mkdir(parents=True)
    (folder / "Own.json").write_text(json.dumps({"visualStyles": {"slicer": {"*": {"background": [{"show": False}]}}}}), encoding="utf-8")
    assert colours.tokens(built)["panels"]["slicer"] is None
    _change(built / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(
        visualStyles={"slicer": {"*": {"background": [{"show": True}]}}}))
    assert "slicer" not in colours.tokens(built)["panels"]


def test_the_base_theme_is_the_one_the_report_names(tmp_path):
    built = build_report(tmp_path / "src")
    folder = built / "StaticResources" / "SharedResources" / "BaseThemes"
    folder.mkdir(parents=True)
    for name, ground in (("AAA_Other", "#FF0000"), ("CY24SU10", "#FFFFFF")):
        (folder / f"{name}.json").write_text(json.dumps({"name": name, "background": ground, "visualStyles": {
            "slicer": {"*": {"background": [{"color": {"solid": {"color": ground}}}]}}}}), encoding="utf-8")
    _change(built / "definition" / "report.json", lambda d: d.update(themeCollection={"baseTheme": {"name": "CY24SU10", "type": "SharedResources"}}))
    assert colours.tokens(built)["background"] == "#FFFFFF" and colours.base_theme(built) == {}


@pytest.mark.parametrize("color", ["#111111", "#0F1626"])  # the second one is the new text colour already
@pytest.mark.parametrize("points", [[{"properties": {"fill": _slot(2)}}], [{"properties": {"fill": _slot(3)}}], None])
def test_funnel_numbers_of_a_fixed_colour_stay_readable_when_the_bars_turn_dark(tmp_path, monkeypatch, points, color):
    objects = {"labels": [{"properties": {"color": _fill(color)}}], **({"dataPoint": points} if points else {})}
    built = _page(tmp_path / "src", WHITE, ("f", "funnel", 1, {"visual": {"objects": objects}}))
    _change(built / "StaticResources" / "RegisteredResources" / "DemoTheme.json", lambda d: d.update(dataColors=["#AADDFF"] * 8))
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0D1B4C", mode="light")
    now, shown = colours.tokens(copy), _read(copy, "visual.json")["visual"]["objects"]
    fill = colours.resolve(shown["dataPoint"][0]["properties"]["fill"], now) if points else now["dataColors"][0]
    assert theme.contrast_ratio(colours.resolve(shown["labels"][0]["properties"]["color"], now), fill) >= 4.5


# ---- check and gate

def test_a_model_next_to_an_online_report_is_never_read(report, tmp_path):  # noqa: F811
    show(report, "Orders", visual("barChart", [KIND, number("Orders")]))
    assert found(report)
    (report / "definition.pbir").write_text(json.dumps(ONLINE), encoding="utf-8")
    assert resolve_project_input(str(report))[1] is None
    assert not found(report)
    copy = tmp_path / "copy"
    shutil.copytree(report.parent, copy)
    tables = copy / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl"
    text = tables.read_text(encoding="utf-8")
    assert "COUNTROWS(Sales)" in text
    tables.write_text(text.replace("COUNTROWS(Sales)", "COUNTROWS(Sales) + 1"), encoding="utf-8")
    result = gate.run(str(copy / report.name), baseline=report, style_only=True)
    assert "meaning.model_changed" not in {i["check"] for i in result.get("new", [])} and result["verdict"] != "fail"


@pytest.mark.parametrize("role, repeats", [("Data", False), ("Image", False), ("Rows", True)])
def test_a_column_in_a_new_card_is_a_figure_of_its_own(report, role, repeats):  # noqa: F811
    show(report, "Orders", visual("cardVisual", [number("Orders"), KIND]))
    file = next(f for f in report.rglob("visual.json") if "cardVisual" in f.read_text(encoding="utf-8"))

    def split(doc):
        state = doc["visual"]["query"]["queryState"]
        rows = [p for well in state.values() for p in well["projections"]]
        doc["visual"]["query"]["queryState"] = {"Data": {"projections": [p for p in rows if "Measure" in p["field"]]}}
        doc["visual"]["query"]["queryState"].setdefault(role, {"projections": []})["projections"] += [p for p in rows if "Measure" not in p["field"]]
    _change(file, split)
    assert bool(found(report)) == repeats


def test_gate_compares_reports_whose_pages_are_all_hidden(copies):  # noqa: F811
    for root in copies:
        for page in root.rglob("page.json"):
            _change(page, lambda d: d.update(visibility="HiddenInViewMode"))
    assert _new(*copies) == ("pass", [])


def test_a_fixed_problem_does_not_hide_a_new_one(copies):  # noqa: F811
    before, after = copies
    _edit(before, "6eef7fa2804207db6a94", "valueAxis", "start", "4000000D")
    _edit(after, "2c82531fad7beac43747", "valueAxis", "start", "1000000D")
    assert [i["message"][:80] for i in _new(before, after)[1] if "starts at 1,000,000" in i["message"]]
    _edit(after, "6eef7fa2804207db6a94", "valueAxis", "start", "4000000D")
    _edit(after, "6eef7fa2804207db6a94", "title", "text", "'Renamed'", "visualContainerObjects")
    folders = [(next(r.glob("*.Report")), next(r.glob("*.SemanticModel")) / "definition") for r in (before, after)]
    assert [place for _, place in added(*folders) if "Renamed" in place] == [] and len(added(*folders)) == 1


def test_a_visual_of_the_same_name_on_another_page_is_another_visual(copies):  # noqa: F811
    before, after = copies
    for root in copies:
        file = next(root.rglob("2c82531fad7beac43747/visual.json"))
        source = next(root.rglob("6eef7fa2804207db6a94/visual.json"))
        assert file.parents[2] == source.parents[2]
        page = file.parents[2].with_name("copied")
        shutil.copytree(file.parents[2], page)
        _change(page / "page.json", lambda d: d.update(name="copied", displayName="Second"))
        _change(root / "Contoso Retail.Report/definition/pages/pages.json", lambda d: d["pageOrder"].append("copied"))

    def cut(root, second):
        for file in root.rglob("6eef7fa2804207db6a94/visual.json"):
            if (file.parents[2].name == "copied") == second:
                _change(file, lambda d: d["visual"].setdefault("objects", {}).update(valueAxis=[{"properties": {"start": _lit("4000000D")}}]))
    cut(before, False)
    cut(after, True)  # fixed on the first page, new on the second
    assert ["Second" in i["message"] for i in _new(before, after)[1] if "starts at 4,000,000" in i["message"]] == [True]
