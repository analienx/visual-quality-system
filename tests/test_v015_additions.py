"""Text in theme colours, stacking of groups, labels in bars, the data behind a report, emptied charts, short gate answers."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from tests.test_check import visual
from tests.test_independent_review import expected
from tests.test_reach import _shot, change, number, of, pages, pair, report  # noqa: F401 - the fixtures
from tests.test_review_findings import _fill, _lit, _page, _restyle, _slot, _words
from tests.test_trail import add, show
from vqs import colours, look
from vqs.check import QUESTION, question, render_text, sheet
from vqs.cli import main
from vqs.theme import contrast_ratio

SLICER = {"visual": {"visualContainerObjects": {"background": [{"properties": {"show": _lit("true"), "color": _slot(7)}}]}}}
DARK = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#12212E")}, "selector": {"id": "default"}}]}}}


def _doc(folder, name):
    return json.loads(next(f for f in folder.rglob("visual.json") if f.parent.name == name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- text that takes its colour from the theme

def test_a_slicer_header_in_the_themes_colour_is_readable_on_a_coloured_panel(tmp_path, monkeypatch):
    built = _page(tmp_path / "a", {}, ("choice", "slicer", 1, SLICER))
    file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "dataColors": ["#F2E6FF"] * 8}), encoding="utf-8")
    assert colours.tokens(built)["dataColors"][0] == "#F2E6FF"  # the header was easy to read
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--palette", "petrol-gold", mode="light")
    rows = {path[2]: both for (_, _, path), both in colours.report_text(copy, unset=True).items()}
    assert set(rows) == {"header", "items"} and all(contrast_ratio(*both) >= 4.5 for both in rows.values()), rows


def test_text_without_a_colour_keeps_its_old_one_on_a_picture_that_stays(tmp_path, monkeypatch):
    plain = _words()
    del plain["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]["textStyle"]["color"]
    built = _page(tmp_path / "a", {}, ("photo", "image", 0, {}), ("words", "textbox", 1, plain))
    before = colours.tokens(built)["foreground"]
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--palette", "petrol-gold", mode="light")
    assert set(colours.text_on_pictures(copy, unset=True).values()) == {before}
    assert colours.text_on_pictures(copy).values()  # written down now


def test_a_white_gauge_on_its_own_coloured_panel_stays_visible_in_dark_mode(tmp_path, monkeypatch):
    white = {"color": _slot(0)}
    gauge = {"visual": {"visualContainerObjects": {"background": [{"properties": {"show": _lit("true"), "color": _fill("#744EC2")}}]},
                        "objects": {**{g: [{"properties": dict(white)}] for g in ("target", "calloutValue", "labels")},
                                    "dataPoint": [{"properties": {"fill": _slot(0)}}]}}}
    built = _page(tmp_path / "a", {}, ("goal", "gauge", 1, gauge))
    assert len([k for k in colours.report_text(built) if k[1] == "goal"]) == 3
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--palette", "petrol-gold", mode="dark")
    rows = {path[2]: both for (_, name, path), both in colours.report_text(copy).items() if name == "goal"}
    assert len(rows) == 3 and all(contrast_ratio(*both) >= 4.5 for both in rows.values()), rows
    bar = colours.resolve(_doc(copy, "goal")["visual"]["objects"]["dataPoint"][0]["properties"]["fill"], colours.tokens(copy))
    assert contrast_ratio(bar, rows["target"][1]) >= 3, (bar, rows)


def test_numbers_in_influencer_bubbles_are_judged_on_their_bubble(tmp_path, monkeypatch):
    bubbles = {"primaryColor": _slot(4, -0.25), "primaryFontColor": _slot(0), "secondaryColor": _slot(4, 0.6), "secondaryFontColor": _slot(1)}
    drivers = {"visual": {"objects": {"keyInfluencersVisual": [{"properties": bubbles}]}}}
    built = _page(tmp_path / "a", {}, ("why", "keyDriversVisual", 1, drivers))
    file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "dataColors": ["#0098FF"] * 8}), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#6B2FA0,#FFB300", mode="dark")
    rows = {path[5]: both for (_, name, path), both in colours.report_text(copy).items() if name == "why"}
    assert rows["primaryFontColor"][1] != rows["secondaryFontColor"][1]
    assert all(contrast_ratio(*both) >= 4.5 for both in rows.values()), rows


def test_a_page_colour_counts_only_when_power_bi_shows_it(tmp_path):
    """Microsoft's classic theme makes a page colour see-through unless the page says otherwise."""
    page = {"objects": {"background": [{"properties": {"color": _fill("#063080")}}], "outspace": [{"properties": {"color": _fill("#D6E8F8")}}]}}
    file = tmp_path / "definition" / "report.json"
    file.parent.mkdir()
    for name, seen in (("CY24SU10", "#D6E8F8"), ("Mine", "#063080")):
        file.write_text(json.dumps({"themeCollection": {"baseTheme": {"name": name}}}), encoding="utf-8")
        assert colours._paper(page, colours.tokens(tmp_path)) == seen
    said = {"objects": {**page["objects"], "background": [{"properties": {"color": _fill("#063080"), "transparency": _lit("0D")}}]}}
    file.write_text(json.dumps({"themeCollection": {"baseTheme": {"name": "CY24SU10"}}}), encoding="utf-8")
    assert colours._paper(said, colours.tokens(tmp_path)) == "#063080"
    themes = tmp_path / "StaticResources" / "SharedResources" / "BaseThemes"
    themes.mkdir(parents=True)
    for clear, seen in ((0, "#063080"), (100, "#D6E8F8"), ("x", "#D6E8F8")):
        (themes / "CY24SU10.json").write_text(json.dumps({"visualStyles": {"page": {"*": {"background": [{"transparency": clear}]}}}}), encoding="utf-8")
        assert colours._paper(page, colours.tokens(tmp_path)) == seen


def test_a_slicer_header_on_the_themes_own_dark_band_stays_readable(tmp_path, monkeypatch):
    header = {"visual": {"objects": {"header": [{"properties": {"fontColor": _slot(0)}}]},
                         "visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]}}}
    built = _page(tmp_path / "a", {"background": [{"properties": {"color": _fill("#EEF1F7"), "transparency": _lit("0D")}}]}, ("pick", "slicer", 1, header))
    file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    theme = json.loads(file.read_text(encoding="utf-8"))
    theme["visualStyles"] = {"slicer": {"*": {"header": [{"background": {"solid": {"color": "#12239E"}}}]}}}
    file.write_text(json.dumps(theme), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="light")
    ink, ground = next(both for (_, _, path), both in colours.report_text(copy).items() if path[2] == "header")
    assert contrast_ratio(ink, ground) >= 4.5, (ink, ground)


def test_a_colour_for_a_new_card_is_no_changed_selection():
    from vqs.theme import _selector_fingerprint

    new, data = {"value": [{"properties": {}, "selector": {"id": "default"}}]}, {"value": [{"selector": {"id": "x"}}]}
    assert _selector_fingerprint(new) == _selector_fingerprint({}) != _selector_fingerprint(data)


@pytest.mark.parametrize("switch", [None, "false"])
def test_a_new_card_on_its_own_dark_fill_gets_a_colour_it_obeys(tmp_path, monkeypatch, switch):
    fill = [{"properties": {"show": _lit(switch)}}] if switch else []
    card = {"visual": {"objects": {"value": [{"properties": {"show": _lit("true")}}],
                                   "fillCustom": [*fill, {"properties": {"fillColor": _slot(2)}, "selector": {"id": "default"}}]}}}
    built = _page(tmp_path / "a", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]}, ("k", "cardVisual", 1, card))
    file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "dataColors": ["#8FB4FF", "#FFB27F", "#7FE4A7"]}), encoding="utf-8")  # easy to read before
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0D1B4C", mode="light")
    ink, ground = next(both for (_, _, path), both in colours.report_text(copy, unset=True).items() if path[2] == "value")
    assert contrast_ratio(ink, ground) >= 4.5 and (ground != "#FFFFFF") is (switch is None), (ink, ground)
    first, *more = _doc(copy, "k")["visual"]["objects"]["value"]
    assert "fontColor" not in first["properties"] and all(e["selector"] == {"id": "default"} for e in more)
    assert bool(more) is (switch is None)


@pytest.mark.parametrize("base, drawn", [("CY24SU10", True), ("Fluent2-CY26SU10", False), ("CY18SU07", False)])
def test_a_text_box_with_only_a_colour_is_drawn_by_the_classic_theme(tmp_path, monkeypatch, base, drawn):
    band = {"visual": {**_words("#FFFFFF")["visual"], "visualContainerObjects": {"background": [{"properties": {"color": _fill("#1F3A8A")}}]}}}
    built = _page(tmp_path / "a", {"background": [{"properties": {"color": _fill("#EEF1F7"), "transparency": _lit("0D")}}]},
                  ("band", "textbox", 0, band), ("pick", "slicer", 5, {"visual": {
                      "objects": {"header": [{"properties": {"fontColor": _slot(0)}}]},
                      "visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]}}}))
    file = built / "definition" / "report.json"
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["themeCollection"]["baseTheme"] = {**(doc["themeCollection"].get("baseTheme") or {}), "name": base}
    file.write_text(json.dumps(doc), encoding="utf-8")
    assert (colours._surface(_doc(built, "band"), colours.tokens(built)) == (True, "#1F3A8A")) is drawn
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="light")
    if drawn:
        assert all(contrast_ratio(*both) >= 4.5 for (_, name, _), both in colours.report_text(copy, unset=True).items() if name in ("band", "pick"))


def test_a_dark_bar_on_a_white_visual_turns_light_on_a_dark_one(tmp_path, monkeypatch):
    bar = {"visual": {"visualContainerObjects": {"background": [{"properties": {"show": _lit("true"), "color": _fill("#FFFFFF")}}]},
                      "objects": {"dataPoint": [{"properties": {"fill": _slot(0, -0.8)}}]}}}
    copy = _restyle(_page(tmp_path / "a", {}, ("b", "barChart", 1, bar)), tmp_path / "out", monkeypatch, "--palette", "petrol-gold", mode="dark")
    theme, doc = colours.tokens(copy), _doc(copy, "b")
    shown = colours.resolve(doc["visual"]["objects"]["dataPoint"][0]["properties"]["fill"], theme)
    assert colours.lightness(shown) > 0.6 and contrast_ratio(shown, theme["background"]) >= 4.5, shown


def test_an_empty_folder_of_the_user_survives_a_failed_copy(tmp_path, monkeypatch):
    from vqs import restyle

    def half(source, palette, mode, out, *args, **more):
        (out / "half").mkdir(parents=True)
        raise ValueError("no")

    monkeypatch.setattr(restyle, "restyle", half)
    (mine := tmp_path / "mine").mkdir()
    for out, stays in ((mine, True), (tmp_path / "new", False)):
        with pytest.raises(ValueError, match="no"):
            restyle.request(tmp_path / "R.Report", brand="#0B5FFF", mode="light", out=out)
        assert out.exists() is stays and not (stays and any(out.iterdir()))


def test_a_short_gate_answer_says_what_was_not_checked():
    from vqs.gate import render_text as short

    text = short({"verdict": "pass", "counts": {"new": 0}, "model": "not checked: online", "unmatched_waivers": 2})
    assert "Data model not checked: online" in text and "match nothing here: 2" in text
    assert short({"verdict": "pass", "counts": {"new": 0}, "unmatched_waivers": 0}) == "PASS: 0 new problems"


def test_a_new_card_gets_the_colour_in_its_own_default_state():
    from vqs.restyle import _make_room

    card, old = {"visualType": "cardVisual"}, {"visualType": "card"}
    for doc in (card, old):
        _make_room(doc, "objects", "value", 0)
    assert card["objects"]["value"][0]["selector"] == {"id": "default"} and "selector" not in old["objects"]["value"][0]


def test_wrongly_shaped_text_groups_do_not_stop_the_reader():
    theme = {
        "background": "#FFFFFF", "foreground": "#000000", "foregroundNeutralSecondary": "#444444", "dataColors": ["#118DFF"],
        "panels": {}, "styles": {}, "margin": "#FFFFFF"}
    for header in ({}, "x", [None], [{"properties": None}], [3]):
        doc = {"position": {"x": 0, "y": 0, "z": 0, "width": 100, "height": 100}, "visual": {"visualType": "slicer", "objects": {"header": header}}}
        list(colours.page_text({}, {"a": doc}, theme, unknown=True, unset=True))


# ---------------------------------------------------------------- what lies behind a text

def test_a_groups_place_in_the_stack_counts_before_that_of_what_is_in_it(tmp_path):
    panel = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#000000")}}]}}}
    white = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#FFFFFF")}}]}}}
    built = _page(tmp_path / "a", {}, ("low", "shape", 5, white), ("inside", "shape", 0, {**panel, "parentGroupName": "group"}),
                  ("group", "x", 10, {}), ("words", "textbox", 20, _words("#111111")))
    file = next(f for f in built.rglob("visual.json") if f.parent.name == "group")
    doc = json.loads(file.read_text(encoding="utf-8"))
    del doc["visual"]
    file.write_text(json.dumps({**doc, "visualGroup": {"displayName": "g", "groupMode": "ScaleMode"}}), encoding="utf-8")
    assert {ground for (_, name, _), (_, ground) in colours.report_text(built).items() if name == "words"} == {"#000000"}


def test_a_group_with_a_background_of_its_own_can_be_restyled(tmp_path, monkeypatch):
    built = _page(tmp_path / "a", {}, ("group", "x", 0, {}), ("words", "textbox", 1, {**_words("#111111"), "parentGroupName": "group"}))
    file = next(f for f in built.rglob("visual.json") if f.parent.name == "group")
    doc = json.loads(file.read_text(encoding="utf-8"))
    del doc["visual"]
    file.write_text(json.dumps({**doc, "visualGroup": {"displayName": "g", "groupMode": "ScaleMode", "objects": {
        "background": [{"properties": {"show": _lit("true"), "color": _fill("#12212E")}}]}}}), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch)
    assert all(contrast_ratio(*both) >= 4.5 for both in colours.report_text(copy).values())


def test_a_restyle_that_fails_halfway_leaves_no_copy(tmp_path, monkeypatch, capsys):
    from vqs import restyle

    built = _page(tmp_path / "a", {}, ("words", "textbox", 1, _words("#111111")))
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "notes.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(restyle, "_keep_readable", lambda *a: {}["broken"])
    for name, left in (("new", False), ("mine", True)):
        assert main(["restyle", str(built), "--out", str(tmp_path / name)]) == 2
        assert "blocked" in capsys.readouterr().out and (tmp_path / name).exists() is left
    assert (tmp_path / "mine" / "notes.txt").read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("kind", ["shape", "actionButton"])
def test_a_dark_panel_in_a_colour_of_its_own_stays_dark(tmp_path, monkeypatch, kind):
    copy = _restyle(_page(tmp_path / "a", {}, ("panel", kind, 0, DARK)), tmp_path / "out", monkeypatch)
    fill = colours.resolve(_doc(copy, "panel")["visual"]["objects"]["fill"][0]["properties"]["fillColor"], colours.tokens(copy))
    assert colours.lightness(fill) <= 0.35


def test_a_dark_blue_banner_takes_the_brand_colour(tmp_path, monkeypatch):
    blue = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#1F3F7A")}}]}}}
    copy = _restyle(_page(tmp_path / "a", {}, ("panel", "shape", 0, blue)), tmp_path / "out", monkeypatch)
    fill = colours.resolve(_doc(copy, "panel")["visual"]["objects"]["fill"][0]["properties"]["fillColor"], colours.tokens(copy))
    assert colours.same_hue(fill, colours.tokens(copy)["dataColors"][0]) and fill != "#1F3F7A", (fill, colours.tokens(copy)["dataColors"])


def test_a_thin_dark_line_still_turns_light(tmp_path, monkeypatch):
    line = {**DARK, "position": {"x": 0, "y": 0, "z": 0, "width": 400, "height": 3}}
    copy = _restyle(_page(tmp_path / "a", {}, ("line", "shape", 0, line)), tmp_path / "out", monkeypatch)
    fill = colours.resolve(_doc(copy, "line")["visual"]["objects"]["fill"][0]["properties"]["fillColor"], colours.tokens(copy))
    assert colours.lightness(fill) > 0.5


# ---------------------------------------------------------------- numbers of bars

def _bars(place, fill="#101820", **state):
    labels = {"show": _lit("true"), "color": _fill("#202020"), **({"labelPosition": _lit(f"'{place}'")} if place else {})}
    return {"visual": {"query": {"queryState": {"Y": {"projections": [{}]}, **state}}, "objects": {
        "labels": [{"properties": labels}], "dataPoint": [{"properties": {"fill": _fill(fill)}}]}}}


@pytest.mark.parametrize(("place", "ground"), [("InsideEnd", "#101820"), ("InsideCenter", "#101820"), ("OutsideEnd", "#FFFFFF"), (None, None), ("Auto", None)])
def test_numbers_are_judged_against_the_bar_or_the_page_only_when_their_place_is_known(tmp_path, place, ground):
    built = _page(tmp_path / "a", {}, ("bars", "clusteredBarChart", 0, _bars(place)))
    grounds = {g for (_, _, path), (_, g) in colours.report_text(built).items() if "labels" in path}
    assert grounds == ({ground} if ground else set())


def test_numbers_inside_bars_of_several_colours_are_not_judged(tmp_path):
    several = _bars("InsideEnd", Series={"projections": [{}]})
    ruled = _bars("InsideEnd")
    ruled["visual"]["objects"]["dataPoint"][0]["selector"] = {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}
    built = _page(tmp_path / "a", {}, ("several", "barChart", 0, several), ("ruled", "barChart", 1, ruled))
    assert not [path for _, _, path in colours.report_text(built) if "labels" in path]


def test_numbers_inside_dark_bars_are_readable_after_a_restyle(tmp_path, monkeypatch):
    copy = _restyle(_page(tmp_path / "a", {}, ("bars", "clusteredColumnChart", 0, _bars("InsideEnd"))), tmp_path / "out", monkeypatch)
    found = [both for (_, _, path), both in colours.report_text(copy).items() if "labels" in path]
    assert found and all(contrast_ratio(*both) >= 4.5 for both in found)


# ---------------------------------------------------------------- the question for an AI

def test_the_sheet_tells_what_the_data_leaves_out(report):  # noqa: F811
    text = sheet(report)
    top = text[:text.index("PAGE ")]
    assert "DATA QUERIES" in top and 'keeps only rows where [Status] <> "Cancelled"' in top
    assert "Sales[Area] → Region[Name], SWITCHED OFF" in top and "SECURITY ROLES (their readers see less): North" in top
    assert "secret" not in top and "private" not in top


def test_a_long_report_cut_short_keeps_the_data_facts(report):  # noqa: F811
    show(report, "Orders", *(visual("card", [number("Orders")], title="A long title " * 20) for _ in range(60)))
    text = question(report, limit=5000)
    assert "CUT HERE" in text and "SWITCHED OFF" in text and "keeps only rows" in text and len(text) < 5000 + len(QUESTION) + 200


def test_the_first_0_rows_are_an_empty_table_and_not_a_cut(report):  # noqa: F811
    sales = report.parent / "R.SemanticModel" / "definition" / "tables" / "Sales.tmdl"
    text = sales.read_text(encoding="utf-8")
    for rows, said in ((0, False), (500, True)):
        sales.write_text(text.replace("Table.SelectRows(", f"Table.FirstN(X, {rows}), Y = Table.SelectRows(", 1), encoding="utf-8")
        assert ("only the first" in sheet(report)) is said


def test_a_damaged_model_is_named_and_does_not_stop_the_question(report):  # noqa: F811
    from vqs.trail import behind_pages

    class View:
        dax, rows = {}, {}

    broken = report.parent.parent / "broken"
    broken.mkdir()
    (broken / "model.bim").write_text('{"model": 5', encoding="utf-8")
    assert "damaged" in " ".join(behind_pages(View(), broken, report.parent))
    (broken / "model.bim").write_text('{"model": {"tables": [{"name": "T", "partitions": 5, "columns": "x"}]}}', encoding="utf-8")
    assert isinstance(behind_pages(View(), broken, report.parent), list)


def test_what_lies_between_two_tables_is_told(tmp_path):
    from vqs.trail import behind_pages

    class View:
        dax, rows = {"Total": "SUM(Sales[Amount])"}, {"p": [{"fields": [{"kind": "Column", "table": "Category"}]}]}

        @staticmethod
        def measures(visual):
            return ["Total"]

    def table(name, source, *columns):
        return {"name": name, "columns": [{"name": c} for c in columns], **({"partitions": [{"name": name, "source": source}]} if source else {})}

    rows = 'let S = Sql.Database("a", "b"), F = Table.SelectRows(S, each [Active] = true) in F'
    model = {"tables": [table("Category", None, "Id", "Name"), table("Product", {"type": "m", "expression": rows}, "Id", "Cat"),
                        table("Sales", {"type": "entity", "entityName": "Sales"}, "Product", "Amount"), table("Other", None, "X")],
             "relationships": [{"name": "a", "fromTable": "Product", "fromColumn": "Cat", "toTable": "Category", "toColumn": "Id", "isActive": False},
                               {"name": "b", "fromTable": "Sales", "fromColumn": "Product", "toTable": "Product", "toColumn": "Id"}]}
    (tmp_path / "model.bim").write_text(json.dumps({"model": model}), encoding="utf-8")
    text = "\n".join(lines := behind_pages(View(), tmp_path, tmp_path))
    assert "Product: the query keeps only rows where [Active] = true" in text and "0 queries" not in text and "Other" not in text
    assert "no query in the files, so rows may be left out at the source: Category, Sales" in text
    assert "Product[Cat] → Category[Id], SWITCHED OFF" in text and "Sales[Product] → Product[Id]" in text
    assert "  and 1 more" in behind_pages(View(), tmp_path, tmp_path, most=1) and not any("more" in line for line in lines)


def test_a_pbix_says_how_to_include_its_formulas():
    result = {"verdict": "pass", "report": "Sales.pbix", "pages": 1, "findings": [], "note": "n"}
    assert "Power BI template" in render_text(result) and "Power BI template" not in render_text({**result, "report": "Sales.pbip"})


# ---------------------------------------------------------------- charts that went empty

def _rows(pair, tmp_path, before, after):  # noqa: F811
    page = pages(pair[1])["Areas"]
    row = {"before": str(_shot(tmp_path / "a.png", *before)), "after": str(_shot(tmp_path / "b.png", *after))}
    look._differences({page: row}, {"before": pair[0], "after": pair[1]}, {page: (800, 400)}, expected(pair))
    return row


def test_a_card_in_the_place_of_a_chart_is_not_an_emptied_chart(pair, tmp_path):  # noqa: F811
    bars, few = [(10 + 20 * i, 30, 10, 60, 40) for i in range(4)], [(10, 30, 6, 3, 40)]
    file = next(f for f in pair[0].rglob("visual.json") if "Sales by kind" in f.read_text(encoding="utf-8"))
    was = file.read_text(encoding="utf-8")
    assert '"barChart"' in was
    file.write_text(was.replace('"barChart"', '"tableEx"'), encoding="utf-8")
    assert "nearly_empty_now" not in _rows(pair, tmp_path, bars, few)
    file.unlink()
    assert "nearly_empty_now" not in _rows(pair, tmp_path, bars, few)


def test_a_chart_that_lost_its_bars_is_named(pair, tmp_path):  # noqa: F811
    bars = [(10 + 20 * i, 30, 10, 60, 40) for i in range(4)]
    assert _rows(pair, tmp_path, bars, [(10, 30, 6, 3, 40)])["nearly_empty_now"] == ["“Sales by kind” (barChart)"]
    assert "nearly_empty_now" not in _rows(pair, tmp_path, bars, [(x, y, w, h - 15, v) for x, y, w, h, v in bars])  # smaller bars
    assert "nearly_empty_now" not in _rows(pair, tmp_path, [(0, 0, 400, 200, 250), *bars], [(0, 0, 400, 200, 20), *((x, y, w, h, 220) for x, y, w, h, _ in bars)])  # dark mode
    assert "nearly_empty_now" not in _rows(pair, tmp_path, [(10, 30, 6, 3, 40)], bars)  # it was empty before


# ---------------------------------------------------------------- names in any language

@pytest.mark.parametrize("server", [False, True])
def test_names_in_any_language_reach_a_pipe(report, server):  # noqa: F811
    show(report, "Areas", visual("card", [number("Orders")], title="Tržby → 2026 年"))
    asks = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {"name": "vqs_check", "arguments": {"report_dir": str(report)}}}]
    done = subprocess.run([sys.executable, "-m", "vqs", *(["mcp"] if server else ["check", str(report), "--ask"])], check=False, capture_output=True, timeout=120,
                          input=b"".join(json.dumps({"jsonrpc": "2.0", **ask}).encode() + b"\n" for ask in asks) if server else b"", env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"})
    assert "Tržby → 2026 年" in done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")[-500:]


# ---------------------------------------------------------------- the short answer of gate

def test_gate_in_a_few_lines(pair, capsys):  # noqa: F811
    base, head = map(str, pair)
    assert main(["gate", head, "--baseline", base, "--format", "text"]) == 0
    assert capsys.readouterr().out.strip() == "PASS: 0 new problems"
    change(pair[1], "SUM(Sales[Amount])", "SUM(Sales[Amount]) * 2")
    code = main(["gate", head, "--baseline", base, "--format", "text"])
    out = capsys.readouterr().out
    assert "Changed formulas" in out and "* 2" in out and "Overview" in out and out.startswith(("PASS", "FAIL")[code])
    assert main(["gate", head, "--baseline", base + "x", "--format", "text"]) == 2
    assert "pass" not in capsys.readouterr().out.replace("not a pass", "")


def test_gate_says_which_pages_it_cannot_judge():
    from vqs.config import default_config
    from vqs.gate import _items, _on_pictures
    from vqs.pipeline import run_check

    dark = {"foreground": "#FFFFFF", "background": None, "role": "title", "count": 1, "paragraph": 0, "unresolved": "canvas-image"}
    facts = {"rules": {"typography.text_contrast": {"readings": [{**dark, "page": p, "visual": v} for p, v in (("p1", "a"), ("p1", "b"), ("p2", "c"))]}}}
    item, = _items(run_check(facts, config=default_config())["findings"], facts)
    assert item["status"] == "blocked" and "3 texts lie on a picture" in item["message"] and item["message"].endswith("Look at the pages p1, p2")
    for detail in ({"evidence": {"unresolved": 5}}, {"evidence": {"unresolved": [{"page": "p"}], "failures": [{}]}}, {"evidence": []}, [], None):
        assert _on_pictures({"check": "typography.text_contrast", "detail": detail}) == ""


def test_gate_names_each_new_problem_in_the_short_answer(pair, capsys):  # noqa: F811
    show(pair[1], "Areas", visual("barChart", [{**of("Region", "Name")}, number("Net Sales")], title="Net sales by area", x=400))
    add(pair[1], "\tmeasure More = 1")
    assert main(["gate", str(pair[1]), "--baseline", str(pair[0]), "--format", "text"]) == 1
    assert capsys.readouterr().out.startswith("FAIL: ")
