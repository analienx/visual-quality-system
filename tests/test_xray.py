"""Tests for vqs xray: fast, low-noise whole-report PBIR X-ray CLI and MCP tool."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from vqs.cli import main as cli_main
from vqs.mcp.server import PROTOCOL_VERSION, handle_message
from vqs.xray import SCHEMA, main_xray, xray_report

CONTOSO_PBIP = (
    Path(__file__).resolve().parent.parent
    / "examples"
    / "contoso-retail-verified"
    / "Contoso Retail.pbip"
)


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _make_minimal_report(root: Path, pages: dict[str, dict[str, dict]]) -> Path:
    """Create a valid minimal PBIR report with arbitrary pages and visual docs."""
    _write_json(root / "definition.pbir", {"version": "4.0", "datasetReference": {}})
    _write_json(root / "definition" / "version.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0",
    })
    _write_json(root / "definition" / "report.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json",
        "themeCollection": {"baseTheme": {"name": "CY24SU10"}},
    })
    page_order = list(pages.keys())
    _write_json(root / "definition" / "pages" / "pages.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": page_order,
    })
    for pid, visuals in pages.items():
        pdir = root / "definition" / "pages" / pid
        _write_json(pdir / "page.json", {
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json",
            "name": pid,
            "displayName": pid,
            "width": 1280,
            "height": 720,
        })
        for vid, vdoc in visuals.items():
            _write_json(pdir / "visuals" / vid / "visual.json", vdoc)
    return root


def _visual_doc(
    name: str,
    vtype: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    objects: dict | None = None,
    vco: dict | None = None,
    query_state: dict | None = None,
    hidden: bool = False,
    parent_group: str | None = None,
) -> dict:
    doc: dict = {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.7.0/schema.json",
        "name": name,
        "position": {"x": x, "y": y, "width": w, "height": h, "z": 1000},
        "visual": {
            "visualType": vtype,
            "objects": objects or {},
            "visualContainerObjects": vco or {},
        },
    }
    if query_state is not None:
        doc["visual"]["query"] = {"queryState": query_state}
    if hidden:
        doc["isHidden"] = True
    if parent_group:
        doc["parentGroupName"] = parent_group
    return doc


def _dp_entry(entity: str, prop: str, lit_val: str, hex_color: str) -> dict:
    return {
        "properties": {
            "fill": {"solid": {"color": {"expr": {"Literal": {"Value": f"'{hex_color}'"}}}}},
        },
        "selector": {
            "data": [{
                "scopeId": {
                    "Comparison": {
                        "ComparisonKind": 0,
                        "Left": {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}},
                        "Right": {"Literal": {"Value": f"'{lit_val}'"}},
                    },
                },
            }],
        },
    }


def _cat_query(entity: str, prop: str) -> dict:
    return {
        "Category": {
            "projections": [{
                "field": {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}},
            }],
        },
    }


def test_xray_detects_real_contoso_cross_page_color_table_and_spacing_issues():
    res = xray_report(CONTOSO_PBIP)
    assert res["schema"] == SCHEMA
    assert res["status"] == "attention"
    assert res["summary"]["page_count"] == 5
    assert res["summary"]["visible_overlaps"] == 0
    assert res["summary"]["fractional_positions"] == 1

    drift_dims = {d["dimension"] for d in res["cross_page_drift"]}
    assert {
        "outer_margin_bottom",
        "header_textbox_convention",
        "page_title_font_size",
        "kpi_row_top_y_px",
        "kpi_label_weight",
        "border_radius_card_px",
        "chart_gridline_style",
    } <= drift_dims

    # Semantic color observations catch unpinned donut + 3 multi-color bar charts.
    ca = res["color_audit"]
    assert any(u["visual_id"] == "sales-by-channel" for u in ca["unpinned_shared_dimensions"])
    assert len(ca["multi_color_bars"]) == 3

    # Table utilization catches both fitToContent wide matrices.
    assert len(res["table_utilization"]) == 2
    assert any("never that a report is well-designed" in lim for lim in res["limitations"])


def test_xray_harmonized_report_returns_no_static_alerts(tmp_path: Path):
    solid_va = [{"properties": {"gridlineStyle": {"expr": {"Literal": {"Value": "'solid'"}}}}}]
    pad8 = [{"properties": {s: {"expr": {"Literal": {"Value": "8D"}}} for s in ("top", "right", "bottom", "left")}}]
    border8 = [{"properties": {"show": {"expr": {"Literal": {"Value": "true"}}}, "radius": {"expr": {"Literal": {"Value": "8D"}}}}}]
    grow = [{"properties": {"columnAdjustment": {"expr": {"Literal": {"Value": "'growToFit'"}}}}}]

    def _page_visuals():
        return {
            "Title": _visual_doc("Title", "textbox", 24, 24, 608, 42),
            "Subtitle": _visual_doc("Subtitle", "textbox", 24, 66, 608, 34),
            "Slicer": _visual_doc(
                "Slicer", "slicer", 960, 24, 296, 76,
                vco={"border": border8, "padding": [{"properties": {"top": {"expr": {"Literal": {"Value": "0D"}}}}}]},
            ),
            "Ch1": _visual_doc(
                "Ch1", "clusteredBarChart", 24, 116, 608, 280,
                objects={"valueAxis": solid_va},
                vco={"border": border8, "padding": pad8},
            ),
            "Tbl1": _visual_doc(
                "Tbl1", "pivotTable", 648, 116, 608, 280,
                objects={"columnHeaders": grow},
                vco={"border": border8, "padding": pad8},
                query_state={"Rows": {"projections": [{}]}, "Values": {"projections": [{}, {}]}},
            ),
        }

    report = _make_minimal_report(tmp_path / "Clean.Report", {"p1": _page_visuals(), "p2": _page_visuals()})
    res = xray_report(report)
    assert res["status"] == "no_static_alerts"
    assert res["verdict"] == "pass"
    assert res["cross_page_drift"] == []
    assert res["table_utilization"] == []
    assert res["spacing_audit"]["finding_count"] == 0
    assert res["color_audit"]["same_value_conflicts"] == []
    assert res["color_audit"]["multi_color_bars"] == []


def test_xray_detects_same_value_color_conflict_and_ignores_hidden_overlap(tmp_path: Path):
    p1 = {
        "ch1": _visual_doc(
            "ch1", "clusteredBarChart", 24, 24, 500, 300,
            objects={"dataPoint": [_dp_entry("Dim Store", "Channel", "Online", "#11AA88")]},
            query_state=_cat_query("Dim Store", "Channel"),
        ),
        # Hidden visual overlapping ch1 must NOT count as a visible overlap.
        "hidden_box": _visual_doc("hidden_box", "clusteredBarChart", 24, 24, 500, 300, hidden=True),
    }
    p2 = {
        "ch2": _visual_doc(
            "ch2", "clusteredBarChart", 24, 24, 500, 300,
            objects={"dataPoint": [_dp_entry("Dim Store", "Channel", "Online", "#E6B84C")]},
            query_state=_cat_query("Dim Store", "Channel"),
        ),
    }
    report = _make_minimal_report(tmp_path / "Conflict.Report", {"p1": p1, "p2": p2})
    res = xray_report(report)
    assert res["summary"]["visible_overlaps"] == 0
    assert res["summary"]["hidden_visuals"] == 1
    conflicts = res["color_audit"]["same_value_conflicts"]
    assert len(conflicts) == 1
    assert conflicts[0]["field"] == "Dim Store.Channel"
    assert conflicts[0]["value"] == "Online"
    assert set(conflicts[0]["colors"]) == {"#11AA88", "#E6B84C"}


def test_xray_baseline_diff_identifies_only_changed_pages_and_global_theme_change(tmp_path: Path):
    base_pages = {
        "p1": {"c1": _visual_doc("c1", "card", 24, 24, 300, 100)},
        "p2": {"c2": _visual_doc("c2", "card", 24, 24, 300, 100)},
        "p3": {"c3": _visual_doc("c3", "card", 24, 24, 300, 100)},
    }
    base = _make_minimal_report(tmp_path / "Base.Report", base_pages)
    edited = tmp_path / "Edited.Report"
    shutil.copytree(base, edited)

    # Modify ONLY p2
    v2_path = edited / "definition" / "pages" / "p2" / "visuals" / "c2" / "visual.json"
    v2 = json.loads(v2_path.read_text(encoding="utf-8"))
    v2["position"]["width"] = 320
    v2_path.write_text(json.dumps(v2, indent=2), encoding="utf-8")

    res = xray_report(edited, baseline=base)
    bdiff = res["baseline_diff"]
    assert bdiff["global_changed"] is False
    assert bdiff["changed_pages"] == ["p2"]
    assert bdiff["unchanged_pages"] == ["p1", "p3"]
    assert bdiff["recommended_recapture_pages"] == ["p2"]

    # Now mutate global report.json -> forces recapture of all 3 pages.
    rep_json = edited / "definition" / "report.json"
    rd = json.loads(rep_json.read_text(encoding="utf-8"))
    rd["layoutOptimization"] = "None"
    rep_json.write_text(json.dumps(rd, indent=2), encoding="utf-8")
    res_global = xray_report(edited, baseline=base)
    assert res_global["baseline_diff"]["global_changed"] is True
    assert res_global["baseline_diff"]["recommended_recapture_pages"] == ["p1", "p2", "p3"]


def test_xray_malformed_json_fails_closed_and_non_ascii_path_works(tmp_path: Path):
    # 1. Malformed visual.json fails closed without crashing.
    bad = _make_minimal_report(tmp_path / "Bad.Report", {"p1": {"c1": _visual_doc("c1", "card", 24, 24, 200, 100)}})
    (bad / "definition" / "pages" / "p1" / "visuals" / "c1" / "visual.json").write_text("{not-json", encoding="utf-8")
    payload, _text, rc = main_xray(bad, fmt="json")
    assert payload["status"] == "blocked"
    assert payload["verdict"] == "blocked"
    assert rc == 2

    # 1b. Wrong-shaped but valid JSON fails closed without crashing.
    (bad / "definition" / "pages" / "p1" / "visuals" / "c1" / "visual.json").write_text(
        json.dumps(["wrong-shape"]), encoding="utf-8",
    )
    payload_shape, _text2, rc2 = main_xray(bad, fmt="json")
    assert payload_shape["status"] == "blocked"
    assert rc2 == 2

    # 2. Non-ASCII PBIR path succeeds cleanly.
    non_ascii = _make_minimal_report(
        tmp_path / "Přehled prodeje.Report",
        {"p1": {"c1": _visual_doc("c1", "card", 24, 24, 200, 100)}},
    )
    res_ok = xray_report(non_ascii)
    assert res_ok["status"] == "no_static_alerts"
    assert res_ok["summary"]["page_count"] == 1


def test_xray_cli_and_mcp_roundtrip(tmp_path: Path):
    report = _make_minimal_report(tmp_path / "CliDemo.Report", {"p1": {"c1": _visual_doc("c1", "card", 24, 24, 200, 100)}})
    out_md = tmp_path / "xray.md"
    rc = cli_main(["xray", str(report), "--format", "markdown", "--out", str(out_md)])
    assert rc == 0
    md_text = out_md.read_text(encoding="utf-8")
    assert "# VQS X-Ray (NO STATIC ALERTS)" in md_text
    assert "## Static Limitations" in md_text

    # MCP roundtrip
    session: dict = {}
    handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }, session)
    handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    resp = handle_message({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "vqs_xray", "arguments": {"report_dir": str(report)}},
    }, session)
    assert resp is not None and "error" not in resp
    envelope = json.loads(resp["result"]["content"][0]["text"])
    assert envelope["schema"] == SCHEMA
    assert envelope["status"] == "no_static_alerts"
