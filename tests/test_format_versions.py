"""Report formats and validator answers found in 220 public reports. All examples here are made up."""
from __future__ import annotations

import json
import shutil

import pytest

from tests.test_theme_engine import build_report
from vqs import colours, gate, meaning, restyle, theme
from vqs.cli import main
from vqs.pbir import read_report_files
from vqs.powerbi.author import mscli

BASE = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/"


def _formats(folder, **versions):
    for kind, pattern in (("report", "report.json"), ("page", "pages/*/page.json"),
                          ("visualContainer", "pages/*/visuals/*/visual.json")):
        for file in (folder / "definition").glob(pattern):
            doc = json.loads(file.read_text(encoding="utf-8"))
            doc["$schema"] = f"{BASE}{kind}/{versions[kind]}/schema.json"
            file.write_text(json.dumps(doc), encoding="utf-8")


def _rules(report):
    return {issue["rule"] for issue in read_report_files(report)["issues"]}


@pytest.mark.parametrize("report_format,page,visual,readable", [
    ("1.0.0", "1.0.0", "1.4.0", True), ("2.1.0", "2.0.0", "2.4.0", True), ("3.9.0", "2.7.0", "2.31.0", True),
    ("4.0.0", "2.0.0", "2.4.0", False), ("3.3.0", "3.0.0", "2.4.0", False), ("3.3.0", "2.0.0", "3.0.0", False)])
def test_every_minor_version_is_read_and_an_unknown_major_blocks(tmp_path, report_format, page, visual, readable):
    report = build_report(tmp_path)
    _formats(report, report=report_format, page=page, visualContainer=visual)
    assert not _rules(report) & {"unsupported_report_version", "unsupported_schema"} if readable else (
        _rules(report) & {"unsupported_report_version", "unsupported_schema"})


@pytest.mark.parametrize("schema", [None, 7, "", BASE.replace("microsoft", "example") + "report/3.3.0/schema.json",
                                    BASE + "report/3.3/schema.json", BASE + "report/3.3.0/schema.json/x"])
def test_a_strange_report_schema_blocks(tmp_path, schema):
    report = build_report(tmp_path)
    file = report / "definition" / "report.json"
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "$schema": schema}), encoding="utf-8")
    assert _rules(report) & {"unsupported_report_version", "report_metadata_incomplete"} or main(
        ["gate", str(report), "--baseline", str(report)]) == 2


def _answer(*urls, errors=()):
    items = [{"message": f'JSON Schema "{u}" could not be fetched; schema validation skipped for: x'} for u in urls]
    groups = {"PBIR_SCHEMA_UNREACHABLE": {"severity": "warning", "items": items}} if items else {}
    if errors:
        groups["PBIR_X"] = {"severity": "error", "items": [{"message": e} for e in errors]}
    result = "failed" if errors else "succeededWithWarnings" if items else "succeeded"
    return mscli._structured(json.dumps({"data": {
        "result": result, "errorCount": len(errors), "warningCount": len(items), "diagnostics": groups}}), int(bool(errors)))


def test_an_unpublished_schema_is_named_but_an_outage_is_not_a_check():
    new_format = BASE + "visualContainer/2.99.0/schema.json"
    partly, offline = _answer(new_format), _answer(new_format, BASE + "pagesMetadata/1.0.0/schema.json")
    assert mscli.not_checked(partly) is None and partly["missingSchemas"] == [new_format]
    assert "unreachable" in mscli.not_checked(offline)
    no_page_index = _answer(new_format, BASE + "versionMetadata/1.0.0/schema.json")
    assert "unreachable" in mscli.not_checked(no_page_index)
    assert mscli.schema_gap(partly, _answer()) and not mscli.schema_gap(partly, partly)
    assert mscli.introduced(partly, partly, same_folder=False) == []
    worse = _answer(new_format, errors=["bad"])
    assert [r["code"] for r in mscli.introduced(partly, worse, same_folder=True)] == ["PBIR_X"]


def test_the_reports_own_theme_is_compared_under_the_same_schema(tmp_path, monkeypatch):
    """Microsoft's validator checks a theme's schema only when the theme names one, as the copy's does."""
    from vqs import restyle

    monkeypatch.setattr(restyle.colours, "custom_theme", lambda _r: {"name": "Own", "textClasses": {}})
    seen = []

    def validate(folder):
        seen.append(json.loads(next(folder.rglob("VQSOwnTheme.json")).read_text(encoding="utf-8")))
        return _answer(errors=["old"])
    copy, report = _answer(errors=["old"]), build_report(tmp_path)
    check = restyle.compare_validation(_answer(), copy)
    assert check["state"] == "new_errors"
    restyle._discount_own_theme(report, copy, check, validate)
    assert check["state"] == "ok" and check["own_theme_problems"] == 1 and seen[0]["$schema"] == theme.THEME_SCHEMA


def _with_bim(tmp_path, name, text):
    report = build_report(tmp_path / name)
    for old in report.parent.glob("*.SemanticModel"):
        shutil.rmtree(old)
    model = report.parent / "Old.SemanticModel"
    model.mkdir()
    (model / "model.bim").write_text(text, encoding="utf-8")
    pbir = report / "definition.pbir"
    pbir.write_text(json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../Old.SemanticModel"}}}),
                    encoding="utf-8")
    return report


def test_gate_compares_an_older_model_file_as_a_whole(tmp_path):
    base, same, changed = (_with_bim(tmp_path, n, t) for n, t in (("a", "{}"), ("b", "{}"), ("c", '{"x": 1}')))
    result = gate.run(str(same), baseline=base, style_only=True)
    assert result["verdict"] == "pass" and "as a whole" in result["model"]
    assert gate.run(str(changed), baseline=base, style_only=True)["verdict"] == "fail"
    assert gate.run(str(same))["verdict"] == "blocked"  # nothing to compare the unread model with
    (same.parent / "Old.SemanticModel" / "model.bim").unlink()
    assert gate.run(str(same), baseline=base, style_only=True)["verdict"] == "blocked"


@pytest.mark.parametrize("group", ["y1AxisReferenceLine", "xAxisReferenceLine", "referenceLine"])
def test_a_red_target_line_stays_red(tmp_path, monkeypatch, group):
    report = build_report(tmp_path / "src")
    visual = next(f for f in report.rglob("visual.json") if "Chart" in f.read_text(encoding="utf-8"))
    doc = json.loads(visual.read_text(encoding="utf-8"))
    doc["visual"].setdefault("objects", {})[group] = [{"properties": {"lineColor": {"solid": {"color": {"expr": {
        "Literal": {"Value": "'#E31B1E'"}}}}}}, "selector": {"id": "1"}}]
    visual.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")]) == 0
    assert "status_colour_lost" not in {p["rule"] for p in meaning.compare(
        report, next((tmp_path / "out").glob("*.Report")))["problems"]}


def _color_visual(report, change):
    visual = next(f for f in report.rglob("visual.json") if "Chart" in f.read_text(encoding="utf-8"))
    doc = json.loads(visual.read_text(encoding="utf-8"))
    change(doc["visual"])
    visual.write_text(json.dumps(doc), encoding="utf-8")
    return visual


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_scale_the_page_calls_darker_keeps_its_direction(tmp_path, monkeypatch, mode):
    report = build_report(tmp_path / "src")
    stop = lambda c: {"color": {"Literal": {"Value": f"'{c}'"}}}

    def change(visual):
        visual["visualType"] = "filledMap"
        visual["objects"] = {"dataPoint": [{"properties": {"fill": {"solid": {"color": {"expr": {"FillRule": {
            "Input": {}, "FillRule": {"linearGradient2": {"min": stop("#f9bba9"), "max": stop("#F15628")}}}}}}}}}]}
        visual["note"] = "darker means more"
    visual = _color_visual(report, change)
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    main(["restyle", str(report), "--palette", "petrol-gold", "--mode", mode, "--out", str(tmp_path / "out")])
    copy = next((tmp_path / "out").glob("*.Report"))
    ends = next(iter(colours.scales(json.loads((copy / visual.relative_to(report)).read_text(encoding="utf-8")),
                                    colours.tokens(copy)).values()))
    assert colours.lightness(ends["min"]) > colours.lightness(ends["max"])
    assert "scale_contradicts_text" not in {p["rule"] for p in meaning.compare(report, copy)["problems"]}


def test_a_barely_tinted_background_does_not_turn_into_a_colour(tmp_path, monkeypatch):
    report = build_report(tmp_path / "src")
    themed = json.loads((report / "definition" / "report.json").read_text(encoding="utf-8"))
    themed["themeCollection"]["customTheme"] = {"name": "Own.json", "type": "RegisteredResources",
                                                "reportVersionAtImport": {"visual": "2.4.0", "report": "3.0.0", "page": "2.0.0"}}
    (report / "definition" / "report.json").write_text(json.dumps(themed), encoding="utf-8")
    own = report / "StaticResources" / "RegisteredResources" / "Own.json"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text(json.dumps({"name": "Own.json", "dataColors": ["#89D3EA"] * 8}), encoding="utf-8")
    page = next(report.rglob("page.json"))
    doc = json.loads(page.read_text(encoding="utf-8"))
    doc["objects"] = {"background": [{"properties": {"color": {"solid": {"color": {"expr": {
        "ThemeDataColor": {"ColorId": 7, "Percent": 0.6}}}}}}}]}
    page.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    main(["restyle", str(report), "--brand", "#6B2FA0,#FFB300", "--mode", "light", "--out", str(tmp_path / "out")])
    problems = meaning.compare(report, next((tmp_path / "out").glob("*.Report")))["problems"]
    assert "background_became_colour" not in {p["rule"] for p in problems}


def test_several_models_do_not_block_a_report_that_names_an_online_one(tmp_path):
    reports = []
    for name in ("a", "b"):
        report = build_report(tmp_path / name)
        for model in ("One", "Two"):
            folder = report.parent / f"{model}.SemanticModel" / "definition"
            folder.mkdir(parents=True)
            (folder / "model.tmdl").write_text("model Model", encoding="utf-8")
        (report / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {
            "byConnection": {"connectionString": "Data Source=x;initial catalog=Demo"}}}), encoding="utf-8")
        reports.append(report)
    assert gate.run(str(reports[1]), baseline=reports[0], style_only=True)["verdict"] == "pass"
    (reports[1] / "definition.pbir").write_text(json.dumps({"version": "4.0", "datasetReference": {}}), encoding="utf-8")
    assert gate.run(str(reports[1]), baseline=reports[0], style_only=True)["verdict"] == "blocked"


def test_a_path_windows_cannot_copy_is_said_in_plain_words(tmp_path, monkeypatch, capsys):
    report = build_report(tmp_path / "src")

    def fail(*_a, **_k):
        raise shutil.Error([("long/file.json", "copy", "[WinError 3]")])
    monkeypatch.setattr(theme.shutil, "copytree", fail)
    assert main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")]) == 2
    assert "shorter --out" in capsys.readouterr().out


@pytest.mark.parametrize("kind,expected", [("funnel", {"show", "color"}), ("barChart", {"show", "labelColor"})])
def test_axis_text_is_coloured_by_the_name_each_chart_knows(tmp_path, monkeypatch, kind, expected):
    report = build_report(tmp_path / "src")

    def change(visual):
        visual["visualType"] = kind
        visual["objects"] = {"categoryAxis": [{"properties": {"show": {"expr": {"Literal": {"Value": "true"}}}}}]}
    visual = _color_visual(report, change)
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")])
    copy = next((tmp_path / "out").glob("*.Report")) / visual.relative_to(report)
    axis = json.loads(copy.read_text(encoding="utf-8"))["visual"]["objects"]["categoryAxis"]
    assert set(axis[0]["properties"]) == expected


def _restyled_page(tmp_path, monkeypatch, objects=None, mode="light", box=None):
    """(page objects, slicer objects) of the restyled copy; `box` moves the first chart."""
    report = build_report(tmp_path / "src")
    page = next(report.rglob("page.json"))
    doc = json.loads(page.read_text(encoding="utf-8"))
    doc.update(width=1280, height=720, objects=objects or {})
    page.write_text(json.dumps(doc), encoding="utf-8")
    for n, visual in enumerate(sorted(page.parent.glob("visuals/*/visual.json"))):
        doc = json.loads(visual.read_text(encoding="utf-8"))
        doc["position"] = {"x": 40 + 60 * n, "y": 40, "z": 0, "width": 40, "height": 100}
        if n == 0:
            doc["visual"].update(visualType="slicer", objects={"header": [{"properties": {}}]})
            doc["position"].update(box or {})
        visual.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--palette", "petrol-gold", "--mode", mode, "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    first = min((copy / page.relative_to(report)).parent.glob("visuals/*/visual.json"))
    slicer = json.loads(first.read_text(encoding="utf-8"))
    chosen = json.loads((tmp_path / "out" / "theme-manifest.json").read_text(encoding="utf-8"))["palette"]
    return json.loads((copy / page.relative_to(report)).read_text(encoding="utf-8"))["objects"], slicer["visual"][
        "objects"], chosen


def test_a_see_through_dark_page_has_a_dark_margin_behind_it(tmp_path, monkeypatch):
    half = {"background": [{"properties": {"transparency": {"expr": {"Literal": {"Value": "50D"}}}}}]}
    page, _, palette = _restyled_page(tmp_path / "dark", monkeypatch, half, "dark")
    assert palette["canvas"] in json.dumps(page["outspace"])
    page, _, _ = _restyled_page(tmp_path / "light", monkeypatch, half, "light")
    assert "outspace" not in page


@pytest.mark.parametrize("box,role", [({}, "canvas"), ({"x": 0}, "surface"), ({"width": 200}, "surface")])
def test_visuals_that_touch_stay_one_area_with_the_page(tmp_path, monkeypatch, box, role):
    page, _, palette = _restyled_page(tmp_path, monkeypatch, box=box)
    assert palette["canvas"] != palette["surface"] and palette[role] in json.dumps(page["background"])


@pytest.mark.parametrize("colour,role", [("#FFFFFF", "surface"), ("#F0F0F0", "canvas")])
def test_a_page_that_was_not_one_area_with_its_visuals_stays_apart(tmp_path, monkeypatch, colour, role):
    plain = {"background": [{"properties": {"color": theme._inline_color(colour)}}]}
    page, _, palette = _restyled_page(tmp_path, monkeypatch, plain, box={"x": 0})
    assert palette[role] in json.dumps(page["background"])


@pytest.mark.parametrize("base,style", [
    ("Fluent2-CY26SU08", None), ("CY24SU10", {"color": {"solid": {"color": "#EAEAEA"}}}), ("CY24SU10", "odd")])
def test_the_theme_decides_the_colour_of_a_page_without_its_own(tmp_path, monkeypatch, base, style):
    monkeypatch.setattr(colours, "tokens", lambda r, real=colours.tokens: {**real(r), "fluent": base.startswith("Fluent")})
    monkeypatch.setattr(colours, "custom_theme", lambda r: {"visualStyles": {"page": {"*": {"background": [style]}}}})
    page, _, palette = _restyled_page(tmp_path, monkeypatch, box={"x": 0})
    assert palette["surface" if style == "odd" else "canvas"] in json.dumps(page["background"])


@pytest.mark.parametrize("apart,seamless", [(0, 1), (1, 2), (2, 0)])
def test_all_plain_pages_of_a_report_look_alike(tmp_path, apart, seamless):
    report, copy = tmp_path / "A.Report", tmp_path / "B.Report"
    for n in range(apart + 1):
        folder = report / "definition" / "pages" / f"p{n}"
        (folder / "visuals" / "v").mkdir(parents=True)
        (folder / "page.json").write_text(json.dumps({"width": 1280, "height": 720}), encoding="utf-8")
        (folder / "visuals" / "v" / "visual.json").write_text(json.dumps({
            "position": {"x": 40 if n else 0, "y": 40, "width": 100, "height": 100},
            "visual": {"visualType": "barChart"}}), encoding="utf-8")
    shutil.copytree(report, copy)
    for page in copy.rglob("page.json"):
        page.write_text(json.dumps({"objects": {"background": [{"properties": {
            "color": theme._inline_color("#EAF4F2")}}]}}), encoding="utf-8")
    assert restyle._keep_seamless(report, copy, {"canvas": "#EAF4F2", "surface": "#FFFFFF"}) == seamless
    assert sum("#FFFFFF" in page.read_text(encoding="utf-8") for page in copy.rglob("page.json")) == seamless


def test_slicers_have_no_strips_behind_title_and_items(tmp_path, monkeypatch):
    _, slicer, palette = _restyled_page(tmp_path, monkeypatch)
    assert "background" not in slicer["header"][0]["properties"]
    assert palette["surface"] in json.dumps(slicer["items"][0]["properties"]["background"])


@pytest.mark.parametrize("brand,own,light", [
    ("#6B2FA0,#FFB300", {}, True), ("#FFB300,#6B2FA0", {}, False), ("#6B2FA0,#FFB300", {"dataPoint": []}, False),
    ("#6B2FA0,#FFB300", {"labels": [{"properties": []}]}, True), ("#6B2FA0,#FFB300", {"labels": []}, True)])
def test_funnel_numbers_are_readable_on_their_bars(tmp_path, monkeypatch, brand, own, light):
    report = build_report(tmp_path / "src")
    file = min(report.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["visual"].update(visualType="funnel", objects=own)
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    out = tmp_path / "out"
    assert main(["restyle", str(report), "--brand", brand, "--mode", "dark", "--out", str(out)]) == 0
    ink = json.loads((out / "theme-manifest.json").read_text(encoding="utf-8"))["palette"]["foreground"]
    copy = json.loads((next(out.glob("*.Report")) / file.relative_to(report)).read_text(encoding="utf-8"))
    assert (ink in json.dumps(copy["visual"]["objects"].get("labels"))) is light


@pytest.mark.parametrize("kind,fill_group,ink_group,ink_name,fill,ink", [
    ("actionButton", "fill", "text", "fontColor", "#E31B1E", "#FFFFFF"),
    ("cardVisual", "fillCustom", "value", "fontColor", "#F6F6F6", "#141414")])
def test_dark_mode_leaves_no_light_button_or_card(tmp_path, monkeypatch, kind, fill_group, ink_group, ink_name, fill, ink):
    from vqs.colours import contrast
    report = build_report(tmp_path / "src")
    file = next(report.glob("definition/pages/*/visuals/*/visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    colour = lambda c: {"solid": {"color": {"expr": {"Literal": {"Value": f"'{c}'"}}}}}
    doc["visual"].update(visualType=kind, objects={
        fill_group: [{"properties": {"fillColor": colour(fill)}, "selector": {"id": "default"}}],
        ink_group: [{"properties": {ink_name: colour(ink)}, "selector": {"id": "default"}}]})
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    out = tmp_path / "out"
    assert main(["restyle", str(report), "--brand", "#2F9BFF", "--mode", "dark", "--out", str(out)]) == 0
    objects = json.loads((next(out.glob("*.Report")) / file.relative_to(report)).read_text(encoding="utf-8"))["visual"]["objects"]
    get = lambda g, k: objects[g][0]["properties"][k]["solid"]["color"]["expr"]["Literal"]["Value"].strip("'")
    new_fill, new_ink = get(fill_group, "fillColor"), get(ink_group, ink_name)
    assert contrast(new_fill, "#FFFFFF") > 2 and contrast(new_fill, new_ink) >= 4.5


@pytest.mark.parametrize("kind,group,prop,size,mode,dimmed", [
    ("gauge", "background", "color", (310, 396), "dark", True),
    ("shape", "fill", "fillColor", (1280, 80), "dark", True),
    ("actionButton", "fill", "fillColor", (1280, 720), "dark", True),
    ("actionButton", "fill", "fillColor", (120, 36), "dark", True),
    ("actionButton", "fill", "fillColor", (67, 22), "dark", True),
    ("shape", "fill", "fillColor", (16, 16), "dark", False),  # a marker is an accent
    ("lineChart", "visualTooltip", "background", (400, 300), "dark", True),
    ("shape", "background", "color", (1280, 4), "dark", False),  # so is a thin strip
    ("lineChart", "dataPoint", "fill", (400, 300), "dark", False),
    ("slicer", "items", "background", (200, 300), "dark", True),
    ("tableEx", "values", "backColorPrimary", (500, 300), "dark", True),
    ("gauge", "background", "color", (310, 396), "light", False),
    ("shape", "fill", "fillColor", ("wide", None), "dark", False)])
def test_dark_mode_dims_panels_that_take_a_theme_colour(tmp_path, monkeypatch, kind, group, prop, size, mode, dimmed):
    from vqs.colours import contrast
    report = build_report(tmp_path / "src")
    file = min(report.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    themed = {"ThemeDataColor": {"ColorId": 3, "Percent": 0}}
    entry = [{"properties": {prop: {"solid": {"color": {"expr": themed}}}}}]
    holder = "visualContainerObjects" if group in ("background", "visualTooltip") else "objects"
    doc["visual"].update({"visualType": kind, "objects": {}, "visualContainerObjects": {}, holder: {group: entry}})
    doc["position"].update(width=size[0], height=size[1])
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    out = tmp_path / "out"
    assert main(["restyle", str(report), "--brand", "#2F9BFF,#FFF200", "--mode", mode, "--out", str(out)]) == 0
    copy = json.loads((next(out.glob("*.Report")) / file.relative_to(report)).read_text(encoding="utf-8"))
    expr = copy["visual"][holder][group][0]["properties"][prop]["solid"]["color"]["expr"]
    if dimmed:
        assert contrast(expr["Literal"]["Value"].strip("'"), "#FFFFFF") > 4.5
    else:
        assert expr == themed


@pytest.mark.parametrize("change", [
    {"objects": []}, {"objects": "x"}, {"objects": {"background": "x", "outspace": 3}}, {"objects": {"background": [7]}},
    {"width": "1280"}, {"height": None}, {"objects": {"outspace": [{"properties": 5}]}}])
def test_a_wrongly_shaped_page_never_crashes_restyle(tmp_path, monkeypatch, change):
    report = build_report(tmp_path / "src")
    page = next(report.rglob("page.json"))
    page.write_text(json.dumps({**json.loads(page.read_text(encoding="utf-8")), **change}), encoding="utf-8")
    for n, visual in enumerate(sorted(page.parent.glob("visuals/*/visual.json"))[:3]):
        doc = json.loads(visual.read_text(encoding="utf-8"))
        doc["position"] = [{"x": "0"}, [], {"x": 0, "y": 0, "width": 9, "height": 9}][n]
        visual.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--palette", "petrol-gold", "--out", str(tmp_path / "out")]) in (0, 1, 2)


@pytest.mark.parametrize("through,margin,seen", [
    ("0D", None, "#102030"), ("50D", None, "#889098"), ("50D", "#102030", "#102030"), ("odd", None, "#102030")])
def test_gate_judges_text_on_the_page_colour_a_reader_sees(through, margin, seen):
    def fill(colour, transparency="0D"):
        return [{"properties": {"color": theme._inline_color(colour),
                                "transparency": {"expr": {"Literal": {"Value": transparency}}}}}]
    page = {"objects": {"background": fill("#102030", through), **({"outspace": fill(margin)} if margin else {})}}
    found = colours._paper(page, {})
    assert all(abs(a - b) < 0.01 for a, b in zip(colours.rgb(found), colours.rgb(seen)))


@pytest.mark.parametrize("shape,behind", [((175, 25, 50, 10), "#FFFFFF"), ((0, 0, 400, 80), "#2F9BFF")])
def test_only_a_shape_covering_half_is_the_background_of_a_text(tmp_path, shape, behind):
    from vqs import colours

    def ink(color):
        return {"solid": {"color": {"expr": {"Literal": {"Value": f"'{color}'"}}}}}

    box = dict(zip(("x", "y", "width", "height"), shape))
    docs = {
        "under": {"position": {**box, "z": 1}, "visual": {"visualType": "shape", "objects": {
            "fill": [{"properties": {"fillColor": ink("#2F9BFF")}}]}}},
        "over": {"position": {"x": 0, "y": 0, "width": 400, "height": 60, "z": 2}, "visual": {
            "visualType": "slicer", "visualContainerObjects": {
                "background": [{"properties": {"show": {"expr": {"Literal": {"Value": "false"}}}}}],
                "title": [{"properties": {"fontColor": ink("#EEEEEE")}}]}}}}
    page = {"objects": {"background": [{"properties": {"color": ink("#FFFFFF"),
                                                       "transparency": {"expr": {"Literal": {"Value": "0D"}}}}}]}}
    rows = colours.page_text(page, docs, colours.tokens(tmp_path))
    assert [ground for name, _, _, ground in rows if name == "over"] == [behind]


def _themed(slot, percent=0):
    return {"solid": {"color": {"expr": {"ThemeDataColor": {"ColorId": slot, "Percent": percent}}}}}


def _restyled_visual(tmp_path, monkeypatch, **change):
    report = build_report(tmp_path / "src")
    file = min(report.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["visual"].update(change)
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    out = tmp_path / "out"
    assert main(["restyle", str(report), "--brand", "#2F9BFF,#FFF200", "--mode", "dark", "--out", str(out)]) == 0
    copy = next(out.glob("*.Report"))
    theme_file = next(copy.glob("StaticResources/RegisteredResources/VQS*.json"))
    return json.loads((copy / file.relative_to(report)).read_text(encoding="utf-8"))["visual"], json.loads(
        theme_file.read_text(encoding="utf-8"))


def _hex(color):
    return color["solid"]["color"]["expr"]["Literal"]["Value"].strip("'")


def test_dark_mode_colours_the_area_around_the_page_and_keeps_dark_shades_dark(tmp_path, monkeypatch):
    from vqs.colours import lightness

    entry = [{"properties": {"color": _themed(3, -0.5)}}]
    visual, theme_doc = _restyled_visual(tmp_path, monkeypatch, visualContainerObjects={"background": entry})
    outspace = theme_doc["visualStyles"]["page"]["*"]["outspace"][0]
    assert lightness(outspace["color"]["solid"]["color"]) < 0.3
    color = visual["visualContainerObjects"]["background"][0]["properties"]["color"]
    assert color == _themed(3, -0.5)  # half of a yellow is already dark: not turned into a pale panel


def test_a_funnel_bar_makes_room_for_its_recoloured_numbers(tmp_path, monkeypatch):
    from vqs.colours import contrast

    # White numbers on a pale tint: in dark mode the numbers turn dark and so does the tint.
    objects = {"labels": [{"properties": {"color": _themed(0)}}], "dataPoint": [{"properties": {"fill": _themed(2, 0.4)}}]}
    visual, _ = _restyled_visual(tmp_path, monkeypatch, visualType="funnel", objects=objects)
    label = _hex(visual["objects"]["labels"][0]["properties"]["color"])
    assert contrast(label, _hex(visual["objects"]["dataPoint"][0]["properties"]["fill"])) >= 4.5


def test_tooltip_text_follows_its_dimmed_background(tmp_path, monkeypatch):
    from vqs.colours import contrast

    dark = {"solid": {"color": {"expr": {"Literal": {"Value": "'#202020'"}}}}}
    tip = [{"properties": {"background": _themed(3), "titleFontColor": dark, "valueFontColor": dark}}]
    visual, _ = _restyled_visual(tmp_path, monkeypatch, visualContainerObjects={"visualTooltip": tip})
    props = visual["visualContainerObjects"]["visualTooltip"][0]["properties"]
    for name in ("titleFontColor", "valueFontColor"):
        assert contrast(_hex(props[name]), _hex(props["background"])) >= 4.5


def test_a_pale_table_stripe_turns_into_a_quiet_dark_one(tmp_path, monkeypatch):
    from vqs.colours import mix

    objects = {"values": [{"properties": {"backColorSecondary": _themed(3, 0.6)}}]}
    visual, theme_doc = _restyled_visual(tmp_path, monkeypatch, visualType="tableEx", objects=objects)
    stripe = _hex(visual["objects"]["values"][0]["properties"]["backColorSecondary"])
    assert stripe == mix(theme_doc["dataColors"][1], theme_doc["background"], 0.6)


@pytest.mark.parametrize("change", [
    {"objects": "x"}, {"objects": [1]}, {"objects": {"labels": "x", "dataPoint": 3}},
    {"objects": {"labels": [{"properties": "y"}], "dataPoint": ["x"]}},
    {"objects": {"labels": [{"properties": {"color": _themed(0)}}], "dataPoint": ["x", {"properties": 5}]}},
    {"visualContainerObjects": "x"}, {"visualContainerObjects": {"visualTooltip": [{"properties": 5}]}}])
def test_a_wrongly_shaped_funnel_or_tooltip_never_crashes_restyle(tmp_path, monkeypatch, change):
    report = build_report(tmp_path / "src")
    file = min(report.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["visual"].update({"visualType": "funnel", **change})
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--brand", "#2F9BFF,#FFF200", "--mode", "dark",
                 "--out", str(tmp_path / "out")]) in (0, 1, 2)


def _with_theme(tmp_path, name="Own.json", base=False, **styles):
    report = build_report(tmp_path / name)
    folder = report / "StaticResources" / ("SharedResources/BaseThemes" if base else "RegisteredResources")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps({"name": "Own", "visualStyles": {k: {"*": v} for k, v in styles.items()}}),
                               encoding="utf-8")
    file = report / "definition" / "report.json"
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc.setdefault("themeCollection", {})["baseTheme" if base else "customTheme"] = {
        "name": name.removesuffix(".json") if base else name, "type": "SharedResources" if base else "RegisteredResources"}
    file.write_text(json.dumps(doc), encoding="utf-8")
    return report


def _new_styles(report, tmp_path, monkeypatch, mode):
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    out = tmp_path / f"out-{mode}"
    assert main(["restyle", str(report), "--brand", "#2F9BFF", "--mode", mode, "--out", str(out)]) == 0
    return json.loads(next(out.rglob("VQS*.json")).read_text(encoding="utf-8"))["visualStyles"]


@pytest.mark.parametrize("mode, panel, text", [("dark", "#BCD9FF", "#455A64"), ("light", "#0A2A5C", "#9ADCDC")])
@pytest.mark.parametrize("base", [False, True])
def test_panels_and_texts_a_theme_sets_for_one_visual_type_stay_readable(tmp_path, monkeypatch, mode, panel, text, base):
    solid = {"solid": {"color": panel}}
    report = _with_theme(tmp_path, base=base, slicer={"background": [{"color": solid, "transparency": 20}]}, lineChart={
        "title": [{"fontColor": {"solid": {"color": text}}, "fontSize": 14}],
        "categoryAxis": [{"labelColor": {"solid": {"color": text}}}]})
    styles = _new_styles(report, tmp_path, monkeypatch, mode)
    slicer, chart = styles["slicer"]["*"], styles["lineChart"]["*"]
    ground = styles["*"]["*"]["background"][0]["color"]["solid"]["color"]
    # Of a theme below the report's own one only the colours are taken: Power BI keeps applying the rest itself.
    assert (slicer["background"][0].get("transparency"), chart["title"][0].get("fontSize")) == ((None, None) if base else (20, 14))
    assert theme.contrast_ratio(slicer["header"][0]["fontColor"]["solid"]["color"],
                          slicer["background"][0]["color"]["solid"]["color"]) >= 4.5
    for shown in (chart["title"][0]["fontColor"], chart["categoryAxis"][0]["labelColor"]):
        assert theme.contrast_ratio(shown["solid"]["color"], ground) >= 4.5


@pytest.mark.parametrize("styles", [3, {"slicer": 3}, {"slicer": {"*": 3}}, {"slicer": {"*": {"background": 3, "title": [3]}}},
                                    {"slicer": {"*": {"background": [{"color": [1]}], "title": [{"fontColor": 5}]}}}])
def test_a_wrongly_shaped_theme_style_is_skipped(tmp_path, monkeypatch, styles):
    report = _with_theme(tmp_path)
    file = next(report.rglob("Own.json"))
    file.write_text(json.dumps({"name": "Own", "visualStyles": styles}), encoding="utf-8")
    assert colours.tokens(report)["panels"] == {}
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")]) in (0, 2)


def test_gate_sees_light_text_on_a_panel_that_only_the_theme_colours(tmp_path):
    def write(name, panel):
        report = _with_theme(tmp_path, name, slicer={"background": [{"color": {"solid": {"color": panel}}}]})
        file = min(report.rglob("visual.json"))
        doc = json.loads(file.read_text(encoding="utf-8"))
        doc["visual"] = {"visualType": "slicer", "objects": {"header": [{"properties": {"fontColor": {"solid": {"color": {
            "expr": {"Literal": {"Value": "'#F1F5F9'"}}}}}}}]}}
        file.write_text(json.dumps(doc), encoding="utf-8")
        return report
    dark, light = write("Dark.json", "#111C2E"), write("Light.json", "#BCD9FF")
    assert "text_unreadable" in {p["rule"] for p in meaning.compare(dark, light)["problems"]}
    assert "text_unreadable" not in {p["rule"] for p in meaning.compare(dark, dark)["problems"]}


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_green_number_in_a_new_card_stays_green(tmp_path, monkeypatch, mode):
    report = build_report(tmp_path / "src")
    files = sorted(report.rglob("visual.json"))[:3]
    assert len(files) == 3
    for file, color in zip(files, ("#16A34A", "#1F2937", "#1F2937")):
        doc = json.loads(file.read_text(encoding="utf-8"))
        doc["visual"] = {"visualType": "cardVisual", "objects": {"value": [{"properties": {"fontColor": {"solid": {"color": {
            "expr": {"Literal": {"Value": f"'{color}'"}}}}}}, "selector": {"id": "default"}}]}}
        file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", mode, "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    shown = [_hex(json.loads((copy / f.relative_to(report)).read_text(encoding="utf-8"))["visual"]["objects"]["value"][0][
        "properties"]["fontColor"]) for f in files]
    assert colours.signal(shown[0]) == "green" and not colours.signal(shown[1])


PICTURE = {"image": {"name": {"expr": {"Literal": {"Value": "'a.png'"}}}, "url": {"expr": {"ResourcePackageItem": {
    "PackageName": "RegisteredResources", "PackageType": 1, "ItemName": "a.png"}}}}}


def _with_picture(folder, picture=PICTURE, transparency="0D"):
    report = build_report(folder)
    file = min(report.rglob("page.json"))
    page = json.loads(file.read_text(encoding="utf-8"))
    page["objects"] = {"background": [{"properties": {"image": picture, "transparency": {
        "expr": {"Literal": {"Value": transparency}}}}}]}
    file.write_text(json.dumps(page), encoding="utf-8")
    return report, file.relative_to(report)


@pytest.mark.parametrize("mode, picture, before, after", [
    ("dark", PICTURE, "0D", 85), ("light", PICTURE, "0D", 0), ("dark", PICTURE, "90D", 90), ("dark", {"image": None}, "0D", None),
    ("dark", [], "0D", None)])
def test_a_page_picture_makes_room_for_the_dark_page(tmp_path, monkeypatch, capsys, mode, picture, before, after):
    report, page = _with_picture(tmp_path / "src", picture, before)
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", mode, "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    assert colours.page_picture(json.loads((copy / page).read_text(encoding="utf-8"))) == after
    assert ("85% see-through" in capsys.readouterr().out) == (after == 85)
    assert "picture_not_adapted" not in {p["rule"] for p in meaning.compare(report, copy)["problems"]}


def test_gate_names_a_dark_page_that_kept_its_picture(tmp_path, monkeypatch):
    report, page = _with_picture(tmp_path / "src")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    doc = json.loads((copy / page).read_text(encoding="utf-8"))
    doc["objects"]["background"][0]["properties"]["transparency"]["expr"]["Literal"]["Value"] = "0D"
    (copy / page).write_text(json.dumps(doc), encoding="utf-8")
    assert "picture_not_adapted" in {p["rule"] for p in meaning.compare(report, copy)["problems"]}
    assert "picture_not_adapted" not in {p["rule"] for p in meaning.compare(copy, copy)["problems"]}


def test_text_on_a_see_through_page_is_judged_by_the_dark_margin(tmp_path, monkeypatch):
    report = build_report(tmp_path / "src")
    page = min(report.rglob("page.json"))
    doc = json.loads(page.read_text(encoding="utf-8"))
    doc["objects"] = {"background": [{"properties": {"transparency": {"expr": {"Literal": {"Value": "100D"}}}}}]}
    page.write_text(json.dumps(doc), encoding="utf-8")
    file = min(page.parent.rglob("visual.json"))
    visual = json.loads(file.read_text(encoding="utf-8"))
    visual["visual"] = {"visualType": "lineChart", "objects": {"categoryAxis": [{"properties": {"labelColor": {"solid": {"color": {
        "expr": {"Literal": {"Value": "'#333333'"}}}}}}}]}, "visualContainerObjects": {"background": [
            {"properties": {"show": {"expr": {"Literal": {"Value": "false"}}}}}]}}
    file.write_text(json.dumps(visual), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "dark", "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    shown = json.loads((copy / file.relative_to(report)).read_text(encoding="utf-8"))["visual"]["objects"]["categoryAxis"][0]
    margin = colours.tokens(copy)["margin"]
    assert colours.lightness(margin) < 0.3
    assert theme.contrast_ratio(_hex(shown["properties"]["labelColor"]), margin) >= 4.5


@pytest.mark.parametrize("mode, kept", [("light", True), ("dark", False)])
def test_white_text_on_a_page_picture_stays_white_while_the_picture_stays(tmp_path, monkeypatch, mode, kept):
    report, page = _with_picture(tmp_path / "src")
    file = min((report / page).parent.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["visual"] = {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
        {"value": "Sales", "textStyle": {"color": "#FFFFFF"}}]}]}}]}}
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", mode, "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    run = json.loads((copy / file.relative_to(report)).read_text(encoding="utf-8"))["visual"]["objects"]["general"][0][
        "properties"]["paragraphs"][0]["textRuns"][0]["textStyle"]["color"]
    if kept:
        assert run == "#FFFFFF"
    else:
        assert theme.contrast_ratio(run, colours.tokens(copy)["margin"]) >= 4.5


def _card_on(folder, under, own=None):
    """A white-numbered card on a visual of type `under`, or on a panel of its `own`."""
    report = build_report(folder)
    file = min(min(report.rglob("page.json")).parent.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    panel = [{"properties": {"show": {"expr": {"Literal": {"Value": "true" if own else "false"}}}, **(own or {})}}]
    doc["visual"] = {"visualType": "card", "objects": {"labels": [{"properties": {"color": {"solid": {"color": {
        "expr": {"Literal": {"Value": "'#FFFFFF'"}}}}}}}]}, "visualContainerObjects": {"background": panel}}
    doc["position"] = {"x": 20, "y": 20, "z": 9, "width": 100, "height": 60}
    file.write_text(json.dumps(doc), encoding="utf-8")
    if under:
        doc.update(name="under", visual={"visualType": under}, position={"x": 0, "y": 0, "z": 1, "width": 400, "height": 300})
        (file.parent.parent / "under").mkdir()
        (file.parent.parent / "under" / "visual.json").write_text(json.dumps(doc), encoding="utf-8")
    return report, file.relative_to(report)


BY_VALUE = {"color": {"solid": {"color": {"expr": {"Conditional": {"Cases": [{"Condition": {"Literal": {"Value": "true"}}, "Value": {
    "Literal": {"Value": "'#a1343c'"}}}]}}}}}}


@pytest.mark.parametrize("under, own, kept", [("image", None, True), (None, None, False), ("image", BY_VALUE, False)])
def test_only_text_on_a_picture_keeps_its_colour(tmp_path, monkeypatch, under, own, kept):
    report, file = _card_on(tmp_path / "src", under, own)
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "light", "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    visual = json.loads((copy / file).read_text(encoding="utf-8"))["visual"]
    assert (_hex(visual["objects"]["labels"][0]["properties"]["color"]) == "#FFFFFF") == kept


@pytest.mark.parametrize("run", [{"value": "Sales", "textStyle": {"fontSize": "20pt"}}, {"value": "Sales"}])
def test_text_without_a_colour_of_its_own_stays_readable_on_a_coloured_page(tmp_path, monkeypatch, run):
    report, _ = _card_on(tmp_path / "src", None)
    page = min(report.rglob("page.json"))
    doc = json.loads(page.read_text(encoding="utf-8"))
    doc["objects"] = {"background": [{"properties": {"color": {"solid": {"color": {"expr": {"ThemeDataColor": {
        "ColorId": 2, "Percent": 0}}}}}, "transparency": {"expr": {"Literal": {"Value": "0D"}}}}}]}
    page.write_text(json.dumps(doc), encoding="utf-8")
    file = min(page.parent.rglob("visual.json"))
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["visual"] = {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [run]}]}}]}}
    file.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "light", "--brand", "#4B0F7A", "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    rows = [pair for (_, visual, _), pair in colours.report_text(copy).items() if visual == file.parent.name]
    assert rows and all(theme.contrast_ratio(*pair) >= 4.5 for pair in rows)


def test_text_on_a_picture_that_already_has_its_colour_is_not_written_again(tmp_path, monkeypatch):
    report, file = _card_on(tmp_path / "src", "image")
    doc = json.loads((report / file).read_text(encoding="utf-8"))
    white = {"solid": {"color": {"expr": {"ThemeDataColor": {"ColorId": 0, "Percent": 0}}}}}
    doc["visual"]["objects"]["labels"][0]["properties"]["color"] = white
    (report / file).write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(mscli, "validate", lambda *a, **k: _answer())
    assert main(["restyle", str(report), "--mode", "light", "--out", str(tmp_path / "out")]) == 0
    copy = next((tmp_path / "out").glob("*.Report"))
    assert json.loads((copy / file).read_text(encoding="utf-8"))["visual"]["objects"]["labels"][0]["properties"]["color"] == white
