"""xray agent findings: stable ids, exact fixes and the design checks (with negative controls)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_xray import _cat_query, _dp_entry, _make_minimal_report, _visual_doc
from vqs.xray import flat_findings, format_xray_markdown, xray_report


def _lit(value: str) -> dict:
    return {"expr": {"Literal": {"Value": value}}}


def _card(name: str, x: float, fill: str | None) -> dict:
    vco = ({"background": [{"properties": {"show": _lit("true"), "color": {"solid": {"color": _lit(f"'{fill}'")}}}}]}
           if fill else {})
    return _visual_doc(name, "card", x, 116, 296, 96, vco=vco)


def _by_rule(res: dict, rule: str) -> list[dict]:
    return [f for f in res["findings"] if f["rule"] == rule]


def test_single_tinted_kpi_card_is_flagged_with_an_exact_fix(tmp_path: Path):
    row = {f"k{i}": _card(f"k{i}", 24 + i * 312, "#EAF1F8" if i == 0 else "#FFFFFF") for i in range(4)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": row}))
    [finding] = _by_rule(res, "kpi_fill_outlier")
    assert finding["id"] == "xray.kpi_fill_outlier|page=p1|visual=k0"
    assert finding["severity"] == "review"
    [op] = finding["fix"]
    assert op["file"] == "definition/pages/p1/visuals/k0/visual.json"
    assert (op["from"], op["to"]) == ("'#EAF1F8'", "'#FFFFFF'")
    assert "Exact Fixes" in format_xray_markdown(res)


def test_uniform_or_two_tone_kpi_rows_are_not_flagged(tmp_path: Path):
    uniform = {f"k{i}": _card(f"k{i}", 24 + i * 312, "#FFFFFF") for i in range(4)}
    two_tone = {f"k{i}": _card(f"k{i}", 24 + i * 312, "#EAF1F8" if i < 2 else "#FFFFFF") for i in range(4)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": uniform, "p2": two_tone}))
    assert _by_rule(res, "kpi_fill_outlier") == []


def test_truncated_bar_axis_is_flagged_but_line_axis_is_not(tmp_path: Path):
    start = {"valueAxis": [{"properties": {"start": _lit("500D")}}]}
    page = {"bar": _visual_doc("bar", "clusteredColumnChart", 24, 116, 600, 400, objects=start),
            "line": _visual_doc("line", "lineChart", 648, 116, 600, 400, objects=start)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": page}))
    [finding] = _by_rule(res, "truncated_bar_axis")
    assert finding["visual"] == "bar"
    assert finding["fix"][0]["to"] == "0D"


def test_shared_bar_colors_flag_a_hidden_grouping_but_one_color_per_bar_does_not(tmp_path: Path):
    def bars(name: str, colors: list[str]) -> dict:
        points = [_dp_entry("Hub", "Name", f"H{i}", c) for i, c in enumerate(colors)]
        doc = _visual_doc(name, "clusteredBarChart", 24, 116, 600, 400, objects={"dataPoint": points})
        doc["visual"]["query"] = {"queryState": _cat_query("Hub", "Name")}
        return doc
    page = {"grouped": bars("grouped", ["#111111", "#222222", "#111111", "#333333", "#222222"]),
            "per_bar": bars("per_bar", ["#111111", "#222222", "#333333"])}
    page["per_bar"]["position"]["x"] = 648
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": page}))
    assert [f["visual"] for f in _by_rule(res, "multi_color_bars")] == ["grouped"]


def test_findings_are_stable_and_survive_wrong_shaped_values(tmp_path: Path):
    odd = _card("k0", 24, None)
    odd["visual"]["visualContainerObjects"] = {"background": [{"properties": {"color": {"solid": {"color": 7}}}}]}
    odd["position"]["x"] = 24.5
    row = {"k0": odd, **{f"k{i}": _card(f"k{i}", 24 + i * 312, "#FFFFFF") for i in range(1, 4)}}
    report = _make_minimal_report(tmp_path / "R.Report", {"p1": row})
    first, second = xray_report(report), xray_report(report)
    assert first["findings"] == second["findings"]
    [frac] = _by_rule(first, "fractional_position")
    assert frac["fix"] == [{"file": "definition/pages/p1/visuals/k0/visual.json", "op": "replace",
                            "pointer": "/position/x", "from": 24.5, "to": 24}]
    # Malformed fill: still reported as an outlier, but no fix is invented for it.
    [outlier] = _by_rule(first, "kpi_fill_outlier")
    assert outlier["fix"] is None
    json.dumps(first)


def test_off_canvas_visual_is_reported_but_does_not_poison_the_spacing_audit(tmp_path: Path):
    page = {"k0": _card("k0", 24, None), "k1": _card("k1", 340, None),
            "far": _visual_doc("far", "card", 1200, 116, 296, 96)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": page}))
    assert res["status"] != "blocked"
    assert res["spacing_audit"]["status"] != "unknown"
    assert [f["visual"] for f in _by_rule(res, "off_canvas")] == ["far"]


@pytest.mark.parametrize("x,lopsided", [(880.08, False), (900, False), (500, True)])
def test_page_margins_count_visuals_at_the_page_edge(tmp_path: Path, x, lopsided):
    """Ends at 1280.08 (rounding), 1300 (off the page, so the edge is unknown) or 900 (really lopsided)."""
    page = {"a": _visual_doc("a", "card", 0, 0, 851, 96), "b": _visual_doc("b", "card", x, 300, 400, 96)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": page}))
    assert bool(_by_rule(res, "page_margin_asymmetry")) is lopsided


def test_same_highlight_on_every_page_is_advisory_not_a_regression(tmp_path: Path):
    def row():
        return {f"k{i}": _card(f"k{i}", 24 + i * 312, "#EAF1F8" if i == 0 else "#FFFFFF") for i in range(4)}
    res = xray_report(_make_minimal_report(tmp_path / "R.Report", {"p1": row(), "p2": row()}))
    assert {f["severity"] for f in _by_rule(res, "kpi_fill_outlier")} == {"advisory"}


def test_a_page_with_only_some_of_the_usual_values_is_not_odd():
    def odd(values):
        drift = [{"dimension": "container_padding_table", "values_by_page": values}]
        return [f["message"] for f in flat_findings({"cross_page_drift": drift}, {})]

    usual = {"a": ["8", "unset"], "b": ["8", "unset"]}
    assert odd({**usual, "c": ["8"]}) == []  # one of its tables was removed
    assert "c=['12']" in odd({**usual, "c": ["12"]})[0] and "c=['12', '8']" in odd({**usual, "c": ["12", "8"]})[0]
