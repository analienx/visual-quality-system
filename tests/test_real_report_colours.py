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
    _put(report, "panel", "card", {"labels": [{"properties": {"color": _slot(1, 0.4)}}]},
         {"background": [{"properties": {"color": _slot(3)}}]})
    out, _ = _dark(report, tmp_path)
    assert _run(out, tmp_path / "again", "--mode", "dark") == 0
    again = tmp_path / "again" / "Demo.Report"
    for f in out.glob("StaticResources/**/*.json"):
        assert f.read_text(encoding="utf-8") == (again / f.relative_to(out)).read_text(encoding="utf-8"), f.name
    path = ("panel", "visualContainerObjects", "background", 0, "properties", "color")
    assert _shown(out, *path) == _shown(again, *path) == DARK["surface"]
    # known: a muted KPI value becomes full-strength text the second time
    text = _shown(again, "panel", "objects", "labels", 0, "properties", "color")
    assert contrast_ratio(text, DARK["surface"]) >= 4.5


@pytest.mark.parametrize("theme", ["[1]", "not json", '{"dataColors": 5, "visualStyles": 3, "minimum": []}',
                                   '{"dataColors": ["red"], "background": {}, "textClasses": []}'])
def test_a_malformed_theme_never_crashes(report, theme):
    (report / "StaticResources/RegisteredResources/DemoTheme.json").write_text(theme, encoding="utf-8")
    found = colours.tokens(report)
    assert found["background"] == "#FFFFFF" and len(found["dataColors"]) == 8


def test_text_scales_and_shaded_marks_stay_readable(report, tmp_path, fake_ms):  # noqa: F811
    _put(report, "kpi", "cardVisual", {"referenceLabelValue": [{"properties": {"valueFontColor": _scale("#000000", "#41A4FF")}}]})
    _put(report, "drivers", "keyDriversVisual", {"keyInfluencersVisual": [{"properties": {"primaryColor": _slot(2, 0.2)}}]})
    out, _ = _dark(report, tmp_path, "--brand", "#7A1FA2")
    doc = json.loads((out / "definition/pages/T1/visuals/kpi/visual.json").read_text(encoding="utf-8"))
    [stops] = colours.scales(doc, colours.tokens(out)).values()
    assert all(contrast_ratio(c, DARK["surface"]) >= 4.5 for c in stops.values())
    mark = _shown(out, "drivers", "objects", "keyInfluencersVisual", 0, "properties", "primaryColor")
    assert contrast_ratio(mark, DARK["surface"]) >= 2.9


@pytest.mark.parametrize("brand", ["#7A1FA2", "#FFB300", "#0B5FFF"])
def test_a_scale_never_becomes_one_colour(report, tmp_path, fake_ms, brand):  # noqa: F811
    _theme(report, dataColors=["#1E2F4B", "#3B5E96"])
    mixed = _scale("#B1BFD5", "#1E2F4B")  # one end in the visual, the other from the theme
    stops = mixed["solid"]["color"]["expr"]["FillRule"]["FillRule"]["linearGradient2"]
    stops["max"]["color"] = {"ThemeDataColor": {"ColorId": 2, "Percent": 0}}
    _put(report, "map", "shapeMap", {"dataPoint": [{"properties": {"fill": mixed}}]})
    _put(report, "cells", "tableEx", {"values": [{"properties": {"backColor": _scale("#B3D8DD", "#429EAA")}}]})
    out, _ = _dark(report, tmp_path, "--brand", brand)
    for name in ("map", "cells"):
        doc = json.loads((out / "definition/pages/T1/visuals" / name / "visual.json").read_text(encoding="utf-8"))
        [ends] = colours.scales(doc, colours.tokens(out)).values()
        assert contrast_ratio(ends["min"], ends["max"]) >= 1.6, name
        assert contrast_ratio(ends["max"], DARK["surface"]) > contrast_ratio(ends["min"], DARK["surface"])
        if name == "cells":
            assert all(contrast_ratio(c, DARK["foreground"]) >= 4.4 for c in ends.values())


@pytest.mark.parametrize("brand", ["#7A1FA2", "#FFB300", "#0B5FFF"])
@pytest.mark.parametrize("ends", [("#B1BFD5", "#1E2F4B"), ("#D64550", "#118DFF")])
def test_a_map_on_the_themes_own_scale_keeps_its_shades(report, tmp_path, fake_ms, brand, ends):  # noqa: F811
    _theme(report, minimum=ends[0], center="#6A7A98", maximum=ends[1])
    stops = {k: {"color": {"expr": {"Literal": {"Value": f"'{k}Color'"}}}} for k in ("min", "max")}
    _put(report, "map", "shapeMap", {"dataPoint": [{"properties": {"fillRule": {"linearGradient2": stops}}}]})
    out, theme = _dark(report, tmp_path, "--brand", brand)
    written = json.loads((out / "definition/pages/T1/visuals/map/visual.json").read_text(encoding="utf-8"))
    rule = written["visual"]["objects"]["dataPoint"][0]["properties"]["fillRule"]["linearGradient2"]
    assert all(set(rule[k]["color"]) == {"expr"} for k in stops)  # Power BI draws nothing without the wrapper
    if ends[0] == "#D64550":
        return
    assert contrast_ratio(theme["minimum"], theme["maximum"]) >= 1.4
    assert contrast_ratio(theme["maximum"], DARK["foreground"]) >= 4.4  # also a data bar behind numbers
    doc = json.loads((out / "definition/pages/T1/visuals/map/visual.json").read_text(encoding="utf-8"))
    [ends] = colours.scales(doc, colours.tokens(out)).values()
    assert not colours.flattened({"min": "#B1BFD5", "max": "#1E2F4B"}, ends)
    head = tmp_path / "flat" / "Demo.Report"
    shutil.copytree(report, head)
    _theme(head, minimum="#A129D5", maximum="#A837D6")
    assert ("scale_flattened", "map") in {(p["rule"], p["visual"]) for p in meaning.compare(report, head)["problems"]}


def test_map_bubbles_stay_visible_when_dark_becomes_light(report, tmp_path, fake_ms):  # noqa: F811
    _theme(report, background="#111111", foreground="#FFFFFF")
    _put(report, "map", "azureMap", {"bubbleLayer": [{"properties": {"fillColor": _scale("#8A6D1B", "#E6C84F")}}]})
    assert _run(report, tmp_path / "out", "--mode", "light") == 0
    out, _ = _copy(tmp_path)
    doc = json.loads((out / "definition/pages/T1/visuals/map/visual.json").read_text(encoding="utf-8"))
    [ends] = colours.scales(doc, colours.tokens(out)).values()
    assert all(contrast_ratio(c, LIGHT["surface"]) >= 2.9 for c in ends.values())


def test_colours_from_a_measure_are_announced_when_the_mode_flips(report, tmp_path, capsys, fake_ms):  # noqa: F811
    measure = {"solid": {"color": {"expr": {"Measure": {"Expression": {}, "Property": "Colour"}}}}}
    _put(report, "cells", "tableEx", {"values": [{"properties": {"backColor": measure}}]})
    _put(report, "scale", "tableEx", {"values": [{"properties": {"backColor": _scale("#FCE4D6", "#D4EDFC")}}]})
    _dark(report, tmp_path)
    text = capsys.readouterr().out
    assert "Formulas return colours: “Colour” (1 visual on Page T1). VQS never changes formulas" in text
    assert _run(report, tmp_path / "light") == 0
    assert "Formulas return colours" not in capsys.readouterr().out


@pytest.mark.parametrize("broken", [
    {"visual": []}, {"visual": {"visualType": 3, "objects": []}, "position": "x"}, [],
    {"visual": {"visualType": "card", "objects": {"labels": {}, "legend": [3, {"properties": []}]},
                "visualContainerObjects": {"background": "x", "title": [None]}}, "position": {"x": "a"}},
    {"visual": {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": 5}]}}]}}}])
def test_malformed_visuals_and_pages_never_crash(report, tmp_path, capsys, fake_ms, broken):  # noqa: F811
    head = tmp_path / "h" / "Demo.Report"
    shutil.copytree(report, head)
    target = _add(head, "T1", "bad", "card")
    target.write_text(json.dumps(broken), encoding="utf-8")
    _run(head, tmp_path / "out", "--mode", "dark")
    assert "Traceback" not in capsys.readouterr().out
    colours.report_text(head)
    assert gate.run(str(head), baseline=report)["verdict"] in ("pass", "fail", "blocked")
    (head / "definition/pages/T1/page.json").write_text(json.dumps({"name": "T1", "objects": []}), encoding="utf-8")
    target.unlink()
    colours.report_text(head)
    _run(head, tmp_path / "out2", "--mode", "dark")
    gate.run(str(head), baseline=report)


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
    path.write_text(text.replace("#D64550", "#DBEAFE").replace("#118DFF", "#1E3A5F"), encoding="utf-8")
    ramp = pair[0] / "definition/pages/T1/visuals/var/visual.json"
    ramp.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    assert _problems(pair) == set()
    path.write_text(ramp.read_text(encoding="utf-8").replace("#DBEAFE", "#22406A"), encoding="utf-8")
    assert _problems(pair) == {("scale_flattened", "var")}
    ramp.write_text(text, encoding="utf-8")
    doc = json.loads(text)
    doc["visual"]["visualContainerObjects"]["background"][0]["properties"]["color"] = _hex("#111C2E")
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _problems(pair) == {("text_unreadable", "var")}


@pytest.mark.parametrize("was,now,flagged", [("#898989", "#D0D0D0", True), ("#747474", "#7B7B7B", False)])
def test_gate_flags_a_label_that_faded(pair, was, now, flagged):  # 3.5 to 1.5 is a loss, 4.7 to 4.2 is not
    for report, colour in zip(pair, (was, now)):
        _put_line = {"y1AxisReferenceLine": [{"properties": {"dataLabelColor": _hex(colour)}}]}
        if (report / "definition/pages/T1/visuals/line").exists():
            shutil.rmtree(report / "definition/pages/T1/visuals/line")
        _put(report, "line", "columnChart", _put_line)
    assert (("text_unreadable", "line") in _problems(pair)) is flagged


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
    assert "model not checked" in "".join(gate.github_annotations(result, workdir))
    assert "not checked" in gate.sarif(result, workdir)["runs"][0]["properties"]["model"]
    assert gate.run(str(head))["verdict"] == "blocked"  # nothing to compare with
    (base / "definition.pbir").write_text("not json", encoding="utf-8")
    assert gate.run(str(head), baseline=base)["verdict"] == "blocked"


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


def _formulas_in_the_model(report, *measures):
    folder = report.parent / "Demo.SemanticModel" / "definition" / "tables"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Looks.tmdl").write_text("table Looks\n" + "".join(f"\tmeasure {m}\n" for m in measures), encoding="utf-8")


def test_formulas_with_colours_are_named_once_with_what_does_not_suit(report, tmp_path, capsys, fake_ms):  # noqa: F811
    _formulas_in_the_model(report, "Ink = [Base Ink]", '\'Base Ink\' = "#14213D"', 'Fine = "#35C9B4"',
                           'Bar = "data:image/svg+xml;utf8,<svg><rect fill=\'#2F5D9F\'/></svg>"')

    def by(name):
        return {"solid": {"color": {"expr": {"Measure": {"Expression": {}, "Property": name}}}}}
    for n in range(3):
        _put(report, f"t{n}", "tableEx", {"values": [{"properties": {"fontColorPrimary": by("Ink")}}]})
    _put(report, "ok", "tableEx", {"values": [{"properties": {"fontColorPrimary": by("Fine")}}]})
    _put(report, "bar", "image", {"image": [{"properties": {"sourceField": {"expr": {"Measure": {"Expression": {}, "Property": "Bar"}}}}}]})
    _dark(report, tmp_path)
    text = capsys.readouterr().out
    assert text.count("Formulas return colours") == 1 and "“Ink” (#14213D; 3 visuals on Page T1)" in text
    assert "“Fine”" not in text  # readable on the dark page
    assert "Formulas draw pictures (SVG or HTML) in fixed colours: “Bar” (#2F5D9F; 1 visual on Page T1)" in text
    assert _run(report, tmp_path / "light") == 0  # nothing flips: the picture is only a note
    text = capsys.readouterr().out
    assert "CHECK in Desktop: Formulas" not in text and "“Bar”" in text


def test_darker_is_higher_stays_true_in_shaded_cells(report, tmp_path, fake_ms):  # noqa: F811
    _put(report, "heat", "pivotTable", {"values": [{"properties": {"backColor": _scale("#F4F6FA", "#6FA8D3", "#DCEAF6")}}]},
         {"title": [{"properties": {"text": _lit("'Activity | Darker cells = higher activity'")}}]})
    out, _ = _dark(report, tmp_path)
    doc = json.loads((out / "definition/pages/T1/visuals/heat/visual.json").read_text(encoding="utf-8"))
    [ends] = colours.scales(doc, colours.tokens(out)).values()
    assert contrast_ratio(ends["max"], "#000000") < contrast_ratio(ends["min"], "#000000")
    for row in ("surface", "rowAlternate"):  # the highest value stands out from the table, and all are readable
        assert contrast_ratio(ends["max"], DARK[row]) >= 1.5
    assert contrast_ratio(ends["min"], ends["max"]) >= 1.4 and contrast_ratio(ends["min"], DARK["foreground"]) >= 4.5
    assert not meaning.compare(report, out)["problems"]


def test_bars_that_shared_a_colour_still_share_it(report, tmp_path, fake_ms):  # noqa: F811
    paid = {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": {"Column": {
        "Expression": {"SourceRef": {"Entity": "T"}}, "Property": "State"}}, "Right": {"Literal": {"Value": "'Paid'"}}}}}]}
    fills = [("#E8833A", paid), ("#E8833A", {"metadata": "T.Costs"}), ("#2563EB", {"metadata": "T.Sales"})]
    _put(report, "bars", "clusteredColumnChart", {"dataPoint": [{"properties": {"fill": _hex(c)}, "selector": s} for c, s in fills]})
    out, _ = _dark(report, tmp_path)
    one, two, other = (_shown(out, "bars", "objects", "dataPoint", n, "properties", "fill") for n in range(3))
    assert one == two != other
