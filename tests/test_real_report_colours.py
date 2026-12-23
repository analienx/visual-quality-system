"""Faults found by rendering Microsoft's public sample reports, rebuilt here as small made-up reports."""
from __future__ import annotations

import json
import shutil

import pytest

from tests.test_gate import MINI_REPORT
from tests.test_restyle import _add, _lit, _run, fake_ms  # noqa: F401 - pytest fixture
from tests.test_theme_engine import build_report
from vqs import colours, gate, meaning
from vqs.theme import audit_candidate, contrast_ratio, load_palette

DARK, LIGHT = load_palette("dark", None), load_palette("light", None)


def _hex(value):
    return {"solid": {"color": _lit(f"'{value}'")}}


def _slot(number, percent=0):
    return {"solid": {"color": {"expr": {"ThemeDataColor": {"ColorId": number, "Percent": percent}}}}}


def _scale(low, high, mid=None):
    stops = {"min": low, "max": high, **({"mid": mid} if mid else {})}
    return {"solid": {"color": {"expr": {"FillRule": {"Input": {"Measure": {}}, "FillRule": {
        f"linearGradient{len(stops)}": {k: {"color": {"Literal": {"Value": f"'{v}'"}}} for k, v in stops.items()}}}}}}}


def _put(report, name, kind, objects=None, chrome=None, **position):
    path = _add(report, "T1", name, kind)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"].update(objects=objects or {}, visualContainerObjects=chrome or {})
    doc["position"].update(position)
    path.write_text(json.dumps(doc), encoding="utf-8")


def _theme(report, **changes):
    path = report / "StaticResources" / "RegisteredResources" / "DemoTheme.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **changes}), encoding="utf-8")


def _copy(tmp_path):
    report = tmp_path / "out" / "Demo.Report"
    return report, json.loads(next((report / "StaticResources/RegisteredResources").glob("*.json")).read_text(encoding="utf-8"))


def _shown(report, name, *path):
    node = json.loads((report / "definition/pages/T1/visuals" / name / "visual.json").read_text(encoding="utf-8"))["visual"]
    for step in path:
        node = node[step]
    return colours.resolve(node, colours.tokens(report))


@pytest.fixture
def report(tmp_path):
    return build_report(tmp_path)


def _dark(report, tmp_path, *extra):
    assert _run(report, tmp_path / "out", "--mode", "dark", *extra) == 0
    out, theme = _copy(tmp_path)
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"
    return out, theme


def test_the_reports_own_theme_keeps_its_sizes_fonts_and_switches(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, textClasses={"callout": {"fontSize": 21, "fontFace": "DIN", "color": "#111111"}},
           visualStyles={"card": {"*": {"labels": [{"fontSize": 19, "color": {"solid": {"color": "#111111"}}}],
                                        "wordWrap": [{"show": True}]}}})
    _, theme = _dark(report, tmp_path)
    assert theme["textClasses"]["callout"] == {"fontSize": 21, "fontFace": "DIN", "color": DARK["foreground"]}
    assert "fontSize" not in theme["textClasses"]["title"]  # a size the report did not set is not invented
    card = theme["visualStyles"]["card"]["*"]
    assert card["labels"][0]["fontSize"] == 19 and card["wordWrap"] == [{"show": True}]
    assert card["labels"][0]["color"] == {"solid": {"color": DARK["foreground"]}}


def test_every_named_text_colour_is_readable(report, tmp_path, fake_ms):  # noqa: F811
    _, theme = _dark(report, tmp_path)
    for name in ("foreground", "foregroundNeutralSecondary", "foregroundNeutralTertiary", "foregroundNeutralLight"):
        assert contrast_ratio(theme[name], DARK["surface"]) >= 4.5, name
    for name in ("minimum", "center", "maximum"):  # also drawn as data bars behind numbers
        assert contrast_ratio(theme[name], DARK["foreground"]) >= 4.4, name
    gridline = theme["visualStyles"]["*"]["*"]["valueAxis"][0]["gridlineColor"]["solid"]["color"]
    assert contrast_ratio(gridline, DARK["surface"]) < 2


def test_white_and_grey_theme_slots_stay_structure(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, dataColors=["#3B5E96", "#FFFFFF", "#EEEEEE", "#EA1313", "#118DFF"])
    _put(report, "panel", "card", {"labels": [{"properties": {"color": _slot(5)}}]},
         {"background": [{"properties": {"color": _slot(3)}}]})
    _put(report, "table", "tableEx", {"values": [{"properties": {
        "backColorPrimary": _slot(3), "backColorSecondary": _slot(4, 0.6), "fontColorPrimary": _slot(1)}}]})
    out, theme = _dark(report, tmp_path)
    assert colours.is_neutral(theme["dataColors"][1]) and colours.lightness(theme["dataColors"][1]) < 0.3
    assert _shown(out, "panel", "visualContainerObjects", "background", 0, "properties", "color") == DARK["surface"]
    assert colours.signal(_shown(out, "panel", "objects", "labels", 0, "properties", "color")) == "red"
    row = _shown(out, "table", "objects", "values", 0, "properties", "backColorSecondary")
    assert colours.lightness(row) < 0.3  # Power BI would tint it towards white
    assert theme["dataColors"][0] == DARK["dataColors"][0]  # the first real chart colour leads


def test_slots_used_only_for_chart_data_take_the_palette(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, dataColors=["#3B5E96", "#808080", "#EA1313"])
    _put(report, "bars", "barChart", {"dataPoint": [
        {"selector": {"data": [{"scopeId": {"x": i}}]}, "properties": {"fill": _slot(i)}} for i in (2, 3, 4)]})
    assert _dark(report, tmp_path)[1]["dataColors"] == DARK["dataColors"]


def test_fixed_white_and_black_follow_the_mode(report, tmp_path, fake_ms):  # noqa: F811
    # Theme colours 0 and 1 are pure white and black in Power BI, whatever the theme says.
    _put(report, "chart", "barChart", {"legend": [{"properties": {"labelColor": _slot(1)}}]},
         {"background": [{"properties": {"color": _slot(0)}}]})
    assert colours.resolve(_slot(1), {**colours.tokens(report), "foreground": "#ABCDEF"}) == "#000000"
    out, _ = _dark(report, tmp_path)
    assert _shown(out, "chart", "objects", "legend", 0, "properties", "labelColor") == DARK["foreground"]
    assert _shown(out, "chart", "visualContainerObjects", "background", 0, "properties", "color") == DARK["surface"]


def test_in_a_dark_report_white_was_the_text(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, background="#111111", foreground="#FFFFFF")
    _put(report, "chart", "columnChart", {"y1AxisReferenceLine": [{"properties": {"lineColor": _slot(0, -0.1)}}],
                                          "legend": [{"properties": {"labelColor": _slot(0)}}]},
         {"background": [{"properties": {"color": _slot(1)}}]})
    assert _run(report, tmp_path / "out", "--mode", "light") == 0
    out, _ = _copy(tmp_path)
    assert _shown(out, "chart", "visualContainerObjects", "background", 0, "properties", "color") == LIGHT["surface"]
    assert _shown(out, "chart", "objects", "legend", 0, "properties", "labelColor") == LIGHT["foreground"]
    line = _shown(out, "chart", "objects", "y1AxisReferenceLine", 0, "properties", "lineColor")
    assert contrast_ratio(line, LIGHT["surface"]) >= 4.5


@pytest.mark.parametrize("low,least", [("#118DFF", 2.9), ("#DBEAFE", 1.1)])  # the second was pale and may stay pale
@pytest.mark.parametrize("brand", ["#7A1FA2", "#FFD700"])
def test_the_faint_end_of_a_ramp_stays_as_visible_as_it_was(report, tmp_path, fake_ms, low, least, brand):  # noqa: F811
    _put(report, "ramp", "lineChart", {"dataPoint": [{"properties": {"fill": _scale(low, "#0B1F3A")}}]})
    assert _run(report, tmp_path / "out", "--brand", brand) == 0
    out, _ = _copy(tmp_path)
    doc = json.loads((out / "definition/pages/T1/visuals/ramp/visual.json").read_text(encoding="utf-8"))
    stops = next(iter(colours.scales(doc, colours.tokens(out)).values()))
    faint, strong = (contrast_ratio(stops[k], LIGHT["surface"]) for k in ("min", "max"))
    assert least <= faint < strong / 1.2
    if least < 2:
        assert faint < 2


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_red_to_blue_scale_keeps_both_meanings(report, tmp_path, fake_ms, mode):  # noqa: F811
    _put(report, "var", "barChart", {"dataPoint": [{"properties": {"fill": _scale("#D64550", "#118DFF", "#E6E6E6")}}]})
    _put(report, "ramp", "barChart", {"dataPoint": [{"properties": {"fill": _scale("#DBEAFE", "#1E3A5F")}}]})
    assert _run(report, tmp_path / "out", "--mode", mode, "--brand", "#7A1FA2,#FFB300") == 0
    out, _ = _copy(tmp_path)
    found = {}
    for name in ("var", "ramp"):
        doc = json.loads((out / "definition/pages/T1/visuals" / name / "visual.json").read_text(encoding="utf-8"))
        found[name] = next(iter(colours.scales(doc, colours.tokens(out)).values()))
    assert colours.same_hue("#D64550", found["var"]["min"]) and colours.same_hue("#118DFF", found["var"]["max"])
    assert colours.same_hue(found["ramp"]["max"], "#7A1FA2")  # negative control: a plain ramp takes the brand


def test_a_scale_that_uses_the_themes_colours_keeps_them_behind_text(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, minimum="#FCE4D6", center="#FAFAFA", maximum="#D4EDFC")
    _put(report, "tile", "cardVisual", {"fillCustom": [{"properties": {
        "fillColor": _scale("minColor", "maxColor", "midColor")}}]})
    out, _ = _dark(report, tmp_path)
    doc = json.loads((out / "definition/pages/T1/visuals/tile/visual.json").read_text(encoding="utf-8"))
    stops = next(iter(colours.scales(doc, colours.tokens(out)).values()))
    assert colours.same_hue("#FCE4D6", stops["min"]) and colours.same_hue("#D4EDFC", stops["max"])
    assert all(contrast_ratio(c, DARK["foreground"]) >= 4.4 for c in stops.values())


def test_a_named_measure_keeps_its_signal_colour(report, tmp_path, fake_ms):  # noqa: F811
    _put(report, "plan", "clusteredColumnChart", {"dataPoint": [
        {"selector": {"metadata": "Fact.Overspent"}, "properties": {"fill": _slot(5)}},  # #B45309
        {"selector": {"metadata": "Fact.Within plan"}, "properties": {"fill": _slot(2)}}]})
    out, _ = _dark(report, tmp_path, "--brand", "#7A1FA2")
    path = ("properties", "fill")
    assert colours.signal(_shown(out, "plan", "objects", "dataPoint", 0, *path)) == "amber"
    assert colours.same_hue(_shown(out, "plan", "objects", "dataPoint", 1, *path), "#7A1FA2")


def test_text_on_a_banner_and_painted_cells_stay_readable(report, tmp_path, fake_ms):  # noqa: F811
    _put(report, "banner", "shape", {"fill": [{"properties": {"show": _lit("true")}},
                                             {"selector": {"id": "default"}, "properties": {"fillColor": _hex("#2C4771")}}]})
    _put(report, "words", "textbox", {"general": [{"properties": {"paragraphs": [
        {"textRuns": [{"value": "Won", "textStyle": {"color": "#FFFFFF"}}]}]}}]}, z=5)
    _put(report, "bars", "tableEx", {"columnFormatting": [{"properties": {"dataBars": {
        "positiveColor": _hex("#A0D1FF"), "axisColor": _hex("#FFFFFF")}}}]}, x=600)
    cell = {"solid": {"color": {"expr": {"Conditional": {"Cases": [{"Value": {"Literal": {"Value": "'#F7A1A1'"}}}]}}}}}
    _put(report, "cells", "tableEx", {"values": [{"properties": {"backColor": cell}}]}, x=600)
    out, _ = _dark(report, tmp_path, "--brand", "#FFB300")
    text = colours.report_text(out)
    [(ink, ground)] = [v for k, v in text.items() if k[1] == "words"]
    assert contrast_ratio(ink, ground) >= 4.5 and colours.same_hue(ground, "#FFB300")
    bar = _shown(out, "bars", "objects", "columnFormatting", 0, "properties", "dataBars", "positiveColor")
    assert contrast_ratio(bar, DARK["foreground"]) >= 4.5 and colours.same_hue(bar, "#A0D1FF")
    painted = _shown(out, "cells", "objects", "values", 0, "properties", "backColor", "solid", "color", "expr",
                     "Conditional", "Cases", 0, "Value")
    assert contrast_ratio(painted, DARK["foreground"]) >= 4.5 and colours.same_hue(painted, "#F7A1A1")


def test_white_shapes_are_not_painted_in_the_brand_colour(report, tmp_path, fake_ms):  # noqa: F811
    _put(report, "sheet", "shape", {"fill": [{"properties": {"fillColor": _hex("#FFFFFF")}}]})
    _put(report, "strip", "shape", {"fill": [{"properties": {"fillColor": _hex("#2C4771")}}]})
    out, _ = _dark(report, tmp_path)
    assert _shown(out, "sheet", "objects", "fill", 0, "properties", "fillColor") == DARK["surface"]
    assert _shown(out, "strip", "objects", "fill", 0, "properties", "fillColor") == DARK["accent"]


def test_a_second_restyle_keeps_theme_and_panels(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, dataColors=["#3B5E96", "#FFFFFF"], minimum="#FCE4D6", maximum="#D4EDFC")
    _put(report, "panel", "card", {"labels": [{"properties": {"color": _slot(1)}}]},
         {"background": [{"properties": {"color": _slot(3)}}]})
    out, _ = _dark(report, tmp_path)
    assert _run(out, tmp_path / "again", "--mode", "dark") == 0
    again = tmp_path / "again" / "Demo.Report"
    for f in (*out.glob("StaticResources/**/*.json"), out / "definition/pages/T1/visuals/panel/visual.json"):
        assert f.read_text(encoding="utf-8") == (again / f.relative_to(out)).read_text(encoding="utf-8"), f.name


@pytest.mark.parametrize("theme", ["[1]", "not json", '{"dataColors": 5, "visualStyles": 3, "minimum": []}',
                                   '{"dataColors": ["red"], "background": {}, "textClasses": []}'])
def test_a_malformed_theme_never_crashes(report, theme):
    (report / "StaticResources/RegisteredResources/DemoTheme.json").write_text(theme, encoding="utf-8")
    found = colours.tokens(report)
    assert found["background"] == "#FFFFFF" and len(found["dataColors"]) == 8


# ---- the gate sees the same faults
@pytest.fixture
def pair(tmp_path):
    base = build_report(tmp_path / "a")
    _put(base, "var", "barChart", {"dataPoint": [{"properties": {"fill": _scale("#D64550", "#118DFF")}}],
                                   "legend": [{"properties": {"labelColor": _slot(1)}}]},
         {"background": [{"properties": {"color": _slot(0)}}]})
    _put(base, "panel", "tableEx", {"values": [{"properties": {"backColorPrimary": _slot(8), "fontColorPrimary": _slot(1)}}]})
    _theme(base, dataColors=["#3B5E96"] * 6 + ["#FFFFFF"])
    head = tmp_path / "b" / "src" / "Demo.Report"
    shutil.copytree(base, head)
    return base, head


def _problems(pair):
    return {(p["rule"], p["visual"]) for p in meaning.compare(*pair)["problems"]}


def test_gate_reports_a_theme_that_turns_white_rows_lime(pair):
    assert _problems(pair) == set()
    _theme(pair[1], dataColors=["#3B5E96"] * 6 + ["#9CE444"])
    assert _problems(pair) == {("background_became_colour", "panel")}


def test_gate_reports_text_and_scales_that_lost_their_meaning(pair):
    path = pair[1] / "definition/pages/T1/visuals/var/visual.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("#D64550", "#50146A").replace("#118DFF", "#E3BFF2"), encoding="utf-8")
    assert _problems(pair) == {("scale_colours_lost", "var")}
    doc = json.loads(text)
    doc["visual"]["visualContainerObjects"]["background"][0]["properties"]["color"] = _hex("#111C2E")
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _problems(pair) == {("text_unreadable", "var")}


# ---- two reports on the same online model
def _online(tmp_path, name, link):
    report = tmp_path / f"{name}.Report"
    shutil.copytree(MINI_REPORT, report)
    (report / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": link}), encoding="utf-8")
    return report


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


SAME = {"byConnection": {"connectionString": "Data Source=x;initial catalog=Sales"}}


def test_gate_compares_reports_on_the_same_online_model(workdir):
    base, head = (_online(workdir, n, SAME) for n in ("base", "head"))
    result = gate.run(str(head), baseline=base)
    assert result["verdict"] == "pass" and "not checked" in gate.compact(result)["model"]
    assert gate.run(str(head))["verdict"] == "blocked"  # nothing to compare with


@pytest.mark.parametrize("link", [{"byConnection": {"connectionString": "Data Source=x;initial catalog=Other"}},
                                  {"byConnection": {}}, {"byConnection": []}, {"byConnection": {"connectionString": ""}}, []])
def test_gate_still_blocks_when_the_online_model_is_not_proven_the_same(workdir, link):
    base, head = _online(workdir, "base", SAME), _online(workdir, "head", link)
    assert gate.run(str(head), baseline=base)["verdict"] == "blocked"
    assert gate.run(str(base), baseline=head)["verdict"] == "blocked"
    if link != SAME:
        twin = _online(workdir, "twin", link)
        if not (isinstance(link, dict) and isinstance(link["byConnection"], dict) and any(link["byConnection"].values())):
            assert gate.run(str(twin), baseline=head)["verdict"] == "blocked"
