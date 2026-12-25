"""vqs restyle: one-command themed copy. Microsoft's CLI is always faked here."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.test_theme_engine import build_report
from vqs import meaning
from vqs import restyle as rs
from vqs.cli import main
from vqs.theme import audit_candidate, contrast_ratio, palette_presets


def _ok(errors=()):
    """A fake mscli.validate result carrying `errors` as 'CODE: message' lines."""
    lines = list(errors)
    return {"status": "invalid" if lines else "valid", "errorCount": len(lines), "warningCount": 0,
            "errors": lines, "warnings": [], "diagnostics_full": {"errors": lines, "warnings": []}}


@pytest.fixture
def fake_ms(monkeypatch):
    state = {"copy": _ok(), "source": _ok()}

    def validate(path, *a, **k):
        if "vqs-own-theme-" in str(path):
            return state.get("own", state["source"])
        return state["source"] if str(path).endswith("Demo.Report") and "src" in str(path) else state["copy"]

    monkeypatch.setattr(rs.mscli, "validate", validate)
    return state


def _tree(root: Path) -> str:
    digest = hashlib.sha256()
    for item in sorted(p for p in root.parent.rglob("*") if p.is_file()):
        digest.update(item.relative_to(root.parent).as_posix().encode() + item.read_bytes())
    return digest.hexdigest()


def _run(report, out, *extra):
    return main(["restyle", str(report), "--out", str(out), *extra])


def test_restyle_text_output_and_original_untouched(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    before = _tree(report)
    assert _run(report, tmp_path / "out") == 0
    text = capsys.readouterr().out
    assert "Open: " in text and "Demo.pbip" in text
    assert "Colours changed:" in text and "left unchanged" in text
    assert "no new errors" in text and "Original report: not modified" in text
    assert not text.lstrip().startswith("{")
    assert _tree(report) == before
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"


def test_new_microsoft_error_exits_1(tmp_path, capsys, fake_ms):
    fake_ms["source"] = _ok(["PBIR_A: old"])
    fake_ms["copy"] = _ok(["PBIR_A: old", "PBIR_A: more", "PBIR_B: new"])
    assert _run(build_report(tmp_path), tmp_path / "out") == 1
    text = capsys.readouterr().out
    assert "NEW ERRORS" in text and "PBIR_A 1 -> 2" in text and "PBIR_B 0 -> 1" in text


def test_old_problems_of_the_reports_own_theme_are_not_blamed_on_the_copy(tmp_path, capsys, fake_ms):
    fake_ms["copy"] = _ok(["PBIR_THEME: a", "PBIR_THEME: b", "PBIR_B: new"])
    fake_ms["own"] = _ok(["PBIR_THEME: a", "PBIR_THEME: b"])
    assert _run(build_report(tmp_path / "1"), tmp_path / "out1") == 1  # one is really new
    text = capsys.readouterr().out
    assert "PBIR_B 0 -> 1" in text and "PBIR_THEME" not in text
    fake_ms["copy"] = fake_ms["own"]
    assert _run(build_report(tmp_path / "2"), tmp_path / "out2") == 0
    assert "2 problems from the report's own theme" in capsys.readouterr().out


def test_preexisting_errors_are_not_new(tmp_path, fake_ms):
    fake_ms["source"] = fake_ms["copy"] = _ok(["PBIR_A: old"])
    assert _run(build_report(tmp_path), tmp_path / "out") == 0


@pytest.mark.parametrize("status", ["missing", "timeout", "error"])
def test_validator_unavailable_is_never_a_pass(tmp_path, capsys, fake_ms, status):
    fake_ms["copy"] = {"status": status, "note": "not on PATH", "errors": [], "warnings": []}
    assert _run(build_report(tmp_path), tmp_path / "out") == 2
    text = capsys.readouterr().out
    assert "not validated" in text and "This is not a pass" in text and "no new errors" not in text


def test_json_format(tmp_path, capsys, fake_ms):
    assert _run(build_report(tmp_path), tmp_path / "out", "--format", "json", "--mode", "dark") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["mode"] == "dark" and doc["validation"]["state"] == "ok" and doc["originalUnmodified"]


def test_blocked_without_traceback(tmp_path, capsys, fake_ms):
    bad = tmp_path / "Bad.Report"
    (bad / "definition").mkdir(parents=True)
    (bad / "definition" / "report.json").write_text("[1, 2]", encoding="utf-8")
    assert _run(bad, tmp_path / "out") == 2
    out = capsys.readouterr().out
    assert out.startswith("blocked: ") and "Traceback" not in out


def test_occupied_out_blocks(tmp_path, capsys, fake_ms):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.txt").write_text("x", encoding="utf-8")
    assert _run(build_report(tmp_path), tmp_path / "out") == 2
    assert capsys.readouterr().out.startswith("blocked: ")


def test_non_ascii_paths(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path / "přehled")
    assert _run(report, tmp_path / "výstup") == 0
    assert (tmp_path / "výstup" / "theme-manifest.json").is_file()


# ---- --brand
@pytest.mark.parametrize("text", ["", "0B5FFF", "#0B5FF", "#GGGGGG", "#0B5FFF,#0b5fff", "#111111,#222222,#333333,#444444",
                                  "#0B5FFF,", "#0B5FFF80"])
def test_bad_brand_blocks(tmp_path, capsys, fake_ms, text):
    assert _run(build_report(tmp_path), tmp_path / "out", "--brand", text) == 2
    out = capsys.readouterr().out
    assert out.startswith("blocked: --brand") and "Traceback" not in out
    assert not (tmp_path / "out").exists()


def test_brand_and_palette_are_exclusive(tmp_path, fake_ms):
    with pytest.raises(SystemExit):
        _run(build_report(tmp_path), tmp_path / "out", "--brand", "#0B5FFF", "--palette", "graphite-red")


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_brand_palette_is_complete_and_distinguishable(mode):
    from vqs.series_readability import categorical_series_findings
    from vqs.theme import palette_contrast_check

    palette, adjusted, _ = rs.brand_palette("#0B5FFF", mode)
    assert palette_contrast_check(palette) == []
    assert palette["dataColors"][0] == "#0B5FFF" and adjusted == []
    assert len(set(palette["dataColors"])) == 8
    assert categorical_series_findings(palette["dataColors"]) == []
    assert set(palette) == set(rs.load_palette(mode, None))


def adjusted_first(text: str) -> str:
    return text.split("brand 1 #FFD700 -> ")[1].split()[0]


def test_failing_brand_colour_is_adjusted_and_reported(tmp_path, capsys, fake_ms):
    from vqs.theme import contrast_ratio

    palette, adjusted, _ = rs.brand_palette("#FFD700,#0B5FFF", "light")  # yellow on white is ~1.4:1
    assert adjusted[0]["old"] == "#FFD700" and adjusted[0]["new"] == palette["dataColors"][0] != "#FFD700"
    assert contrast_ratio(adjusted[0]["new"], palette["surface"]) >= 3.0
    assert palette["dataColors"][1] == "#0B5FFF" and len(adjusted) == 1
    assert _run(build_report(tmp_path), tmp_path / "out", "--brand", "#FFD700") == 0
    text = capsys.readouterr().out
    assert f"brand 1 #FFD700 -> {adjusted_first(text)}" in text
    doc = json.loads((tmp_path / "out" / "theme-manifest.json").read_text(encoding="utf-8"))
    assert doc["palette"]["dataColors"][0] == adjusted[0]["new"]
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"


# ---- fixtures for --gallery
def _lit(v):
    return {"expr": {"Literal": {"Value": v}}}


def _add(report: Path, page: str, name: str, vtype: str) -> Path:
    pages = report / "definition" / "pages"
    if not (pages / page / "page.json").is_file():
        (pages / page).mkdir(parents=True)
        (pages / page / "page.json").write_text(json.dumps(
            {"name": page, "displayName": f"Page {page}", "width": 1280, "height": 720}), encoding="utf-8")
        order = json.loads((pages / "pages.json").read_text(encoding="utf-8"))
        order["pageOrder"].append(page)
        (pages / "pages.json").write_text(json.dumps(order), encoding="utf-8")
    target = pages / page / "visuals" / name / "visual.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({
        "name": name, "position": {"x": 20, "y": 20, "width": 280, "height": 180, "z": 0, "tabOrder": 0},
        "visual": {"visualType": vtype, "query": {"queryState": {}}, "objects": {},
                   "visualContainerObjects": {}}}), encoding="utf-8")
    return target


@pytest.mark.parametrize("colour", ["#6B7F32", "#D81FA9", "#C8546A", "#F0164B", "#808080", "#000000", "#FFFFFF"])
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_mid_tone_and_extreme_brands_are_not_refused(colour, mode):
    from vqs.series_readability import categorical_series_findings
    from vqs.theme import palette_contrast_check

    palette, _, _ = rs.brand_palette(colour, mode)
    assert palette_contrast_check(palette) == [] and categorical_series_findings(palette["dataColors"]) == []


def test_dark_only_palette_says_so_in_light_mode(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    assert _run(report, tmp_path / "a", "--palette", "warm-basalt") == 0
    assert "warm-basalt has no light version" in capsys.readouterr().out
    assert _run(report, tmp_path / "b", "--palette", "warm-basalt", "--mode", "dark") == 0
    assert "has no" not in capsys.readouterr().out


def test_failed_integrity_is_never_a_pass(tmp_path, capsys, fake_ms, monkeypatch):
    real = rs.audit_candidate
    monkeypatch.setattr(rs, "audit_candidate", lambda p: {**real(p), "integrityStatus": "fail"})
    assert _run(build_report(tmp_path), tmp_path / "out") == 2
    assert "Integrity check: FAIL" in capsys.readouterr().out


def _rule(*colors):
    return {"solid": {"color": {"expr": {"Conditional": {"Cases": [
        {"Condition": {"Literal": {"Value": "true"}}, "Value": {"Literal": {"Value": f"'{c}'"}}} for c in colors]}}}}}


def _table(report, name, **props):
    path = _add(report, "T1", name, "tableEx")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["objects"]["values"] = [{"properties": props, "selector": {"metadata": "Sales.Gap"}}]
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_conditional_text_keeps_hue_and_becomes_readable(tmp_path, capsys, fake_ms):
    import colorsys

    from vqs.theme import contrast_ratio, load_palette

    report = build_report(tmp_path)
    _table(report, "gap", fontColor=_rule("#35C9B4", "#BE123C"))  # the second is 2.7:1 on the dark surface
    _table(report, "cells", backColor=_rule("#E6E6E6"), fontColor=_rule("#BE123C"))
    before = _tree(report)
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    text = capsys.readouterr().out
    copy = tmp_path / "out" / "Demo.Report" / "definition" / "pages" / "T1" / "visuals"
    doc = json.loads((copy / "gap" / "visual.json").read_text(encoding="utf-8"))
    cases = doc["visual"]["objects"]["values"][0]["properties"]["fontColor"]["solid"]["color"]["expr"]["Conditional"]["Cases"]
    good, bad = (c["Value"]["Literal"]["Value"].strip("'") for c in cases)
    dark = load_palette("dark", None)
    assert good == "#35C9B4" and bad != "#BE123C"  # already readable: untouched
    assert min(contrast_ratio(bad, dark[r]) for r in ("surface", "rowAlternate")) >= 4.5
    hue = [colorsys.rgb_to_hls(*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))[0] for c in ("#BE123C", bad)]
    assert abs(hue[0] - hue[1]) < 0.02
    assert f"gap #BE123C -> {bad}" in text and "CHECK in Desktop: Page T1 / cells" in text
    # a rule that also paints the cell is reported, never guessed
    assert "#BE123C" in (copy / "cells" / "visual.json").read_text(encoding="utf-8")
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass" and _tree(report) == before


def _kpi(report, name, color):
    path = _add(report, "T1", name, "card")
    if color is None:
        return
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["objects"]["labels"] = [{"properties": {"color": {"solid": {"color": _lit(f"'{color}'")}}}}]
    path.write_text(json.dumps(doc), encoding="utf-8")


def _kpi_color(tmp_path, name, out="out"):
    path = tmp_path / out / "Demo.Report" / "definition" / "pages" / "T1" / "visuals" / name / "visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc["visual"]["objects"]["labels"][0]["properties"]["color"]["solid"]["color"]["expr"]["Literal"]["Value"]


def test_red_kpis_stand_out_from_cards_without_their_own_colour(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    for i in range(6):
        _kpi(report, f"k{i}", None)  # the usual case: only the exceptions carry a colour
    for name in ("bad1", "bad2"):
        _kpi(report, name, "#BE123C")
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    [line] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("Meaning kept")]
    assert "2 visuals on Page T1 #BE123C -> " in line


def test_red_kpi_that_stands_out_stays_red(tmp_path, capsys, fake_ms):
    from vqs.theme import contrast_ratio, load_palette

    report = build_report(tmp_path)
    for i in range(4):
        _kpi(report, f"k{i}", "#111111")
    _kpi(report, "bad", "#BE123C")
    _kpi(report, "brandblue", "#0B5FFF")  # negative control: a standout that is not a status colour
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    dark, red = load_palette("dark", None), _kpi_color(tmp_path, "bad").strip("'")
    assert int(red[1:3], 16) > 1.5 * int(red[3:5], 16) and contrast_ratio(red, dark["surface"]) >= 4.5
    assert f"Meaning kept: Page T1 / bad #BE123C -> {red}" in capsys.readouterr().out
    for name in ("k0", "brandblue"):
        assert _kpi_color(tmp_path, name).strip("'") == dark["foreground"]
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"


def test_red_on_most_kpis_is_old_styling_and_is_replaced(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    for i in range(6):
        _kpi(report, f"r{i}", "#BE123C")
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    assert "Meaning kept" not in capsys.readouterr().out
    assert _kpi_color(tmp_path, "r0") != "'#BE123C'"


def _edit(report, visual, change, page="T1"):
    path = report / "definition" / "pages" / page / "visuals" / visual / "visual.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc["visual"])
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _restyled(tmp_path, visual, out="out"):
    path = tmp_path / out / "Demo.Report" / "definition" / "pages" / "T1" / "visuals" / visual / "visual.json"
    return json.loads(path.read_text(encoding="utf-8"))["visual"]


def _map(report, low, high, title):
    _add(report, "T1", "map", "shapeMap")
    stops = {k: {"color": {"Literal": {"Value": f"'{c}'"}}} for k, c in (("min", low), ("max", high))}

    def change(visual):
        visual.setdefault("objects", {})["dataPoint"] = [{"properties": {"fill": {"solid": {"color": {"expr": {
            "FillRule": {"FillRule": {"linearGradient2": stops}}}}}}}}]
        visual["visualContainerObjects"] = {"title": [{"properties": {"text": _lit(f"'{title}'")}}]}
    _edit(report, "map", change)


def _scale(tmp_path):
    rule = _restyled(tmp_path, "map")["objects"]["dataPoint"][0]["properties"]["fill"]["solid"]["color"]["expr"]
    stops = rule["FillRule"]["FillRule"]["linearGradient2"]
    return [stops[k]["color"]["Literal"]["Value"].strip("'") for k in ("min", "max")]


@pytest.mark.parametrize("extra", [["--mode", "dark"], ["--mode", "dark", "--brand", "#0B5FFF,#FF7A00"]])
def test_map_that_says_darker_is_higher_stays_true(tmp_path, capsys, fake_ms, extra):
    from vqs.theme import contrast_ratio, load_palette

    report = build_report(tmp_path)
    _map(report, "#DCE8FC", "#1F56BB", "Sales · darker = higher")
    assert _run(report, tmp_path / "out", *extra) == 0
    low, high = _scale(tmp_path)
    assert contrast_ratio(high, "#000000") * 1.5 < contrast_ratio(low, "#000000")  # still darker = higher
    assert contrast_ratio(high, load_palette("dark", None)["surface"]) >= 3.0  # and the top value is visible
    assert "colour scale is reversed" not in capsys.readouterr().out
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"


@pytest.mark.parametrize("palette", palette_presets())
@pytest.mark.parametrize("mode,low,high,words", [("dark", "#DCE8FC", "#1F56BB", "darker = higher"),
                                                 ("light", "#1F56BB", "#DCE8FC", "lighter = higher")])
def test_every_palette_keeps_a_described_scale_and_passes_its_own_gate(tmp_path, capsys, fake_ms, palette, mode, low, high, words):
    report = build_report(tmp_path)
    _map(report, low, high, f"Sales · {words}")
    assert _run(report, tmp_path / "out", "--mode", mode, "--palette", palette) == 0
    head = next((tmp_path / "out").glob("*.Report"))
    assert [p for p in meaning.compare(report, head)["problems"] if "scale" in p["rule"]] == []
    ends = [contrast_ratio(c, "#000000") for c in _scale(tmp_path)]
    assert max(ends) >= 1.5 * min(ends) and (ends[1] < ends[0]) == (mode == "dark")


def test_reversed_scale_without_a_description_is_reported(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    _map(report, "#DCE8FC", "#1F56BB", "Sales")
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    assert "Page T1 / map: the colour scale is reversed, higher values are now lighter" in capsys.readouterr().out


def test_scale_that_keeps_its_direction_is_not_reported(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    _map(report, "#DCE8FC", "#1F56BB", "Sales · darker = higher")
    assert _run(report, tmp_path / "out", "--mode", "light") == 0
    assert "map" not in capsys.readouterr().out


def test_target_line_and_muted_text_keep_their_meaning(tmp_path, capsys, fake_ms):
    from vqs.theme import contrast_ratio, load_palette

    report = build_report(tmp_path)
    _add(report, "T1", "goal", "barChart")
    _edit(report, "goal", lambda v: v.setdefault("objects", {}).update(xAxisReferenceLine=[{"properties": {
        "lineColor": {"solid": {"color": _lit("'#D97706'")}},
        "dataLabelColor": {"solid": {"color": _lit("'#92400E'")}}}}], yAxisReferenceLine=[{"properties": {
            "lineColor": {"solid": {"color": _lit("'#808080'")}}}}]))  # negative control: a neutral line
    _add(report, "T1", "head", "textbox")
    colours = ["#101828", "#52617A", "#1F56BB", "#FFFFFF"]  # title, subtitle, blue heading, text on a banner
    _edit(report, "head", lambda v: v.setdefault("objects", {}).update(general=[{"properties": {"paragraphs": [
        {"textRuns": [{"value": "x", "textStyle": {"color": c}}]} for c in colours]}}]))
    assert _run(report, tmp_path / "out", "--mode", "dark") == 0
    dark = load_palette("dark", None)
    objects = _restyled(tmp_path, "goal")["objects"]

    def colour(axis, prop):
        return objects[axis][0]["properties"][prop]["solid"]["color"]["expr"]["Literal"]["Value"].strip("'")

    assert rs._is_status(colour("xAxisReferenceLine", "lineColor"))
    assert rs._is_status(colour("xAxisReferenceLine", "dataLabelColor"))
    assert contrast_ratio(colour("xAxisReferenceLine", "dataLabelColor"), dark["surface"]) >= 4.5
    assert colour("yAxisReferenceLine", "lineColor") == dark["outline"]
    runs = [p["textRuns"][0]["textStyle"]["color"]
            for p in _restyled(tmp_path, "head")["objects"]["general"][0]["properties"]["paragraphs"]]
    assert runs == [dark["foreground"], dark["mutedForeground"], dark["foreground"], dark["foreground"]]
    assert audit_candidate(tmp_path / "out")["integrityStatus"] == "pass"


def test_out_inside_the_project_says_what_to_do(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    assert _run(report, report.parent / "result") == 2
    assert "must be outside the report's project folder" in capsys.readouterr().out


# ---- --gallery
def _gallery(tmp_path, report, *extra):
    return _run(report, tmp_path / "g", "--gallery", *extra), tmp_path / "g" / "restyle-gallery.html"


def test_gallery_is_self_contained_escaped_and_complete(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    for i in range(12):
        path = _add(report, "T1", f"v{i}", "barChart")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"]["visualContainerObjects"]["title"] = [{"properties": {"text": _lit("'<script>x</script>'")}}]
    doc["position"]["width"] = 1000
    path.write_text(json.dumps(doc), encoding="utf-8")
    hidden = _add(report, "T1", "hid", "HIDDENTYPE")
    doc = json.loads(hidden.read_text(encoding="utf-8"))
    hidden.write_text(json.dumps({**doc, "isHidden": True}), encoding="utf-8")
    before = _tree(report)
    rc, page = _gallery(tmp_path, report)
    text = page.read_text(encoding="utf-8")
    assert rc == 0 and str(page) in capsys.readouterr().out
    assert text.count("<svg") == 33 and "not a Power BI render" in text  # 18 dark + 15 light, no duplicates
    assert "--palette warm-basalt --mode dark" in text and "--palette warm-basalt --mode light" not in text
    assert "<script" not in text and "&lt;script&gt;" in text and "HIDDENTYPE" not in text
    assert "http" not in text.replace("http://www.w3.org/2000/svg", "").replace("http-equiv", "")
    assert "Page T1" in text  # the busiest page is the default
    assert _tree(report) == before and [p.name for p in page.parent.iterdir()] == [page.name]


def test_gallery_blocks_on_unknown_page_and_broken_report(tmp_path, capsys, fake_ms):
    report = build_report(tmp_path)
    rc, page = _gallery(tmp_path, report, "--page", "nope")
    assert rc == 2 and "no such page" in capsys.readouterr().out and not page.exists()
    assert _run(report, tmp_path / "o", "--page", "nope") == 2  # --page alone is refused, not ignored
    _add(report, "T1", "broken", "barChart").write_text("[1]", encoding="utf-8")
    rc, page = _gallery(tmp_path, report)
    assert rc == 2 and capsys.readouterr().out.count("blocked: ") == 2 and not page.exists()
